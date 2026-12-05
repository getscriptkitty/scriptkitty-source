#!/usr/bin/env python3
"""ScriptKitty for Windows: a diary of every change, and the old version kept first.

Pure Python 3 standard library plus ctypes. One file, two halves.

  python win.py serve      runs as SYSTEM (a scheduled task at boot, see packaging/install-win.ps1)
  python win.py status | list | mark | undo N | back TIME|mN

THE SHAPE (decided by the owner, not changed here)
  Local. A diary of every change. Edits and deletes keep the old version first; creates get a
  diary line only. No kernel driver, no entitlement. Deletes and saves that replace a file by
  rename: a hard link ("pointer trick") made earlier, in <drive>:\\.scriptkitty\\links\\<volume
  serial>-<file id>. Edits in place (same file id, so a link would show the new bytes): a Volume
  Shadow Copy, at most one a minute and only when an in-place change was seen since the newest
  copy ("pruned when empty": a quiet minute makes no copy). Never more than 48 copies of OURS per
  volume (Windows keeps 64 per volume, shared with System Restore); our oldest goes first; a copy
  we did not make is never touched. And since deleting a copy makes Windows delete every OLDER copy
  of that volume first (Volsnap 95, real run 7), ours are deleted only while every older copy of
  the volume is ours too (copies_safe_to_delete): above a restore point, ours stay, and at the cap
  no new copy is made.

THE TOOL IS AN UNDO BUTTON, NEVER A JUDGE. It never blocks, refuses, delays or warns a program.
  Events are read after the fact (ReadDirectoryChangesW), nothing is held. When it cannot keep
  something the change has already gone through; the diary line says "none" and why; a go-back
  over it names that file and the command ends with exit code 1.

GO-BACK (back TIME|mN, undo N)
  - First it keeps how every file is NOW (a hard link, or a copy into <drive>:\\.scriptkitty\\back
    when the old version comes from a shadow copy), writes a diary line for it, and prints a
    bookmark; `back mK` on that bookmark takes the go-back back.
  - Then it puts the old version back (a temp file next to it, then a rename over it; for a file
    that is open in another program: in-place overwrite, only when "now" was kept as a copy).
  - Per file, the version at TIME is the one kept before the FIRST change after TIME. A shadow
    copy is used only when no other change to that file falls between the copy and TIME; else the
    file is named "a program was writing then", left as it is, exit 1 (same rule as Linux).
  - A file CREATED after TIME is LEFT IN PLACE and listed as "made after that time; left as it is".
    (The Linux version removes made files; this port does not. Exception: a file that a go-back of
    ours put back is removed when that go-back is taken back, and only if still unchanged.)
  - Since 30 Nov (limits.html line 86) the put-back also gives the file back how it looked: its read-only, hidden,
    system, archive and not-indexed flags and its access rules (the DACL, and whether it takes its folder's rules),
    read from the version put back (the shadow copy's file, or the kept link) and set on the file once it is in place.
    A read-only file in the way is made writable for the rename only. Flags or rules that cannot be set again are
    named, and the go-back ends with an error. Not restored: alternate data streams; ownership only as the line's owner.
  - Exit 0 when everything was put back, 1 if any file could not be, with the reason in plain words.

KNOWN LIMITS (read in the code, not measured)
  - Events arrive after the write: a delete of a file we never linked (made and deleted within a
    moment, or open without FILE_SHARE_DELETE at link time) has no old version; the line says so.
  - A REMOVED event for a name we never indexed (a folder, or a file made and deleted too fast) is
    not diaried.
  - Bursts: a MODIFIED line for a path is skipped when the previous one for it was < 0.5 s ago and
    names the same shadow copy; a go-back to a moment inside such a burst may be less exact.
  - A copy is "before" a change if its recorded time is earlier than the time the watcher thread saw
    the event. A write landing during the copy's own creation can be inside it and still be named
    as not covered by it (the safe direction), or at event-lag scale the other way.
  - Changes while the service is down are not in the diary (the next start only indexes).
  - Our hard links hold deleted data until the keep time (default 24 h) ends.
  - Any open handle on a file makes a program's rename over it fail with access denied (MoveFileEx error 5, whatever
    the share mode; measured 11-24 on Windows 11 24H2). The watcher's own look at a file is therefore guarded by a
    Read-Handle oplock and closed the moment a rename, delete or write wants the file (_OplockGuard, _NtAt.meta).
    The open asks for the oplock in the same step (FILE_OPEN_REQUIRING_OPLOCK), so a rename that comes first waits for it.
    And the watcher lets go of the file as soon as its link is made (Platform.held reads what the line needs at the look;
    Watcher._seen_file calls let_go): while we hold it, a rename over it waits for the guard thread, which needs the GIL.
    Not guarded: the by-name reads (os.stat, os.path.exists) other paths make. A file another program still holds open
    for writing gets no oplock; the watcher lets go of it and looks again a moment later (Keeper.writing), and keeps an
    unguarded handle only after WRITING_SECS, or when something else about the file comes first (item 2, 28 Nov).

NOT TESTED  (nothing here has ever run on Windows; "compiles and the fake-platform checks pass" is
all that is claimed. Everything below was written from memory and may be wrong.)
  ctypes signatures, via ctypes.WinDLL('kernel32', use_last_error=True):
   - CreateFileW(LPCWSTR, DWORD, DWORD, LPVOID, DWORD, DWORD, HANDLE) -> HANDLE (restype wintypes.HANDLE);
     a failed call returns INVALID_HANDLE_VALUE (-1), which I compare as c_void_p(-1).value.
   - ReadDirectoryChangesW(HANDLE, LPVOID, DWORD, BOOL, DWORD, LPDWORD, LPVOID, LPVOID) -> BOOL, called
     synchronously (no OVERLAPPED), one daemon thread per root, 64 KB buffer.
  constants: FILE_LIST_DIRECTORY=0x1; share mode 7 (READ|WRITE|DELETE); OPEN_EXISTING=3;
   FILE_FLAG_BACKUP_SEMANTICS=0x02000000; FILE_NOTIFY_CHANGE_FILE_NAME=0x1, DIR_NAME=0x2, SIZE=0x8,
   LAST_WRITE=0x10; actions ADDED=1 REMOVED=2 MODIFIED=3 RENAMED_OLD=4 RENAMED_NEW=5; ERROR_NOTIFY_ENUM_DIR=1022
   (buffer overflow; I also treat "returned 0 bytes" as overflow).
  struct layout: FILE_NOTIFY_INFORMATION = DWORD NextEntryOffset, DWORD Action, DWORD FileNameLength (bytes),
   then UTF-16-LE name, parsed with struct '<III' at offset 0..12 and the name at +12.
  Python behaviour assumed on Windows (instead of ctypes): os.link calls CreateHardLinkW; os.stat gives
   st_dev = volume serial and st_ino = NTFS file id and st_nlink = link count on this Python (3.8+ assumed,
   3.12 changed some of this); os.replace over an existing file works (MoveFileEx REPLACE_EXISTING) and fails
   with PermissionError when the target is open without FILE_SHARE_DELETE; msvcrt.locking(LK_NBLCK, 1).
  Windows error numbers I map to words: 32 sharing violation, 5 access denied, 1142 too many links,
   1 invalid function (not NTFS), 112 disk full.
  command flags:
   - powershell.exe -NoProfile -NonInteractive -Command <script>; the volume goes in through the
     environment variable SK_VOL, never into the script text.
   - Invoke-CimMethod -ClassName Win32_ShadowCopy -MethodName Create -Arguments @{Volume=..;
     Context='ClientAccessible'} (property names ReturnValue, ShadowID); Get-CimInstance Win32_ShadowCopy
     with properties ID, DeviceObject, VolumeName.
   - vssadmin delete shadows /shadow={GUID} /quiet
   - icacls <dir> /inheritance:r /grant:r *S-1-5-18:(OI)(CI)F *S-1-5-32-544:(OI)(CI)F (the users\\<SID> folders)
   - attrib +h <dir>
  shadow paths: DeviceObject is assumed to read like \\\\?\\GLOBALROOT\\Device\\HarddiskVolumeShadowCopyN and
   that Python open() accepts <DeviceObject>\\<path without drive>. Whether SYSTEM may read it: assumed.
  NTFS: 1024 links per file (taken from the owner's brief); a link to a file open without
   FILE_SHARE_DELETE is assumed to be refused sometimes (the owner's note); I never relied on either.
  The window's put-back (InProfile, class _NtAt), ctypes on ntdll and kernel32, run here only against a fake:
   - NtCreateFile(PHANDLE, ACCESS_MASK, POBJECT_ATTRIBUTES, PIO_STATUS_BLOCK, PLARGE_INTEGER, ULONG attrs, ULONG
     share, ULONG disposition, ULONG options, PVOID, ULONG) -> NTSTATUS, read as unsigned; anything but 0 is a refusal.
     OBJECT_ATTRIBUTES {ULONG Length; HANDLE RootDirectory; PUNICODE_STRING; ULONG Attributes; PVOID; PVOID} (48 bytes
     on x64), Attributes OBJ_CASE_INSENSITIVE 0x40 | OBJ_DONT_REPARSE 0x1000 (Windows 10 1709 or later assumed);
     UNICODE_STRING {USHORT Length, USHORT MaximumLength (bytes, no NUL counted); PWSTR}; IO_STATUS_BLOCK {PVOID; ULONG_PTR}.
     options always FILE_SYNCHRONOUS_IO_NONALERT 0x20 | FILE_OPEN_REPARSE_POINT 0x200000, plus FILE_DIRECTORY_FILE 0x1
     or FILE_NON_DIRECTORY_FILE 0x40; dispositions FILE_OPEN 1, FILE_CREATE 2, FILE_OPEN_IF 3; FILE_ATTRIBUTE_NORMAL 0x80.
     access: folders FILE_LIST_DIRECTORY 0x1 | FILE_ADD_FILE 0x2 | FILE_ADD_SUBDIRECTORY 0x4 | FILE_TRAVERSE 0x20 |
     FILE_READ_ATTRIBUTES 0x80 | SYNCHRONIZE 0x100000, share 7; read FILE_READ_DATA 0x1 | 0x80 | SYNCHRONIZE, share 7;
     write and create FILE_WRITE_DATA 0x2 | 0x80 | FILE_WRITE_ATTRIBUTES 0x100 | SYNCHRONIZE, share 3 (create: 0);
     rename and delete DELETE 0x10000 | 0x80 | SYNCHRONIZE, share 7.
   - The profile folder: CreateFileW with the folder access above, share 7, OPEN_EXISTING 3,
     FILE_FLAG_BACKUP_SEMANTICS 0x02000000 | FILE_FLAG_OPEN_REPARSE_POINT 0x00200000.
   - A shadow copy's profile folder (the old version of an in-place edit): the same walk from
     the copy's GLOBALROOT device path + the profile without the drive, read-only (folders without
     FILE_ADD_FILE / FILE_ADD_SUBDIRECTORY: the copy cannot be written, and asking may be refused).
   - Every handle: GetFileInformationByHandleEx(h, FileAttributeTagInfo 9, FILE_ATTRIBUTE_TAG_INFO {DWORD; DWORD}, 8);
     FILE_ATTRIBUTE_DIRECTORY 0x10 must match what was asked; FILE_ATTRIBUTE_REPARSE_POINT 0x400 refuses a file, and
     a folder only when the tag has the name-surrogate bit 0x20000000 (a junction 0xA0000003, a symbolic link
     0xA000000C): a OneDrive folder's cloud tag lacks it, and every open below a held folder is relative to it.
  The watcher and the store (class _NtAt too, also only against a fake here; the logic runs on the Pi as _PosixAt):
   - Every file and folder under a watched root is opened relative to the folder above it as above. A folder is
     listed with GetFileInformationByHandleEx(h, FileFullDirectoryRestartInfo 15, then FileFullDirectoryInfo 14,
     64 KB) until error 18; FILE_FULL_DIR_INFO read at NextEntryOffset 0, FileAttributes 56, FileNameLength 60,
     FileName 68. One name is opened with FILE_READ_ATTRIBUTES | FILE_WRITE_ATTRIBUTES | SYNCHRONIZE, share 7, no
     folder option. Its key: FileIdInfo 18 {ULONGLONG VolumeSerialNumber; BYTE FileId[16]} as '%x-%x' (serial, the id
     as a little-endian number), assumed to equal os.stat's st_dev and st_ino on Python 3.12+; size from
     FileStandardInfo 1 {LARGE_INTEGER; LARGE_INTEGER EndOfFile; ...}. Its store link: NtSetInformationFile
     FileLinkInformation 11 with the rename's layout (ReplaceIfExists 0, RootDirectory = the held links folder);
     FILE_WRITE_ATTRIBUTES on the file assumed enough; 0xC0000035 (already there) is fine.
   - Our folders (state, <volume>\\.scriptkitty, its links): CreateDirectoryW with SECURITY_ATTRIBUTES {DWORD; PVOID;
     BOOL} holding the SDDL D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA) (ConvertStringSecurityDescriptorToSecurityDescriptorW,
     revision 1), error 183 = already there; then CreateFileW as for the profile folder plus READ_CONTROL 0x20000 |
     WRITE_DAC 0x40000; no reparse point of any kind; GetSecurityInfo(h, SE_FILE_OBJECT 1, OWNER 1) and
     ConvertSidToStringSidW: S-1-5-18 or S-1-5-32-544, else refused; SetSecurityInfo(h, 1, DACL 4 | PROTECTED
     0x80000000, NULL, NULL, the SDDL's DACL from GetSecurityDescriptorDacl, NULL).
   - A put-back's look (limits.html line 86): a name opened as above with FILE_READ_ATTRIBUTES | READ_CONTROL |
     SYNCHRONIZE (to read) or also FILE_WRITE_ATTRIBUTES | WRITE_DAC (to set); outside a profile CreateFileW with the
     same access, OPEN_EXISTING, BACKUP_SEMANTICS | OPEN_REPARSE_POINT, SeRestorePrivilege on, and GetFinalPathNameByHandleW
     must give back the path. Flags: GetFileInformationByHandleEx(h, FileBasicInfo 0, FILE_BASIC_INFO), FileAttributes
     at 32, of which READONLY 0x1 | HIDDEN 0x2 | SYSTEM 0x4 | ARCHIVE 0x20 | NOT_CONTENT_INDEXED 0x2000 are carried;
     set with NtSetInformationFile FileBasicInformation 4, every time 0 (unchanged), 0 attributes sent as NORMAL 0x80.
     Rules: GetSecurityInfo(h, 1, DACL 4) and ConvertSecurityDescriptorToStringSecurityDescriptorW(sd, 1, 4, &s, NULL);
     set back from that SDDL with ConvertStringSecurityDescriptorToSecurityDescriptorW + GetSecurityDescriptorDacl and
     SetSecurityInfo(h, 1, 4 | PROTECTED 0x80000000 when the SDDL's D: flags hold P, else UNPROTECTED 0x20000000, ...).
     Assumed, to be measured on the VM: with UNPROTECTED the ACEs marked ID are taken from the folder again; with
     PROTECTED they are kept as given. A rename over a READONLY file is refused (access denied): the flag is taken off
     the file in the way first and put back on it if the rename still fails.
   - NtSetInformationFile(HANDLE, PIO_STATUS_BLOCK, PVOID, ULONG, FILE_INFORMATION_CLASS int) with
     FileRenameInformation 10: {BOOLEAN ReplaceIfExists (=1) at 0, HANDLE RootDirectory (the held folder) at 8,
     ULONG FileNameLength (bytes) at 16, WCHAR FileName at 20}, length = sizeof the whole struct; FileDispositionInformation
     13: one BOOLEAN 1; FileEndOfFileInformation 20: LARGE_INTEGER 0; FileBasicInformation 4 {4 x LARGE_INTEGER; ULONG}
     (40 bytes), 0 = unchanged, times as 100 ns since 1601 (unix ns // 100 + 116444736000000000), result ignored.
   - ReadFile / WriteFile (HANDLE, LPVOID, DWORD, LPDWORD, NULL) on the synchronous handle; FlushFileBuffers; CloseHandle.
   - NTSTATUS read as: 0xC000050B REPARSE_POINT_ENCOUNTERED, 0xC0000034 / 0xC000003A not found, 0xC0000035 name
     collision, 0xC0000103 NOT_A_DIRECTORY, 0xC00000BA FILE_IS_A_DIRECTORY, 0xC0000022 access denied, 0xC0000043
     sharing violation, 0xC0000056 delete pending, 0xC0000121 cannot delete, 0xC000007F disk full, 0xC0000033 name
     invalid, 0xC000000D invalid parameter; others: RtlNtStatusToDosError and the number.
  Also unverified: Windows deleting our shadow copies on its own when shadow storage fills (handled by
   reconciling with the list each tick); Win32_ShadowCopy.Create working for ClientAccessible on every
   client edition; ReFS (file ids are 128-bit there and os.stat truncates).
"""
import argparse
import collections
import contextlib
import errno
import hashlib
import itertools
import json
import math
import os
import queue
import re
import shutil
import stat as statmod
import struct
import subprocess
import sys
import textwrap
import threading
import time

ADDED, REMOVED, MODIFIED, RENAMED_OLD, RENAMED_NEW = 1, 2, 3, 4, 5
KEEP_SECS = 86400.0
# The window's view (see Views): per person, in <state>\\users\\<SID>\\
VIEW_EVERY = 2.0        # at most this often
HEARTBEAT = 10.0        # view.json is written at least this often; the window calls the service down after 30 s
BEAT_EVERY = 5.0        # while a long step runs, the heartbeat thread rewrites view.json at least this often
# How long each kind of step may go without the loop stamping its progress before the heartbeat stops saying "busy" and
# lets the view go stale (the window then says the service is not there, and that is true: a step this long is stuck).
# The vssadmin and PowerShell calls inside a step each time out at 300 s, so a snapshot (a list, a delete, a create)
# gets three of them; the window gives up on a go-back after 600 s, so a go-back gets no more than that.
BEAT_LIMITS = {'snapshot': 900.0, 'prune': 900.0, 'batch': 600.0, 'goback': 600.0, 'scan': 600.0, 'list': 900.0}
# Steps the loop vouches for (the view stays fresh) but the person is NOT told about: looking at Windows' list of copies is
# not taking one, and the loop does it on every pass (run 7: "busy snapshot" for 9m50s; runs 8 and 10: the header stayed on
# "Taking a snapshot; one moment." after the snapshot was done).
QUIET_STEPS = ('list',)
BEAT_DEFAULT = 300.0
# How far behind its own watchers the service is (Lag; the diary-gap finding, break case 9 on VM 118, 2026-11-26: the loop was
# minutes behind its queue, and `sk mark` and `sk back` read a diary that did not hold the wreck yet, then said "put back: 0;
# not put back: 0" with exit 0). The service writes <state>\\progress.json at least this often, from the heartbeat thread, so
# a loop busy for minutes inside one batch still says how far it has got.
PROGRESS_EVERY = 2.0
PROGRESS_STALE = 30.0   # a progress.json older than this (by the wall clock): the service has stopped or hangs as a whole
# lane clock-names-6: between two writes of progress.json (heartbeats, or the last one and the stop), the wall clock moving on
# by more than this less than the monotonic clock is the clock set back, not the two clocks' drift
CLOCK_BACK_TOL = 1.0
_PROGRESS_LOCK = threading.Lock()   # progress.json is written by the loop and by the heartbeat thread: one at a time
BACK_WAIT = 300.0       # `sk back` waits this long for the service to write down everything before it began, then refuses
MARK_WAIT = 60.0        # `sk mark` waits this long, then takes the bookmark anyway and says how far behind the service was
WINDOW_BEHIND = 3.0     # the window's go-back runs inside the loop: changes older than this not written down are written down first
WINDOW_DRAIN = 120.0    # for at most this long (Keeper.catch_up); still behind after it, or asked between a tick's steps: refused
# A rename flood (limits.html, Windows row 7, VM 118 12-01): an ordinary user swapped two of his own file names 751,941
# times in 60 s; each rename cost the loop two folder-by-folder opens, a store link and a diary line (about 610 events a
# second), so it was 11 minutes behind and refused every go-back meanwhile. As on Linux (daemon.py CHURN_N, rename-flood
# 1-3): a file we know that is renamed more than CHURN_N times in CHURN_S seconds (by the watcher's times) is churning;
# its further renames only move it in the maps (Keeper._fold_move), with no open and no line. The diary gets one "gap"
# line kind "fold-open" for the folder before the first rename it leaves out, and one kind "fold" (count, frm, to, open)
# when the folder has been quiet CHURN_S, at a go-back from the window, and at a stop. A start that finds an open one
# with no close writes the close itself (cut). A go-back over that stretch names the folder (FOLD_WHY) and leaves the
# names in it as they are. A rename onto a name we know (a replace: that file is gone) is never folded, nor is one into
# or out of a place not kept, a folder, or a file a look or a held REMOVED is waiting on.
CHURN_N, CHURN_S = 20, 1.0
FOLD_WHY = ('its names were changed %s between %s and %s, faster than they could be written down one by one, '
            'so the names in it were left as they are now')
FOLD_CUT = ('ScriptKitty stopped while this was going on (it did not get to count the renames), so this stretch runs '
            'until it started again')
FOLD_OPEN = ('its names were changed again and again from %s, faster than they could be written down one by one, and '
             'ScriptKitty has not written down when that stopped, so the names in it were left as they are now')
UNSEEN_MAX = 200000     # names the service was told of and found gone (Keeper.unseen), at most
UNSEEN_LATE = 5.0       # found gone this long after the watcher reported it: the loop was behind (not a file made and deleted in a blink)
UNSEEN_WHY = ('it was made while ScriptKitty was behind and deleted before ScriptKitty reached it, so no link to it was made, '
              'and no shadow copy holds it')
VIEW_SECS = 86400
VIEW_LINES = 2000
QUIET_LINES = 400       # of those, at most this many may be the system's own churn (see Views.cap_groups)
MINE_MAX = 5000
NO_SHADOW_YET = 'no shadow copy had been made before this change'
BUSY_CODE = 'return value 9'   # what create_shadow's reason says when Win32_ShadowCopy.Create returned 9 (another copy in progress)
BUSY_RETRY_WAIT = 5.0       # seconds before the one retry of a copy Windows was too busy to make
CLOUD_GAP = 60.0        # cloud calls of one person this close together, one after the other, are ONE burst in the list.
#                         Each call starts its own process and goes through the proxy, so an agent's four deletes on the real
#                         run were 13 s, 1 s and 1 s apart (2026-11-15): 4 s made two lines. A minute is one agent's run.
BACK_GAP = 10.0        # put-back lines this close together, one after the other, are ONE card in the notebook (a go-back of 2000 files is one)
GROUP_GAP = 2.0         # lines of one kind of file this close together are ONE change in the list (a burst, as on Linux)
ASK_MAX = 65536
# The window's undo and go-back run as SYSTEM and write into the person's own profile, where they can put a
# junction or a symbolic link in any folder, before or during the put-back. The plain put-back goes by path and
# would follow such a link (into System32: administrator rights for them). So the window's put-back runs on
# InProfile, which opens each folder from the profile down without following a link and writes relative to the
# folder it holds. Set this to False to answer the window with the administrator command instead.
WINDOW_UNDO = True
ASK_PER_PASS = 5
ASK_FLOOD = 100         # more waiting than this: the rest is deleted unread
ANSWER_KEEP = 600.0
REPARSE = 0x400         # FILE_ATTRIBUTE_REPARSE_POINT
SID_RE = re.compile(r'S-1-5-21(-\d+)+')
ASK_ID = re.compile(r'[A-Za-z0-9_-]{8,64}')
CAP = 48
INTERVAL = 60.0
# A copy of ours counts as cleared by Windows only when two looks at least this many seconds apart both miss it (run 9 finding
# 92: during a fast `sk mark` loop one look missed copies that vssadmin still listed, and the notebook said Windows cleared them).
CLEARED_CONFIRM_SECS = 5.0
# How often the service looks at Windows' list of copies (Platform.list_shadows, one PowerShell call that lists every disk's
# copies) when nothing it knows of can have changed it. Real run 22 (finding 170): looking on every pass of the loop, once per
# disk, was 795 of the service's 815 PowerShell calls, 0.56 calls a second and 79% of its time, while the PC sat quiet. Now a
# look is taken (Keeper._look_due): at the first tick; LOOK_EVERY seconds after the last look, for what ScriptKitty cannot see
# coming (a copy deleted by hand, or by Windows to make room when a restore point is made or the space limit is lowered);
# LOOK_SOON seconds after ScriptKitty itself made or deleted a copy of that disk (Windows may clear the oldest as a new copy
# goes in); LOOK_SOON seconds after a look that missed a copy, so the two looks some seconds apart that a cleared copy needs
# (CLEARED_CONFIRM_SECS, finding 92) still happen; and before every copy ScriptKitty makes (make_copy looks first, as before).
# Not read: Windows' System log between looks (a Volsnap event would say Windows cleared a copy, but a copy deleted by hand
# leaves none, finding 144, so the slow look is needed anyway, and reading the log is itself a PowerShell call).
LOOK_EVERY = 60.0
LOOK_SOON = CLEARED_CONFIRM_SECS
# A look is waited for by the service's loop, and while it waits no change is written down (real Windows run 27, finding 202 of
# run 26: the look's PowerShell, started 03:42:33 for its two Get-CimInstance queries, had used 2.9 s of CPU at 03:46:19 and
# still had no answer; every trace sample of the loop sat in list_shadows; two copies at 03:42:52 and 03:43:01 had no diary
# line until it ended at the 300 s every PowerShell call is allowed). So a look gives up: each CIM query is asked with
# -OperationTimeoutSec LOOK_CIM_SECS and -ErrorAction Stop (a query that timed out must not leave a part of the list, where our
# copies would read as gone), and the PowerShell is stopped at LOOK_TIMEOUT. A look that gave up reads as one that could not
# be read (None): no copy is judged gone by it, none is deleted, and the next look is LOOK_EVERY later.
LOOK_CIM_SECS = 30
LOOK_TIMEOUT = 40.0
# A PowerShell stopped at its timeout: its output pipes are waited for at most this long after the stop, then left (run 28,
# Platform._ps). So a look holds the loop at most LOOK_TIMEOUT + 2 * KILL_GRACE (the taskkill is bounded by it too).
KILL_GRACE = 3.0
# W41: even bounded, a look held the loop for all of its LOOK_TIMEOUT + 2 * KILL_GRACE, and make_copy and tick each took one.
# Now a look runs on a thread of its own (Keeper._look_start) and the loop waits for looks at most LIST_WAIT seconds a tick,
# tick's own and make_copy's together; a look that answers later is judged at the next tick, once (Keeper._look_take).
# LIST_STALL is the most the loop may stand still for a look: WINDOW_BEHIND, the most a change may wait unwritten before the
# window's go-back has to catch up first. make_copy takes the last list that answered when it answered at most LIST_TTL
# seconds ago, else asks for a new one within the tick's LIST_WAIT, else goes on with the last list that answered, however
# old; what such a list can get wrong, and how each is held, is in Keeper.make_copy.
LIST_STALL = WINDOW_BEHIND
LIST_WAIT = 1.5
LIST_TTL = 1.0
# n28 (real run 18, finding 144): a copy that is gone is said to be cleared BY WINDOWS only with Windows' own evidence, a System
# log Volsnap event of these ids for that volume between the look that last saw the copy and the look that missed it
# (Platform.volsnap_cleared). 33 is one event per copy (the oldest); 25, 35 and 36 take every copy of the volume.
WINDOWS_CLEARED_EVENTS = (25, 33, 35, 36)
VOLSNAP_ALL = (25, 35, 36)
VOLSNAP_SLACK = 2.0     # seconds either side of the looks: the event is written as the copy goes
# os.replace on Windows fails with PermissionError (WinError 5, or 32) while another reader, or the antivirus, has the target or
# the temp file open without FILE_SHARE_DELETE; it passes a moment later. Tried this often, this far apart (run 9 finding 90).
REPLACE_TRIES = 20
REPLACE_WAIT = 0.05
COALESCE = 0.5
# Windows reports one write twice: a second MODIFIED event for the same file 18 to 37 s later (findings 27 and 32, five D: files,
# the same size, the same shadow copy, no other write). A change of the same size kept from the same shadow copy within this
# many seconds of the first, and with the file's last-write time (and change time, and USN, where read) unchanged since that
# first line, is that echo and gets no line of its own; the first line already keeps the old version. A real second write moves
# the last-write time, or (a copy that keeps its source's) the USN, so it still gets one (a go-back to a moment between two
# edits of one shadow interval needs both lines to know it cannot be exact).
LATE_ECHO = 120.0
DEFAULT_ROOTS = ['C:\\Users']
DEFAULT_STATE = 'C:\\ProgramData\\ScriptKitty'

_SKIP = ('\\appdata\\local\\temp\\', '\\.scriptkitty\\', '\\$recycle.bin\\', '\\programdata\\scriptkitty\\',
         '\\appdata\\local\\scriptkitty\\', '\\system volume information\\')      # the window's and the cat's own small files (icons, the address file)
_SKIP_PREFIX = []       # our own state folder, whatever it is called (a test or SK_STATE): set by Keeper
# Browser and app caches are only caches under AppData. A folder called "cache" in a project is the
# user's own data (first real-agent run on Windows: build\cache was never watched, so it was deleted
# for good), so these are skipped only below \appdata\.
_APPDATA_SKIP = ('\\cache\\', '\\cache2\\', '\\code cache\\', '\\gpucache\\', '\\inetcache\\')
# The user's registry hive and its logs are held open by Windows for as long as the profile is loaded.
_HIVE = ('ntuser.dat', 'usrclass.dat')
_VOLUME_FILES = ('pagefile.sys', 'hiberfil.sys', 'swapfile.sys')
FIXED_FS = ('ntfs', 'refs')     # the file systems with hard links, so the only ones ScriptKitty can keep copies on


def norm_root(p):
    """'d:', 'D:/' and 'D:\\' are one whole-disk root: 'D:\\'. Anything else is returned as it was."""
    return p[0].upper() + ':\\' if isinstance(p, str) and re.fullmatch(r'[A-Za-z]:[\\/]*', p) else p


def skipped(path):
    p = path.replace('/', '\\').lower() + '\\'
    if any(s in p for s in _SKIP) or any(p.startswith(x) for x in _SKIP_PREFIX):
        return True
    if '\\appdata\\' in p and any(s in p for s in _APPDATA_SKIP):
        return True
    b = os.path.basename(path).lower()
    if b.startswith(_HIVE) or b.startswith('.sk-back-'):
        return True
    q = path.replace('/', '\\').lower()
    if q.rsplit('\\', 1)[-1] in _VOLUME_FILES and re.fullmatch(r'[a-z]:\\[^\\]+', q):
        return True         # Windows' own files at the top of a disk: paging, hibernation, the app swap file
    return False


def ago(secs):
    secs = max(0, int(secs))
    if secs < 90:
        return '%ds' % secs
    if secs < 5400:
        return '%dm' % (secs // 60)
    if secs < 172800:
        return '%dh' % (secs // 3600)
    return '%dd' % (secs // 86400)


def why_of(e):
    w = getattr(e, 'winerror', None)
    words = {32: 'the file was open in a program that does not allow it to be deleted or renamed meanwhile',
             5: 'access was denied', 1142: 'the file already has the most links NTFS allows',
             1: 'the disk is not NTFS, so it has no hard links', 112: 'the disk is full'}
    return words.get(w) or getattr(e, 'strerror', None) or e.__class__.__name__


def busy_file(e):
    """True for the Windows errors that mean "someone has this file open just now": try again in a moment."""
    return isinstance(e, PermissionError) or getattr(e, 'winerror', None) in (5, 32, 33)


def replace_retry(src, dst, tries=None, wait=None):
    """os.replace, tried again while Windows says the file is in use (busy_file); the last error is raised."""
    tries = REPLACE_TRIES if tries is None else tries
    for i in range(max(1, tries)):
        try:
            os.replace(src, dst)
            return
        except OSError as e:
            if not busy_file(e) or i >= tries - 1:
                raise
            time.sleep(REPLACE_WAIT if wait is None else wait)


_TMP_SEQ = [0]
_TMP_LOCK = threading.Lock()


def write_json_atomic(dst, obj, **kw):
    """Write obj as JSON to dst through a temp file of its own (a unique name per write, so a temp left open by the antivirus
    or a reader never blocks the next write), then replace_retry. The temp file is removed when the replace fails."""
    with _TMP_LOCK:
        _TMP_SEQ[0] += 1
        n = _TMP_SEQ[0]
    tmp = os.path.join(os.path.dirname(dst), '.%s.%d-%d.tmp' % (os.path.basename(dst), os.getpid(), n))
    try:
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(obj, fh, **kw)
        replace_retry(tmp, dst)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


Held = collections.namedtuple('Held', 'dir key size link')
# Platform.held(busy_ok=True): a program still has the file open for writing, and our look let go of it (Keeper.writing)
STILL_WRITTEN = 'still written'
STILL_WRITTEN_WORDS = 'a program still has the file open for writing, so ScriptKitty let go and looks again in a moment'


class StillWritten(OSError):
    """_NtAt.meta(plain_last=False): no oplock was granted on any try (a program still has the file open for writing),
    and no handle is kept."""


def when_words(t):
    """A time of day for the words ("23:10"), or "the last time ScriptKitty looked" when it is not known."""
    try:
        return time.strftime('%H:%M', time.localtime(float(t)))
    except (TypeError, ValueError, OverflowError, OSError):
        return 'the last time ScriptKitty looked'


def _n_copies(n, one='copy', many='copies'):
    """"1 copy" / "N copies" (round 6: count sentences agree with their number)."""
    return '1 %s' % one if n == 1 else '%d %s' % (n, many)


def _ymdhms(ns):
    """A file time in ns for the preview's words ("2026-11-23 01:10:05")."""
    try:
        return time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(ns / 1e9))
    except (TypeError, ValueError, OverflowError, OSError):
        return 'a time not known'


def dacl_protected(sddl):
    """True when access rules written as SDDL ('D:PAI(A;;FA;;;SY)...') are set on the file itself (P), False when it
    takes its folder's rules too."""
    m = re.match(r'(?:[OG]:[^:]*?)*D:([A-Z]*)', sddl or '')
    return bool(m and 'P' in m.group(1))


def protect_dacl(sddl):
    """The same rules as one set on the file itself (D:P...): a copy kept in our store would otherwise take the store
    folder's rules (SYSTEM and the administrators only), and a put-back from it would leave its owner locked out."""
    if not sddl or dacl_protected(sddl):
        return sddl

    def explicit(m):                    # an ACE that came from its folder becomes one set on the file itself
        f = m.group(1).split(';')
        if len(f) > 1:
            f[1] = f[1].replace('ID', '')
        return '(' + ';'.join(f) + ')'
    return re.sub(r'\(([^)]*)\)', explicit, re.sub(r'D:([A-Z]*)', lambda m: 'D:P' + m.group(1), sddl, count=1))


def own_aces(sddl):
    """The access rules set on the file itself (an ACE whose flags hold ID came from its folder), in order."""
    d = re.search(r'D:[A-Z]*((?:\([^)]*\))*)', sddl or '')
    aces = re.findall(r'\(([^)]*)\)', d.group(1)) if d else []
    return [a for a in aces if 'ID' not in (a.split(';') + ['', ''])[1]]


def look_words(old, now):
    """What of a file's look did not come back, in plain words, or ''."""
    if not old or not now:
        return ''
    bits = []
    oa, na = old.get('attrs') or 0, now.get('attrs') or 0
    for bit, w in ((1, 'read-only'), (2, 'hidden'), (4, 'system')):
        if (oa ^ na) & bit:
            bits.append('its %s flag is %s, it was %s' % (w, 'on' if na & bit else 'off', 'on' if oa & bit else 'off'))
    if old.get('mode') is not None and now.get('mode') is not None and old['mode'] != now['mode']:
        bits.append('its permissions are %o, they were %o' % (now['mode'], old['mode']))
    od, nd = old.get('dacl'), now.get('dacl')
    if od and nd:
        if dacl_protected(od) != dacl_protected(nd):
            bits.append("it no longer takes its folder's access rules, it did before" if dacl_protected(nd) else
                        "it takes its folder's access rules, it did not before")
        elif own_aces(od) != own_aces(nd):
            bits.append('its access rules are not the ones it had')
    return '; '.join(bits)


# who a person's access can come through on a file's rules, besides their own SID: Everyone, Authenticated Users, Users,
# Interactive, and the person's other groups from Platform.groups_of (limits.html line 86, row rg: a file whose owner's
# only access was through a local group such as skgrp came back shut to them and the go-back said nothing)
PERSON_GROUPS = ('WD', 'AU', 'BU', 'IU', 'S-1-1-0', 'S-1-5-11', 'S-1-5-32-545', 'S-1-5-4')
# never counted as a person's access: with UAC their own programs run without the Administrators group, so access only
# through it is no access to them
GROUP_NEVER = ('BA', 'S-1-5-32-544')
# the built-in groups a file's rules may name by their two SDDL letters instead of their SID
_SDDL_ALIAS = {'S-1-5-32-546': 'BG', 'S-1-5-32-547': 'PU', 'S-1-5-32-548': 'AO', 'S-1-5-32-549': 'SO',
               'S-1-5-32-550': 'PO', 'S-1-5-32-551': 'BO', 'S-1-5-32-552': 'RE', 'S-1-5-32-554': 'RU',
               'S-1-5-32-555': 'RD', 'S-1-5-32-556': 'NO', 'S-1-5-32-558': 'MU', 'S-1-5-32-559': 'LU'}


def person_sids(sid, groups=()):
    """Every name a person's access can come through on a file's rules: their own SID, PERSON_GROUPS and `groups` (SIDs
    as text, each built-in one with its SDDL letters too), never the Administrators."""
    extra = []
    for g in groups or ():
        if isinstance(g, str) and g.startswith('S-1-') and g not in GROUP_NEVER:
            extra += [g] + ([_SDDL_ALIAS[g]] if g in _SDDL_ALIAS else [])
    return (sid,) + PERSON_GROUPS + tuple(extra)


SE_GROUP_ENABLED, SE_GROUP_USE_FOR_DENY_ONLY, SE_GROUP_LOGON_ID = 0x4, 0x10, 0xC0000000


def token_group_sids(pairs):
    """Of the (SID text, attributes) pairs Windows gives for a person's groups (Authz, Platform._groups_authz), the
    SIDs that can give them access on a file's rules: enabled, not deny-only, not a logon session's own SID; in order,
    each once."""
    out = []
    for sid, attrs in pairs or ():
        if not isinstance(sid, str) or not sid.startswith('S-1-') or not isinstance(attrs, int):
            continue
        if not attrs & SE_GROUP_ENABLED or attrs & SE_GROUP_USE_FOR_DENY_ONLY:
            continue
        if attrs & SE_GROUP_LOGON_ID == SE_GROUP_LOGON_ID:
            continue
        if sid not in out:
            out.append(sid)
    return out


_SDDL_RIGHTS = {'FA': 0x1F01FF, 'FR': 0x120089, 'FW': 0x120116, 'FX': 0x1200A0, 'GA': 0x10000000, 'GR': 0x80000000,
                'GW': 0x40000000, 'GX': 0x20000000, 'RC': 0x20000, 'SD': 0x10000, 'WD': 0x40000, 'WO': 0x80000,
                'CC': 0x1, 'DC': 0x2, 'LC': 0x4, 'SW': 0x8, 'RP': 0x10, 'WP': 0x20, 'DT': 0x40, 'LO': 0x80, 'CR': 0x100}
_READ_BITS, _WRITE_BITS = 0x1 | 0x80000000 | 0x10000000, 0x2 | 0x40000000 | 0x10000000


def sddl_rights(sddl, sids):
    """Of 'read' and 'write', what the access rules written as SDDL give to any of `sids`, in Windows' own way: the
    rules in order, the first one that names a right (deny or allow) decides it; a rule only for what is made inside
    (IO) does not count. A frozenset."""
    d = re.search(r'D:[A-Z]*((?:\([^)]*\))*)', sddl or '')
    decided, got = set(), set()
    for ace in re.findall(r'\(([^)]*)\)', d.group(1)) if d else []:
        f = (ace.split(';') + [''] * 6)[:6]
        if f[0] not in ('A', 'D') or 'IO' in f[1] or f[5] not in sids:
            continue
        m = f[2]
        if m.lower().startswith('0x'):
            try:
                mask = int(m, 16)
            except ValueError:
                continue
        else:
            mask = 0
            for i in range(0, len(m), 2):
                mask |= _SDDL_RIGHTS.get(m[i:i + 2], 0)
        for right, bits in (('read', _READ_BITS), ('write', _WRITE_BITS)):
            if right not in decided and mask & bits:
                decided.add(right)
                if f[0] == 'A':
                    got.add(right)
    return frozenset(got)


def lost_access(old, now, sid, groups=()):
    """The plain words of the access `sid` had to the version put back (by its rules) and has no more on the file
    now, or '' (limits.html line 86, row d: a file whose only access came from its folder's CREATOR OWNER rule; row rg:
    access through one of the owner's groups, `groups` = their group SIDs from Platform.groups_of)."""
    od, nd = (old or {}).get('dacl'), (now or {}).get('dacl')
    if not od or not nd or not sid:
        return ''
    who = person_sids(sid, groups)
    gone = sddl_rights(od, who) - sddl_rights(nd, who)
    if not gone:
        return ''
    return ('its owner (%s) can no longer %s it: the access it had came from rules that did not come back' % (
        sid, ' or '.join(w for r, w in (('read', 'open'), ('write', 'change')) if r in gone)))


def regain_dacl(old, now, sid, groups=()):
    """The access rules to give the file so `sid` has back what lost_access names, or None: the file's own rules as they
    are now, then each rule of the version put back that came from its folder (ID) and allowed `sid` or one of their
    groups, now set on the file itself; the folder's present rules still follow (row rg follow-up: the go-back named
    the access a removed folder rule gave and left the file shut to its owner; the folder itself is never changed)."""
    od, nd = (old or {}).get('dacl'), (now or {}).get('dacl')
    if not od or not nd or not sid or not lost_access(old, now, sid, groups):
        return None
    who, mine = person_sids(sid, groups), own_aces(nd)
    d = re.search(r'D:[A-Z]*((?:\([^)]*\))*)', od)
    back = []
    for ace in re.findall(r'\(([^)]*)\)', d.group(1)) if d else []:
        f = (ace.split(';') + [''] * 6)[:6]
        if f[0] == 'A' and 'ID' in f[1] and 'IO' not in f[1] and f[5] in who:
            f[1] = ''                   # set on the file itself: not from its folder, nothing to pass on
            a = ';'.join(f)
            if a not in mine and a not in back:
                back.append(a)
    if not back:
        return None
    return ('D:P' if dacl_protected(nd) else 'D:AI') + ''.join('(%s)' % a for a in mine + back)


def is_reparse(st):
    """A symlink, junction or any other reparse point (from an lstat result)."""
    return bool(getattr(st, 'st_file_attributes', 0) & REPARSE) or statmod.S_ISLNK(st.st_mode)


def _norm(p):
    return os.path.normcase(os.path.normpath(p))


def under(path, folder):
    """True when path is inside folder (never folder itself, never a sibling that shares the name's start)."""
    if not path or not folder or '\0' in path:
        return False
    return _norm(path).startswith(_norm(folder).rstrip(os.sep) + os.sep)


# ---------------------------------------------------------------------------------------------
# Platform: every OS call is here. A fake overrides the shadow, watch and volume calls.
# ---------------------------------------------------------------------------------------------

class Beat:
    """What the service's main loop is doing right now, for the heartbeat thread to read. The loop stamps it when a
    long step starts and ends and on every sign of progress (Beat.stamp); the heartbeat vouches that the service is
    alive ONLY while the stamp is fresher than that step's limit (BEAT_LIMITS). A loop that hangs inside a step stops
    stamping, so after the limit the heartbeat goes quiet and view.json ages until the window says the service is not
    there. It never vouches for a loop it cannot see moving."""

    def __init__(self):
        self._lock = threading.Lock()
        self._stack = []                # [(what, since)] innermost last
        self._stamp = time.time()

    def stamp(self):
        with self._lock:
            self._stamp = time.time()

    def step(self, what):
        return _Step(self, what)

    def _push(self, what):
        with self._lock:
            self._stack.append((what, time.time()))
            self._stamp = time.time()

    def _pop(self):
        with self._lock:
            if self._stack:
                self._stack.pop()
            self._stamp = time.time()

    def vouch(self, now=None):
        """-> (what, since) while a long step is running AND the loop has stamped it within the step's limit;
        None when nothing long is running (the loop writes view.json itself) or when the step has gone quiet."""
        now = time.time() if now is None else now
        with self._lock:
            if not self._stack:
                return None
            what, since = self._stack[-1]
            if now - self._stamp >= BEAT_LIMITS.get(what, BEAT_DEFAULT):
                return None
            return what, since

    def steps(self):
        """-> the names of the steps running now, outermost first."""
        with self._lock:
            return [w for w, _ in self._stack]

    def current(self):
        """-> (what, since) of the step running now, vouched for or not (the loop's own view write uses this)."""
        with self._lock:
            return self._stack[-1] if self._stack else None


class Lag:
    """How far behind its own watchers the service's main loop is. serve hands it the queue the watchers fill and says, around
    each batch, the time of that batch's oldest change. behind() -> (the time of the oldest change the watchers reported that is
    not written down yet, or None; how many are waiting). Read from the heartbeat thread too, so it takes the queue's own lock."""

    def __init__(self):
        self._lock = threading.Lock()
        self.q = None
        self.batch = None           # (oldest t, count) of the batch the loop is handling now

    def start(self, batch):
        with self._lock:
            self.batch = (min(x[2] for x in batch), len(batch)) if batch else None

    def done(self):
        with self._lock:
            self.batch = None

    def behind(self):
        with self._lock:
            b = self.batch
        head, n = None, 0
        q = self.q
        if q is not None:
            with q.mutex:
                n = len(q.queue)
                if n:
                    head = min(x[2] for x in itertools.islice(q.queue, 100))
        c = [x for x in ((b[0] if b else None), head) if x is not None]
        return (min(c) if c else None), n + (b[1] if b else 0)


def times_words(n):
    return 'once' if n == 1 else 'twice' if n == 2 else '%s times' % format(n, ',')


def clock(t):
    return time.strftime('%H:%M:%S', time.localtime(t))


def fold_span_why(evs):
    """The words for a folder's rename flood over several stretches (Cli._events 'fold' events, one a stretch): from the
    first stretch's start to the last one's end, with the sum of their counts. A stretch with no closing line (still
    going on, or the service stopped): FOLD_OPEN from the first start. One whose count is not known (cut by a stop): the
    count is unknown, and FOLD_CUT says why."""
    lns = [e.get('line') or {} for e in evs]
    frm = min(ln['frm'] if isinstance(ln.get('frm'), (int, float)) else ln.get('t', e['t']) for e, ln in zip(evs, lns))
    if any(e['t'] == float('inf') for e in evs):
        return FOLD_OPEN % clock(frm)
    to = max(e['t'] for e in evs)
    counts = [ln.get('count') for ln in lns]
    if all(isinstance(c, int) for c in counts):
        return FOLD_WHY % (times_words(sum(counts)), clock(frm), clock(to))
    return FOLD_WHY % ('an unknown number of times', clock(frm), clock(to)) + '. ' + FOLD_CUT


def behind_words(state, b, n, now):
    """What a go-back or a bookmark says when the service has not written down everything before it (Keeper.caught)."""
    if state == 'walking':
        return ("ScriptKitty's service has just started and is still taking its first look at your files, so changes "
                'made while it was stopped%s are not all written down yet.'
                % ((' (from %s)' % clock(b)) if isinstance(b, (int, float)) and not isinstance(b, bool) else ''))
    if state == 'behind':
        return ('ScriptKitty is still %s behind the changes on this computer: the oldest of the %d it has not written down yet '
                'is from %s.' % (ago(max(0.0, now - b)), n, clock(b)))
    if state == 'silent':
        return ("ScriptKitty's service has not reported for %s, so it may have stopped, and changes since %s may not be written "
                'down.' % (ago(max(0.0, now - b)) if b else 'a while', clock(b) if b else 'then'))
    return "ScriptKitty's service has not said how far it has got, so the newest changes may not be written down yet."


class _Step:
    def __init__(self, beat, what):
        self.beat, self.what = beat, what

    def __enter__(self):
        self.beat._push(self.what)
        self.t0 = time.time()
        trace('step+', what=self.what)
        return self

    def __exit__(self, *a):
        self.beat._pop()
        trace('step-', what=self.what, secs=round(time.time() - self.t0, 3))
        return False


# ---- a timing trace, off unless asked for (run 22: the window's first go-back on a real Windows answered in 178 s
# of which the put-back was 13.1 s, and nobody could say where the rest went). On when the service starts with SK_TRACE set
# (the file to write) or with a file `trace.on` in its state folder (only an administrator can make one there; the trace is
# then <state>\\trace.jsonl). One JSON line per event: the loop's steps, each PowerShell / vssadmin call, each ask from the
# window (how long it waited before the loop took it), the go-back's phases; and every SK_TRACE_SAMPLE seconds (default 1)
# the main loop's stack, innermost first, so a wait shows where it sits without guessing where to put a timer.
_TRACE = {'fh': None, 'main': None, 'lock': threading.Lock()}


def trace(_ev, **kv):
    fh = _TRACE['fh']
    if fh is None:
        return
    kv['w'], kv['t'] = _ev, round(time.time(), 3)
    try:
        with _TRACE['lock']:
            fh.write(json.dumps(kv, default=str) + '\n')
    except Exception:           # a trace must never stop the thing it watches
        pass


def trace_start(state):
    """-> the trace file's path when the trace is on, else None. Starts the stack sampler."""
    path = os.environ.get('SK_TRACE') or None
    if not path and state and os.path.exists(os.path.join(state, 'trace.on')):
        path = os.path.join(state, 'trace.jsonl')
    if not path:
        return None
    try:
        _TRACE['fh'] = open(path, 'a', encoding='utf-8', buffering=1)
    except OSError:
        return None
    _TRACE['main'] = threading.get_ident()
    try:
        every = max(0.1, float(os.environ.get('SK_TRACE_SAMPLE') or 1.0))
    except ValueError:
        every = 1.0
    threading.Thread(target=_trace_sampler, args=(every,), daemon=True, name='sk-trace').start()
    trace('start', pid=os.getpid(), every=every)
    return path


def _trace_sampler(every):
    while _TRACE['fh'] is not None:
        time.sleep(every)
        try:
            fr = sys._current_frames().get(_TRACE['main'])
            st = []
            while fr is not None and len(st) < 14:
                st.append('%s:%d' % (fr.f_code.co_name, fr.f_lineno))
                fr = fr.f_back
            trace('sample', s=st)
        except Exception:
            pass


class Platform:
    is_windows = os.name == 'nt'

    def now(self):
        return time.time()

    def mono(self):
        """A clock that is never set back (lane clock-names-6): Keeper.write_progress holds the wall clock against it."""
        return time.monotonic()

    def state_dir(self):
        d = os.environ.get('SK_STATE')
        if d:
            return d
        if self.is_windows:
            return DEFAULT_STATE
        raise SystemExit('not Windows: set SK_STATE to a folder to use this for testing')

    def volume_of(self, path):
        if self.is_windows:
            return os.path.splitdrive(path)[0].upper() + '\\'
        return '/'

    def store_dir(self, path):
        return os.path.join(self.volume_of(path), '.scriptkitty')

    def _at(self):
        if getattr(self, '_atb', None) is None:
            self._atb = _NtAt() if self.is_windows else _PosixAt()
        return self._atb

    def private_dir(self, path, hide=False):
        """Our own folder, SYSTEM's and the administrators' only. A person can make C:\\ProgramData\\ScriptKitty,
        or D:\\.scriptkitty on a disk ScriptKitty has not used yet, before ScriptKitty does: they would then
        control the diary, or the store a put-back reads from. So one already there must be a real folder that is
        ours (NtAt.secure_root); otherwise Refused, and ScriptKitty does not use it."""
        parent = os.path.dirname(os.path.normpath(path))
        if parent and parent != path:
            os.makedirs(parent, exist_ok=True)
        at = self._at()
        at.close(at.secure_root(path))
        if hide and self.is_windows:
            subprocess.run(['attrib', '+h', path], capture_output=True)

    def store_links(self, path):
        """(the store's links folder held open, '') for path's volume, or (None, why) when that volume's store is
        not ours. Checked once per volume and kept."""
        vol = self.volume_of(path)
        stores = self.__dict__.setdefault('_stores', {})
        if vol not in stores:
            sd = self.store_dir(path)
            try:
                self.private_dir(sd, hide=True)
                got = (self._at().secure_root(os.path.join(sd, 'links')), '')
            except OSError as e:
                got = (None, 'the folder that keeps old versions on %s cannot be used: %s' % (vol, why_of(e)))
            stores[vol] = got
        return stores[vol]

    def secure_dir(self, path, sid=None, rights=None):
        """A folder only SYSTEM and administrators control (protected, no inheritance). With sid and rights
        ('R' read, 'M' modify) that one person gets exactly that on it. True when it is usable."""
        os.makedirs(path, exist_ok=True)
        if not self.is_windows:
            return True
        grants = ['*S-1-5-18:(OI)(CI)F', '*S-1-5-32-544:(OI)(CI)F']
        if sid:
            if not SID_RE.fullmatch(sid) or rights not in ('R', 'M'):
                return False
            grants.append('*%s:(OI)(CI)%s' % (sid, rights))
        try:
            p = subprocess.run(['icacls', path, '/inheritance:r', '/grant:r'] + grants,
                               capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.SubprocessError):
            return False
        return p.returncode == 0

    def let_pass(self, path):
        """Everyone signed in may walk THROUGH this folder to a name they already know; nobody may list it."""
        if self.is_windows:
            subprocess.run(['icacls', path, '/grant', '*S-1-5-11:(X)'], capture_output=True)

    def profiles(self):
        """[(SID, profile folder)] of the people with a profile: the S-1-5-21-* keys of ProfileList."""
        if not self.is_windows:
            return []
        import winreg
        out = []
        base = r'SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList'
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base) as k:
                i = 0
                while True:
                    try:
                        sid = winreg.EnumKey(k, i)
                    except OSError:
                        break
                    i += 1
                    if not SID_RE.fullmatch(sid):
                        continue
                    try:
                        with winreg.OpenKey(k, sid) as sk:
                            path = winreg.QueryValueEx(sk, 'ProfileImagePath')[0]
                    except OSError:
                        continue
                    out.append((sid, os.path.expandvars(path)))
        except OSError:
            pass
        return out

    @contextlib.contextmanager
    def lock(self, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        f = open(path, 'a+b')
        locked = False
        try:
            if self.is_windows:
                import msvcrt
                for _ in range(200):
                    try:
                        f.seek(0)
                        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                        locked = True
                        break
                    except OSError:
                        time.sleep(0.05)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX)
                locked = True
            yield
        finally:
            if locked and self.is_windows:
                import msvcrt
                f.seek(0)
                try:
                    msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            f.close()

    # --- files
    # The service runs as SYSTEM. A person can swap a folder of their own for a junction at any moment, also
    # between a check and the use. So the watcher reaches every file one folder at a time from the watched root,
    # each open relative to the folder above it and never following a link or junction (_NtAt), and links into
    # the store exactly the file it holds open: what it diaries and keeps is always in the person's own folders.
    def _reach(self, at, root, path):
        """The folder path held open, reached from root without links; Refused, ValueError or OSError if not."""
        rel = os.path.relpath(os.path.normpath(path), os.path.normpath(root))
        parts = [] if rel == '.' else rel.split(os.sep)
        if any(x in ('', '.', '..') for x in parts):
            raise ValueError('not under the kept folder')
        h = at.root(root, ro=True)
        try:
            for part in parts:
                nh = at.child_dir(h, part, False, ro=True)
                at.close(h)
                h = nh
        except BaseException:
            at.close(h)
            raise
        return h

    @staticmethod
    def _linker(at, m):
        def link(lh, name):
            try:
                at.link(m, lh, name)
                return True, ''
            except OSError as e:
                return False, why_of(e)
        return link

    def walk(self, root, start=None):
        """(path, key, size, link) of every plain file under start (root when None). link(store links folder,
        name) makes the store's hard link to exactly that file: call it before taking the next one."""
        at = self._at()
        try:
            h = self._reach(at, root, start or root)
        except (OSError, ValueError):
            return
        yield from self._walk_held(at, h, start or root)

    def _walk_held(self, at, h, path):
        try:
            try:
                names = at.listdir(h)
            except OSError:
                return
            sub = []
            for name, isdir in names:
                p = os.path.join(path, name)
                if skipped(p):
                    continue
                if isdir:
                    sub.append((name, p))
                    continue
                try:
                    kind, m = at.meta(h, name)
                except OSError:
                    continue                          # gone, or a link
                if kind == 'dir':
                    sub.append((name, p))
                    continue
                try:
                    key, size = at.key(m)
                    yield p, key, size, self._linker(at, m)
                except OSError:
                    pass
                finally:
                    at.close(m)
            for name, p in sub:
                try:
                    nh = at.child_dir(h, name, False, ro=True)     # a junction now: refused, not entered
                except OSError:
                    continue
                yield from self._walk_held(at, nh, p)
        finally:
            at.close(h)

    @contextlib.contextmanager
    def held(self, root, path, busy_ok=False, name_as=None):
        """What is at path now, reached from root without links: None (gone, a link or junction, or not reachable
        that way), else Held(dir, key, size, link) valid inside the with. busy_ok: STILL_WRITTEN instead, with no handle
        kept, when a program still has the file open for writing (the watcher's look, which can wait: Keeper._seen).
        name_as: the readings the line needs are kept under this name (the event's, when a rename has moved the file
        since: Keeper._writing_before)."""
        at = self._at()
        h = m = None
        got = None
        name = path if name_as is None else name_as
        try:
            try:
                h = self._reach(at, root, os.path.dirname(os.path.normpath(path)))
                kind, m = at.meta(h, os.path.basename(os.path.normpath(path)), plain_last=not busy_ok)
                if kind == 'dir':
                    got = Held(True, None, 0, None)
                else:
                    key, size = at.key(m)
                    got = Held(False, key, size, self._linker(at, m))
            except StillWritten:
                got = STILL_WRITTEN if busy_ok else None
            except (OSError, ValueError):
                got = None
            if got is not None and got is not STILL_WRITTEN and not got.dir and self.is_windows:
                # What the line needs about the file is read now, through the held (guarded) handle, once: last-write
                # time, change time, USN, owner. Platform.mtime, ctime_usn and owner_of answer from this while held, so
                # nothing opens the file a second time by its name, and the watcher can let go of the file (let_go) as
                # soon as its link is made, long before the line is written: every moment we hold it is a moment a
                # program's rename over it, or its next write, waits for us (_OplockGuard).
                b = at.basic(m)
                cell = [m]

                def release(cell=cell):
                    if cell[0] is not None:
                        at.close(cell[0])
                        cell[0] = None
                self._held_now[os.path.normcase(os.path.normpath(name))] = {
                    'mt': None if b is None else b[0], 'ct': None if b is None else b[1], 'usn': at.usn(m),
                    'owner': at.owner(m), 'release': release}
                m = cell
            yield got
        finally:
            self._held_now.pop(os.path.normcase(os.path.normpath(name)), None)
            if isinstance(m, list):
                if m[0] is not None:
                    at.close(m[0])
            elif m is not None:
                at.close(m)
            if h is not None:
                at.close(h)

    @property
    def _held_now(self):
        d = self.__dict__.get('_held_now_d')
        if d is None:
            d = self.__dict__['_held_now_d'] = {}
        return d

    def _held_handle(self, path):
        """The readings taken when the file at path was looked at (held), while it is held; else None."""
        if not self.__dict__.get('_held_now_d'):
            return None
        return self._held_now.get(os.path.normcase(os.path.normpath(path)))

    def let_go(self, path):
        """Close the watcher's handle to the file at path now, if it is held: its link is made and what the line needs
        was read when it was looked at. The rest of held's with goes on without it."""
        hh = self._held_handle(path)
        if hh is not None:
            hh['release']()

    def stat_file(self, path):
        """(key, size) of a regular file, or None. key = volume serial + file id."""
        try:
            st = os.stat(path, follow_symlinks=False)
        except OSError:
            return None
        if not statmod.S_ISREG(st.st_mode) or not st.st_ino:
            return None
        return '%x-%x' % (st.st_dev, st.st_ino), st.st_size

    def mtime(self, path):
        """The last-write time of the file at path, in ns, or None. Advisory only (the late-echo test): never used to write."""
        hh = self._held_handle(path)
        if hh is not None:
            return hh['mt']
        try:
            return os.stat(path, follow_symlinks=False).st_mtime_ns
        except OSError:
            return None

    def ctime(self, path):
        """The file's change time, as a number, or None. On NTFS this is the ChangeTime of FILE_BASIC_INFO: a write moves it
        and two notices of one write read the same value (run 25: settings.dat lines 108, 130, 147 one value). It is NOT
        the time of the write: measured on Windows run 25 (sandbox/winrec/run-25/p-ctimes.txt), cmd's copy (CopyFile) and
        robocopy /COPY:DAT give the destination the SOURCE's ChangeTime with its last-write time, so two such copies
        read apart only when their sources' ChangeTimes differ (run 25's x.txt: 149 and 170 did). Off Windows (the Pi's
        fakes) st_ctime_ns, the inode change time, which every write moves. Advisory only, like mtime: it tells two
        notices of ONE write from two writes with the same last-write time and size (Views.same_write)."""
        return self.ctime_usn(path)[0]

    def ctime_usn(self, path):
        """(change time, USN) of the file, each a number or None, read through ONE handle (the change log reads both per
        change line). The USN is the update sequence number of the file's newest record in the NTFS change journal
        (FSCTL_READ_FILE_USN_DATA, the Usn of the USN_RECORD it answers): every change NTFS records for the file moves
        it, the time-keeping copy that leaves ChangeTime as the source's too (run 26, sandbox/winrec/run-26). None where
        the volume keeps no journal or the call fails, and off Windows (the Pi's fakes give their own)."""
        if not self.is_windows:
            try:
                return os.stat(path, follow_symlinks=False).st_ctime_ns, None
            except OSError:
                return None, None
        hh = self._held_handle(path)
        if hh is not None:
            return hh['ct'], hh['usn']
        try:
            import ctypes
            k, basic = self._ct_api()
            # FILE_READ_ATTRIBUTES, share read/write/delete, OPEN_EXISTING, BACKUP_SEMANTICS | OPEN_REPARSE_POINT
            h = k.CreateFileW(path, 0x80, 7, None, 3, 0x02000000 | 0x00200000, None)
            if h is None or h == self._ct_bad:
                return None, None
            try:
                b = basic()
                ct = int(b.ChangeTime) if k.GetFileInformationByHandleEx(h, 0, ctypes.byref(b), ctypes.sizeof(b)) else None
                usn = None
                buf, got = ctypes.create_string_buffer(1024), ctypes.c_ulong(0)
                # FSCTL_READ_FILE_USN_DATA, no input: a USN_RECORD_V2 on NTFS (Usn at byte 24), V3 on ReFS (at byte 40)
                if k.DeviceIoControl(h, 0x000900eb, None, 0, buf, 1024, ctypes.byref(got), None) and got.value >= 48:
                    major = int.from_bytes(buf.raw[4:6], 'little')
                    off = {2: 24, 3: 40}.get(major)
                    if off is not None and got.value >= off + 8:
                        usn = int.from_bytes(buf.raw[off:off + 8], 'little', signed=True)
                return ct, usn
            finally:
                k.CloseHandle(h)
        except (OSError, AttributeError, ValueError):
            return None, None

    def _ct_api(self):
        if getattr(self, '_ct', None) is None:
            import ctypes
            from ctypes import wintypes

            class FILE_BASIC_INFO(ctypes.Structure):
                _fields_ = [('CreationTime', ctypes.c_longlong), ('LastAccessTime', ctypes.c_longlong),
                            ('LastWriteTime', ctypes.c_longlong), ('ChangeTime', ctypes.c_longlong),
                            ('FileAttributes', wintypes.DWORD)]
            k = ctypes.WinDLL('kernel32', use_last_error=True)        # its own instance: argtypes not shared with _NtAt
            k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                      wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
            k.CreateFileW.restype = wintypes.HANDLE
            k.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
            k.GetFileInformationByHandleEx.restype = wintypes.BOOL
            k.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID,
                                          wintypes.DWORD, ctypes.POINTER(ctypes.c_ulong), wintypes.LPVOID]
            k.DeviceIoControl.restype = wintypes.BOOL
            k.CloseHandle.argtypes = [wintypes.HANDLE]
            k.CloseHandle.restype = wintypes.BOOL
            self._ct_bad = ctypes.c_void_p(-1).value
            self._ct = (k, FILE_BASIC_INFO)
        return self._ct

    def digest(self, path):
        """SHA-256 of a regular file, or None (the check of what a put-back wrote)."""
        if self.stat_file(path) is None:
            return None
        try:
            h = hashlib.sha256()
            with open(path, 'rb') as f:
                for buf in iter(lambda: f.read(1 << 20), b''):
                    h.update(buf)
            return h.hexdigest()
        except OSError:
            return None

    def nlink(self, path):
        try:
            return os.stat(path).st_nlink
        except OSError:
            return 0

    def exists(self, path):
        return os.path.lexists(path)

    @staticmethod
    def is_link(path):
        """True when path itself is a junction or a symbolic link (a reparse point whose tag names another place, or
        a POSIX symlink), not followed. A reparse point that names nothing (a OneDrive folder) is not one."""
        try:
            st = os.lstat(path)
        except (OSError, ValueError):
            return False
        if statmod.S_ISLNK(st.st_mode):
            return True
        return bool(getattr(st, 'st_file_attributes', 0) & REPARSE and getattr(st, 'st_reparse_tag', 0) & SURROGATE)

    def isdir(self, path):
        return os.path.isdir(path) and not os.path.islink(path)

    @staticmethod
    def shadow_list(folder):
        """[(name, 'dir' | 'file' | 'link')] in a folder of a shadow copy (Cli._name_losses). A junction or a symbolic
        link is listed as 'link' and never entered (limits.html line 88: a deleted junction was neither put back nor
        named); any other reparse point is left out: only what the copy itself holds. Raises OSError when it cannot be
        read."""
        out = []
        with os.scandir(folder) as it:
            for en in it:
                try:
                    if en.is_symlink() or (getattr(en, 'is_junction', None) and en.is_junction()):
                        out.append((en.name, 'link'))
                        continue
                    st = en.stat(follow_symlinks=False)
                    if getattr(st, 'st_file_attributes', 0) & 0x400:        # FILE_ATTRIBUTE_REPARSE_POINT
                        if getattr(st, 'st_reparse_tag', 0) & SURROGATE:
                            out.append((en.name, 'link'))
                        continue
                    if en.is_dir(follow_symlinks=False):
                        out.append((en.name, 'dir'))
                    elif en.is_file(follow_symlinks=False):
                        out.append((en.name, 'file'))
                except OSError:
                    continue
        return out

    def link(self, existing, new):
        """Hard link: (ok, reason)."""
        try:
            os.makedirs(os.path.dirname(new), exist_ok=True)
            os.link(existing, new)
            return True, ''
        except FileExistsError:
            return True, ''
        except OSError as e:
            return False, why_of(e)

    def copy(self, src, dst):
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
            return True, ''
        except OSError as e:
            return False, why_of(e)

    def replace(self, src, dst):
        try:
            os.replace(src, dst)
            return True, ''
        except PermissionError as e:
            # Windows refuses to rename over a read-only file: the flag comes off the file in the way, for the rename
            # only (the put-back then gives the file its old version's flags, limits.html line 86)
            if not self.is_windows or not self._readonly(dst):
                return False, why_of(e)
            try:
                os.chmod(dst, statmod.S_IREAD | statmod.S_IWRITE)
            except OSError:
                return False, why_of(e)
            try:
                os.replace(src, dst)
                return True, ''
            except OSError as e2:
                try:
                    os.chmod(dst, statmod.S_IREAD)
                except OSError:
                    pass
                return False, why_of(e2)
        except OSError as e:
            return False, why_of(e)

    @staticmethod
    def _readonly(path):
        try:
            st = os.stat(path, follow_symlinks=False)
        except OSError:
            return False
        return bool(getattr(st, 'st_file_attributes', 0) & 0x1)

    def _look_handle(self, path, write):
        """A handle on the file at path for reading (or setting) its look, never through a reparse point at its end;
        for setting, only when the handle's own final path is `path`. (handle, backend)."""
        at = self._at()
        if write:
            self._enable_privilege('SeRestorePrivilege')        # best effort: WRITE_DAC on a file that denies the service
        acc = at.FILE_READ_ATTRIBUTES | at.READ_CONTROL | at.SYNCHRONIZE
        if write:
            acc |= at.FILE_WRITE_ATTRIBUTES | at.WRITE_DAC
        h = at.k.CreateFileW(path, acc, 7, None, at.OPEN_EXISTING,
                             at.FILE_FLAG_BACKUP_SEMANTICS | at.FILE_FLAG_OPEN_REPARSE_POINT, None)
        if not h or h == at.invalid:
            raise at._last('opening %s' % path)
        h = at._check(h, False)
        if write:
            import ctypes
            k = at.k
            k.GetFinalPathNameByHandleW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_ulong, ctypes.c_ulong]
            k.GetFinalPathNameByHandleW.restype = ctypes.c_ulong
            buf = ctypes.create_unicode_buffer(32768)
            got = k.GetFinalPathNameByHandleW(h, buf, 32768, 0)
            final = buf.value[:got] if got else ''
            if final.startswith('\\\\?\\'):
                final = final[4:]
            if not final or _norm(final) != _norm(path):
                at.close(h)
                raise OSError(13, 'it is not where it was (%s)' % (final or 'no path'))
        return h, at

    def look(self, path):
        """How the file at path looks (limits.html line 86): {'attrs', 'dacl'} on Windows, {'attrs', 'mode'} elsewhere;
        None when it cannot be read."""
        if not self.is_windows:
            try:
                st = os.stat(path, follow_symlinks=False)
            except OSError:
                return None
            if not statmod.S_ISREG(st.st_mode):
                return None
            return {'attrs': 0 if st.st_mode & 0o222 else 1, 'dacl': None, 'mode': st.st_mode & 0o7777}
        try:
            h, at = self._look_handle(path, False)
        except OSError:
            return None
        try:
            return at.look_h(h)
        except OSError:
            return None
        finally:
            at.close(h)

    def put_look(self, path, look, protect=False):
        """Give the file at path the look `look`; protect: its rules set on the file itself (a copy in our store).
        (ok, the plain words of what did not take)."""
        if not look:
            return True, ''
        if protect:
            look = dict(look, dacl=protect_dacl(look.get('dacl')))
        try:
            if not self.is_windows:
                if look.get('mode') is not None:
                    if statmod.S_ISLNK(os.lstat(path).st_mode):
                        return False, 'it is a link now'
                    os.chmod(path, look['mode'])
            else:
                h, at = self._look_handle(path, True)
                try:
                    at.put_look_h(h, look)
                finally:
                    at.close(h)
        except OSError as e:
            return False, why_of(e)
        return True, ''

    def overwrite(self, src, dst):
        """In-place write of src's bytes into dst (same file id). Written over from the start and cut to length only
        after: a file another program holds part of (a byte-range lock) is refused at the first write, and is then left
        as it was, not emptied (limits.html, Windows)."""
        try:
            with open(src, 'rb') as a, open(dst, 'r+b') as b:
                shutil.copyfileobj(a, b)
                b.truncate()
            return True, ''
        except OSError as e:
            return False, why_of(e)

    def remove(self, path):
        try:
            os.remove(path)
            return True, ''
        except OSError as e:
            return False, why_of(e)

    # --- shadow copies
    @staticmethod
    def _ps(script, vol=None, timeout=300):
        # Not subprocess.run: on Windows, run's timeout kills the PowerShell and then waits with NO limit for its output pipes
        # to close, so anything still holding them (a program the PowerShell started, which inherited them) holds the
        # service's loop past the timeout (real Windows run 28 on VM 118, sandbox/winrec/README.md (213)). Here the PowerShell
        # and what it started are stopped (taskkill /T /F), the pipes are waited for at most KILL_GRACE s and then left (the
        # reader threads are daemon threads), and TimeoutExpired is raised as before: at most timeout + KILL_GRACE + the
        # taskkill's own KILL_GRACE.
        env = dict(os.environ)
        if vol:
            env['SK_VOL'] = vol
        t0 = time.time()
        killed = ''
        try:
            p = subprocess.Popen(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
            try:
                out, err = p.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                killed = Platform._stop_tree(p)
                try:
                    p.communicate(timeout=KILL_GRACE)
                except subprocess.TimeoutExpired:
                    killed += ', pipes left'
                except (OSError, ValueError):
                    pass
                raise subprocess.TimeoutExpired(p.args, timeout)
            return subprocess.CompletedProcess(p.args, p.returncode, out, err)
        finally:
            trace('ps', s=script[:48], vol=vol, secs=round(time.time() - t0, 3), **({'killed': killed} if killed else {}))

    @staticmethod
    def _stop_tree(p):
        """Stops a timed-out PowerShell and every process it started (taskkill /T /F, itself bounded by KILL_GRACE); falls
        back to killing the PowerShell alone. Says what was done, for the trace."""
        how = 'kill'
        try:
            r = subprocess.run(['taskkill', '/T', '/F', '/PID', str(p.pid)], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=KILL_GRACE)
            how = 'taskkill %s' % r.returncode
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            p.kill()
        except OSError:
            pass
        return how

    def create_shadow(self, vol):
        """(dict(id, device) or None, reason)."""
        if not re.fullmatch(r'[A-Za-z]:\\', vol):
            return None, 'not a drive root: %r' % vol
        script = ("$r = Invoke-CimMethod -ClassName Win32_ShadowCopy -MethodName Create "
                  "-Arguments @{Volume=$env:SK_VOL; Context='ClientAccessible'}; "
                  "if ($r.ReturnValue -ne 0) { [Console]::Error.WriteLine('return value ' + $r.ReturnValue); exit 2 }; "
                  "$s = Get-CimInstance Win32_ShadowCopy | Where-Object { $_.ID -eq $r.ShadowID }; "
                  "Write-Output ($s.ID + '|' + $s.DeviceObject)")
        try:
            p = self._ps(script, vol)
        except (OSError, subprocess.SubprocessError) as e:
            return None, 'could not run PowerShell: %s' % why_of(e)
        out = p.stdout.strip().splitlines()
        if p.returncode != 0 or not out or '|' not in out[-1]:
            return None, ('Windows would not make a copy: ' + (p.stderr.strip() or 'no answer'))[:200]
        sid, dev = out[-1].split('|', 1)
        return {'id': sid.strip(), 'device': dev.strip()}, ''

    def list_shadows(self, vol):
        """list of dict(id, device, vol, volname, t) of every shadow copy Windows lists (all volumes, ours and not), or None
        when the list could not be read. `vol` is the drive ('C:\\') the copy is of, or None when Windows names no drive
        letter for it: Win32_ShadowCopy.VolumeName is the volume's \\?\\Volume{guid}\\ name (`volname`), matched to
        Win32_Volume.DeviceID (assumed the same form; first tested on a real Windows in run 7). `t` is when Windows made the
        copy (InstallDate, as seconds since 1970), or None when Windows gave no time: on a volume, deleting one copy makes
        Windows delete every OLDER copy first (System log Volsnap 95, real run 7 case 6), so whoever deletes needs the order
        (copies_safe_to_delete)."""
        script = ("$m = @{}; Get-CimInstance Win32_Volume -OperationTimeoutSec %d -ErrorAction Stop | ForEach-Object { "
                  "if ($_.DriveLetter) { $m[$_.DeviceID] = $_.DriveLetter } }; "
                  "Get-CimInstance Win32_ShadowCopy -OperationTimeoutSec %d -ErrorAction Stop | ForEach-Object { $t = ''; "
                  "if ($_.InstallDate) { $t = [string]$_.InstallDate.ToFileTimeUtc() }; "
                  "Write-Output ($_.ID + '|' + $_.DeviceObject + '|' + $_.VolumeName + '|' + $m[$_.VolumeName] + '|' + $t) }"
                  % (LOOK_CIM_SECS, LOOK_CIM_SECS))
        try:
            p = self._ps(script, timeout=LOOK_TIMEOUT)       # the loop waits for it: bounded (LOOK_TIMEOUT, run 27)
        except (OSError, subprocess.SubprocessError):        # TimeoutExpired too: a look that could not be read
            return None
        if p.returncode != 0:
            return None
        res = []
        for ln in p.stdout.splitlines():
            parts = ln.strip().split('|')
            if len(parts) >= 2:
                d = parts[3].strip() if len(parts) >= 4 else ''
                ft = parts[4].strip() if len(parts) >= 5 else ''
                res.append({'id': parts[0], 'device': parts[1],
                            'volname': (parts[2].strip().lower() or None) if len(parts) >= 3 else None,
                            'vol': d.upper().rstrip('\\') + '\\' if re.fullmatch(r'[A-Za-z]:\\?', d) else None,
                            't': int(ft) / 1e7 - 11644473600.0 if ft.isdigit() and int(ft) > 0 else None})
        return res

    def count_shadows(self):
        """How many shadow copies `vssadmin list shadows` shows (each one names its own ...ShadowCopyN device, a part of the
        text that is the same in every language), or None when it could not be read. remove_own_copies compares it with
        list_shadows: a copy one list has and the other does not could sit under ours, so nothing is deleted then."""
        try:
            p = subprocess.run(['vssadmin', 'list', 'shadows'], capture_output=True, text=True, timeout=300)
        except (OSError, subprocess.SubprocessError):
            return None
        out = p.stdout or ''
        n = len(re.findall(r'GLOBALROOT\\Device\\HarddiskVolumeShadowCopy\d+', out))
        if p.returncode != 0 and n == 0:
            # vssadmin answers non-zero when there is no copy at all ("No items found that satisfy the query.")
            return 0 if 'No items found' in out else None
        return n

    def delete_shadow(self, sid):
        if not re.fullmatch(r'\{[0-9A-Fa-f-]{36}\}', sid):
            return False, 'not a shadow copy id: %r' % sid
        try:
            t0 = time.time()
            p = subprocess.run(['vssadmin', 'delete', 'shadows', '/shadow=' + sid, '/quiet'],
                               capture_output=True, text=True, timeout=300)
            trace('vssadmin-delete', secs=round(time.time() - t0, 3))
        except (OSError, subprocess.SubprocessError) as e:
            return False, why_of(e)
        return p.returncode == 0, (p.stderr.strip() or p.stdout.strip())[:200]

    def volsnap_cleared(self, since):
        """Windows' own record that it deleted shadow copies BY ITSELF to make room, since `since` (seconds since 1970): the
        System log's Volsnap events WINDOWS_CLEARED_EVENTS (33: "The oldest shadow copy of volume C: was deleted to keep disk
        space usage for shadow copies of volume C: below the user defined limit", one per copy, real run 6 finding 63; 25, 35,
        36: all copies of the volume deleted or aborted for lack of shadow-copy space). A copy a person or a program deletes
        (vssadmin delete shadows, System Protection) leaves no such event (real run 18 finding 144), nor does Windows' 64-copy
        limit (finding 142); Volsnap 95 (an older copy deleted because a NEWER one was deleted) is not "to make room" either.
        -> [{'rec': record id, 'id': event id, 't': seconds since 1970, 'vol': 'C:\\' or None, 'dev':
        'harddiskvolumeshadowcopyN' or None}], or None when the log could not be read (then nothing is credited to Windows)."""
        try:
            ft = max(0, int((float(since) + 11644473600.0) * 1e7))
        except (TypeError, ValueError):
            return None
        ids = ','.join(str(i) for i in sorted(WINDOWS_CLEARED_EVENTS))
        # StartTime as LOCAL time: Get-WinEvent read a UTC DateTime as local and found nothing (real run 19, r19-query-forms.txt:
        # "ids + utc time: 0", "ids + local time: 3"). Each event names the copy it deleted (Properties[0]
        # "\Device\HarddiskVolumeShadowCopy5", Properties[1] "C:", run 19), the same device as Win32_ShadowCopy.DeviceObject.
        script = ("try { $s = [DateTime]::FromFileTime(%d); "
                  "Get-WinEvent -FilterHashtable @{LogName='System'; ProviderName='volsnap'; Id=%s; StartTime=$s} "
                  "-ErrorAction Stop | ForEach-Object { $d = ''; $v = ''; "
                  "foreach ($p in $_.Properties) { $x = [string]$p.Value; "
                  "if (-not $d -and $x -match '^[A-Za-z]:\\\\?$') { $d = $x }; "
                  "if (-not $v -and $x -match '\\\\Device\\\\(HarddiskVolumeShadowCopy\\d+)$') { $v = $Matches[1] } }; "
                  "if (-not $d -and $_.Message -match '(?<![\\w])([A-Za-z]):') { $d = $Matches[1] + ':' }; "
                  "Write-Output ([string]$_.Id + '|' + [string]$_.RecordId + '|' + [string]$_.TimeCreated.ToFileTimeUtc() + '|' + $d + '|' + $v) } "
                  "} catch { if ($_.FullyQualifiedErrorId -match 'NoMatchingEventsFound') { exit 0 }; "
                  "[Console]::Error.WriteLine([string]$_); exit 2 }" % (ft, ids))
        try:
            p = self._ps(script)
        except (OSError, subprocess.SubprocessError):
            return None
        if p.returncode != 0:
            return None
        return parse_volsnap_lines(p.stdout)

    def shadow_file(self, shadow, path):
        return shadow['device'].rstrip('\\') + os.path.splitdrive(path)[1]

    # --- the watcher (Windows only)
    # --- disks
    def system_volume(self):
        return (os.environ.get('SystemDrive') or 'C:').upper().rstrip('\\') + '\\'

    def volumes_present(self):
        """[(root, kind, fs)] of every disk letter in use: kind is 'fixed', 'removable', 'network', 'cdrom', 'ram' or
        'unknown'; fs is the file system's name ('' when it cannot be read: a locked or empty drive)."""
        if not self.is_windows:
            return []
        import ctypes
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.SetErrorMode(1)       # SEM_FAILCRITICALERRORS: an empty drive answers an error, not a dialog
        buf = ctypes.create_unicode_buffer(512)
        n = k.GetLogicalDriveStringsW(len(buf), buf)
        kinds = {2: 'removable', 3: 'fixed', 4: 'network', 5: 'cdrom', 6: 'ram'}
        out = []
        for root in [r for r in buf[:n].split('\0') if r]:
            fs = ctypes.create_unicode_buffer(64)
            ok = k.GetVolumeInformationW(root, None, 0, None, None, None, fs, len(fs))
            out.append((root.upper(), kinds.get(k.GetDriveTypeW(root), 'unknown'), fs.value if ok else ''))
        return out

    def fixed_volumes(self):
        """The disks watched whole, besides C:\\Users: every other fixed NTFS or ReFS volume (not removable, not a
        network drive, not the one Windows runs from, which is watched as C:\\Users only)."""
        sysv = self.system_volume()
        return [r for r, kind, fs in self.volumes_present() if kind == 'fixed' and fs.lower() in FIXED_FS and r != sysv]

    def owner_of(self, path, also=None):
        """The SID (as text) of whoever owns the file at path; for a file that is gone, of the kept copy `also`,
        else of the nearest folder above that is still there. None when it cannot be read."""
        if not self.is_windows:
            return None
        hh = self._held_handle(path)
        if hh is not None:
            # the file the watcher holds: as read through that (guarded) handle when it was looked at, not by the name
            sid = hh['owner']
            if sid:
                return sid
            cands = ([also] if also else [])
        else:
            cands = [path] + ([also] if also else [])
        d = os.path.dirname(path)
        while d and d != os.path.dirname(d):
            cands.append(d)
            d = os.path.dirname(d)
        for x in cands:
            sid = self._owner_sid(x)
            if sid:
                return sid
        return None

    @staticmethod
    def _owner_sid(path):
        import ctypes
        adv = ctypes.WinDLL('advapi32', use_last_error=True)
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        vp = ctypes.c_void_p
        adv.GetNamedSecurityInfoW.argtypes = [ctypes.c_wchar_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.POINTER(vp), vp, vp, vp,
                                              ctypes.POINTER(vp)]
        adv.GetNamedSecurityInfoW.restype = ctypes.c_ulong
        adv.ConvertSidToStringSidW.argtypes = [vp, ctypes.POINTER(vp)]
        k.LocalFree.argtypes = [vp]
        psid, psd, s = vp(), vp(), vp()
        if adv.GetNamedSecurityInfoW(path, 1, 1, ctypes.byref(psid), None, None, None, ctypes.byref(psd)) != 0:   # file, OWNER
            return None
        try:
            if not adv.ConvertSidToStringSidW(psid, ctypes.byref(s)):
                return None
            try:
                return ctypes.wstring_at(s.value)
            finally:
                k.LocalFree(s)
        finally:
            k.LocalFree(psd)

    # SIDs that are services, not people: a call from one has no person to put a cloud change back for
    SERVICE_SIDS = ('S-1-5-18', 'S-1-5-19', 'S-1-5-20')

    _privs = set()

    def _enable_privilege(self, name):
        """Turn on a privilege the service's token holds (SeRestorePrivilege: name any owner). True when it is on."""
        if name in Platform._privs:
            return True
        import ctypes
        from ctypes import wintypes as wt
        adv = ctypes.WinDLL('advapi32', use_last_error=True)
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        vp = ctypes.c_void_p

        class LUID(ctypes.Structure):
            _fields_ = [('Low', wt.DWORD), ('High', wt.LONG)]

        class TP(ctypes.Structure):
            _fields_ = [('Count', wt.DWORD), ('Luid', LUID), ('Attr', wt.DWORD)]

        k.GetCurrentProcess.restype = vp
        k.CloseHandle.argtypes = [vp]
        adv.OpenProcessToken.argtypes = [vp, wt.DWORD, ctypes.POINTER(vp)]
        adv.LookupPrivilegeValueW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.POINTER(LUID)]
        adv.AdjustTokenPrivileges.argtypes = [vp, wt.BOOL, ctypes.POINTER(TP), wt.DWORD, vp, vp]
        tok = vp()
        if not adv.OpenProcessToken(k.GetCurrentProcess(), 0x0028, ctypes.byref(tok)):     # ADJUST_PRIVILEGES | QUERY
            return False
        try:
            luid = LUID()
            if not adv.LookupPrivilegeValueW(None, name, ctypes.byref(luid)):
                return False
            tp = TP(1, luid, 2)                                                                  # SE_PRIVILEGE_ENABLED
            ctypes.set_last_error(0)
            ok = bool(adv.AdjustTokenPrivileges(tok, False, ctypes.byref(tp), 0, None, None)) and ctypes.get_last_error() == 0
            if ok:
                Platform._privs.add(name)
            return ok
        finally:
            k.CloseHandle(tok)

    def set_owner(self, path, sid):
        """Give the file at path back to its owner `sid` (text), after a put-back wrote it as the service (Windows run 24,
        README finding 184: put back as SYSTEM, D:\\r24's files were SYSTEM's, so the person's next change to them was
        no longer hers: not in her window, not in the room's tap). By handle: the file is opened without following a
        reparse point at its end, and its owner is set only when the handle's own final path IS `path` (a folder above
        it swapped for a junction meanwhile is never followed into someone else's file). (ok, why)."""
        if not self.is_windows:
            return False, 'not Windows'
        if not sid or not str(sid).startswith('S-1-') or sid in self.SERVICE_SIDS:
            return False, 'no person to give it to'
        import ctypes
        from ctypes import wintypes as wt
        adv = ctypes.WinDLL('advapi32', use_last_error=True)
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        vp = ctypes.c_void_p
        if not self._enable_privilege('SeRestorePrivilege'):
            return False, 'SeRestorePrivilege could not be turned on'
        k.CreateFileW.argtypes = [ctypes.c_wchar_p, wt.DWORD, wt.DWORD, vp, wt.DWORD, wt.DWORD, vp]
        k.CreateFileW.restype = vp
        k.CloseHandle.argtypes = [vp]
        k.LocalFree.argtypes = [vp]
        k.GetFinalPathNameByHandleW.argtypes = [vp, ctypes.c_wchar_p, wt.DWORD, wt.DWORD]
        k.GetFinalPathNameByHandleW.restype = wt.DWORD
        adv.ConvertStringSidToSidW.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(vp)]
        adv.SetSecurityInfo.argtypes = [vp, ctypes.c_int, wt.DWORD, vp, vp, vp, vp]
        adv.SetSecurityInfo.restype = wt.DWORD
        # WRITE_OWNER | READ_CONTROL; share read, write, delete; OPEN_EXISTING; OPEN_REPARSE_POINT | BACKUP_SEMANTICS
        h = k.CreateFileW(path, 0x00080000 | 0x00020000, 7, None, 3, 0x00200000 | 0x02000000, None)
        if h is None or h == vp(-1).value:
            return False, 'could not open it (error %d)' % ctypes.get_last_error()
        try:
            buf = ctypes.create_unicode_buffer(32768)
            got = k.GetFinalPathNameByHandleW(h, buf, 32768, 0)
            final = buf.value[:got] if got else ''
            if final.startswith('\\\\?\\'):
                final = final[4:]
            if not final or _norm(final) != _norm(path):
                return False, 'it is not where it was (%s)' % (final or 'no path')
            psid = vp()
            if not adv.ConvertStringSidToSidW(sid, ctypes.byref(psid)):
                return False, 'not a SID: %s' % sid
            try:
                rc = adv.SetSecurityInfo(h, 1, 1, psid, None, None, None)                      # file, OWNER
            finally:
                k.LocalFree(psid)
            return (rc == 0), ('' if rc == 0 else 'SetSecurityInfo error %d' % rc)
        finally:
            k.CloseHandle(h)

    def groups_of(self, sid):
        """The SIDs (text) of the groups the person `sid` is in, local and domain, directly or through another group,
        for lost_access (limits.html line 86, row rg). () whenever it cannot be told (not Windows, a service, an account
        not known here, any error): then only the groups every person is in are counted, as before. Read once per
        person for ten minutes: a domain controller out of reach can take seconds to answer, and a go-back asks per
        file."""
        if not self.is_windows or not isinstance(sid, str) or not sid.startswith('S-1-') or sid in self.SERVICE_SIDS:
            return ()
        seen = getattr(self, '_groups_seen', None)
        if seen is None:
            seen = {}
            self._groups_seen = seen
        hit = seen.get(sid)
        if hit and time.monotonic() - hit[0] < 600:
            return hit[1]
        try:
            got = tuple(self._groups_of(sid))
        except Exception as ex:
            trace('groups-not-read', sid=sid, why=str(ex))
            got = ()
        seen[sid] = (time.monotonic(), got)
        return got

    @staticmethod
    def _groups_of(sid):
        """Authz first: every group as Windows itself works it out for an access check, a domain group and a group
        reached through another one included (row rg follow-up 2: NetUserGetLocalGroups gives local groups only, so
        an owner whose access came through a domain group was neither named nor given back). When Authz cannot tell
        (a domain account with no domain controller in reach, any refusal or error): the local groups, as before."""
        try:
            got = Platform._groups_authz(sid)
        except Exception as ex:
            trace('groups-authz-not-read', sid=sid, why=str(ex))
            got = None
        return list(got) if got else Platform._groups_net(sid)

    @staticmethod
    def _groups_authz(sid):
        """AuthzInitializeContextFromSid, then its group SIDs (AuthzContextInfoGroupsSids) through token_group_sids.
        None whenever it cannot be told."""
        import ctypes
        from ctypes import wintypes as wt
        az = ctypes.WinDLL('authz', use_last_error=True)
        adv = ctypes.WinDLL('advapi32', use_last_error=True)
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        vp = ctypes.c_void_p

        class LUID(ctypes.Structure):
            _fields_ = [('LowPart', wt.DWORD), ('HighPart', wt.LONG)]

        class SID_AND_ATTRIBUTES(ctypes.Structure):
            _fields_ = [('Sid', vp), ('Attributes', wt.DWORD)]

        class TOKEN_GROUPS(ctypes.Structure):
            _fields_ = [('GroupCount', wt.DWORD), ('Groups', SID_AND_ATTRIBUTES * 1)]

        az.AuthzInitializeResourceManager.argtypes = [wt.DWORD, vp, vp, vp, ctypes.c_wchar_p, ctypes.POINTER(vp)]
        az.AuthzInitializeResourceManager.restype = wt.BOOL
        az.AuthzInitializeContextFromSid.argtypes = [wt.DWORD, vp, vp, vp, LUID, vp, ctypes.POINTER(vp)]
        az.AuthzInitializeContextFromSid.restype = wt.BOOL
        az.AuthzGetInformationFromContext.argtypes = [vp, ctypes.c_int, wt.DWORD, ctypes.POINTER(wt.DWORD), vp]
        az.AuthzGetInformationFromContext.restype = wt.BOOL
        az.AuthzFreeContext.argtypes = [vp]
        az.AuthzFreeResourceManager.argtypes = [vp]
        adv.ConvertStringSidToSidW.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(vp)]
        adv.ConvertSidToStringSidW.argtypes = [vp, ctypes.POINTER(vp)]
        k.LocalFree.argtypes = [vp]
        psid, rm, cx = vp(), vp(), vp()
        if not adv.ConvertStringSidToSidW(sid, ctypes.byref(psid)):
            return None
        try:
            if not az.AuthzInitializeResourceManager(1, None, None, None, None, ctypes.byref(rm)):    # NO_AUDIT
                return None
            try:
                if not az.AuthzInitializeContextFromSid(0, psid, rm, None, LUID(0, 0), None, ctypes.byref(cx)):
                    return None
                try:
                    size = wt.DWORD(0)
                    az.AuthzGetInformationFromContext(cx, 2, 0, ctypes.byref(size), None)    # GroupsSids: the size
                    if size.value < ctypes.sizeof(TOKEN_GROUPS):
                        return None
                    buf = ctypes.create_string_buffer(size.value)
                    if not az.AuthzGetInformationFromContext(cx, 2, size.value, ctypes.byref(size), buf):
                        return None
                    count = TOKEN_GROUPS.from_buffer(buf).GroupCount
                    at = TOKEN_GROUPS.Groups.offset
                    if at + count * ctypes.sizeof(SID_AND_ATTRIBUTES) > len(buf):
                        return None
                    arr = ctypes.cast(ctypes.addressof(buf) + at, ctypes.POINTER(SID_AND_ATTRIBUTES))
                    pairs = []
                    for i in range(count):
                        s = vp()
                        if not arr[i].Sid or not adv.ConvertSidToStringSidW(arr[i].Sid, ctypes.byref(s)):
                            continue
                        try:
                            pairs.append((ctypes.wstring_at(s.value), int(arr[i].Attributes)))
                        finally:
                            k.LocalFree(s)
                    return token_group_sids(pairs) or None
                finally:
                    az.AuthzFreeContext(cx)
            finally:
                az.AuthzFreeResourceManager(rm)
        finally:
            k.LocalFree(psid)

    @staticmethod
    def _groups_net(sid):
        """The local groups of `sid`, directly or through a domain group (NetUserGetLocalGroups, LG_INCLUDE_INDIRECT).
        A domain group itself is never among them: Authz gives those."""
        import ctypes
        from ctypes import wintypes as wt
        adv = ctypes.WinDLL('advapi32', use_last_error=True)
        net = ctypes.WinDLL('netapi32', use_last_error=True)
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        vp = ctypes.c_void_p
        adv.ConvertStringSidToSidW.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(vp)]
        adv.ConvertSidToStringSidW.argtypes = [vp, ctypes.POINTER(vp)]
        adv.LookupAccountSidW.argtypes = [ctypes.c_wchar_p, vp, ctypes.c_wchar_p, ctypes.POINTER(wt.DWORD),
                                          ctypes.c_wchar_p, ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD)]
        adv.LookupAccountNameW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, vp, ctypes.POINTER(wt.DWORD),
                                           ctypes.c_wchar_p, ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD)]
        net.NetUserGetLocalGroups.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, wt.DWORD, wt.DWORD, ctypes.POINTER(vp),
                                              wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD)]
        net.NetUserGetLocalGroups.restype = wt.DWORD
        net.NetApiBufferFree.argtypes = [vp]
        k.LocalFree.argtypes = [vp]
        psid = vp()
        if not adv.ConvertStringSidToSidW(sid, ctypes.byref(psid)):
            return []
        try:
            name, dom = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(256)
            n, dn, use = wt.DWORD(256), wt.DWORD(256), wt.DWORD()
            if not adv.LookupAccountSidW(None, psid, name, ctypes.byref(n), dom, ctypes.byref(dn), ctypes.byref(use)):
                return []
        finally:
            k.LocalFree(psid)
        buf, read, total = vp(), wt.DWORD(), wt.DWORD()
        # level 0, LG_INCLUDE_INDIRECT, MAX_PREFERRED_LENGTH
        rc = net.NetUserGetLocalGroups(None, '%s\\%s' % (dom.value, name.value), 0, 1, ctypes.byref(buf), 0xFFFFFFFF,
                                       ctypes.byref(read), ctypes.byref(total))
        if rc != 0 or not buf.value:
            return []
        try:
            names = [ctypes.cast(buf.value + i * ctypes.sizeof(vp), ctypes.POINTER(ctypes.c_wchar_p))[0]
                     for i in range(read.value)]
        finally:
            net.NetApiBufferFree(buf)
        out = []
        for g in names:
            if not g:
                continue
            sb, d2 = ctypes.create_string_buffer(68), ctypes.create_unicode_buffer(256)
            cb, dn2, use2, s = wt.DWORD(68), wt.DWORD(256), wt.DWORD(), vp()
            if not adv.LookupAccountNameW(None, g, sb, ctypes.byref(cb), d2, ctypes.byref(dn2), ctypes.byref(use2)):
                continue
            if not adv.ConvertSidToStringSidW(ctypes.cast(sb, vp), ctypes.byref(s)):
                continue
            try:
                out.append(ctypes.wstring_at(s.value))
            finally:
                k.LocalFree(s)
        return out

    def peer_owner(self, client_port, server_port):
        """The SID (as text) of the person whose process holds the CLIENT end of a localhost TCP connection to our
        own port: the cloud proxy's way of knowing which Windows user made a call. None whenever it cannot be told
        (not Windows, no such connection, two matches, a process that is gone or cannot be opened, a service
        account, any error at all): a line is better with no owner than with a wrong one."""
        if not self.is_windows:
            return None
        try:
            sid = self._peer_sid(int(client_port), int(server_port))
        except Exception:
            return None
        return sid if isinstance(sid, str) and sid.startswith('S-1-') and sid not in self.SERVICE_SIDS else None

    @staticmethod
    def _peer_sid(cport, sport):
        """GetExtendedTcpTable(TCP_TABLE_OWNER_PID_ALL, IPv4) -> the one row 127.0.0.1:cport -> 127.0.0.1:sport ->
        its PID -> that process's token user. Only run on Windows (ctypes calls; see tests for the fake)."""
        import ctypes
        import struct
        from ctypes import wintypes as wt
        ip = ctypes.WinDLL('iphlpapi', use_last_error=True)
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        adv = ctypes.WinDLL('advapi32', use_last_error=True)
        vp = ctypes.c_void_p
        ip.GetExtendedTcpTable.argtypes = [vp, ctypes.POINTER(wt.DWORD), wt.BOOL, wt.ULONG, wt.ULONG, wt.ULONG]
        ip.GetExtendedTcpTable.restype = wt.ULONG
        k.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        k.OpenProcess.restype = wt.HANDLE
        k.CloseHandle.argtypes = [wt.HANDLE]
        k.LocalFree.argtypes = [vp]
        adv.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
        adv.OpenProcessToken.restype = wt.BOOL
        adv.GetTokenInformation.argtypes = [wt.HANDLE, ctypes.c_int, vp, wt.DWORD, ctypes.POINTER(wt.DWORD)]
        adv.GetTokenInformation.restype = wt.BOOL
        adv.ConvertSidToStringSidW.argtypes = [vp, ctypes.POINTER(vp)]
        adv.ConvertSidToStringSidW.restype = wt.BOOL
        size = wt.DWORD(0)
        buf = None
        for _ in range(6):                      # the table can grow between the size call and the read
            buf = ctypes.create_string_buffer(max(size.value, 4))
            rc = ip.GetExtendedTcpTable(buf, ctypes.byref(size), False, 2, 5, 0)    # AF_INET, TCP_TABLE_OWNER_PID_ALL
            if rc == 0:
                break
            if rc != 122:                       # ERROR_INSUFFICIENT_BUFFER: size is now set; anything else: give up
                return None
            buf = None
        if buf is None:
            return None
        rows = struct.unpack_from('<I', buf, 0)[0]
        port = lambda v: ((v & 0xff) << 8) | ((v >> 8) & 0xff)          # network order in the low 16 bits
        loop = 0x0100007F                                              # 127.0.0.1 as stored
        pids = set()
        for i in range(min(rows, 100000)):
            state, la, lp, ra, rp, pid = struct.unpack_from('<6I', buf, 4 + 24 * i)
            if la == loop and ra == loop and port(lp) == cport and port(rp) == sport:
                pids.add(pid)
        if len(pids) != 1:
            return None
        pid = pids.pop()
        if pid in (0, 4):
            return None
        hp = k.OpenProcess(0x1000, False, pid)                           # PROCESS_QUERY_LIMITED_INFORMATION
        if not hp:
            return None
        try:
            tok = wt.HANDLE()
            if not adv.OpenProcessToken(hp, 0x8, ctypes.byref(tok)):     # TOKEN_QUERY
                return None
            try:
                need = wt.DWORD(0)
                adv.GetTokenInformation(tok, 1, None, 0, ctypes.byref(need))     # TokenUser: how much room
                if not need.value or need.value > 4096:
                    return None
                tb = ctypes.create_string_buffer(need.value)
                if not adv.GetTokenInformation(tok, 1, tb, need.value, ctypes.byref(need)):
                    return None
                psid = vp.from_buffer(tb).value                          # TOKEN_USER.User.Sid is the first field
                if not psid:
                    return None
                s = vp()
                if not adv.ConvertSidToStringSidW(psid, ctypes.byref(s)):
                    return None
                try:
                    return ctypes.wstring_at(s.value)
                finally:
                    k.LocalFree(s)
            finally:
                k.CloseHandle(tok)
        finally:
            k.CloseHandle(hp)

    def restart_service(self):
        """Stop and start the scheduled task that runs `serve`, so that it reads its disks again and lets go of the
        ones it no longer watches (a watch holds the disk until the service ends). -> (ok, why)."""
        if not self.is_windows:
            return False, 'not Windows'
        r = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command',
                            "Stop-ScheduledTask -TaskName ScriptKitty -ErrorAction SilentlyContinue; Start-Sleep -Seconds 2; "
                            "Start-ScheduledTask -TaskName ScriptKitty -ErrorAction Stop"], capture_output=True, text=True)
        return r.returncode == 0, (r.stderr or r.stdout or '').strip()[:200]

    def watch(self, root, put, stop):
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                  wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        k.CreateFileW.restype = wintypes.HANDLE
        k.ReadDirectoryChangesW.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, wintypes.BOOL,
                                            wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID,
                                            wintypes.LPVOID]
        k.ReadDirectoryChangesW.restype = wintypes.BOOL
        flt = 0x1 | 0x2 | 0x8 | 0x10
        invalid = ctypes.c_void_p(-1).value
        buf = ctypes.create_string_buffer(65536)
        got = wintypes.DWORD()
        h = None
        while not stop.is_set():
            if h is None or h == invalid:
                h = k.CreateFileW(root, 0x1, 7, None, 3, 0x02000000, None)
                if h is None or h == invalid:
                    time.sleep(5)
                    continue
            ok = k.ReadDirectoryChangesW(h, buf, len(buf), True, flt, ctypes.byref(got), None, None)
            t = time.time()
            if not ok:
                err = ctypes.get_last_error()
                if err == 1022:
                    put(('overflow', root, t))
                else:
                    time.sleep(1)
                    h = None
                continue
            if got.value == 0:
                put(('overflow', root, t))
                continue
            raw = buf.raw[:got.value]
            off = 0
            while True:
                nxt, act, ln = struct.unpack_from('<III', raw, off)
                name = raw[off + 12:off + 12 + ln].decode('utf-16-le', 'replace')
                put((act, root.rstrip('\\') + '\\' + name, t))
                if nxt == 0:
                    break
                off += nxt


# ---------------------------------------------------------------------------------------------
# InProfile: the platform an undo or go-back asked from the window sees. The service runs as SYSTEM and the
# person can turn any folder in their own profile into a junction or a symbolic link, before or during the
# put-back. So every step inside the profile goes through folders opened one level at a time from the profile
# folder down, never following a link, and the step names only the last part, relative to the folder it holds.
# A link in the way makes that step fail; nothing is written or read through it, and a folder swapped after it
# was opened changes nothing, because the step goes on in the folder that was opened. Paths outside the profile
# (the administrator-only store <drive>:\.scriptkitty, shadow-copy devices) pass through to the plain platform.
# Anything not known for certain is refused; there is no fall back to a write by path.
# ---------------------------------------------------------------------------------------------
LINK_WORDS = 'a link or junction was put in the way inside your own folder, so ScriptKitty did not write there'
NOT_FOLDER_WORDS = 'something that is not a folder is in the way inside your own folder, so ScriptKitty did not write there'
NOT_FILE_WORDS = 'that is not a plain file, so ScriptKitty did not touch it'
STEPPED_ASIDE_WORDS = 'a program changed, moved or deleted the file while ScriptKitty was looking at it, so ScriptKitty let go'
OWN_FOLDER = 'your own folder'      # the words that name whose folder it is; InProfile swaps them for an administrator's go-back


def is_refusal(why):
    """Is `why` one of the three refusals above, however the folder in it is named (by prefix, not by exact string)?"""
    return isinstance(why, str) and (why == NOT_FILE_WORDS or why.startswith(
        ('a link or junction was put in the way inside ', 'something that is not a folder is in the way inside ')))
SOMEONE_ELSES_WORDS = ('%s was made by someone else, or someone else may change it, so ScriptKitty does not use it: '
                       'whoever made it could change what ScriptKitty reads there. An administrator should look at it '
                       'and remove it; ScriptKitty then makes its own')
SURROGATE = 0x20000000  # a reparse tag with this bit names another place: a junction or a symbolic link
_RESERVED = re.compile(r'(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?', re.I)


class Refused(PermissionError):
    def __init__(self, words):
        super().__init__(13, words)


class _PosixAt:
    """The *at calls (openat, mkdirat, renameat, unlinkat) with O_NOFOLLOW. Handles are file descriptors."""
    DIRF = os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0)
    NOFOLLOW = getattr(os, 'O_NOFOLLOW', 0)

    def __init__(self):
        if not (self.NOFOLLOW and getattr(os, 'O_DIRECTORY', 0) and os.open in os.supports_dir_fd
                and os.unlink in os.supports_dir_fd and os.rename in os.supports_dir_fd):
            raise Refused('this system cannot open folders without following links, so ScriptKitty did not write there')

    @staticmethod
    def _err(e, fd=None, name=None):
        """Linux says ENOTDIR, BSD and macOS ELOOP or EMLINK, for O_DIRECTORY|O_NOFOLLOW on a link: look at the name."""
        if e.errno in (errno.ELOOP, errno.EMLINK):
            return Refused(LINK_WORDS)
        if e.errno == errno.ENOTDIR:
            try:
                st = os.lstat(name) if fd is None else os.stat(name, dir_fd=fd, follow_symlinks=False)
                if statmod.S_ISLNK(st.st_mode):
                    return Refused(LINK_WORDS)
            except (OSError, TypeError):
                pass
            return Refused(NOT_FOLDER_WORDS)
        return e

    def root(self, folder, ro=False):
        try:
            fd = os.open(folder, self.DIRF)
        except OSError as e:
            raise self._err(e, None, folder)
        if not statmod.S_ISDIR(os.fstat(fd).st_mode):
            os.close(fd)
            raise Refused(NOT_FOLDER_WORDS)
        return fd

    def child_dir(self, fd, name, make, ro=False):
        try:
            try:
                nfd = os.open(name, self.DIRF, dir_fd=fd)
            except FileNotFoundError:
                if not make:
                    raise
                try:
                    os.mkdir(name, 0o755, dir_fd=fd)
                except FileExistsError:
                    pass
                nfd = os.open(name, self.DIRF, dir_fd=fd)
        except OSError as e:
            raise self._err(e, fd, name)
        if not statmod.S_ISDIR(os.fstat(nfd).st_mode):
            os.close(nfd)
            raise Refused(NOT_FOLDER_WORDS)
        return nfd

    def open_file(self, fd, name, how):
        nb = getattr(os, 'O_NONBLOCK', 0)        # a pipe put in the way must not hang the service
        flags = {'read': os.O_RDONLY | nb, 'read-quiet': os.O_RDONLY | nb, 'write': os.O_WRONLY | nb,
                 'create': os.O_WRONLY | os.O_CREAT | os.O_EXCL}[how] | self.NOFOLLOW
        h = None
        if how == 'read-quiet' and getattr(os, 'O_NOATIME', 0):
            try:                                 # a read that leaves the last-access time as it is (owner or root only)
                h = os.open(name, flags | os.O_NOATIME, 0o644, dir_fd=fd)
            except OSError:
                h = None
        try:
            if h is None:
                h = os.open(name, flags, 0o644, dir_fd=fd)
        except OSError as e:
            raise self._err(e, fd, name)
        if not statmod.S_ISREG(os.fstat(h).st_mode):
            os.close(h)
            raise Refused(NOT_FILE_WORDS)
        return h

    def read(self, h, n):
        return os.read(h, n)

    def write(self, h, data):
        view = memoryview(data)
        while view:
            view = view[os.write(h, view):]

    def truncate(self, h, size=0):
        os.ftruncate(h, size)

    def set_times(self, h, atime_ns, mtime_ns, created_ns=None):
        try:                                     # no creation time can be set here; Windows sets it (_NtAt)
            os.utime(h, ns=(atime_ns, mtime_ns))
        except (OSError, NotImplementedError):
            pass

    def times(self, h):
        """(access ns, last-write ns) of an open file, or None."""
        try:
            st = os.fstat(h)
        except OSError:
            return None
        return st.st_atime_ns, st.st_mtime_ns

    def sync(self, h):
        os.fsync(h)

    def rename(self, sfd, sname, dfd, dname):
        try:
            if not statmod.S_ISREG(os.stat(sname, dir_fd=sfd, follow_symlinks=False).st_mode):
                raise Refused(NOT_FILE_WORDS)
            os.replace(sname, dname, src_dir_fd=sfd, dst_dir_fd=dfd)
        except Refused:
            raise
        except OSError as e:
            raise self._err(e)

    def unlink(self, fd, name):
        try:
            os.unlink(name, dir_fd=fd)       # a link goes, never what it points at
        except OSError as e:
            raise self._err(e)

    # ---- how a file looks (limits.html line 86): on the Pi its mode bits stand in for Windows' flags and rules
    def look_h(self, h):
        try:
            st = os.fstat(h)
        except OSError:
            return None
        return {'attrs': 0 if st.st_mode & 0o222 else 1, 'dacl': None, 'mode': st.st_mode & 0o7777}

    def put_look_h(self, h, look):
        if look.get('mode') is not None:
            os.fchmod(h, look['mode'])

    def look(self, fd, name):
        h = self.open_file(fd, name, 'read')
        try:
            return self.look_h(h)
        finally:
            os.close(h)

    def put_look(self, fd, name, look):
        h = self.open_file(fd, name, 'read')
        try:
            self.put_look_h(h, look)
        finally:
            os.close(h)

    def readonly_off(self, fd, name):
        return False              # a rename may replace a read-only file here

    def readonly_on(self, fd, name):
        pass

    def close(self, h):
        if isinstance(h, int):
            os.close(h)

    # ---- the watcher's side: list, look at one name, link it into the store
    def listdir(self, fd):
        """[(name, is a folder)] of the folder held open; a link counts as not a folder."""
        with os.scandir(fd) as it:
            return [(e.name, e.is_dir(follow_symlinks=False)) for e in it]

    def meta(self, fd, name, plain_last=True):
        """('dir', None) or ('file', a handle to link from) for what is at name; a link is Refused. (plain_last: as
        _NtAt.meta's; nothing here waits on a writer.)"""
        try:
            st = os.stat(name, dir_fd=fd, follow_symlinks=False)
        except OSError as e:
            raise self._err(e, fd, name)
        if statmod.S_ISLNK(st.st_mode):
            raise Refused(LINK_WORDS)
        if statmod.S_ISDIR(st.st_mode):
            return 'dir', None
        if not statmod.S_ISREG(st.st_mode):
            raise Refused(NOT_FILE_WORDS)
        return 'file', (fd, name, st)

    @staticmethod
    def key(m):
        return '%x-%x' % (m[2].st_dev, m[2].st_ino), m[2].st_size

    def link(self, m, dfd, dname):
        try:
            os.link(m[1], dname, src_dir_fd=m[0], dst_dir_fd=dfd, follow_symlinks=False)
        except FileExistsError:
            pass
        except OSError as e:
            raise self._err(e)

    def secure_root(self, folder):
        """Our own folder: made if missing, else it must be a real folder that is ours and that nobody else may
        change. The handle, or Refused."""
        try:
            os.mkdir(folder, 0o700)
        except FileExistsError:
            pass
        except OSError as e:
            raise self._err(e, None, folder)
        fd = self.root(folder)
        st = os.fstat(fd)
        if st.st_uid != os.geteuid() or st.st_mode & 0o022:
            os.close(fd)
            raise Refused(SOMEONE_ELSES_WORDS % folder)
        return fd


class _Guarded:
    """A handle of ours on a person's file that steps aside: it carries a Read-Handle oplock, and the moment Windows breaks
    it (someone renames over the file, deletes it, or writes to it) the guard thread closes it (_OplockGuard). Every use
    goes through _NtAt._use under the guard's lock, so a handle the guard closed is never used again (its number could
    already name another file)."""
    __slots__ = ('h', 'closed', 'ev', 'bufs', 'full')

    def __init__(self, h):
        self.h, self.closed, self.ev, self.bufs = h, False, None, None
        self.full = False              # not guarded because every waiter was full (not because of a writer)


class _OplockGuard:
    """Why (the rename-over finding, sk-test-f9ccfd and sk-renameover, Windows 11 24H2, 2026-11-24): while ANY handle is
    open on a file, MoveFileEx(new, file, MOVEFILE_REPLACE_EXISTING) fails with error 5, access denied, whatever the share
    mode (measured on VM 118: read-attributes-only with share read/write/delete, 10 of 10 denied). Our look at a file just
    written (the watcher's handle in _NtAt.meta, held while the line is written) was such a handle: 33 of 100 agent
    rename-overs 0 to 30 ms after a write were denied. A handle that carries a Read-Handle oplock is different: the rename
    breaks the oplock, waits until the handle is closed, then goes through (10 of 10, under 1 ms). This is how Windows'
    own indexer keeps a file open without getting in anyone's way.
    Waiter threads wait on the oplock requests of the guarded handles and close a handle whose oplock broke. One thread
    waits on at most 63 (WaitForMultipleObjects takes 64 handles, one of them its wake event); when every one is full a
    new one starts, up to WAITERS of them (2,016 handles). Past that a handle is not guarded and behaves as before (once
    63 were: item 2, 28 Nov; a folder of new files copied in at once held more). The overlapped buffers live until
    Windows completes the request, a break or the cancel a close causes."""
    MAX = 63                               # requests one waiter thread waits on
    WAITERS = 32                           # waiter threads at most
    FSCTL_REQUEST_OPLOCK = 0x00090240
    LEVEL_RH = 0x1 | 0x2                   # OPLOCK_LEVEL_CACHE_READ | OPLOCK_LEVEL_CACHE_HANDLE
    FLAG_REQUEST = 0x1                     # REQUEST_OPLOCK_INPUT_FLAG_REQUEST
    ERROR_IO_PENDING = 997

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.c = ctypes
        k = self.k = ctypes.WinDLL('kernel32', use_last_error=True)      # its own instance: argtypes not shared
        k.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        k.CreateEventW.restype = wintypes.HANDLE
        k.SetEvent.argtypes = [wintypes.HANDLE]
        k.SetEvent.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.CloseHandle.restype = wintypes.BOOL
        k.WaitForMultipleObjects.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE), wintypes.BOOL,
                                             wintypes.DWORD]
        k.WaitForMultipleObjects.restype = wintypes.DWORD
        k.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID,
                                      wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
        k.DeviceIoControl.restype = wintypes.BOOL
        self.HANDLE = wintypes.HANDLE
        self.lock = threading.Lock()
        # each waiter: 'live' event handle -> _Guarded while its oplock request is pending, 'n' its slots taken (placed or
        # being placed), 'wake' its wake event, 'thread' its thread (started with its first request)
        self.waiters = []
        self.stats = {'granted': 0, 'not_granted': 0, 'broken': 0, 'full': 0}

    def _slot(self):
        """Under self.lock: a waiter with room, one of its slots taken, or None (WAITERS are full, or no event)."""
        for w in self.waiters:
            if w['n'] < self.MAX:
                w['n'] += 1
                return w
        if len(self.waiters) >= self.WAITERS:
            return None
        wake = self.k.CreateEventW(None, False, False, None)
        if not wake:
            return None
        w = {'live': {}, 'n': 1, 'wake': wake, 'thread': None}
        self.waiters.append(w)
        return w

    def guard(self, h):
        """-> a _Guarded for handle h (an asynchronous handle: opened without FILE_SYNCHRONOUS_IO_*). Without a granted
        oplock (another program holds the file open for writing, or WAITERS * MAX are already guarded: .full) the handle
        is still returned wrapped, unguarded, exactly as before this change."""
        c, k = self.c, self.k
        g = _Guarded(h)
        with self.lock:
            w = self._slot()
            if w is None:
                self.stats['full'] += 1
                g.full = True
                return g
        placed = False
        try:
            ev = k.CreateEventW(None, True, False, None)
            if not ev:
                return g
            ov = c.create_string_buffer(32)                        # OVERLAPPED (x64): hEvent at 24
            c.memmove(c.addressof(ov) + 24, c.byref(c.c_void_p(ev)), 8)
            inb = c.create_string_buffer(struct.pack('<HHII', 1, 12, self.LEVEL_RH, self.FLAG_REQUEST), 12)
            outb = c.create_string_buffer(struct.pack('<HH', 1, 24), 24)
            ok = k.DeviceIoControl(h, self.FSCTL_REQUEST_OPLOCK, inb, 12, outb, 24, None, ov)
            err = c.get_last_error()
            if ok or err != self.ERROR_IO_PENDING:
                # not granted (STATUS_OPLOCK_NOT_GRANTED and the like), or completed at once: nothing is pending on ev
                k.CloseHandle(ev)
                with self.lock:
                    self.stats['not_granted'] += 1
                return g
            g.ev, g.bufs = ev, (ov, inb, outb)
            with self.lock:
                w['live'][ev] = g
                placed = True
                self.stats['granted'] += 1
                if w['thread'] is None:
                    w['thread'] = threading.Thread(target=self._run, args=(w,), daemon=True,
                                                   name='sk-oplock-guard-%d' % self.waiters.index(w))
                    w['thread'].start()
            k.SetEvent(w['wake'])
            return g
        finally:
            if not placed:
                with self.lock:
                    w['n'] -= 1            # its slot was not used

    def close(self, g):
        """Our own close: the pending request is cancelled by it, and the thread frees the buffers when it completes."""
        with self.lock:
            if not g.closed:
                g.closed = True
                self.k.CloseHandle(g.h)

    def _run(self, w):
        k = self.k
        while True:
            with self.lock:
                evs = list(w['live'])[:self.MAX]
            arr = (self.HANDLE * (len(evs) + 1))(w['wake'], *evs)
            r = k.WaitForMultipleObjects(len(evs) + 1, arr, False, 0xFFFFFFFF)
            if r == 0:
                continue                   # a new handle to watch
            if not 1 <= r <= len(evs):
                time.sleep(0.001)          # WAIT_FAILED: a handle went bad under us; read the list again
                continue
            ev = evs[r - 1]
            with self.lock:
                g = w['live'].pop(ev, None)
                if g is not None:
                    w['n'] -= 1
                    if not g.closed:
                        g.closed = True    # the oplock broke: someone wants the file; step aside now
                        k.CloseHandle(g.h)
                        self.stats['broken'] += 1
            if g is not None:
                g.bufs = None
            k.CloseHandle(ev)


_GUARD = {'g': None, 'lock': threading.Lock()}
# _NtAt.meta: how often, and how far apart, a look that got no oplock (the writer still had the file open) is tried again
OPLOCK_TRIES = 20
OPLOCK_WAIT = 0.005
# Keeper.writing: a look that let go because the writer still had the file open is tried again WRITING_AGAIN later; after
# WRITING_SECS it keeps its handle unguarded, as every look did before (a program that holds a file open for ever, a log)
WRITING_SECS = 2.0
WRITING_AGAIN = 0.25
# NtCreateFile's FILE_OPEN_REQUIRING_OPLOCK: the open and the oplock request are one step. Without it, a rename-over that
# lands between our open and our oplock request (two ctypes calls, and the GIL between them) was still denied: an agent
# renaming over one file in a loop while the watcher looked at it, 247 of 1,890 denied (VM 118, 11-24, rostress A). With it
# the rename waits for the oplock request, breaks it and goes through (5 of 5; plain open 5 of 5 denied, rostress B/C).
FILE_OPEN_REQUIRING_OPLOCK = 0x00010000
STATUS_CANNOT_BREAK_OPLOCK = 0xC0000909     # our open would break another program's oplock: we wait, we do not break it


class _WouldBreakOplock(OSError):
    pass


def _oplock_guard():
    with _GUARD['lock']:
        if _GUARD['g'] is None:
            _GUARD['g'] = _OplockGuard()
        return _GUARD['g']


# ---- a program that holds an oplock on a file and never lets go (two-account Windows run, 1 Dec, win-shared row 5)
# A standard user changed a file of their own, held a Read-Write-Handle oplock on it and never acknowledged the break, then
# asked a go-back covering it. The service's open of the file (and its rename over it) waited for the break with no time
# limit, inside the main loop: nothing else was answered meanwhile (another account's mark 94.0 s, control 0.9 to 1.1 s).
# Now a step that could wait on someone else's oplock is first tried with FILE_OPEN_REQUIRING_OPLOCK, which never waits:
# Windows answers STATUS_CANNOT_BREAK_OPLOCK at once when an oplock is in the way. Only then is the plain step (which asks
# the holder to let go) made on a helper thread, and waited for at most HELD_WAIT seconds; past that the helper's call is
# cancelled (CancelSynchronousIo) and the file is named as not done. A rename or a delete cannot be tried that way first
# (their wait comes after the open), so they run on the helper always, and their limit applies once a look at the file
# (_NtAt._held_look) shows an oplock in the way; a step that is only slow (a busy disk) is waited for as before.
# All such waits together are held to a budget (HELD_BURST seconds, refilled HELD_RATE per second), so many held files,
# or one account asking again and again, cost the service at most that, and other accounts' asks go on being answered.
# The step on the helper is the same call by the same name relative to the same held folder as before (OBJ_DONT_REPARSE),
# and nothing is opened again by name after a wait: a step given up on is never retried.
HELD_WAIT = 0.5          # one step waits at most this long for a program to let go of its oplock
HELD_BURST = 0.75        # all such waits together: at most this much at once ...
HELD_RATE = 0.05         # ... refilled at this many seconds per second (5% of the service's time, at most)
HELD_SLOW = 0.25         # a rename or delete still running after this is looked at: an oplock in the way, or only slow?
HELD_GRACE = 0.25        # after the cancel: how long the helper's call is given to end before it is left behind
HELD_LEFT_MAX = 16       # helpers left behind (their call would not end) at most; past that a held file is not waited for
HELD_FREE = 0.02         # the first of each held wait is not taken from the budget: a well-behaved holder (Windows Search,
                         # Explorer, a sync client) lets go within this, and FILE_OPEN_REQUIRING_OPLOCK cannot tell it from
                         # one that never will, so thousands of such files at once (a checkout, a bulk copy) never use up
                         # the budget and are never refused; a holder that lets go just inside it costs what a slow disk costs
STATUS_CANCELLED = 0xC0000120
STATUS_SHARING_VIOLATION = 0xC0000043
HELD_WORDS = ('another program holds it and did not let go of it when asked (it keeps an oplock on it), so ScriptKitty '
              'stopped waiting for it after %.1f s')
HELD_SPENT_WORDS = ('another program holds it and did not let go of it when asked (it keeps an oplock on it); '
                    'ScriptKitty had already waited for held files a moment ago, so it did not wait for this one')
HELD_MARK = 'it keeps an oplock on it'      # in both: is_held() tells a held file's why from others


def is_held(why):
    """Was `why` a step given up on because another program held the file (HELD_WORDS, HELD_SPENT_WORDS)?"""
    return isinstance(why, str) and HELD_MARK in why


class _HeldOff(OSError):
    """A step given up on because another program held the file (HELD_WORDS). Never retried another way."""
    left = False          # True: the helper's call did not end after the cancel and was left behind


class _HeldWait:
    """The bounded wait for a step that another program's oplock can hold up (the note above HELD_WAIT). One helper thread
    per calling thread runs the step; the caller waits on it with a limit and cancels it past that."""

    def __init__(self, k=None, clock=time.monotonic):
        self.k = k                        # kernel32 (OpenThread, CancelSynchronousIo); None: no cancel (stand-ins)
        self.clock = clock
        self.lock = threading.Lock()
        self.budget = HELD_BURST
        self.t = clock()
        self.local = threading.local()
        self.left_behind = 0
        self.stats = {'held': 0, 'gave_up': 0, 'left': 0, 'late': 0, 'waited': 0.0}

    # ---- the budget
    def allow(self):
        """Seconds a held step may wait now (0: none left)."""
        with self.lock:
            now = self.clock()
            self.budget = min(HELD_BURST, self.budget + (now - self.t) * HELD_RATE)
            self.t = now
            return max(0.0, min(HELD_WAIT, self.budget))

    def charge(self, secs):
        with self.lock:
            self.budget -= max(0.0, secs)
            self.stats['waited'] += max(0.0, secs)

    # ---- the helper
    def _helper(self):
        h = getattr(self.local, 'h', None)
        if h is None:
            with self.lock:
                if self.left_behind >= HELD_LEFT_MAX:
                    return None
            h = self.local.h = _HeldHelper(self)
        return h

    def run(self, fn, late=None, held=False, look=None):
        """fn() on the helper, its result returned. held: an oplock is known to be in the way, so the limit applies from the
        start; else after HELD_SLOW, and only if look() then says an oplock is in the way. Past the limit: the call is
        cancelled and _HeldOff raised, unless it ended anyway (then its result is returned). late(result): for a call left
        behind that ends later (a handle it opened is closed there)."""
        limit = None
        free = 0.0
        if held:
            limit = self.allow()
            with self.lock:
                self.stats['held'] += 1
            if limit <= 0:
                with self.lock:
                    self.stats['gave_up'] += 1
                raise _HeldOff(13, HELD_SPENT_WORDS)
            free = HELD_FREE
            limit += free
        h = self._helper()
        if h is None:
            if held:
                raise _HeldOff(13, HELD_SPENT_WORDS)
            return fn()                   # no helper to spare and nothing known to be held: as before this change
        job = h.start(fn, late)
        t0 = self.clock()
        try:
            while True:
                if limit is None:
                    if job.done.wait(HELD_SLOW):
                        return job.result()
                    if look is not None and look():
                        limit = self.allow()
                        t0 = self.clock()
                        with self.lock:
                            self.stats['held'] += 1
                        if limit <= 0:
                            break
                    continue
                if job.done.wait(max(0.0, limit - (self.clock() - t0))):
                    return job.result()
                break
            h.cancel()
            words = HELD_WORDS % limit if limit - free >= 0.05 else HELD_SPENT_WORDS
            if job.done.wait(HELD_GRACE):
                if job.err is None:
                    return job.r          # it got through after all (the holder let go just then): the step is done
                with self.lock:
                    self.stats['gave_up'] += 1
                raise _HeldOff(13, words) # cancelled (STATUS_CANCELLED) or refused: not done, and said so in words
            with self.lock:
                self.stats['left'] += 1
                self.left_behind += 1
            job.leave()
            self.local.h = None           # that helper is stuck in its call: the next step gets a new one
            e = _HeldOff(13, words)
            e.left = True
            raise e
        finally:
            if limit is not None:
                self.charge(self.clock() - t0 - free)


class _HeldJob:
    __slots__ = ('fn', 'late', 'done', 'r', 'err', 'gone', 'lock')

    def __init__(self, fn, late):
        self.fn, self.late = fn, late
        self.done = threading.Event()
        self.r = self.err = None
        self.gone = False
        self.lock = threading.Lock()

    def result(self):
        if self.err is not None:
            raise self.err
        return self.r

    def leave(self):
        with self.lock:
            self.gone = True
            ended = self.done.is_set()
        if ended:                         # it ended between the cancel's grace and now: tidy up as if late
            self._late()

    def _late(self):
        if self.late is not None:         # a handle it opened, or the one it ran on, is closed here
            try:
                self.late(self.r if self.err is None else None)
            except Exception:
                pass


class _HeldHelper:
    """One thread that runs one step at a time for one calling thread. Its native handle is kept for the cancel."""

    def __init__(self, owner):
        self.owner = owner
        self.go = threading.Event()
        self.ready = threading.Event()
        self.job = None
        self.th_handle = None
        self.th = threading.Thread(target=self._run, daemon=True, name='sk-held')
        self.th.start()
        self.ready.wait(5)

    def _run(self):
        k = self.owner.k
        if k is not None:
            try:
                self.th_handle = k.OpenThread(0x0001, False, threading.get_native_id())    # THREAD_TERMINATE: the cancel
            except Exception:
                self.th_handle = None
        self.ready.set()
        while True:
            self.go.wait()
            self.go.clear()
            job = self.job
            try:
                job.r = job.fn()
            except BaseException as e:    # the caller raises it
                job.err = e
            with job.lock:
                job.done.set()
                gone = job.gone
            if gone:                      # left behind: its caller is gone; close what it opened, and end this thread
                job._late()
                with self.owner.lock:
                    self.owner.left_behind -= 1
                    self.owner.stats['late'] += 1
                return

    def start(self, fn, late):
        job = self.job = _HeldJob(fn, late)
        self.go.set()
        return job

    def cancel(self):
        k = self.owner.k
        if k is not None and self.th_handle:
            try:
                k.CancelSynchronousIo(self.th_handle)
            except Exception:
                pass


_HELD = {'w': None, 'lock': threading.Lock()}


def _held_wait():
    with _HELD['lock']:
        if _HELD['w'] is None:
            k = None
            try:
                import ctypes
                from ctypes import wintypes
                k = ctypes.WinDLL('kernel32', use_last_error=True)     # its own instance: argtypes not shared
                k.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
                k.OpenThread.restype = wintypes.HANDLE
                k.CancelSynchronousIo.argtypes = [wintypes.HANDLE]
                k.CancelSynchronousIo.restype = wintypes.BOOL
            except Exception:
                k = None
            _HELD['w'] = _HeldWait(k)
        return _HELD['w']


class _NtAt:
    """NtCreateFile relative to a held folder handle, one name at a time, OBJ_DONT_REPARSE and
    FILE_OPEN_REPARSE_POINT, and the attributes checked on every handle. Built only on Windows. Every constant
    and struct here is listed under NOT TESTED at the top of this file."""
    # access
    FILE_READ_DATA, FILE_LIST_DIRECTORY = 0x1, 0x1
    FILE_WRITE_DATA, FILE_ADD_FILE = 0x2, 0x2
    FILE_ADD_SUBDIRECTORY = 0x4
    FILE_TRAVERSE = 0x20
    FILE_READ_ATTRIBUTES = 0x80
    FILE_WRITE_ATTRIBUTES = 0x100
    DELETE = 0x10000
    READ_CONTROL = 0x20000
    WRITE_DAC = 0x40000
    SYNCHRONIZE = 0x100000
    # NtCreateFile
    FILE_OPEN, FILE_CREATE, FILE_OPEN_IF = 1, 2, 3
    FILE_DIRECTORY_FILE = 0x1
    FILE_SYNCHRONOUS_IO_NONALERT = 0x20
    FILE_NON_DIRECTORY_FILE = 0x40
    FILE_OPEN_REPARSE_POINT = 0x200000
    OBJ_CASE_INSENSITIVE = 0x40
    OBJ_DONT_REPARSE = 0x1000
    FILE_ATTRIBUTE_NORMAL = 0x80
    FILE_ATTRIBUTE_DIRECTORY = 0x10
    FILE_ATTRIBUTE_REPARSE_POINT = 0x400
    FILE_ATTRIBUTE_READONLY = 0x1
    KEEP_ATTRS = 0x1 | 0x2 | 0x4 | 0x20 | 0x2000   # READONLY HIDDEN SYSTEM ARCHIVE NOT_CONTENT_INDEXED: carried by a put-back
    # CreateFileW
    OPEN_EXISTING = 3
    FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
    FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
    # information classes
    FileStandardInfo = 1                      # GetFileInformationByHandleEx
    FileAttributeTagInfo = 9
    FileFullDirectoryInfo = 14
    FileFullDirectoryRestartInfo = 15
    FileIdInfo = 18
    FileBasicInformation = 4                  # NtSetInformationFile
    FileRenameInformation = 10
    FileLinkInformation = 11
    # who may change our folders: SYSTEM and the administrators, nobody else, nothing inherited
    OUR_SDDL = 'D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)'
    OUR_OWNERS = ('S-1-5-18', 'S-1-5-32-544')  # a person cannot make either the owner of a folder they make
    FileDispositionInformation = 13
    FileEndOfFileInformation = 20
    # NTSTATUS
    WORDS = {0xC000050B: LINK_WORDS,                                          # STATUS_REPARSE_POINT_ENCOUNTERED
             0xC0000103: NOT_FOLDER_WORDS,                                    # STATUS_NOT_A_DIRECTORY
             0xC00000BA: NOT_FILE_WORDS,                                      # STATUS_FILE_IS_A_DIRECTORY
             0xC0000022: 'access was denied',                                 # STATUS_ACCESS_DENIED
             0xC0000043: 'the file was open in a program that does not allow it to be deleted or renamed meanwhile',
             0xC0000056: 'the file is being deleted',                         # STATUS_DELETE_PENDING
             0xC0000121: 'the file is read-only or in use and cannot be deleted',  # STATUS_CANNOT_DELETE
             0xC000007F: 'the disk is full',                                  # STATUS_DISK_FULL
             0xC0000033: 'Windows does not accept that name',                 # STATUS_OBJECT_NAME_INVALID
             0xC000000D: 'Windows refused the request as invalid (an older Windows without OBJ_DONT_REPARSE?), '
                         'so ScriptKitty did not write there'}                # STATUS_INVALID_PARAMETER
    NOT_FOUND = (0xC0000034, 0xC000003A)      # STATUS_OBJECT_NAME_NOT_FOUND, STATUS_OBJECT_PATH_NOT_FOUND
    EXISTS = 0xC0000035                       # STATUS_OBJECT_NAME_COLLISION

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        c = self.c = ctypes
        self.wt = wintypes
        nt = ctypes.WinDLL('ntdll')
        k = self.k = ctypes.WinDLL('kernel32', use_last_error=True)

        class UNICODE_STRING(c.Structure):
            _fields_ = [('Length', c.c_ushort), ('MaximumLength', c.c_ushort), ('Buffer', c.c_void_p)]

        class OBJECT_ATTRIBUTES(c.Structure):
            _fields_ = [('Length', c.c_ulong), ('RootDirectory', c.c_void_p), ('ObjectName', c.POINTER(UNICODE_STRING)),
                        ('Attributes', c.c_ulong), ('SecurityDescriptor', c.c_void_p),
                        ('SecurityQualityOfService', c.c_void_p)]

        class IO_STATUS_BLOCK(c.Structure):
            _fields_ = [('Status', c.c_void_p), ('Information', c.c_size_t)]     # union {NTSTATUS; PVOID}, ULONG_PTR

        class FILE_ATTRIBUTE_TAG_INFO(c.Structure):
            _fields_ = [('FileAttributes', wintypes.DWORD), ('ReparseTag', wintypes.DWORD)]

        class FILE_BASIC_INFORMATION(c.Structure):
            _fields_ = [('CreationTime', c.c_longlong), ('LastAccessTime', c.c_longlong),
                        ('LastWriteTime', c.c_longlong), ('ChangeTime', c.c_longlong), ('FileAttributes', c.c_ulong)]

        self.US, self.OA, self.IOSB = UNICODE_STRING, OBJECT_ATTRIBUTES, IO_STATUS_BLOCK
        self.TAG, self.BASIC = FILE_ATTRIBUTE_TAG_INFO, FILE_BASIC_INFORMATION
        nt.NtCreateFile.argtypes = [c.POINTER(c.c_void_p), c.c_ulong, c.POINTER(OBJECT_ATTRIBUTES),
                                    c.POINTER(IO_STATUS_BLOCK), c.c_void_p, c.c_ulong, c.c_ulong, c.c_ulong, c.c_ulong,
                                    c.c_void_p, c.c_ulong]
        nt.NtCreateFile.restype = c.c_ulong
        nt.NtSetInformationFile.argtypes = [c.c_void_p, c.POINTER(IO_STATUS_BLOCK), c.c_void_p, c.c_ulong, c.c_int]
        nt.NtSetInformationFile.restype = c.c_ulong
        nt.RtlNtStatusToDosError.argtypes = [c.c_ulong]
        nt.RtlNtStatusToDosError.restype = c.c_ulong
        self.nt = nt
        k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                  wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        k.CreateFileW.restype = wintypes.HANDLE
        k.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, c.c_int, wintypes.LPVOID, wintypes.DWORD]
        k.GetFileInformationByHandleEx.restype = wintypes.BOOL
        for fn in (k.ReadFile, k.WriteFile):
            fn.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, c.POINTER(wintypes.DWORD), wintypes.LPVOID]
            fn.restype = wintypes.BOOL
        k.FlushFileBuffers.argtypes = [wintypes.HANDLE]
        k.FlushFileBuffers.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.CloseHandle.restype = wintypes.BOOL
        k.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        k.CreateEventW.restype = wintypes.HANDLE
        k.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID,
                                      wintypes.DWORD, c.POINTER(c.c_ulong), wintypes.LPVOID]
        k.DeviceIoControl.restype = wintypes.BOOL
        k.GetOverlappedResult.argtypes = [wintypes.HANDLE, wintypes.LPVOID, c.POINTER(c.c_ulong), wintypes.BOOL]
        k.GetOverlappedResult.restype = wintypes.BOOL
        k.CreateDirectoryW.argtypes = [wintypes.LPCWSTR, c.c_void_p]
        k.CreateDirectoryW.restype = wintypes.BOOL
        k.LocalFree.argtypes = [c.c_void_p]
        k.LocalFree.restype = c.c_void_p
        adv = self.adv = ctypes.WinDLL('advapi32', use_last_error=True)
        pv = c.POINTER(c.c_void_p)
        adv.GetSecurityInfo.argtypes = [wintypes.HANDLE, c.c_int, wintypes.DWORD, pv, pv, pv, pv, pv]
        adv.GetSecurityInfo.restype = wintypes.DWORD
        adv.SetSecurityInfo.argtypes = [wintypes.HANDLE, c.c_int, wintypes.DWORD, c.c_void_p, c.c_void_p, c.c_void_p,
                                        c.c_void_p]
        adv.SetSecurityInfo.restype = wintypes.DWORD
        adv.ConvertSidToStringSidW.argtypes = [c.c_void_p, pv]
        adv.ConvertSidToStringSidW.restype = wintypes.BOOL
        adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, pv,
                                                                            c.c_void_p]
        adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
        adv.GetSecurityDescriptorDacl.argtypes = [c.c_void_p, c.POINTER(wintypes.BOOL), pv, c.POINTER(wintypes.BOOL)]
        adv.GetSecurityDescriptorDacl.restype = wintypes.BOOL
        adv.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [c.c_void_p, wintypes.DWORD, wintypes.DWORD,
                                                                            pv, c.c_void_p]
        adv.ConvertSecurityDescriptorToStringSecurityDescriptorW.restype = wintypes.BOOL
        self._sd = None
        self.invalid = c.c_void_p(-1).value

    # ---- errors
    def _status(self, st):
        if st in self.NOT_FOUND:
            return FileNotFoundError(2, 'it is not there')
        if st == self.EXISTS:
            return FileExistsError(17, 'something by that name is already there')
        w = self.WORDS.get(st)
        if w in (LINK_WORDS, NOT_FOLDER_WORDS, NOT_FILE_WORDS):
            return Refused(w)
        if w:
            return OSError(13, w)
        try:
            dos = self.nt.RtlNtStatusToDosError(st)
        except Exception:
            dos = 0
        return OSError(13, 'Windows refused that step (status 0x%08X, error %d), so ScriptKitty did not write there'
                       % (st, dos))

    def _last(self, what):
        err = self.c.get_last_error()
        e = OSError(13, '%s failed (Windows error %d)' % (what, err))
        e.winerror = err                      # why_of turns the common numbers into words
        return OSError(13, why_of(e))

    # ---- handles
    def close(self, h):
        if isinstance(h, _Guarded):
            _oplock_guard().close(h)
        elif h:
            self.k.CloseHandle(h)

    @contextlib.contextmanager
    def _use(self, h):
        """The raw handle, for one call: a guarded one under the guard's lock (the guard cannot close it meanwhile), and
        not at all once the guard closed it because someone renamed over, deleted or wrote the file."""
        if not isinstance(h, _Guarded):
            yield h
            return
        g = _oplock_guard()
        with g.lock:
            if h.closed:
                raise OSError(13, STEPPED_ASIDE_WORDS)
            yield h.h

    def _attrs(self, h):
        info = self.TAG()
        if not self.k.GetFileInformationByHandleEx(h, self.FileAttributeTagInfo, self.c.byref(info),
                                                   self.c.sizeof(info)):
            raise Refused('ScriptKitty could not tell what is at that place, so it did not write there')
        return info.FileAttributes, info.ReparseTag

    def _check(self, h, want_dir):
        """A folder may carry a reparse point that names nothing (a OneDrive folder does): every open below it is
        relative to its handle and never reparses. One that names another place (a junction, a symbolic link) is
        refused, and so is a file with any reparse point (read here, a cloud placeholder would read as nothing)."""
        try:
            a, tag = self._attrs(h)
            if a & self.FILE_ATTRIBUTE_REPARSE_POINT and (not want_dir or tag & SURROGATE):
                raise Refused(LINK_WORDS)
            if bool(a & self.FILE_ATTRIBUTE_DIRECTORY) != want_dir:
                raise Refused(NOT_FOLDER_WORDS if want_dir else NOT_FILE_WORDS)
        except BaseException:
            self.close(h)
            raise
        return h

    # an open asking for anything but these may have to wait for another program to let go of an oplock (MS-FSA 2.1.5.1.2:
    # an open asking only to read or write attributes, with SYNCHRONIZE, breaks none held under another key)
    NO_BREAK_ACCESS = 0x80 | 0x100 | 0x100000

    def _open(self, parent, name, access, share, disp, opts, attrs=0, sync=True):
        if (access & ~self.NO_BREAK_ACCESS and disp == self.FILE_OPEN
                and not opts & (self.FILE_DIRECTORY_FILE | FILE_OPEN_REQUIRING_OPLOCK)):
            return self._open_held(parent, name, access, share, disp, opts, attrs, sync)
        return self._open_raw(parent, name, access, share, disp, opts, attrs, sync)

    def _open_held(self, parent, name, access, share, disp, opts, attrs, sync):
        """An open of a file that another program may hold (the note above HELD_WAIT): the same open, by the same name
        relative to the same held folder, made on the helper with a limit when an oplock is in the way. The look is the
        open itself with FILE_OPEN_REQUIRING_OPLOCK, which never waits; its handle is closed unused."""
        def look():
            try:
                h = self._open_raw(parent, name, access, share, disp, opts | FILE_OPEN_REQUIRING_OPLOCK, attrs, False)
            except _WouldBreakOplock:
                return True
            except OSError:
                return False              # not there, refused, ...: the open itself says so
            self.close(h)
            return False
        return _held_wait().run(lambda: self._open_raw(parent, name, access, share, disp, opts, attrs, sync),
                                late=lambda h: h and self.close(h), held=look(), look=look)

    def _held_look(self, parent, name):
        """Is an oplock of another program on this file in the way of renaming it, replacing it or deleting it? Asked
        by an open that would need the holder to let go (no sharing at all), with FILE_OPEN_REQUIRING_OPLOCK so that it
        never waits. A sharing violation counts as held too: a Handle oplock is broken on one, and that wait is what
        is looked for; a file only open elsewhere is not held up by this, so the step goes through at once anyway."""
        try:
            h = self._open_raw(parent, name, self.FILE_READ_DATA | self.SYNCHRONIZE, 0, self.FILE_OPEN,
                               self.FILE_NON_DIRECTORY_FILE | FILE_OPEN_REQUIRING_OPLOCK, 0, False)
        except _WouldBreakOplock:
            return True
        except OSError as e:
            return getattr(e, 'ntstatus', 0) == STATUS_SHARING_VIOLATION
        self.close(h)
        return False

    def _held_set(self, h, cls, info, parent, name):
        """NtSetInformationFile (a rename, a delete) on the helper with a limit while an oplock is in the way. On a
        _HeldOff whose step was left behind, h belongs to the helper (it closes it when the call ends): see .left."""
        def go():
            st = self._set(h, cls, info)
            if st != 0:
                raise self._status(st)
        look = lambda: self._held_look(parent, name)
        return _held_wait().run(go, late=lambda r: self.close(h), held=look(), look=look)

    def _open_raw(self, parent, name, access, share, disp, opts, attrs=0, sync=True):
        c = self.c
        if not parent:
            raise Refused('no folder was held, so ScriptKitty did not write there')
        raw = name.encode('utf-16-le')
        if not raw or len(raw) > 510:
            raise OSError(13, 'Windows does not accept that name')
        buf = c.create_string_buffer(raw + b'\0\0')
        us = self.US(len(raw), len(raw), c.cast(buf, c.c_void_p))
        oa = self.OA(c.sizeof(self.OA), parent, c.pointer(us), self.OBJ_CASE_INSENSITIVE | self.OBJ_DONT_REPARSE,
                     None, None)
        h = c.c_void_p()
        iosb = self.IOSB()
        st = self.nt.NtCreateFile(c.byref(h), access, c.byref(oa), c.byref(iosb), None, attrs, share, disp,
                                  opts | (self.FILE_SYNCHRONOUS_IO_NONALERT if sync else 0) | self.FILE_OPEN_REPARSE_POINT,
                                  None, 0)
        if st != 0:                 # any status but STATUS_SUCCESS, warnings and informational ones included
            self.close(h.value)
            if st & 0xFFFFFFFF == STATUS_CANNOT_BREAK_OPLOCK:
                raise _WouldBreakOplock(13, 'another program holds this file for a moment')
            e = self._status(st)
            e.ntstatus = st & 0xFFFFFFFF
            raise e
        if not h.value or h.value == self.invalid:
            raise Refused('Windows gave no handle, so ScriptKitty did not write there')
        return h.value

    def _dir_access(self, ro):
        """A shadow copy is read-only: asking it for add-file rights would be refused, so a read walk asks less."""
        a = self.FILE_LIST_DIRECTORY | self.FILE_TRAVERSE | self.FILE_READ_ATTRIBUTES | self.SYNCHRONIZE
        return a if ro else a | self.FILE_ADD_FILE | self.FILE_ADD_SUBDIRECTORY

    def root(self, folder, ro=False):
        h = self.k.CreateFileW(folder, self._dir_access(ro), 7, None, self.OPEN_EXISTING,
                               self.FILE_FLAG_BACKUP_SEMANTICS | self.FILE_FLAG_OPEN_REPARSE_POINT, None)
        if not h or h == self.invalid:
            raise self._last('opening your profile folder')
        return self._check(h, True)

    def child_dir(self, parent, name, make, ro=False):
        h = self._open(parent, name, self._dir_access(ro), 7,
                       self.FILE_OPEN_IF if make else self.FILE_OPEN, self.FILE_DIRECTORY_FILE)
        return self._check(h, True)

    def open_file(self, parent, name, how):
        if how == 'read-quiet':
            # a read that leaves the file's last-access time as it is: the check of what a put-back wrote reads it,
            # and NTFS would set it to now (limits.html, Windows: a file that comes back does not get its old last-access
            # time back). LastAccessTime -1 in FILE_BASIC_INFORMATION: not updated for the rest of this handle.
            try:
                h = self._open(parent, name, self.FILE_READ_DATA | self.FILE_READ_ATTRIBUTES | self.FILE_WRITE_ATTRIBUTES |
                               self.SYNCHRONIZE, 7, self.FILE_OPEN, self.FILE_NON_DIRECTORY_FILE)
            except _WouldBreakOplock:
                raise
            except OSError:
                return self.open_file(parent, name, 'read')     # no right to write attributes: a plain read
            h = self._check(h, False)
            b = self.BASIC()                      # 0 = leave as it is
            b.LastAccessTime = -1
            self._set(h, self.FileBasicInformation, b)      # best effort
            return h
        if how == 'read':
            h = self._open(parent, name, self.FILE_READ_DATA | self.FILE_READ_ATTRIBUTES | self.SYNCHRONIZE, 7,
                           self.FILE_OPEN, self.FILE_NON_DIRECTORY_FILE)
        elif how == 'write':
            h = self._open(parent, name, self.FILE_WRITE_DATA | self.FILE_READ_ATTRIBUTES | self.FILE_WRITE_ATTRIBUTES |
                           self.SYNCHRONIZE, 3, self.FILE_OPEN, self.FILE_NON_DIRECTORY_FILE)
        elif how == 'create':
            h = self._open(parent, name, self.FILE_WRITE_DATA | self.FILE_READ_ATTRIBUTES | self.FILE_WRITE_ATTRIBUTES |
                           self.SYNCHRONIZE, 0, self.FILE_CREATE, self.FILE_NON_DIRECTORY_FILE,
                           self.FILE_ATTRIBUTE_NORMAL)
        else:
            raise ValueError(how)
        return self._check(h, False)

    def read(self, h, n):
        buf = self.c.create_string_buffer(n)
        got = self.wt.DWORD()
        if not self.k.ReadFile(h, buf, n, self.c.byref(got), None):
            raise self._last('reading')
        return buf.raw[:got.value]

    def write(self, h, data):
        off = 0
        while off < len(data):
            piece = bytes(data[off:off + (1 << 20)])
            chunk = (self.c.c_char * len(piece)).from_buffer_copy(piece)
            put = self.wt.DWORD()
            if not self.k.WriteFile(h, chunk, len(piece), self.c.byref(put), None) or put.value == 0:
                raise self._last('writing')
            off += put.value

    def _set(self, h, cls, info):
        iosb = self.IOSB()
        return self.nt.NtSetInformationFile(h, self.c.byref(iosb), self.c.byref(info), self.c.sizeof(info), cls)

    def truncate(self, h, size=0):
        st = self._set(h, self.FileEndOfFileInformation, self.c.c_longlong(size))
        if st != 0:
            raise self._status(st)

    def set_times(self, h, atime_ns, mtime_ns, created_ns=None):
        b = self.BASIC()                      # 0 = leave as it is
        b.LastAccessTime = atime_ns // 100 + 116444736000000000
        b.LastWriteTime = mtime_ns // 100 + 116444736000000000
        if created_ns:                        # a put-back keeps the old version's creation time too (limits.html, Windows)
            b.CreationTime = created_ns // 100 + 116444736000000000
        self._set(h, self.FileBasicInformation, b)      # best effort, as copy2's times are

    def times(self, h):
        """(access ns, last-write ns, creation ns) of an open file (FILE_BASIC_INFO, class 0), or None."""
        b = self.BASIC()
        if not self.k.GetFileInformationByHandleEx(h, 0, self.c.byref(b), self.c.sizeof(b)):
            return None
        return ((b.LastAccessTime - 116444736000000000) * 100, (b.LastWriteTime - 116444736000000000) * 100,
                (b.CreationTime - 116444736000000000) * 100 if b.CreationTime else None)

    def sync(self, h):
        self.k.FlushFileBuffers(h)

    def rename(self, sparent, sname, dparent, dname):
        c = self.c
        raw = dname.encode('utf-16-le')
        if not raw or len(raw) > 510:
            raise OSError(13, 'Windows does not accept that name')
        h = self._open(sparent, sname, self.DELETE | self.FILE_READ_ATTRIBUTES | self.SYNCHRONIZE, 7, self.FILE_OPEN,
                       self.FILE_NON_DIRECTORY_FILE)
        self._check(h, False)                 # closes h when it refuses
        try:
            class FILE_RENAME_INFORMATION(c.Structure):
                # x64: BOOLEAN at 0, padded; HANDLE at 8; ULONG at 16; WCHAR[] at 20
                _fields_ = [('ReplaceIfExists', c.c_ubyte), ('RootDirectory', c.c_void_p),
                            ('FileNameLength', c.c_ulong), ('FileName', c.c_ubyte * len(raw))]
            info = FILE_RENAME_INFORMATION()
            info.ReplaceIfExists = 1
            info.RootDirectory = dparent
            info.FileNameLength = len(raw)
            c.memmove(c.addressof(info) + FILE_RENAME_INFORMATION.FileName.offset, raw, len(raw))
            self._held_set(h, self.FileRenameInformation, info, dparent, dname)    # what is replaced may be held
        except _HeldOff as e:
            if e.left:
                h = None                  # the helper's call still runs on it: the helper closes it
            raise
        finally:
            if h is not None:
                self.close(h)

    def unlink(self, parent, name):
        h = self._open(parent, name, self.DELETE | self.FILE_READ_ATTRIBUTES | self.SYNCHRONIZE, 7, self.FILE_OPEN,
                       self.FILE_NON_DIRECTORY_FILE)        # a link is opened itself: deleting it deletes the link
        try:
            self._held_set(h, self.FileDispositionInformation, self.c.c_ubyte(1), parent, name)
        except _HeldOff as e:
            if e.left:
                h = None                  # the helper's call still runs on it: the helper closes it
            raise
        finally:
            if h is not None:
                self.close(h)

    # ---- the watcher's side: list, look at one name, link it into the store
    def listdir(self, h):
        """[(name, is a folder)] of the folder held open (FILE_FULL_DIR_INFO: attributes at 56, name length at
        60, name at 68)."""
        c = self.c
        size = 1 << 16
        buf = c.create_string_buffer(size)
        out, cls = [], self.FileFullDirectoryRestartInfo
        while True:
            if not self.k.GetFileInformationByHandleEx(h, cls, buf, size):
                if c.get_last_error() == 18:          # ERROR_NO_MORE_FILES
                    return out
                raise self._last('listing a folder')
            cls = self.FileFullDirectoryInfo
            raw, off = buf.raw, 0
            while True:
                nxt = int.from_bytes(raw[off:off + 4], 'little')
                attrs = int.from_bytes(raw[off + 56:off + 60], 'little')
                nlen = int.from_bytes(raw[off + 60:off + 64], 'little')
                name = raw[off + 68:off + 68 + nlen].decode('utf-16-le', 'surrogatepass')
                if name not in ('.', '..'):
                    out.append((name, bool(attrs & self.FILE_ATTRIBUTE_DIRECTORY)))
                if not nxt:
                    break
                off += nxt

    def meta(self, parent, name, plain_last=True):
        """('dir', None) or ('file', handle) for what is at name, opened itself (no data access, so a program that
        holds it open does not stop it). A junction or symbolic link is Refused; a cloud placeholder is a file, as
        os.lstat has it.
        The handle is asynchronous and guarded (_OplockGuard): any open handle makes a program's rename over the file fail
        with access denied, so ours carries a Read-Handle oplock and is closed the moment a rename, delete or write wants
        the file. Use it only through key, link, basic and usn (they go through _use).
        plain_last=False (the watcher's look, Platform.held busy_ok): when no try got an oplock, StillWritten, and no
        handle is kept; the watcher looks again later (Keeper.writing)."""
        # A Read-Handle oplock is not granted while a program still has the file open for writing (its write's event can
        # reach us before it closes the file). Then our handle would be unguarded at the moment that program, done
        # writing, renames over the file. So we let go and look again a moment later, OPLOCK_TRIES times; then the
        # watcher's look lets go for good (StillWritten) and tries again later, and any other look keeps the handle
        # unguarded, as every handle was before.
        # The open asks for the oplock in the same step (FILE_OPEN_REQUIRING_OPLOCK): a rename that comes before guard()
        # has asked waits for it instead of being denied. Where our open would break another program's oplock, Windows
        # refuses it rather than break it; we wait and look again, and the last try opens plainly, as before this change.
        guard = _oplock_guard()
        h = None
        for n in range(OPLOCK_TRIES):
            last = n == OPLOCK_TRIES - 1
            plain = last and plain_last
            # READ_CONTROL: the owner is read through this handle too (Platform.owner_of); it has no share-mode effect
            try:
                raw = self._open(parent, name, self.FILE_READ_ATTRIBUTES | self.FILE_WRITE_ATTRIBUTES | self.READ_CONTROL |
                                 self.SYNCHRONIZE, 7, self.FILE_OPEN, 0 if plain else FILE_OPEN_REQUIRING_OPLOCK, sync=False)
            except _WouldBreakOplock:
                time.sleep(OPLOCK_WAIT)
                continue
            h = guard.guard(raw)              # at once: until it has asked, a rename over the file waits
            if h.ev is not None or plain or h.full:
                break                         # (full: no writer in the way, only no room; trying again would not help)
            self.close(h)
            h = None
            if not last:
                time.sleep(OPLOCK_WAIT)
        if h is None:
            raise StillWritten(errno.EBUSY, STILL_WRITTEN_WORDS)
        try:
            with self._use(h) as hh:
                a, tag = self._attrs(hh)
            if a & self.FILE_ATTRIBUTE_REPARSE_POINT and tag & SURROGATE:
                raise Refused(LINK_WORDS)
            if a & self.FILE_ATTRIBUTE_DIRECTORY:
                self.close(h)
                h = None
                return 'dir', None
            return 'file', h
        except BaseException:
            self.close(h)
            raise

    def key(self, h):
        """'<volume serial>-<file id>' and the size, as os.stat's st_dev and st_ino give them (FILE_ID_INFO)."""
        c = self.c

        class FILE_ID_INFO(c.Structure):
            _fields_ = [('VolumeSerialNumber', c.c_ulonglong), ('FileId', c.c_ubyte * 16)]

        class FILE_STANDARD_INFO(c.Structure):
            _fields_ = [('AllocationSize', c.c_longlong), ('EndOfFile', c.c_longlong), ('NumberOfLinks', c.c_ulong),
                        ('DeletePending', c.c_ubyte), ('Directory', c.c_ubyte)]
        fi, si = FILE_ID_INFO(), FILE_STANDARD_INFO()
        with self._use(h) as hh:
            if not (self.k.GetFileInformationByHandleEx(hh, self.FileIdInfo, c.byref(fi), c.sizeof(fi)) and
                    self.k.GetFileInformationByHandleEx(hh, self.FileStandardInfo, c.byref(si), c.sizeof(si))):
                raise self._last('reading which file it is')
        return '%x-%x' % (fi.VolumeSerialNumber, int.from_bytes(bytes(fi.FileId), 'little')), si.EndOfFile

    def link(self, h, dparent, dname):
        """A hard link to exactly the file held open, named dname in the folder held open (FileLinkInformation:
        the same layout as the rename's)."""
        c = self.c
        raw = dname.encode('utf-16-le')
        if not raw or len(raw) > 510:
            raise OSError(13, 'Windows does not accept that name')

        class FILE_LINK_INFORMATION(c.Structure):
            _fields_ = [('ReplaceIfExists', c.c_ubyte), ('RootDirectory', c.c_void_p),
                        ('FileNameLength', c.c_ulong), ('FileName', c.c_ubyte * len(raw))]
        info = FILE_LINK_INFORMATION()
        info.ReplaceIfExists = 0
        info.RootDirectory = dparent
        info.FileNameLength = len(raw)
        c.memmove(c.addressof(info) + FILE_LINK_INFORMATION.FileName.offset, raw, len(raw))
        with self._use(h) as hh:
            st = self._set(hh, self.FileLinkInformation, info)
        if st not in (0, self.EXISTS):
            raise self._status(st)

    def basic(self, h):
        """(last-write time in ns since 1970, as os.stat's st_mtime_ns; ChangeTime as Platform.ctime_usn reads it) of
        the file held open, or None. Read through our guarded handle, so the watcher does not open the file a second time
        by its name (that open would be unguarded, and would make a rename over it fail)."""
        b = self.BASIC()
        try:
            with self._use(h) as hh:
                if not self.k.GetFileInformationByHandleEx(hh, 0, self.c.byref(b), self.c.sizeof(b)):
                    return None
        except OSError:
            return None
        return (b.LastWriteTime - 116444736000000000) * 100, int(b.ChangeTime)

    def usn(self, h):
        """The USN of the file held open (FSCTL_READ_FILE_USN_DATA, as Platform.ctime_usn), or None. The handle is
        asynchronous, so the call carries an OVERLAPPED and waits for it."""
        c, k = self.c, self.k
        buf, got = c.create_string_buffer(1024), c.c_ulong(0)
        ev = k.CreateEventW(None, True, False, None)
        if not ev:
            return None
        try:
            ov = c.create_string_buffer(32)
            c.memmove(c.addressof(ov) + 24, c.byref(c.c_void_p(ev)), 8)
            with self._use(h) as hh:
                ok = k.DeviceIoControl(hh, 0x000900eb, None, 0, buf, 1024, c.byref(got), ov)
                if not ok and c.get_last_error() == 997:
                    ok = k.GetOverlappedResult(hh, ov, c.byref(got), True)
            if not ok or got.value < 48:
                return None
            major = int.from_bytes(buf.raw[4:6], 'little')
            off = {2: 24, 3: 40}.get(major)
            if off is None or got.value < off + 8:
                return None
            return int.from_bytes(buf.raw[off:off + 8], 'little', signed=True)
        except OSError:
            return None
        finally:
            k.CloseHandle(ev)

    # ---- how a file looks: its flags and its access rules (limits.html line 86)
    def look_h(self, h):
        """{'attrs': the carried flags, 'dacl': the access rules as SDDL text, or None} of the file held open (READ_CONTROL
        and FILE_READ_ATTRIBUTES), or None when its flags cannot be read."""
        c = self.c
        b = self.BASIC()
        with self._use(h) as hh:
            if not self.k.GetFileInformationByHandleEx(hh, 0, c.byref(b), c.sizeof(b)):
                return None
            look = {'attrs': int(b.FileAttributes) & self.KEEP_ATTRS, 'dacl': None}
            dacl, psd, s = c.c_void_p(), c.c_void_p(), c.c_void_p()
            if self.adv.GetSecurityInfo(hh, 1, 4, None, None, c.byref(dacl), None, c.byref(psd)) == 0:
                try:
                    if self.adv.ConvertSecurityDescriptorToStringSecurityDescriptorW(psd, 1, 4, c.byref(s), None):
                        try:
                            look['dacl'] = c.wstring_at(s.value)
                        finally:
                            self.k.LocalFree(s)
                finally:
                    self.k.LocalFree(psd)
        return look

    def put_look_h(self, h, look):
        """Set the file held open (WRITE_DAC and FILE_WRITE_ATTRIBUTES) to look as `look` says: its access rules first,
        then its flags (read-only last of all). Raises OSError with the plain words of what did not take."""
        c = self.c
        with self._use(h) as hh:
            sddl = look.get('dacl')
            if sddl:
                p = c.c_void_p()
                if not self.adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, c.byref(p), None):
                    raise self._last('reading its old access rules')
                try:
                    present, dacl, dflt = self.wt.BOOL(), c.c_void_p(), self.wt.BOOL()
                    if not self.adv.GetSecurityDescriptorDacl(p, c.byref(present), c.byref(dacl), c.byref(dflt)):
                        raise self._last('reading its old access rules')
                    how = 0x4 | (0x80000000 if dacl_protected(sddl) else 0x20000000)
                    r = self.adv.SetSecurityInfo(hh, 1, how, None, None, dacl, None)
                    if r != 0:
                        raise OSError(13, 'who may open it could not be set back (Windows error %d)' % r)
                finally:
                    self.k.LocalFree(p)
            b = self.BASIC()
            if not self.k.GetFileInformationByHandleEx(hh, 0, c.byref(b), c.sizeof(b)):
                raise self._last('reading its flags')
            want = (int(b.FileAttributes) & ~self.KEEP_ATTRS & ~self.FILE_ATTRIBUTE_NORMAL) | int(look.get('attrs') or 0)
            if want != int(b.FileAttributes):
                nb = self.BASIC()                     # every time 0: left as it is
                nb.FileAttributes = want or self.FILE_ATTRIBUTE_NORMAL
                st = self._set(hh, self.FileBasicInformation, nb)
                if st != 0:
                    raise OSError(13, 'its read-only or hidden flags could not be set back (status 0x%08X)' % st)

    def _look_open(self, parent, name, write):
        a = self.FILE_READ_ATTRIBUTES | self.READ_CONTROL | self.SYNCHRONIZE
        if write:
            a |= self.FILE_WRITE_ATTRIBUTES | self.WRITE_DAC
        return self._check(self._open(parent, name, a, 7, self.FILE_OPEN, self.FILE_NON_DIRECTORY_FILE), False)

    def look(self, parent, name):
        h = self._look_open(parent, name, False)
        try:
            return self.look_h(h)
        finally:
            self.close(h)

    def put_look(self, parent, name, look):
        h = self._look_open(parent, name, True)
        try:
            self.put_look_h(h, look)
        finally:
            self.close(h)

    def readonly_off(self, parent, name):
        """Take the read-only flag off the file at name, so a rename may replace it. True when it was on (and is now
        off), False when it was not on or the file cannot be opened."""
        try:
            h = self._open(parent, name, self.FILE_READ_ATTRIBUTES | self.FILE_WRITE_ATTRIBUTES | self.SYNCHRONIZE, 7,
                           self.FILE_OPEN, self.FILE_NON_DIRECTORY_FILE)
        except OSError:
            return False
        try:
            b = self.BASIC()
            if not self.k.GetFileInformationByHandleEx(h, 0, self.c.byref(b), self.c.sizeof(b)):
                return False
            if not b.FileAttributes & self.FILE_ATTRIBUTE_READONLY:
                return False
            nb = self.BASIC()
            nb.FileAttributes = (int(b.FileAttributes) & ~self.FILE_ATTRIBUTE_READONLY) or self.FILE_ATTRIBUTE_NORMAL
            return self._set(h, self.FileBasicInformation, nb) == 0
        finally:
            self.close(h)

    def readonly_on(self, parent, name):
        try:
            self.put_look(parent, name, {'attrs': (self.look(parent, name) or {}).get('attrs', 0) | 1, 'dacl': None})
        except OSError:
            pass

    def _our_sd(self):
        if self._sd is None:
            p = self.c.c_void_p()
            if not self.adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(self.OUR_SDDL, 1, self.c.byref(p),
                                                                                 None):
                raise self._last('building the folder rights')
            self._sd = p.value                # kept for the life of the process
        return self._sd

    def owner(self, h):
        """The owner SID of the file held open (meta's handle carries READ_CONTROL for this), or None."""
        try:
            with self._use(h) as hh:
                return self._owner(hh)
        except OSError:
            return None

    def _owner(self, h):
        c = self.c
        psid, psd, s = c.c_void_p(), c.c_void_p(), c.c_void_p()
        if self.adv.GetSecurityInfo(h, 1, 1, c.byref(psid), None, None, None, c.byref(psd)) != 0:   # OWNER
            return None
        try:
            if not self.adv.ConvertSidToStringSidW(psid, c.byref(s)):
                return None
            try:
                return c.wstring_at(s.value)
            finally:
                self.k.LocalFree(s)
        finally:
            self.k.LocalFree(psd)

    def secure_root(self, folder):
        """Our own folder (SYSTEM's and the administrators'): made with OUR_SDDL from the first moment, so nobody
        can open it in between; one already there must be a real folder (no reparse point of any kind) owned by
        SYSTEM or the administrators, and gets OUR_SDDL again, set on the handle. The handle, or Refused."""
        c = self.c
        sd = self._our_sd()

        class SECURITY_ATTRIBUTES(c.Structure):
            _fields_ = [('nLength', self.wt.DWORD), ('lpSecurityDescriptor', c.c_void_p), ('bInheritHandle', self.wt.BOOL)]
        sa = SECURITY_ATTRIBUTES(c.sizeof(SECURITY_ATTRIBUTES), sd, False)
        if not self.k.CreateDirectoryW(folder, c.byref(sa)) and c.get_last_error() != 183:   # ERROR_ALREADY_EXISTS
            raise self._last('making %s' % folder)
        h = self.k.CreateFileW(folder, self._dir_access(False) | self.READ_CONTROL | self.WRITE_DAC, 7, None,
                               self.OPEN_EXISTING, self.FILE_FLAG_BACKUP_SEMANTICS | self.FILE_FLAG_OPEN_REPARSE_POINT,
                               None)
        if not h or h == self.invalid:
            raise self._last('opening %s' % folder)
        try:
            a, tag = self._attrs(h)
            if a & self.FILE_ATTRIBUTE_REPARSE_POINT or not a & self.FILE_ATTRIBUTE_DIRECTORY:
                raise Refused(SOMEONE_ELSES_WORDS % folder)
            if self._owner(h) not in self.OUR_OWNERS:
                raise Refused(SOMEONE_ELSES_WORDS % folder)
            present, dacl, dflt = self.wt.BOOL(), c.c_void_p(), self.wt.BOOL()
            if not self.adv.GetSecurityDescriptorDacl(sd, c.byref(present), c.byref(dacl), c.byref(dflt)):
                raise self._last('reading the folder rights')
            r = self.adv.SetSecurityInfo(h, 1, 0x4 | 0x80000000, None, None, dacl, None)   # DACL, PROTECTED
            if r != 0:
                raise OSError(13, 'ScriptKitty could not set who may change %s (Windows error %d)' % (folder, r))
        except BaseException:
            self.close(h)
            raise
        return h


class InProfile:
    """The plain platform, with every write inside `folder` made relative to folders held open (see above)."""

    def __init__(self, plat, folder, at=None, admin=False):
        self._p = plat
        self._home = os.path.normpath(folder)
        self._at = at
        self._admin = admin       # an administrator's go-back: the words name whose folder it is
        self._shadow = {}         # a shadow copy's path of a profile file -> (that copy's profile folder, the file)

    def __getattr__(self, name):
        return getattr(self._p, name)

    def shadow_file(self, shadow, path):
        """A shadow copy holds the profile as it was, links included, and a junction there names a folder on the
        live disk. So a profile file is read from the copy's profile folder down, never following a link."""
        src = self._p.shadow_file(shadow, path)
        if self._mine(path):
            self._shadow[src] = (self._p.shadow_file(shadow, self._home), path)
        return src

    def _mine(self, path):
        if not isinstance(path, str) or not (under(path, self._home) or _norm(path) == _norm(self._home)):
            return False
        # a disk watched whole holds its own store, <drive>:\\.scriptkitty: that is ours (administrators only), not the
        # person's, so it is read and written by path as it always was
        st = os.path.splitdrive(path)[0] + os.sep + '.scriptkitty'
        return not under(path, st) and _norm(path) != _norm(st)

    def _backend(self):
        if self._at is None:
            self._at = _NtAt() if os.name == 'nt' else _PosixAt()
        return self._at

    def _parts(self, path):
        if '\0' in path:
            raise Refused('that name holds a character Windows does not allow')
        rel = os.path.relpath(os.path.normpath(path), self._home)
        parts = [] if rel == '.' else rel.split(os.sep)
        if not parts:
            raise Refused('ScriptKitty does not replace your profile folder itself')
        for x in parts:
            bad = x in ('', '.', '..') or '/' in x or '\\' in x
            if os.name == 'nt':
                bad = bad or ':' in x or x[-1:] in ('.', ' ') or bool(_RESERVED.fullmatch(x))
            if bad:
                raise Refused('that place is not inside your own folder in a way ScriptKitty can follow')
        return parts

    def _parent(self, path, make=False, base=None):
        """(a held handle of path's folder, its last name), reached from the profile folder without links.
        base: the same walk from a shadow copy's profile folder instead, read-only."""
        at = self._backend()
        parts = self._parts(path)
        ro = base is not None
        h = at.root(base, ro=True) if ro else at.root(self._home)
        try:
            for part in parts[:-1]:
                nh = at.child_dir(h, part, False, ro=True) if ro else at.child_dir(h, part, make)
                at.close(h)
                h = nh
        except BaseException:
            at.close(h)
            raise
        return h, parts[-1]

    def _whose(self, *paths):
        """'your own folder' for the person; for an administrator's go-back, whose folder it is: the profile's name
        under C:\\Users, or D:\\... for a whole other disk."""
        if not self._admin:
            return OWN_FOLDER
        m = re.fullmatch(r'([A-Za-z]:)[\\/]*', self._home)
        if m or self._home.strip('\\/') == '':
            return (m.group(1).upper() if m else '') + '\\...'
        if os.path.basename(self._home).lower() == 'users':
            for p in paths:
                if isinstance(p, str) and self._mine(p):
                    rel = os.path.relpath(os.path.normpath(p), self._home).split(os.sep)[0]
                    if rel not in ('', '.', '..'):
                        return "%s's folder" % rel
            return 'a folder under ' + self._home
        return "%s's folder" % (os.path.basename(self._home) or self._home)

    def _said(self, fn, *paths):
        try:
            fn()
            return True, ''
        except OSError as e:
            return False, why_of(e).replace(OWN_FOLDER, self._whose(*paths))

    def link(self, existing, new):
        if not (self._mine(existing) or self._mine(new)):
            return self._p.link(existing, new)
        return False, 'inside %s ScriptKitty copies instead of linking' % self._whose(existing, new)    # the caller copies then

    def copy(self, src, dst):
        if not (self._mine(src) or self._mine(dst)):
            return self._p.copy(src, dst)
        return self._said(lambda: self._copy(src, dst, True), src, dst)

    def overwrite(self, src, dst):
        if not (self._mine(src) or self._mine(dst)):
            return self._p.overwrite(src, dst)
        return self._said(lambda: self._copy(src, dst, False), src, dst)

    def replace(self, src, dst):
        if not (self._mine(src) or self._mine(dst)):
            return self._p.replace(src, dst)
        if not (self._mine(src) and self._mine(dst)):
            return False, 'ScriptKitty does not move files into or out of %s from the window' % self._whose(src, dst)

        def go():
            at = self._backend()
            sh, sn = self._parent(src)
            try:
                dh, dn = self._parent(dst)
                try:
                    try:
                        at.rename(sh, sn, dh, dn)
                    except (Refused, FileNotFoundError, FileExistsError, _HeldOff):
                        raise                     # (held by another program: not tried again another way)
                    except OSError:
                        # a read-only file in the way: Windows refuses the rename; its flag comes off for the rename
                        # only (limits.html line 86)
                        if not at.readonly_off(dh, dn):
                            raise
                        try:
                            at.rename(sh, sn, dh, dn)
                        except BaseException:
                            at.readonly_on(dh, dn)
                            raise
                finally:
                    at.close(dh)
            finally:
                at.close(sh)
        return self._said(go, src, dst)

    def look(self, path):
        """As Platform.look, read from held folders for a profile file or a shadow copy's version of one."""
        if not (self._mine(path) or path in self._shadow):
            return self._p.look(path)
        at = self._backend()
        try:
            if path in self._shadow:
                base, inprof = self._shadow[path]
                ph, pn = self._parent(inprof, base=base)
            else:
                ph, pn = self._parent(path)
            try:
                return at.look(ph, pn)
            finally:
                at.close(ph)
        except OSError:
            return None

    def put_look(self, path, look, protect=False):
        if not self._mine(path):
            return self._p.put_look(path, look, protect)
        if not look:
            return True, ''
        if protect:
            look = dict(look, dacl=protect_dacl(look.get('dacl')))

        def go():
            at = self._backend()
            h, n = self._parent(path)
            try:
                at.put_look(h, n, look)
            finally:
                at.close(h)
        return self._said(go, path)

    def remove(self, path):
        if not self._mine(path):
            return self._p.remove(path)

        def go():
            at = self._backend()
            h, n = self._parent(path)
            try:
                at.unlink(h, n)
            finally:
                at.close(h)
        return self._said(go, path)

    def digest(self, path):
        """SHA-256 of a file in the profile (or of a shadow copy's version of one), read from held folders, or None."""
        if not (self._mine(path) or path in self._shadow):
            return self._p.digest(path)
        at = self._backend()
        try:
            if path in self._shadow:
                base, inprof = self._shadow[path]
                ph, pn = self._parent(inprof, base=base)
                how = 'read'                    # a shadow copy is read-only: its times never move
            else:
                ph, pn = self._parent(path)
                how = 'read-quiet'              # the check of a put-back leaves its last-access time as put back
            try:
                rh = at.open_file(ph, pn, how)
            finally:
                at.close(ph)
        except OSError:
            return None
        try:
            h = hashlib.sha256()
            while True:
                buf = at.read(rh, 1 << 20)
                if not buf:
                    return h.hexdigest()
                h.update(buf)
        except OSError:
            return None
        finally:
            at.close(rh)

    def _copy(self, src, dst, create):
        at = self._backend()
        times = None
        rf = rh = None
        wf = wh = None
        try:
            if self._mine(src) or src in self._shadow:
                if src in self._shadow:
                    base, inprof = self._shadow[src]
                    ph, pn = self._parent(inprof, base=base)
                else:
                    ph, pn = self._parent(src)
                try:
                    rh = at.open_file(ph, pn, 'read')
                finally:
                    at.close(ph)
                times = at.times(rh)                 # a put-back keeps the old version's last-write time, as copy2 does
                read = lambda n: at.read(rh, n)      # noqa: E731
            else:
                rf = open(src, 'rb')
                st = os.fstat(rf.fileno())
                times = (st.st_atime_ns, st.st_mtime_ns, getattr(st, 'st_birthtime_ns', None))
                read = rf.read
            if self._mine(dst):
                ph, pn = self._parent(dst, make=create)
                try:
                    if create:
                        try:
                            at.unlink(ph, pn)            # a name left in the way: a link goes, not what it names
                        except FileNotFoundError:
                            pass
                        wh = at.open_file(ph, pn, 'create')
                    else:               # written over from the start, cut to length after (see below)
                        wh = at.open_file(ph, pn, 'write')
                finally:
                    at.close(ph)
                write = lambda b: at.write(wh, b)    # noqa: E731
            else:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                wf = open(dst, 'wb' if create else 'r+b')
                write = wf.write
            # A write in place is not cut to nothing first: a file another program holds part of (a byte-range lock)
            # refuses the first write; a cut to nothing before that could leave it empty while the go-back said only
            # that it could not be written (limits.html, Windows). Cut to length once all of it is written.
            done = 0
            while True:
                buf = read(1 << 20)
                if not buf:
                    break
                try:
                    write(buf)
                except OSError as e:
                    if done:
                        raise OSError(getattr(e, 'errno', None) or 13, '%s; it is partly written' % why_of(e)) from e
                    raise
                done += len(buf)
            if wh is not None and not create:
                at.truncate(wh, done)
            elif wf is not None and not create:
                wf.truncate(done)
            if wh is not None:
                if create and times:
                    at.set_times(wh, *times)
                at.sync(wh)
        finally:
            for f in (rf, wf):
                if f is not None:
                    f.close()
            for h in (rh, wh):
                if h is not None:
                    at.close(h)


class InRoots:
    """`sk undo` and `sk back` run with the service's rights (SYSTEM, or an administrator) and put back other
    people's files too: an administrator's `sk back 1h` covers everyone's changes. A person can put a junction in
    their own folder, and a plain put-back would follow it and write (or delete) as SYSTEM wherever it points. So
    every write under a watched root goes through InProfile from that root: refused there instead."""

    def __init__(self, plat, roots, at=None):
        self._p = plat
        self._ins = sorted((InProfile(plat, r, at, admin=True) for r in roots), key=lambda i: -len(i._home))

    def __getattr__(self, name):
        return getattr(self._p, name)

    def _in(self, *paths):
        for ip in self._ins:
            if any(ip._mine(p) for p in paths):
                return ip
        return self._p

    def shadow_file(self, shadow, path):
        return self._in(path).shadow_file(shadow, path)

    def digest(self, path):
        for ip in self._ins:
            if ip._mine(path) or path in ip._shadow:
                return ip.digest(path)
        return self._p.digest(path)

    def link(self, existing, new):
        return self._in(existing, new).link(existing, new)

    def copy(self, src, dst):
        return self._in(src, dst).copy(src, dst)

    def overwrite(self, src, dst):
        return self._in(src, dst).overwrite(src, dst)

    def replace(self, src, dst):
        return self._in(src, dst).replace(src, dst)

    def remove(self, path):
        return self._in(path).remove(path)

    def look(self, path):
        for ip in self._ins:
            if ip._mine(path) or path in ip._shadow:
                return ip.look(path)
        return self._p.look(path)

    def put_look(self, path, look, protect=False):
        return self._in(path).put_look(path, look, protect)


# ---------------------------------------------------------------------------------------------
class Config:
    def __init__(self, roots=None, state=None, keep=KEEP_SECS, cap=CAP, interval=INTERVAL, coalesce=COALESCE):
        self.roots = list(roots or DEFAULT_ROOTS)
        self.state = state
        self.keep, self.cap, self.interval, self.coalesce = keep, cap, interval, coalesce

    @classmethod
    def load(cls, plat):
        """The disks watched: C:\\Users and every other fixed NTFS or ReFS disk (decided at each start, so a disk
        added later is picked up at the next start); `sk keep D:\\` / `sk letgo D:\\` (old names: watch, unwatch) add to and take from that in
        config.json ("watch", "unwatch"). A "roots" list there, written by hand, still means exactly those folders."""
        state = plat.state_dir()
        cfg = cls(state=state)
        j = {}
        try:
            with open(os.path.join(state, 'config.json'), encoding='utf-8') as f:
                j = json.load(f)
            if not isinstance(j, dict):
                j = {}
        except (OSError, ValueError):
            pass
        try:
            if j.get('roots'):
                cfg.roots = [norm_root(r) for r in j['roots']]
            else:
                cfg.roots = list(DEFAULT_ROOTS) + [r for r in plat.fixed_volumes() if r not in DEFAULT_ROOTS]
            for r in j.get('watch') or []:
                if _norm(r) not in [_norm(x) for x in cfg.roots]:
                    cfg.roots.append(norm_root(r))
            gone = {_norm(norm_root(r)) for r in j.get('unwatch') or []}
            cfg.roots = [r for r in cfg.roots if _norm(r) not in gone]
            if j.get('keep_hours'):
                cfg.keep = float(j['keep_hours']) * 3600
        except (TypeError, ValueError, OSError):
            pass
        if os.environ.get('SK_ROOTS'):
            cfg.roots = [r for r in os.environ['SK_ROOTS'].split(os.pathsep) if r]
        return cfg

    @staticmethod
    def edit(plat, fn):
        """Change config.json (read, fn(dict), written whole and moved into place). -> the dict written."""
        path = os.path.join(plat.state_dir(), 'config.json')
        try:
            with open(path, encoding='utf-8') as f:
                j = json.load(f)
            if not isinstance(j, dict):
                j = {}
        except (OSError, ValueError):
            j = {}
        fn(j)
        tmp = path + '.new'
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(j, f, indent=1)
        os.replace(tmp, path)
        return j


class Diary:
    def __init__(self, plat, state):
        self.plat = plat
        self.path = os.path.join(state, 'diary.jsonl')
        self.lockf = os.path.join(state, 'diary.lock')

    def _last_n(self):
        try:
            with open(self.path, 'rb') as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - 8192))
                lines = f.read().splitlines()
        except OSError:
            return 0
        for ln in reversed(lines):
            try:
                return int(json.loads(ln)['n'])
            except (ValueError, KeyError, TypeError):
                continue
        return 0

    def append(self, rec):
        with self.plat.lock(self.lockf):
            n = self._last_n() + 1
            line = json.dumps(dict([('n', n)] + list(rec.items())), separators=(',', ':')) + '\n'
            fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, 'O_BINARY', 0), 0o600)
            try:
                os.write(fd, line.encode('utf-8'))
            finally:
                os.close(fd)
        return n

    def tail(self, nbytes=262144):
        """The last lines of the diary (about nbytes of them), oldest first; a cut first line is dropped."""
        out = []
        try:
            with open(self.path, 'rb') as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - nbytes))
                lines = f.read().splitlines()
        except OSError:
            return out
        if size > nbytes and lines:
            lines = lines[1:]
        for ln in lines:
            try:
                out.append(json.loads(ln))
            except ValueError:
                pass
        return out

    def read(self):
        out = []
        try:
            with open(self.path, 'rb') as f:
                for ln in f:
                    try:
                        out.append(json.loads(ln))
                    except ValueError:
                        pass
        except OSError:
            pass
        return out


class Registry:
    """Our shadow copies (never anyone else's) and the bookmarks."""

    def __init__(self, plat, state):
        self.plat = plat
        self.f = os.path.join(state, 'shadows.json')
        self.lockf = os.path.join(state, 'shadows.lock')
        self.mf = os.path.join(state, 'marks.jsonl')
        self.cf = os.path.join(state, 'cleared.json')
        self.of = os.path.join(state, 'others.json')
        self.gf = os.path.join(state, 'gone.json')

    @staticmethod
    def _read(path, kind, strict=False):
        """The JSON in path when it is a `kind`; missing: an empty one. While another process has the file open Windows can
        refuse the open for a moment (busy_file): tried again. strict (a read-modify-write under the lock): a file that stays
        unreadable raises, so the write never puts an empty list over the real one (run 9 finding 92: copies ScriptKitty
        made were missing from its list)."""
        for i in range(REPLACE_TRIES):
            try:
                with open(path, encoding='utf-8') as fh:
                    j = json.load(fh)
                return j if isinstance(j, kind) else kind()
            except FileNotFoundError:
                return kind()
            except OSError as e:
                if busy_file(e) and i < REPLACE_TRIES - 1:
                    time.sleep(REPLACE_WAIT)
                    continue
                if strict:
                    raise
                return kind()
            except ValueError:          # damaged (not seen since the writes are atomic): as before, an empty one
                return kind()
        return kind()

    def cleared(self, strict=False):
        """{vol: {'n': copies Windows removed by itself since we began counting, 't': when we last saw it}}. Kept on disk, so a
        restart of the service does not make the person forget it was told (the notice lasts the keep time, Views._write)."""
        return self._read(self.cf, dict, strict)

    def note_cleared(self, vol, n, t, win=0):
        """n of our copies of vol are gone; `win` of them Windows' own log says it removed to make room (n28, finding 144:
        the rest name nobody; a record written before n28 has no `n_win`, so it names nobody either)."""
        with self.plat.lock(self.lockf):
            cur = self.cleared(strict=True)
            old = cur.get(vol) if isinstance(cur.get(vol), dict) else {}
            cur[vol] = dict(old, n=int(old.get('n') or 0) + n, n_win=int(old.get('n_win') or 0) + min(int(win or 0), n), t=t)
            self._put_cleared(cur)

    def note_skipped(self, vol, t):
        """No new copy of vol is made because the drive is at its cap and removing our oldest would also remove a restore
        point (or another program's copy) under ours. Stays until a new copy is made there (clear_skipped)."""
        with self.plat.lock(self.lockf):
            cur = self.cleared(strict=True)
            old = cur.get(vol) if isinstance(cur.get(vol), dict) else {}
            cur[vol] = dict(old, skipped_t=t)
            self._put_cleared(cur)

    def clear_skipped(self, vol):
        with self.plat.lock(self.lockf):
            cur = self.cleared(strict=True)
            old = cur.get(vol)
            if isinstance(old, dict) and 'skipped_t' in old:
                old = dict(old)
                del old['skipped_t']
                cur[vol] = old
                self._put_cleared(cur)

    def clear_all_skipped(self):
        """Uninstall (n28): the service that refused a copy is gone, so its "no copy made" records are no longer true. The
        next install's service records one again only when it refuses a copy itself."""
        with self.plat.lock(self.lockf):
            cur = self.cleared(strict=True)
            new = {v: ({k: x for k, x in c.items() if k != 'skipped_t'} if isinstance(c, dict) else c) for v, c in cur.items()}
            if new != cur:
                self._put_cleared(new)

    def note_others_cleared(self, vol, n, t, win=0):
        """n shadow copies of vol that are NOT ours (a restore point, another program's copy) are gone: counted apart from
        ours, so the person is told that too (examiner finding 7): ours share Windows' space with them. `win` of them Windows'
        own log says it removed to make room; the rest a person or a program may have deleted, so nobody is named (n28)."""
        with self.plat.lock(self.lockf):
            cur = self.cleared(strict=True)
            old = cur.get(vol) if isinstance(cur.get(vol), dict) else {}
            cur[vol] = dict(old, others=int(old.get('others') or 0) + n,
                            others_win=int(old.get('others_win') or 0) + min(int(win or 0), n), others_t=t)
            self._put_cleared(cur)

    def _put_cleared(self, cur):
        write_json_atomic(self.cf, cur)

    GONE_KEEP = 4000

    def note_gone(self, ids, why, t):
        """How each of our copies went, from evidence only (finding 158): 'kept' ScriptKitty let it go after the keep
        time, 'room' ScriptKitty let it go to stay under its cap, 'windows' Windows' own log names it (windows_took). A copy
        with no record here went some other way (an administrator, another program, a copy gone before this record began):
        then nobody is named."""
        ids = [i for i in ids if isinstance(i, str)]
        if not ids:
            return
        with self.plat.lock(self.lockf):
            cur = self._read(self.gf, dict, True)
            for i in ids:
                cur[i] = {'why': why, 't': t}
            if len(cur) > self.GONE_KEEP:
                cur = dict(sorted(cur.items(), key=lambda kv: kv[1].get('t') or 0)[-self.GONE_KEEP:])
            write_json_atomic(self.gf, cur)

    def gone_why(self, i):
        x = self._read(self.gf, dict).get(i)
        return x.get('why') if isinstance(x, dict) else None

    def others_seen(self, strict=False):
        """{vol: [ids]}: the shadow copies NOT ours that Windows listed on each volume at our last look (Keeper._reconcile)."""
        return self._read(self.of, dict, strict)

    def set_others_seen(self, vol, ids):
        with self.plat.lock(self.lockf):
            cur = self.others_seen(strict=True)
            cur[vol] = sorted(ids)
            write_json_atomic(self.of, cur)

    def load(self, strict=False):
        return list(self._read(self.f, list, strict))

    def update(self, fn):
        """Read, change and write our list under the lock. The read is strict: a list that cannot be read is never replaced
        by a shorter one (run 9 finding 92), and the write is tried again while Windows says the file is in use."""
        with self.plat.lock(self.lockf):
            new = fn(self.load(strict=True))
            write_json_atomic(self.f, new)
        return new

    def ours(self, vol=None):
        return sorted((s for s in self.load() if vol is None or s['vol'] == vol), key=lambda s: s['t'])

    def get(self, sid):
        for s in self.load():
            if s['id'] == sid:
                return s
        return None

    def marks(self):
        out = {}
        try:
            with open(self.mf, encoding='utf-8') as fh:
                for ln in fh:
                    try:
                        j = json.loads(ln)
                        out[int(j['m'])] = float(j['t'])
                    except (ValueError, KeyError):
                        pass
        except OSError:
            pass
        return out

    def add_mark(self, t):
        with self.plat.lock(self.lockf):
            k = max(self.marks() or {0: 0}) + 1
            with open(self.mf, 'a', encoding='utf-8') as fh:
                fh.write(json.dumps({'m': k, 't': round(t, 3)}) + '\n')
        return k


# ---------------------------------------------------------------------------------------------
class Keeper:
    """The diary, the index of files, the links, the shadow copies. Plain Python."""

    def __init__(self, plat, cfg):
        self.plat, self.cfg = plat, cfg
        try:
            plat.private_dir(cfg.state)
        except OSError as e:
            if type(e) is not PermissionError:        # a store someone else made is a different refusal (Refused)
                raise SystemExit('ScriptKitty did not start: %s' % why_of(e))
            raise SystemExit('This command needs an administrator: ScriptKitty keeps its records where only administrators can open them. '
                             'To put something back without one, open ScriptKitty\'s window (double-click the cat in the notification area).')
        pre = cfg.state.replace('/', '\\').lower().rstrip('\\') + '\\'
        if pre not in _SKIP_PREFIX:
            _SKIP_PREFIX.append(pre)     # changes inside our own folder are never diaried
        self.diary = Diary(plat, cfg.state)
        self.reg = Registry(plat, cfg.state)
        self.index = {}        # path -> (key, size)
        self.dirty = {}        # volume -> an in-place change was seen since the newest copy
        self.last_copy = {}
        self.last_fail = {}
        self.nolink = {}       # key -> why no link
        self.last_change = {}  # path -> (t, shadow id, size, last-write ns, change time, USN, when those were read)
        self.refs = {}         # kept ref path -> last diary time that names it
        self.known = {}        # path -> (t, size, last-write ns or None): how ScriptKitty last saw the file (see _late_check)
        self.held_rm = {}      # path -> (event t, when held): a REMOVED that may be our own put-back's rename-over (_hold_removed)
        self.writing = {}      # path -> {t, kind, since, next}: a look waiting while a program writes the file (_writing_before)
        self._tail_cache = (None, [])
        self._next_prune = 0
        self._held_said = {}   # vol -> how many of ours past the keep time were last said to stay (tick)
        self._next_look = {}   # vol -> plat.now() when tick next looks at Windows' list of copies (absent: now; LOOK_EVERY)
        self._look_lock = threading.Lock()
        self._look_thr = None  # the thread of the look running now, or of the last one (_look_start)
        self._look_new = None  # (disks, our ids read before it, its start, when it answered, its list) not judged yet
        self._look_last = None     # (when it answered, its list) of the newest look judged that could be read
        self.list_wait = LIST_WAIT     # the most make_copy waits for a look when tick gives it no bound (Cli.mark: more)
        self.beat = Beat()     # what the loop is doing, for the heartbeat thread (see Beat)
        self.lag = Lag()       # how far behind its watchers the loop is (serve gives it the queue; see caught)
        self.unseen = {}       # path -> [first, last event t]: a change the watcher reported and the loop found gone (_seen)
        self.unseen_dirs = set()   # the folders those were in, so a folder's own REMOVED finds them
        self.churn, self.churn_at = {}, 0.0    # key -> renames in the CHURN_S window that began at churn_at (event times)
        self.churny = {}       # key -> event time of its last rename: renamed again and again (see CHURN_N)
        self.folds = {}        # folder (lower) -> {path, frm, to, n, open, wall}: renames there not written one by one
        self._prof, self._prof_at = [], 0
        for ln in self.diary.read():
            kp = ln.get('kept')
            r = kp.get('ref') if isinstance(kp, dict) else None      # a cloud line's 'kept' is true or false
            if r:
                self.refs[r] = max(self.refs.get(r, 0), ln.get('t', 0))
            self._knew(ln.get('op'), ln.get('path'), ln.get('t', 0), ln.get('size'), ln.get('mt'), ln.get('from'), kp)

    # --- helpers
    def volumes(self):
        return sorted({self.plat.volume_of(r) for r in self.cfg.roots})

    def link_path(self, path, key):
        return os.path.join(self.plat.store_dir(path), 'links', key)

    def _owner_wanted(self, path):
        """Inside a person's own profile the folder says whose it is. Anywhere else (another disk, a shared folder)
        the owner of the file is written on the line, so that its owner sees the change in their own view."""
        wall = time.time()
        if wall >= getattr(self, '_prof_at', 0):
            self._prof_at = wall + 60.0
            try:
                self._prof = [f for _, f in self.plat.profiles()]
            except Exception:
                self._prof = []
        return not any(under(path, f) for f in self._prof)

    def _log(self, op, path, t, size, kept, **extra):
        rec = {'t': round(t, 3), 'op': op, 'path': path, 'size': size, 'kept': kept}
        try:
            if self._owner_wanted(path):
                who = self.plat.owner_of(path, kept.get('ref') if isinstance(kept, dict) else None)
                if isinstance(who, str):
                    rec['owner'] = who
        except Exception:
            pass                # an owner that cannot be read leaves the line as it was
        rec.update(extra)
        n = self.diary.append(rec)
        if kept.get('ref'):
            self.refs[kept['ref']] = t
        self._knew(op, path, t, size, extra.get('mt'), extra.get('from'), kept)
        return n

    KNOWN_OPS = ('create', 'change', 'replace', 'rename', 'back')

    def _knew(self, op, path, t, size, mt, frm=None, kept=None):
        """Keep `known` (the last size and last-write time of each file, from its diary lines and from every look at it).
        A put-back's line names a file that is there afterwards only when it kept how it was (link, copy, or absent): a
        go-back that removes a file, or one that could not keep the file, leaves `known` as it was (its size 0 would
        make the watcher's delete of that very file look like a late change)."""
        if not isinstance(path, str) or not path:
            return
        if op == 'back' and not (isinstance(kept, dict) and kept.get('how') in ('link', 'copy', 'absent')):
            return
        if op == 'rename' and isinstance(frm, str):
            self.known.pop(frm, None)
        if op in self.KNOWN_OPS:
            self.known[path] = (t, size, mt if isinstance(mt, int) else None)
        elif op == 'delete':
            self.known.pop(path, None)

    def _note(self, text, t=None):
        self.diary.append({'t': round(t if t is not None else self.plat.now(), 3), 'op': 'note', 'path': '',
                           'size': 0, 'kept': {'how': 'none'}, 'text': text})

    def up_note(self, was):
        """The service's start as a diary line (lane clock-names-2, gate C1 on 8bf9b8b, 11-28): from `down_from` (the
        last time the service before this one was heard, its progress.json `at`; none on a first start or after an
        older build) to this line's time, changes on this computer were not heard, so a file missing with no line can
        have gone then.  serve writes it once its first walk is done, when its watchers have run for the whole walk, so
        the time is never earlier than the moment changes were heard again.  unheard_spans reads these lines.  -> n
        Lane clock-names-3 (gate on 2225854): when the service before this one was still behind when it was last heard
        (its progress.json `behind_from`), the changes from then were never written down either, so down_from is the
        earlier of the two.
        Lane clock-names-5 (gate on fac6be9, 11-28, FAIL: Windows, the clock set back across T while the service runs,
        then a stop, a delete, a restart): `at` was written after the change, so it was before now and the line said
        down_from, a stop that ended before T, and the file went unnamed as already gone (hidden), exit 0.
        progress.json's `heard_max` (write_progress: the latest time a service ever heard, kept across restarts) is
        after now then, so the clock went back while a service ran: the line keeps the later of `at` and `heard_max`
        as clock_back_from."""
        num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
        a = was.get('at') if isinstance(was, dict) else None
        bf = was.get('behind_from') if isinstance(was, dict) else None
        hm = was.get('heard_max') if isinstance(was, dict) else None
        late = max([x for x in (a, hm) if num(x)], default=None)       # the latest time a service before this one heard
        if num(a) and num(bf) and bf < a:
            a = bf
        t = (int(self.plat.now() * 1000) + 1) / 1000.0
        ln = {'t': t, 'op': 'note', 'path': '', 'size': 0, 'kept': {'how': 'none'}, 'up': True}
        if late is not None and late > t:
            # lane clock-names-4 (gate on 4605bfa, 11-28, FAIL 1, clockback-past) and clock-names-5 (gate on fac6be9):
            # a service before this one heard a time later than now, so the clock was set back, while it was stopped
            # (`at` later than now) or while it ran (`heard_max` later than now, `at` not).  Kept on the line, so that
            # unheard_spans knows the diary's times no longer say when a file went.
            ln['clock_back_from'] = int(late * 1000) / 1000.0
            ln['text'] = ('the service started; the clock is earlier than a time a service before this one heard '
                          '(%s), so the clock was set back: changes before now were not heard, and when they were made '
                          'cannot be told' % clock(late))
        elif num(a):
            ln['down_from'] = int(a * 1000) / 1000.0
            ln['text'] = 'the service started; changes from %s until now were not heard' % clock(a)
        else:
            ln['text'] = 'the service started; changes before now were not heard'
        return self.diary.append(ln)

    def _root_of(self, path):
        best = None
        for r in self.cfg.roots:
            if under(path, r) and (best is None or len(r) > len(best)):
                best = r
        return best

    def _store(self, path):
        lh, why = self.plat.store_links(path)
        if lh is None:
            vol = self.plat.volume_of(path)
            if vol not in self.__dict__.setdefault('_store_said', set()):
                self._store_said.add(vol)
                self._note(why)
        return lh, why

    def _keep(self, path, key, link):
        """The store's hard link to the file the watcher holds open (link: from Platform.walk or held)."""
        lh, why = self._store(path)
        if lh is None:
            self.nolink[key] = why
            return
        if self.plat.exists(self.link_path(path, key)):
            return
        ok, why = link(lh, key)
        if not ok:
            self.nolink[key] = why

    def _kept_link(self, path, key):
        lh, why = self._store(path)
        if lh is None:
            return {'how': 'none', 'why': why}
        lp = self.link_path(path, key)
        if self.plat.exists(lp):
            return {'how': 'link', 'ref': lp, 'key': key}
        return {'how': 'none', 'why': 'no link to it had been made: ' +
                self.nolink.get(key, 'we had not seen the file before (made and changed too fast)')}

    # --- how far behind the service is (Lag): written by the service, read by `sk back`, `sk mark` and `sk status`
    def progress_file(self):
        return os.path.join(self.cfg.state, 'progress.json')

    def write_progress(self):
        b, n = self.lag.behind()
        num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
        with _PROGRESS_LOCK:
            now = self.plat.now()
            mono = getattr(self.plat, 'mono', None)
            try:
                mono = mono() if callable(mono) else None
            except Exception:
                mono = None
            # lane clock-names-5 (gate on fac6be9): heard_max, the latest time any service has heard, read back from the
            # file each time so that it outlives a restart (an older build's file: its `at`).  Never lowered by a clock set
            # back, so up_note can tell the clock went back while a service ran, after which `at` alone is before now.
            prev = self.read_progress() or {}
            hm = prev.get('heard_max', prev.get('at'))
            if not num(hm) or hm < now:
                hm = now
            # lane clock-names-6 (gate on b451cd5, 11-29, FAIL: a set-back inside one heartbeat was not seen): the clock
            # ran on from the last write to a time later than heard_max, was set back to a time still later than
            # heard_max, and the next write took `now` as heard_max, so the times heard in between (T among them) were
            # lost.  The monotonic clock is never set back: the last write's wall time moved on by the monotonic time
            # since is the latest the wall clock can have shown, so heard_max takes it when the wall clock is behind it
            # by more than CLOCK_BACK_TOL.  Only between writes of this service (a restart or a reboot starts the
            # monotonic clock anew; a set-back while stopped is up_note's `at` later than now).
            last = getattr(self, '_progress_last', None)
            if last is not None and num(mono) and mono >= last[1]:
                reached = last[0] + (mono - last[1])
                if now < reached - CLOCK_BACK_TOL:
                    hm = max(hm, reached)
                    cb = getattr(self, 'clock_back_from', None)
                    self.clock_back_from = int(max(reached, cb if num(cb) else reached) * 1000) / 1000.0
            if num(mono):
                self._progress_last = (now, mono)
            j = {'at': now, 'wall': time.time(), 'behind_from': b, 'waiting': n, 'heard_max': hm}
            if num(getattr(self, 'clock_back_from', None)):
                j['clock_back_from'] = self.clock_back_from
            walk = getattr(self, 'walking', None)
            if walk is not None:            # serve's first walk (lane clock-names-3): no start line yet, see caught
                j['walking'] = True
                j['down_from'] = walk.get('from')
            write_json_atomic(self.progress_file(), j, separators=(',', ':'))
        return j

    def down_note(self):
        """The service's stop (lane clock-names-6): progress.json written once more, so a set-back since the last
        heartbeat is held against the monotonic clock too, and, when this service saw the clock set back while it ran,
        a diary line saying so: its clock_back_from (the latest time the wall clock can have shown) tells unheard_spans
        that the diary's times no longer order when a file went, even before the next start line.  -> n, or None"""
        self.write_progress()
        cb = getattr(self, 'clock_back_from', None)
        if not isinstance(cb, (int, float)) or isinstance(cb, bool):
            return None
        t = (int(self.plat.now() * 1000) + 1) / 1000.0
        return self.diary.append({'t': t, 'op': 'note', 'path': '', 'size': 0, 'kept': {'how': 'none'}, 'down': True,
                                  'clock_back_from': cb,
                                  'text': ('the service stopped; the clock was set back while it ran (it had reached '
                                           '%s), so when changes were made cannot be told' % clock(cb))})

    def read_progress(self):
        try:
            with open(self.progress_file(), encoding='utf-8') as f:
                j = json.load(f)
            return j if isinstance(j, dict) and isinstance(j.get('at'), (int, float)) else None
        except (OSError, ValueError):
            return None

    def caught(self, need):
        """Has every change before `need` been written down? -> (state, time, waiting): 'caught'; 'behind' (time: the oldest
        change not written down yet); 'silent' (progress.json is older than PROGRESS_STALE: time, when it was last heard);
        'early' (not heard from since `need`); 'unknown' (no progress.json). Inside the service it asks the queue itself.
        'walking' (lane clock-names-3, gate W1 on 2225854, 11-28): the service has just started and is on its first walk,
        so its start line (up_note) is not written yet and the diary cannot say it was stopped just before; time: when the
        service before it was last heard (None when not known).  Never 'caught' then: a go-back that took the diary as
        whole called a file deleted while it was stopped, after the go-back's time, "already gone at that time", exit 0."""
        if self.lag.q is not None:
            walk = getattr(self, 'walking', None)
            if walk is not None:
                b, n = self.lag.behind()
                return 'walking', walk.get('from'), n
            b, n = self.lag.behind()
            return ('behind' if b is not None and b <= need else 'caught'), b, n
        j = self.read_progress()
        if j is None:
            return 'unknown', None, 0
        b, n = j.get('behind_from'), j.get('waiting') or 0
        if not isinstance(j.get('wall'), (int, float)) or time.time() - j['wall'] > PROGRESS_STALE:
            return 'silent', j['at'], n
        if j.get('walking') is True:
            d = j.get('down_from')
            return 'walking', (d if isinstance(d, (int, float)) and not isinstance(d, bool) else None), n
        if isinstance(b, (int, float)) and b <= need:
            return 'behind', b, n
        if j['at'] <= need:
            return 'early', None, n
        return 'caught', None, 0

    def catch_up(self, need, secs=None):
        """Inside the service: handle the queued changes from before `need` now, for at most `secs` (WINDOW_DRAIN). The
        window's go-back runs in this very loop, so waiting for the loop would wait for ever; it does the loop's work first."""
        q = self.lag.q
        if q is None:
            return
        end = time.time() + (WINDOW_DRAIN if secs is None else secs)
        while time.time() < end:
            batch = []
            while len(batch) < 5000:
                with q.mutex:
                    if not q.queue or q.queue[0][2] > need:
                        break
                try:
                    batch.append(q.get_nowait())
                except queue.Empty:
                    break
            if not batch:
                break
            self.lag.start(batch)
            try:
                self.handle(batch)
            finally:
                self.lag.done()
        self._writing_before(force=True)        # the go-back needs their lines now: looked at plainly, as before item 2

    def shadow_before(self, vol, t):
        best = None
        for s in self.reg.ours(vol):
            if s['t'] < t:
                best = s
        return best

    # --- first walk
    def scan(self, progress=None):
        with self.beat.step('scan'):
            last = time.time()
            t0 = self.plat.now()
            for root in self.cfg.roots:
                for p, key, size, link in self.plat.walk(root):
                    self.index[p] = (key, size)
                    self.known[p] = (t0, size, None)     # no last-write time read on the first walk (one stat per file)
                    self._keep(p, key, link)
                    if time.time() - last >= 2.0:
                        last = time.time()
                        self.beat.stamp()
                        if progress:
                            progress()

    # --- events
    def handle(self, events):
        old = None
        for n, ev in enumerate(events):
            if n % 100 == 0:
                self.beat.stamp()            # a big batch is still moving: say so (see Beat)
            act, path, t = ev
            if self.writing and act not in (ADDED, MODIFIED, RENAMED_OLD):
                # a look still waiting on this path is made first, plainly (another change to it is covered by that look,
                # _seen; a rename's old name waits for its new name, below)
                self._writing_before(None if act == 'overflow' else path, force=True)
            if act == 'overflow':
                self._flush_held()
                self.rescan(path, t)
                continue
            if self.held_rm and not (act == RENAMED_NEW and old):
                self._flush_held(path)       # anything else about a held path: the REMOVED was the person's after all
            if act == RENAMED_OLD:
                if old:
                    self._writing_before(old[0], force=True)
                    self._gone(old[0], old[1], 'moved out of the folders ScriptKitty keeps')
                old = (path, t)
                continue
            if act == RENAMED_NEW and old:
                o, old = old, None
                if self._fold_move(o[0], path, t):
                    continue
                if skipped(path):
                    self._writing_before(o[0], force=True)
                    self._gone(o[0], o[1], 'moved to a folder ScriptKitty does not keep')
                else:
                    self._writing_before(o[0], force=True, moved_to=path)    # looked at where it is now, its line as it was
                    self._renamed(o[0], path, t)
                continue
            if old:
                self._writing_before(old[0], force=True)
                self._gone(old[0], old[1], 'moved out of the folders ScriptKitty keeps')
                old = None
            if skipped(path):
                continue
            if act == MODIFIED and self.folds and path.lower() in self.folds:
                continue            # a folding folder's own last-write time (one per rename, VM 118: 2.9 events a rename):
                                    # it says nothing of its files, which are counted, and looking at it costs an open
            if act == REMOVED:
                if not self._hold_removed(path, t):
                    self._gone(path, t, '')
            elif act in (ADDED, RENAMED_NEW):
                self._seen(path, t, 'added')
            elif act == MODIFIED:
                self._seen(path, t, 'modified')
        if old:
            self._writing_before(old[0], force=True)
            self._gone(old[0], old[1], 'moved out of the folders ScriptKitty keeps')
        self._flush_held(older=self.HOLD_SECS)
        self._writing_before()

    # --- the REMOVED Windows reports for our own put-back's rename-over (examiner finding 1, 2026-11-16)
    # A put-back writes `.sk-back-<name>-<mark>` and renames it over the file (Cli._restore, plat.replace). Windows reports
    # that rename-over as a REMOVED of the file just BEFORE the RENAMED_OLD/RENAMED_NEW pair (real run 6, n5-diary.txt:
    # a delete line 0.0 s after each back line, for exactly the paths that existed). Written down, that REMOVED became a
    # 'delete' of the person's, kept by a link to the wreck, plus a late 'change' line: the room and the notebook then
    # claimed losses, and that line's Undo wrote the wreck back over the good restore (finding 2). So such a REMOVED is
    # held, the way _late_check holds a delete to what the file really was: when our put-back's rename follows, it is
    # part of the put-back and writes nothing; when anything else about the path comes first, or nothing comes within
    # HOLD_SECS, it is written as the person's delete, with its own time, as before.
    HOLD_SECS = 5.0

    # The same REMOVED comes for an editor's save (real run 7 case 4, c4-events.txt): Created essay.txt.tmp, Changed it,
    # Deleted essay.txt, Renamed essay.txt.tmp -> essay.txt. Written as it came, that was a 'delete' + 'rename' pair, and
    # the window's Undo of the save did not cleanly put the person's version back. So a held REMOVED of P followed by a
    # rename of X onto P that is not our put-back is folded into one 'replace' line from X, kept from the file P was
    # before the save (the index still holds it: _renamed drops the hold, _renamed_file finds P's old file id).
    def _hold_removed(self, path, t):
        """Hold a REMOVED of `path` when a rename-over can be behind it: the file is there again (the rename-over has
        already happened by the time Windows reports it; a real delete leaves nothing). Our own put-back's (a 'back' line
        for this path in the last PUTBACK_SECS, then the .sk-back rename) and an editor's save (a rename of another name
        onto it) both do this; anything else about the path, or HOLD_SECS with nothing, writes it as a delete after all.
        -> True when held."""
        if not self.plat.exists(path) or self.plat.isdir(path) or path not in self.index:
            return False
        self.held_rm[path] = (t, self.plat.now())
        return True

    def _flush_held(self, path=None, older=None):
        """Write held REMOVEDs as the person's deletes: the one for `path` (and anything held under it), or all of them,
        or (older=secs) those held at least that long with no put-back rename behind them."""
        if not self.held_rm:
            return
        now = self.plat.now()
        if path is not None:
            low, pre = path.lower(), path.lower().rstrip('\\/') + os.sep
            pick = [p for p in self.held_rm if p.lower() == low or p.lower().startswith(pre)]
        elif older is not None:
            pick = [p for p, (_, h) in self.held_rm.items() if now - h >= older]
        else:
            pick = list(self.held_rm)
        for p in pick:
            t, _ = self.held_rm.pop(p)
            self._gone(p, t, '')

    # --- a look that waits while a program still has the file open for writing (item 2, 28 Nov)
    # Windows grants no Read-Handle oplock while another program has the file open for writing, and that program's write
    # is often reported before it closes the file. Our look then kept its handle unguarded (after OPLOCK_TRIES tries 5 ms
    # apart), and that program's rename over the file the moment it was done was denied (_OplockGuard's why). Now such a
    # look lets go at once and waits here: it is tried again WRITING_AGAIN later (each tick). Further changes reported
    # while it waits are covered by it: one line, at the first change's own time, for the file as it is once the program
    # lets go (a write in many pieces is reported many times; looked at late, each would read the same end). Anything
    # else about the path (a rename, a delete, its folder moved, an overflow, a go-back's catch_up, the service stopping)
    # has it looked at first, plainly; so does a look that has waited WRITING_SECS. The cost: two saves within one wait
    # are one line, and a go-back to a time between them gives the file as before the first.
    def _writing_before(self, path=None, force=False, moved_to=None):
        """Try again the looks waiting on `path` and anything under it, or on every path. force: look now, plainly.
        moved_to: `path` was just renamed to this; each file is looked at there, its line written as the event's."""
        if not self.writing:
            return
        if path is None:
            pick = list(self.writing)
        else:
            low, pre = path.lower(), path.lower().rstrip('\\/') + os.sep
            pick = [p for p in self.writing if p.lower() == low or p.lower().startswith(pre)]
        for p in pick:
            self._writing_try(p, force, None if moved_to is None or path is None else moved_to + p[len(path):])

    def _writing_try(self, path, force=False, at=None):
        b = self.writing.pop(path, None)
        if b is None:
            return
        now = self.plat.now()
        force = force or now - b['since'] >= WRITING_SECS
        if not force and now < b['next']:
            self.writing[path] = b
            return
        self._seen(path, b['t'], b['kind'], late=force, at=at)
        nb = self.writing.get(path)
        if nb is not None:                     # still written: it waits again, from when it was first found so
            nb['since'] = b['since']

    def _tail(self):
        """The diary's tail, read again only when the diary has grown (a put-back of thousands of files asks per file)."""
        try:
            size = os.stat(self.diary.path).st_size
        except OSError:
            return []
        if self._tail_cache[0] != size:
            self._tail_cache = (size, self.diary.tail())
        return self._tail_cache[1]

    def _seen(self, path, t, kind, late=False, at=None):
        """late: looked at plainly even if a program still has the file open for writing (_writing_before). at: where the
        file is now, when a rename has moved it since this event; its line is still written for `path`."""
        if not late and path in self.writing:
            return                  # the look that waits on the writer covers this change too (_writing_before)
        at = path if at is None else at
        root = self._root_of(at)
        if root is None:
            return
        with self.plat.held(root, at, busy_ok=not late, name_as=path) as got:
            if got is STILL_WRITTEN:
                now = self.plat.now()
                self.writing[path] = {'t': t, 'kind': kind, 'since': now, 'next': now + WRITING_AGAIN}
                return
            if got is None:
                # gone, or a link or junction, or reachable only through one. Gone and never seen: the loop was behind (break
                # case 9d: 20,100 files made and deleted before it reached them had no line at all, and the go-back said ok).
                # Remembered, so that its REMOVED writes what is known of it (_gone_unseen). Reached at once and gone, it was only
                # a file made and deleted in a blink (a program's temporary file): no line, as before.
                if path not in self.index and self.plat.now() - t >= UNSEEN_LATE and not self.plat.exists(path):
                    u = self.unseen.get(path)
                    if u:
                        u[1] = t
                    else:
                        if len(self.unseen) >= UNSEEN_MAX:
                            for p in list(self.unseen)[:UNSEEN_MAX // 10]:
                                del self.unseen[p]
                        self.unseen[path] = [t, t]
                        self.unseen_dirs.add(os.path.dirname(path))
                return
            if got.dir:
                if kind == 'added':
                    for p, key, size, link in self.plat.walk(root, at):
                        self._seen_file(path + p[len(at):], t, 'added', key, size, link)
                return
            self._seen_file(path, t, kind, got.key, got.size, got.link)

    def _seen_file(self, path, t, kind, key, size, link):
        self.unseen.pop(path, None)
        old = self.index.get(path)
        self._keep(path, key, link)
        let_go = getattr(self.plat, 'let_go', None)
        if let_go is not None:
            let_go(path)            # its link is made: the rest needs only what was read at the look (Platform.held)
        vol = self.plat.volume_of(path)
        if old is None:
            if kind == 'added':
                mt = self.plat.mtime(path)
                self._log('create', path, t, size, {'how': 'new'}, **({} if mt is None else {'mt': mt}))
            else:
                self._inplace(path, t, size, vol)
        elif old[0] != key:
            kept, _ = self._kept_late(path, t, self._kept_link(path, old[0]), old[1])
            self._log('replace', path, t, size, kept, old_key=old[0])
        elif kind == 'modified':
            self._inplace(path, t, size, vol)
        self.index[path] = (key, size)
        self.known[path] = (t, size, self.plat.mtime(path))     # a coalesced or echoed write is seen too, with no line

    def _inplace(self, path, t, size, vol):
        sh = self.shadow_before(vol, t)
        self.dirty[vol] = True
        sid = sh['id'] if sh else None
        last = self.last_change.get(path)
        if last and t - last[0] < self.cfg.coalesce and last[1] == sid:
            return
        mt = self.plat.mtime(path)
        ct, usn = self.plat.ctime_usn(path)
        if (last and sid and last[1] == sid and last[2] == size and mt is not None and last[3] == mt and 0 <= t - last[0] < LATE_ECHO
                and (ct is None or last[4] is None or last[4] == ct) and (usn is None or last[5] is None or last[5] == usn)
                and (len(last) < 7 or last[6] < t)):
            # the late echo of the write already in the diary: nothing about the file moved, its USN included (run 26: a
            # second time-keeping copy from a source equal in last-write time, ChangeTime and size, 105 s after the first
            # in one shadow interval, had no line at all; one write noticed twice keeps one USN, 35 pairs of 35 there).
            # "Nothing moved since" is known only when the first line's reading was taken BEFORE this event (last[6] < t):
            # a reading taken after it already holds what this event reports, so equal readings prove nothing (real run 27
            # on VM 118: two copies over x.txt at 03:42:52 and 03:43:01 were handled together after the loop waited 318 s
            # on a look; both read the same USN, the later one's, and the second copy had no line, h-diary-x5.txt line 210).
            # The cost: one write noticed twice, both handled late, has two lines; their equal USN still makes them one
            # write to Views.same_write, so an Undo or the tap treats them as one.
            return
        self.last_change[path] = (t, sid, size, mt, ct, usn, self.plat.now())
        if sh:
            kept = {'how': 'shadow', 'id': sh['id'], 'vol': vol, 'st': sh['t']}
        else:
            kept = {'how': 'none', 'why': NO_SHADOW_YET}
        # the line carries the file's last-write time (`mt`, ns, the same reading as the echo test above), so that a later reader
        # can tell the late echo of one write (same `mt`) from a real second write (a new `mt`); no reading, no field.
        # And its change time (`ct`): a copy that keeps the last-write time writes new bytes under the same `mt` and size,
        # and only `ct` moves (a checker on same_write).
        extra = {} if mt is None else {'mt': mt}
        if ct is not None:
            extra['ct'] = ct
        if usn is not None:
            # and its USN (the NTFS change journal's number of its newest record): two time-keeping copies from sources
            # with the same last-write time, ChangeTime and size leave `mt` and `ct` alike, and the USN still moves
            # (Windows run 26, round 8)
            extra['usn'] = usn
        self._log('change', path, t, size, kept, **extra)

    def _gone(self, path, t, extra_why):
        ent = self.index.pop(path, None)
        if ent:
            kept = self._kept_link(path, ent[0])
            size, extra = ent[1], {}
            if kept.get('how') == 'link':
                size, kept, extra = self._late_check(path, t, kept, size)
            if extra_why:
                kept['moved'] = extra_why
            self._log('delete', path, t, size, kept, **extra)
            return
        pre = path + os.sep
        if path in self.unseen_dirs:            # a folder the loop never reached: what was in it (a folder itself has no line)
            self.unseen.pop(path, None)
            self.unseen_dirs.discard(path)
            for p in [p for p in self.unseen if p.startswith(pre)]:
                self._gone_unseen(p, t, extra_why)
        elif path in self.unseen:
            self._gone_unseen(path, t, extra_why)
            return
        for p in [p for p in self.index if p.startswith(pre)]:
            self._gone(p, t, extra_why)

    def _gone_unseen(self, path, t, extra_why):
        """The REMOVED of a file the loop was told of and found already gone (_seen): two lines, its create at the first
        report and its delete now, so a go-back to a time before it was made leaves it alone and one after names it. Kept by
        the newest shadow copy before the delete when that copy is newer than every report of it (a `sk mark` makes one, so
        the files made before a bookmark come back from it); else not kept, and the line says why."""
        first, last = self.unseen.pop(path)
        vol = self.plat.volume_of(path)
        sh = self.shadow_before(vol, t)
        if sh and sh['t'] > last:
            kept = {'how': 'shadow', 'id': sh['id'], 'vol': vol, 'st': sh['t'], 'unseen': True}
        else:
            kept = {'how': 'none', 'why': UNSEEN_WHY}
        if extra_why:
            kept['moved'] = extra_why
        self._log('create', path, first, 0, {'how': 'new'}, unseen=True)
        self._log('delete', path, t, 0, kept, unseen=True, made=round(first, 3))

    def _kept_late(self, path, t, kept, size):
        """The same late check for a replace or a rename kept by a hard link (a file renamed or moved over `path`, or moved
        from it): the link is the old file itself, so a write in place that was never given a line (its event read after the
        file was moved or replaced) is in the link too. Writes the late change line for `path` (the name the file had when it
        was written) and, when a shadow copy holds the version last seen, keeps the line from it with the link as `newer`.
        -> (kept, the link's own size or None when nothing was late)"""
        if kept.get('how') != 'link':
            return kept, None
        lsize, dk, extra = self._late_check(path, t, kept, size)
        return dk, (lsize if dk is not kept else None)

    def _late_check(self, path, t, kept, size):
        """A delete kept by a hard link keeps THE FILE, so a write in place after our last look at it is in the link too
        (real run 4, finding 48: 99 of 100 files overwritten then deleted within 100 ms came back as the overwrite; the
        overwrite's event was read after the file was gone, so it had no line). The link's own size and last-write time
        against how we last saw the file (`known`) tell. When they differ, the missing `change` line is written here,
        marked late with its time unknown, kept from the newest shadow copy whose version of the file has the size and
        last-write time we last saw, and the delete is kept from that shadow too: every put-back of the delete, and every
        go-back to a time before it, takes that version. The link stays on the line as `newer`. No such shadow: the delete
        keeps the link, with the version we wanted on it (`wanted`), so a put-back of it says what came back.
        -> (the delete line's size, its kept, its extra fields)"""
        plat, ref = self.plat, kept['ref']
        st = plat.stat_file(ref)
        if st is None:
            return size, kept, {}
        lsize, lmt = st[1], plat.mtime(ref)
        extra = {} if lmt is None else {'mt': lmt}
        kt, ksize, kmt = self.known.get(path) or (None, size, None)
        vol = plat.volume_of(path)
        ours = lambda: [s for s in self._ours_now(vol) if s['t'] < t][::-1]          # newest first; read only when needed  # noqa: E731

        def ver(s):
            src = plat.shadow_file(s, path)
            sst = plat.stat_file(src)
            return None if sst is None else (sst[1], plat.mtime(src))
        if kmt is not None and lmt is not None:
            late = (lsize, lmt) != (ksize, kmt)
        elif lsize != ksize:
            late = True
        else:
            # no last-write time to hold it to (a file known from the first walk or a put-back): the newest shadow copy made
            # after our last look holds the file as we last saw it; a link that differs from it changed after that
            after = [s for s in ours() if kt is None or s['t'] > kt]
            v = ver(after[0]) if after else None
            late = v is not None and v != (lsize, lmt)
        if not late:
            return lsize, kept, extra
        pick = None
        for s in ours():
            if kmt is None and kt is not None and s['t'] < kt:
                break                       # no last-write time: only a copy made after our look can stand for it
            v = ver(s)
            if v and v[0] == ksize and (kmt is None or v[1] == kmt) and v != (lsize, lmt):
                pick = s
                break
        seen_at = when_words(kmt / 1e9 if kmt else kt)
        late_f = {'late': True, 'when': 'unknown'}
        if kt is not None:
            late_f['after'] = round(kt, 3)
        if pick:
            kc = {'how': 'shadow', 'id': pick['id'], 'vol': vol, 'st': pick['t'], 'match': {'size': ksize, 'mt': kmt}}
        else:
            kc = {'how': 'none', 'why': 'it was changed after %s, too soon before it was deleted to be seen, and no shadow '
                                        'copy holds the version from %s' % (seen_at, seen_at)}
        self._log('change', path, t, lsize, kc, **dict(late_f, **extra))
        if pick:
            dk = dict(kc, newer={'how': 'link', 'ref': ref, 'key': kept.get('key'), 'size': lsize, 'mt': lmt})
            self.refs[ref] = t                  # the link is still ours to prune
        else:
            dk = dict(kept, wanted={'size': ksize, 'mt': kmt, 't': kt})
        return lsize, dk, extra

    def _ours_now(self, vol):
        """Our shadow copies of vol, read at most once a second: a wreck of thousands of deletes of files known only from
        the first walk asks for them on every delete (_late_check)."""
        c = self.__dict__.setdefault('_ours_cache', {})
        wall = time.time()
        hit = c.get(vol)
        if hit and 0 <= wall - hit[0] < 1.0:
            return hit[1]
        got = self.reg.ours(vol)
        c[vol] = (wall, got)
        return got

    # --- a rename flood (see CHURN_N): a file renamed again and again is followed in the maps, not line by line
    def _churning(self, key, t):
        """Is the file with this key renamed more than CHURN_N times in CHURN_S seconds (the watcher's times)? Once it is,
        it stays so while it keeps being renamed. Holds only what was renamed in the last window, so it is bounded."""
        last = self.churny.get(key)
        if last is not None:
            if 0 <= t - last < CHURN_S:
                self.churny[key] = max(last, t)
                return True
            del self.churny[key]
        if t - self.churn_at >= CHURN_S or t < self.churn_at:
            self.churn.clear()
            self.churn_at = t
        c = self.churn.get(key, 0) + 1
        self.churn[key] = c
        if c > CHURN_N:
            self.churny[key] = t
            return True
        return False

    def _fold_move(self, old, new, t):
        """One more rename of a file being renamed again and again: the maps follow it and the folder's fold record counts
        it; no open, no store link, no line (fold_close writes the one line). -> False when this rename is handled in full:
        a file we do not know at `old` (or a folder), a name we know at `new` (a replace: that file is gone, a loss is never
        folded), a place not kept, or a path a held REMOVED or a waiting look is about."""
        ent = self.index.get(old)
        if ent is None or new in self.index:
            return False
        if not self._churning(ent[0], t):
            return False
        if skipped(old) or skipped(new):
            return False
        if self.held_rm or self.writing:
            lo, ln = old.lower(), new.lower()
            if any(p.lower() in (lo, ln) for p in list(self.held_rm) + list(self.writing)):
                return False
        if self._root_of(old) is None or self._root_of(new) is None:
            return False
        dirs = [os.path.dirname(old)]
        if os.path.dirname(new).lower() != dirs[0].lower():
            dirs.append(os.path.dirname(new))
        wall = time.time()
        for d in dirs:
            f = self.folds.get(d.lower())
            if f is None:
                # the open line is in the diary before the maps hold the first rename it leaves out: a stop of any kind
                # from here on leaves a line a go-back finds (Linux gate R1)
                n = self._log('gap', d, t, 0, {'how': 'none', 'why': FOLD_OPEN % clock(t)}, kind='fold-open',
                              frm=round(t, 3))
                self.folds[d.lower()] = {'path': d, 'frm': t, 'to': t, 'n': 0, 'open': n, 'wall': wall}
        self.index[new] = self.index.pop(old)
        for m in (self.known, self.last_change):
            v = m.pop(old, None)
            if v is not None:
                m[new] = v
        for d in dirs:
            f = self.folds[d.lower()]
            f['to'] = max(f['to'], t)
            f['n'] += 1
            f['wall'] = wall
        return True

    def fold_close(self, force=False):
        """Write the closing line of each folder whose folded renames have stopped (none for CHURN_S), or of all of them
        when force (a go-back from the window, the service stopping). A line that cannot be written keeps the fold open,
        so the next pass writes it again; the open line names it to a go-back meanwhile. Never raises."""
        if not self.folds:
            if self.churny and not self.churn:
                self.churny.clear()
            return
        wall = time.time()
        for d, f in list(self.folds.items()):
            if not force and wall - f['wall'] < CHURN_S:
                continue
            try:
                self._log('gap', f['path'], f['to'], 0,
                          {'how': 'none', 'why': FOLD_WHY % (times_words(f['n']), clock(f['frm']), clock(f['to']))},
                          kind='fold', frm=round(f['frm'], 3), to=round(f['to'], 3), count=f['n'], open=f['open'])
            except OSError as e:
                if not f.get('failed'):
                    f['failed'] = True
                    trace('fold_close', path=f['path'], err=str(e))
                continue
            self.folds.pop(d, None)

    def fold_mend(self):
        """At a start: a fold-open line with no closing line (the service stopped while it was open) gets one, cut, running
        to now. -> how many."""
        opens, closed = {}, set()
        for ln in self.diary.read():
            if ln.get('op') != 'gap':
                continue
            if ln.get('kind') == 'fold-open' and isinstance(ln.get('n'), int):
                opens[ln['n']] = ln
            elif ln.get('kind') == 'fold' and isinstance(ln.get('open'), int):
                closed.add(ln['open'])
        now = self.plat.now()
        c = 0
        for n, ln in sorted(opens.items()):
            if n in closed:
                continue
            frm = ln.get('frm') if isinstance(ln.get('frm'), (int, float)) else ln.get('t', now)
            self._log('gap', ln.get('path') or '', now, 0,
                      {'how': 'none', 'why': FOLD_WHY % ('an unknown number of times', clock(frm), clock(now))
                       + '. ' + FOLD_CUT}, kind='fold', frm=round(frm, 3), to=round(now, 3), count=None, open=n, cut=True)
            c += 1
        return c

    def _renamed(self, old, new, t):
        if skipped(old):
            if self._our_putback(old, new, t):
                for p in [p for p in self.held_rm if p.lower() == new.lower()]:
                    del self.held_rm[p]      # Windows' REMOVED for this rename-over: part of the put-back, no line
                return self._seen_quietly(new)
            self._flush_held(new)
            return self._seen(new, t, 'modified')
        for p in [p for p in self.held_rm if p.lower() == new.lower()]:
            del self.held_rm[p]          # the REMOVED of `new` was this rename-over (a save by rename): one 'replace' below
        self._flush_held(new)
        self._flush_held(old)
        root = self._root_of(new)
        with self.plat.held(root, new) if root else contextlib.nullcontext() as got:
            isdir = bool(got and got.dir)
        if isdir:
            pre = old + os.sep
            for p in [p for p in self.index if p.startswith(pre)]:
                self._rename_one(p, new + os.sep + p[len(pre):], t)
            return
        self._rename_one(old, new, t)

    PUTBACK_NAME = re.compile(r'\.sk-back-(.+)-(\d+)', re.S)
    PUTBACK_SECS = 300

    def _our_putback(self, old, new, t):
        """True when this rename is a go-back of ours landing: the temporary name `.sk-back-<name>-<mark>` next to
        <name>, renamed onto it, and the diary already holds that go-back's 'back' line for this path with that mark
        (the line is written just before the rename, by the service or by an administrator's `sk undo` in another
        process, so the diary is the one place both can see). Such a rename is the put-back itself, already in the
        diary; writing it again as a change of the person's is the stray line seen after an undo on Windows."""
        m = self.PUTBACK_NAME.fullmatch(os.path.basename(old))
        if not m or m.group(1).lower() != os.path.basename(new).lower():
            return False
        if os.path.dirname(old).lower() != os.path.dirname(new).lower():
            return False
        mark = int(m.group(2))
        for ln in reversed(self.diary.tail()):
            if ln.get('op') == 'back' and ln.get('mark') == mark and str(ln.get('path', '')).lower() == new.lower():
                return abs(t - float(ln.get('t') or 0)) < self.PUTBACK_SECS
        return False

    def _seen_quietly(self, path):
        """Know the file as it is now (so a later change or delete of it is kept as usual), with no diary line."""
        root = self._root_of(path)
        if root is None:
            return
        with self.plat.held(root, path) as got:
            if got is None or got.dir:
                return
            self._keep(path, got.key, got.link)
            self.index[path] = (got.key, got.size)
            self.known[path] = (self.plat.now(), got.size, self.plat.mtime(path))

    def _rename_one(self, old, new, t):
        root = self._root_of(new)
        with self.plat.held(root, new) if root else contextlib.nullcontext() as got:
            ent_old = self.index.pop(old, None)
            if got is None or got.dir:
                return
            self._renamed_file(old, new, t, ent_old, got)

    def _renamed_file(self, old, new, t, ent_old, got):
        key, size = got.key, got.size
        prev = self.index.get(new)
        self._keep(new, key, got.link)
        if prev and prev[0] != key:
            kept, _ = self._kept_late(new, t, self._kept_link(new, prev[0]), prev[1])
            self._log('replace', new, t, size, kept, old_key=prev[0], **{'from': old})
        else:
            kept = self._kept_link(new, ent_old[0] if ent_old else key)
            if ent_old:             # the file moved is the file we last saw at its old name: a write in place before the move
                kept, _ = self._kept_late(old, t, kept, ent_old[1])      # is in the link too (the late line is for the old name)
            extra = {'from': old}
            if ent_old is None:
                extra['from_new'] = True    # made and renamed within one batch: it did not exist before
            self._log('rename', new, t, size, kept, **extra)
        self.index[new] = (key, size)

    def rescan(self, root, t):
        """Events were lost: look again and write what differs."""
        self._note('change events were lost for %s; looked at the folder again' % root, t)
        seen = set()
        top = self._root_of(root) or root
        for p, key, size, link in self.plat.walk(top, root):
            seen.add(p)
            ent = self.index.get(p)
            if ent is None:
                self._seen_file(p, t, 'added', key, size, link)
            elif ent != (key, size):
                self._seen_file(p, t, 'modified', key, size, link)
        pre = root.rstrip(os.sep) + os.sep
        for p in [p for p in self.index if p.startswith(pre) and p not in seen]:
            self._gone(p, t, '')

    # --- shadow copies
    def _missing_twice(self, key, missing):
        """The ids in `missing` that were also missing at an earlier look at least CLEARED_CONFIRM_SECS ago (kept per key,
        in memory). An id listed again is forgotten: one look that misses a copy proves nothing (run 9 finding 92)."""
        now = self.plat.now()
        seen = self.__dict__.setdefault('_missing_since', {}).setdefault(key, {})
        # n28: when each id first went missing, the start of the look before (the last that could have listed it), so a
        # Windows event for it is looked for only in that window (windows_took); None at the first look of this process
        prev = self.__dict__.setdefault('_look_before', {})
        froms = self.__dict__.setdefault('_gone_from', {}).setdefault(key, {})
        for i in [i for i in seen if i not in missing]:
            del seen[i]
            froms.pop(i, None)
        out = set()
        for i in missing:
            if i not in seen:
                froms[i] = prev.get(key)
            first = seen.setdefault(i, now)
            if now - first >= CLEARED_CONFIRM_SECS:
                out.add(i)
        for i in out:
            del seen[i]
        prev[key] = self.__dict__.get('_look_t0', now)
        return out

    def _since(self, key, i):
        """The start of the look before copy i first went missing (or None), forgotten once asked (_missing_twice)."""
        return self.__dict__.get('_gone_from', {}).get(key, {}).pop(i, None)

    def _look_due(self, vol, now):
        return now >= self._next_look.get(vol, float('-inf'))

    def _look_soon(self, vol):
        """ScriptKitty made or deleted a copy of vol: Windows may answer by clearing another, so tick looks again soon."""
        t = self.plat.now() + LOOK_SOON
        self._next_look[vol] = min(self._next_look.get(vol, t), t)

    # --- the look off the loop (W41, LIST_WAIT): one look at a time, on a thread of its own
    def _look_start(self, vols):
        """Starts a look at Windows' list of copies (one serves every disk) on a thread of its own, unless one is running.
        Our list is read here, BEFORE the look starts, as _reconcile1 needs. -> (its thread, True when this call started it)."""
        with self._look_lock:
            th = self._look_thr
            if th is not None and th.is_alive():
                return th, False
            vols = list(vols)
            before = {v: {s['id'] for s in self.reg.ours(v)} for v in vols}      # our list read BEFORE Windows' list
            t0 = self.plat.now()

            def run():
                try:
                    listed = self.plat.list_shadows(vols[0] if vols else None)
                except Exception:            # a look that broke reads as one that could not be read: nothing judged by it
                    listed = None
                t1 = self.plat.now()
                with self._look_lock:
                    self._look_new = (vols, before, t0, t1, listed)
            th = self._look_thr = threading.Thread(target=run, name='sk-look', daemon=True)
            th.start()
            return th, True

    def _look_take(self):
        """Judges the look that answered and was not judged yet, once: _reconcile for each disk it was taken for, with our
        list as read before it began; a list that could be read is kept as the last known one (make_copy). A list is never
        judged twice, so one look that missed a copy is never counted as the second look that clears it (finding 92).
        -> (its start, its list or None), or None when no look had answered."""
        with self._look_lock:
            got, self._look_new = self._look_new, None
        if got is None:
            return None
        vols, before, t0, t1, listed = got
        if listed is not None:
            self._look_last = (t1, listed)
        for v in vols:
            self._reconcile(v, (before.get(v, set()), t0, listed))
        return t0, listed

    def _look(self, vols, wait):
        """A look the loop waits for at most `wait` seconds, and only when this call started it: a look still running from
        before was waited for once already, and is judged when it answers. -> (start, list or None) of the newest look
        judged here, or None when none answered in time."""
        got = self._look_take()
        th, mine = self._look_start(vols)
        if mine and wait > 0:
            with self.beat.step('list'):         # a look, not a snapshot: QUIET_STEPS
                th.join(wait)
        return self._look_take() or got

    def _reconcile(self, vol, pre=None):
        """One look at Windows' list of copies for vol (pre: (our ids read before it, its start, the list) when tick shared
        one look among its disks), then when the next is due: LOOK_SOON while a missing copy waits for its second look,
        else LOOK_EVERY."""
        try:
            return self._reconcile1(vol, pre)
        finally:
            ms = self.__dict__.get('_missing_since', {})
            wait = LOOK_SOON if (ms.get(('ours', vol)) or ms.get(('others', vol))) else LOOK_EVERY
            self._next_look[vol] = self.plat.now() + wait

    def _reconcile1(self, vol, pre):
        # Our list is read BEFORE Windows' list. A copy put in our list while Windows' list was being read (by `sk mark` in
        # another process, or by this one) may be missing from that list though it exists: it is not judged by it. And a
        # copy counts as cleared by Windows only when two looks some seconds apart both miss it (run 9 finding 92: during a
        # fast `sk mark` loop the notebook said Windows cleared copies that vssadmin still listed, and they left our list).
        if pre is None:
            before = {s['id'] for s in self.reg.ours(vol)}
            self._look_t0 = self.plat.now()
            with self.beat.step('list'):             # vssadmin / PowerShell: up to 300 s (a look, not a snapshot: QUIET_STEPS)
                listed = self.plat.list_shadows(vol)
        else:
            before, self._look_t0, listed = pre
        if listed is None:
            return None
        ids = {s['id'] for s in listed}
        theirs = []
        try:
            theirs = self._others(vol, listed, ids)
        except Exception as e:           # saying it must never stop the keeping
            self._note('could not compare the other shadow copies on %s (%s)' % (vol, e.__class__.__name__))
        sure = self._missing_twice(('ours', vol), {i for i in before if i not in ids})
        gone = [s for s in self.reg.ours(vol) if s['id'] in sure and s['id'] not in ids]
        for i in sure - {s['id'] for s in gone}:
            self._since(('ours', vol), i)
        if not gone and not theirs:
            return listed
        # n28 (real run 18, finding 144): who removed them is said only from Windows' own log; no event, nobody is named
        mine = [{'id': s['id'], 't': s.get('t'), 'since': self._since(('ours', vol), s['id']), 'dev': s.get('device')}
                for s in gone]
        took = set()
        try:
            lo = [x for g in mine + theirs for x in (g.get('since'), g.get('t')) if isinstance(x, (int, float))]
            events = self.plat.volsnap_cleared(min(lo) - VOLSNAP_SLACK) if lo else None
            took = windows_took(vol, mine + theirs, events, self.__dict__.setdefault('_volsnap_used', set()), self.plat.now())
        except Exception as e:           # saying who must never stop the keeping: then nobody is named
            self._note('could not read Windows\' log of removed shadow copies (%s)' % e.__class__.__name__)
        now = self.plat.now()
        if theirs:
            w = len([g for g in theirs if g['id'] in took])
            self._note('%s on %s that %s not ScriptKitty\'s %s gone (%d of %s removed by Windows, by its own log)'
                       % (_n_copies(len(theirs), 'shadow copy', 'shadow copies'), vol, 'is' if len(theirs) == 1 else 'are',
                          'is' if len(theirs) == 1 else 'are', w, 'it' if len(theirs) == 1 else 'them'))
            try:
                self.reg.note_others_cleared(vol, len(theirs), now, w)
            except Exception as e:
                self._note('could not record that copies on %s are gone (%s)' % (vol, e.__class__.__name__))
        if gone:
            g = {s['id'] for s in gone}
            w = len(g & took)
            self.reg.update(lambda cur: [s for s in cur if s['id'] not in g])
            self._note('%d of our shadow copies on %s %s gone (%d of %s removed by Windows, by its own log)' % (
                len(gone), vol, 'is' if len(gone) == 1 else 'are', w, 'it' if len(gone) == 1 else 'them'))
            try:             # per copy, so a file that cannot come back names who only from this evidence
                self.reg.note_gone(sorted(g & took), 'windows', now)
            except Exception as e:
                self._note('could not record which copies on %s Windows removed (%s)' % (vol, e.__class__.__name__))
            try:             # and the person is told (Views._write puts it in the status; words.cleared_notices says it)
                self.reg.note_cleared(vol, len(gone), now, w)
            except Exception as e:       # saying it must never stop the watching
                self._note('could not record that copies on %s are gone (%s)' % (vol, e.__class__.__name__))
        return listed

    def _gone_note(self, sid, why):
        try:
            self.reg.note_gone([sid], why, self.plat.now())
        except Exception as e:           # saying why must never stop the keeping
            self._note('could not record why a copy went (%s)' % e.__class__.__name__)

    def _safe_ids(self, vol, listed):
        """Our copies of vol that may be deleted, oldest first: only while every older copy of the volume is ours too
        (copies_safe_to_delete; deleting one makes Windows delete every older one first, Volsnap 95, run 7 case 6)."""
        mine = {s['id'] for s in self.reg.ours(vol)}
        out = []
        for g in copies_safe_to_delete(listed, mine).values():
            out += [i for i in g['safe'] if i in mine]
        return out

    def _others(self, vol, listed, ids):
        """Shadow copies of vol that are NOT ours (System Restore's restore points, another program's copies) share Windows'
        space with ours, and when it is full Windows deletes the oldest copy first, whoever's (examiner finding 7). Their ids
        are kept from look to look (others.json); one that is no longer listed at all is returned (_reconcile tells it, and
        who removed it only when Windows' log says, Registry.note_others_cleared). A copy listed with no drive is left out; the
        first look on a volume only remembers. -> [{'id', 't', 'since'}] gone at this look (windows_took)."""
        ours = {s['id'] for s in self.reg.load() if isinstance(s, dict)}
        v = vol.upper()
        now_ids = {s['id'] for s in listed if (s.get('vol') or '').upper() == v and s['id'] not in ours}
        made = self.__dict__.setdefault('_others_t', {})        # when each was made, from Windows' list (in memory)
        for s in listed:
            if s['id'] in now_ids and isinstance(s.get('t'), (int, float)):
                made[s['id']] = (s['t'], s.get('device'))
        seen = self.reg.others_seen()
        gone = set()
        if vol in seen:
            prev = set(seen[vol]) - ours           # a copy of ours seen before it was in our list is not another's
            gone = self._missing_twice(('others', vol), prev - ids)     # two looks, as for ours (finding 92)
            keep = now_ids | (prev - gone)
        else:
            keep = now_ids
        if vol not in seen or set(seen[vol]) != keep:
            self.reg.set_others_seen(vol, keep)
        # told by _reconcile with ours, so one look at Windows' log names who removed them (finding 144)
        out = []
        for i in sorted(gone):
            t, dev = made.pop(i, None) or (None, None)
            out.append({'id': i, 't': t, 'since': self._since(('others', vol), i), 'dev': dev})
        return out

    def make_copy(self, vol, until=None):
        """Make a copy of the volume; delete OUR oldest first to stay under the cap. (entry|None, reason)

        Windows' list of copies is waited for until `until` (time.time(); tick gives its own LIST_WAIT bound), or at most
        list_wait. The list used is the last one that answered when it answered at most LIST_TTL ago, else a new one if it
        answers in that time, else the last one that answered, however old (none: a list that could not be read, as before).
        What such a stale list can get wrong, and how each is held, so that being wrong refuses or skips and never deletes a
        copy that is not ours, nor counts a copy that is gone as room or as kept:
         1. It misses copies made after it. Such a copy is newer than every copy it lists, and deleting a copy makes Windows
            delete only the OLDER copies of the volume with it (Volsnap 95, copies_safe_to_delete), so a copy it misses can
            never go with one of ours that it calls safe; and ours made after it are not in it, so are never called safe.
            Pruning by it takes no copy that is not ours.
         2. It lists copies that are gone since it (deleted by hand, or cleared by Windows). Our list may still count one
            until two looks miss it, so room may be made that was not needed (one copy of ours fewer than the cap). When it
            is the one picked, its delete fails, and only a look newer than the stale list may then say it is gone; none
            answers in time: it is taken as still there and no copy is made ("could not make room"). Before W41 a look that
            could not be read here counted it as gone and as room made.
         3. It is never used to judge a copy gone or cleared, nor to take one out of our list: each look is judged once, as
            it answers (_look_take), with our list read before it began and two looks apart for a cleared copy (finding 92).
            So a stale list neither shortens our list nor keeps a copy in it, and the entry recorded here is the copy
            create_shadow just made, never one from a list. While no look answers, our list is not corrected, as before when
            a look gave up (LOOK_TIMEOUT): a line kept by a copy that went in that time is found gone at the go-back, as for
            a copy gone between two looks (LOOK_EVERY)."""
        end = time.time() + self.list_wait if until is None else until
        left = lambda: max(0.0, end - time.time())        # noqa: E731
        self._let_asks()
        vols = [vol] + [v for v in self.volumes() if v != vol]
        last = self._look_last
        if last is None or not 0 <= self.plat.now() - last[0] <= LIST_TTL:
            self._look(vols, left())
        last = self._look_last
        listed = last[1] if last else None
        ours = self.reg.ours(vol)
        need = len(ours) - self.cfg.cap + 1
        if need > 0:
            safe = self._safe_ids(vol, listed)
            if len(safe) < need:         # removing ours would make Windows remove an older copy that is not ours
                if listed is not None:       # and the person is told (Views._cleared_status -> words.cleared_notices)
                    try:
                        self.reg.note_skipped(vol, self.plat.now())
                    except Exception as e:
                        self._note('could not record that no copy of %s was made (%s)' % (vol, e.__class__.__name__))
                return None, ('could not make room: we keep %s of %s and %s' % (_n_copies(len(ours)), vol,
                              'Windows\' list of copies could not be read' if listed is None else
                              'removing our oldest would also remove an older restore point or copy that is not ours'))
            for sid in safe[:need]:
                self._let_asks()
                with self.beat.step('prune'):
                    ok, why = self.plat.delete_shadow(sid)
                if not ok:
                    self._let_asks()             # the look after a failed delete is one more PowerShell call (finding 173)
                    got = self._look(vols, left())       # gone only by a look newer than `listed` (2 above): none in
                    still = got is None or got[1] is None or any(s['id'] == sid for s in got[1])    # time: still there
                    if still:
                        return None, 'could not make room, deleting our oldest copy failed: ' + why
                self.reg.update(lambda cur, i=sid: [s for s in cur if s['id'] != i])
                self._gone_note(sid, 'room')
                self._look_soon(vol)
        self._let_asks()
        with self.beat.step('snapshot'):
            # gate F2 (11-27): the copy's instant falls somewhere inside create_shadow, so the time read after it can be
            # later than the copy. A file whose line falls in between is not in the copy; t0, read before the call, is
            # the bound Cli._made_since takes (a file it finds in the copy is named by the walk first and skipped).
            before = self.plat.now()
            sh, why = self.plat.create_shadow(vol)
            if not sh and BUSY_CODE in why:
                # Windows' own "another shadow copy operation is already in progress" (Create returned 9): the service or
                # the system is making a copy this moment. Wait a few seconds and ask once more (examiner finding 11).
                time.sleep(BUSY_RETRY_WAIT)
                before = self.plat.now()
                sh, why = self.plat.create_shadow(vol)
        if not sh:
            return None, why
        ent = {'id': sh['id'], 'vol': vol, 't': self.plat.now(), 't0': before, 'device': sh['device']}
        self.reg.update(lambda cur: cur + [ent])
        self._look_soon(vol)
        self.dirty[vol] = False
        self.last_copy[vol] = ent['t']
        try:
            self.reg.clear_skipped(vol)      # a copy is made again: the "no copy" notice ends
        except Exception as e:
            self._note('could not clear the no-copy notice on %s (%s)' % (vol, e.__class__.__name__))
        return ent, ''

    # The window's asks (a go-back, its bookmark, a preview) are read by Views.pump, which the service's loop calls only after
    # a whole tick; a tick looks at Windows' list of copies once per disk and, when one is due, makes a copy, each a
    # PowerShell call that took 0.3 s to 29 s on a real Windows (run 22, trace-a-1: 31 of 35 one-second stack samples in a
    # go-back's wait sat in _ps). So the window waited for every disk's look and copy before its ask was even read, twice per
    # go-back (its bookmark, then the go-back). `between` (set by serve to Views.asks_now) gives the asks a turn before
    # each such call: an ask waits for at most the one call running when it came, not for the whole tick. Those calls are:
    # tick's look (one for every disk that is due, LOOK_EVERY), and in make_copy its look, each delete to make room, the look
    # after a delete that failed and the create; in tick, each delete of a copy past the keep time (finding 173: those two had
    # no turn in 165c0b5, so an ask could wait through several deletes in one tick).
    between = None

    def _let_asks(self):
        f = self.between
        if f is None:
            return
        try:
            f()
        except Exception as e:      # answering must never stop the keeping
            self._note("the window's asks could not be read between steps (%s)" % e.__class__.__name__)

    def tick(self, now=None):
        now = self.plat.now() if now is None else now
        self._flush_held(older=self.HOLD_SECS)    # a held REMOVED with no put-back rename behind it is the person's delete
        self._writing_before()                    # looks waiting on a writer: tried again when due (item 2)
        self.fold_close()                         # a folder whose rename flood has stopped: its one closing line
        vols = self.volumes()
        # W41: the loop waits for looks at most LIST_WAIT in a tick, this look and make_copy's together; a look that answers
        # later (it runs on its own thread) is judged here at a later tick, once
        end = time.time() + LIST_WAIT
        got = self._look_take()
        # one look serves every disk (Windows' list names every disk's copies), so when one disk is due all are looked at with
        # it: otherwise their times drift apart (make_copy's own look moves one) and two disks cost two looks a minute (run 23)
        if any(self._look_due(v, now) for v in vols):
            self._let_asks()
            got = self._look(vols, max(0.0, end - time.time())) or got
        shared = got[1] if got else None    # the list judged in this tick, if any (_look_take judged it for every disk)
        for vol in vols:
            listed = shared                 # (not `due`: that name is the copy that is due, below; run 23 died on it)
            ours = self.reg.ours(vol)
            t_of = {s['id']: s['t'] for s in ours}
            newest = ours[-1]['id'] if ours else None
            old = [s['id'] for s in ours[:-1] if s['t'] < now - self.cfg.keep]
            done = set()
            if old and listed is not None:   # past the keep time; the newest stays, it covers the next change. Deleted
                # only on a tick that looked (LOOK_EVERY at the latest): which copies are safe needs Windows' list
                for sid in self._safe_ids(vol, listed):     # oldest first, and only while every older copy is ours
                    if sid == newest or t_of.get(sid, now) >= now - self.cfg.keep:
                        break
                    self._let_asks()             # each delete is a PowerShell call: the asks go first (finding 173)
                    with self.beat.step('prune'):
                        self.plat.delete_shadow(sid)
                    self.reg.update(lambda cur, i=sid: [x for x in cur if x['id'] != i])
                    self._gone_note(sid, 'kept')
                    self._look_soon(vol)
                    done.add(sid)
                held = len([i for i in old if i not in done])
                if held and self._held_said.get(vol) != held:
                    self._held_said[vol] = held
                    self._note('%d of our shadow copies on %s %s past the keep time and %s: an older copy that is not '
                               'ours (a restore point) would go with %s' % (held, vol, 'is' if held == 1 else 'are',
                                                                         'stays' if held == 1 else 'stay',
                                                                         'it' if held == 1 else 'them'))
            ours = self.reg.ours(vol)
            due = now - self.last_copy.get(vol, -1e18) >= self.cfg.interval
            if due and (self.dirty.get(vol) or not ours):
                ent, why = self.make_copy(vol, until=end)
                if ent:
                    self.last_fail.pop(vol, None)
                else:
                    self.last_copy[vol] = now
                    if self.last_fail.get(vol) != why:
                        self.last_fail[vol] = why
                        self._note('no shadow copy of %s could be made: %s' % (vol, why))
        if now >= self._next_prune:
            self._next_prune = now + 600
            self.prune_links(now)

    def prune_links(self, now):
        with self.beat.step('prune'):
            for n, (ref, t) in enumerate(list(self.refs.items())):
                if n % 200 == 0:
                    self.beat.stamp()
                if now - t <= self.cfg.keep:
                    continue
                in_links = os.sep + 'links' + os.sep in ref
                if self.plat.exists(ref) and (not in_links or self.plat.nlink(ref) == 1):
                    self.plat.remove(ref)
                if not self.plat.exists(ref):
                    del self.refs[ref]


# ---------------------------------------------------------------------------------------------
def cloud_view(ln):
    """What the window may be told of one cloud line (kind 'cloud.*', written by cloud.py): {verb, host, path,
    kept}.  The line's `path` is 'METHOD scheme://host/path'; the query, any user:password@ and control characters
    are left out, and no key, header or body is on the line.  (The same few lines are in daemon.py and mac.py.)"""
    if ln.get('op') != 'adapter' or not str(ln.get('kind') or '').startswith('cloud.'):
        return None
    m = re.match(r'([A-Za-z]+) [A-Za-z][A-Za-z0-9+.-]*://([^/\s?#]*)([^\s?#]*)', str(ln.get('path') or ''))
    method, host, path = (m.group(1).upper(), m.group(2).rsplit('@', 1)[-1], m.group(3)) if m else ('', '', '')
    verb = 'made' if ln.get('cls') == 'create' else 'deleted' if method == 'DELETE' else 'changed'
    clean = lambda x, n: ''.join(ch for ch in x if ch.isprintable())[:n]
    return {'verb': verb, 'host': clean(host, 100) or 'an unknown host', 'path': clean(path, 200),
            'kept': ln.get('kept') if isinstance(ln.get('kept'), bool) else None}


class Views:
    """What the window may ask. The service runs as SYSTEM; the window runs as the person. Between them is a
    folder per person, <state>\\users\\<SID>\\, made by the service with ACLs it sets itself:
        view.json    the `status` and `list` answers (ENGINE-API.md 3.1, 3.2), holding only changes under
                     that person's profile folder. SYSTEM writes it; the person may only read it. While the main loop is
                     inside a long step (a shadow copy, a go-back, a big batch) a second thread keeps it fresh and
                     status.busy = {what, since} says what the step is (Views.heartbeat, Beat); a step that stops
                     stamping its progress for longer than BEAT_LIMITS is not vouched for, and the view ages out.
                     Both threads write through Views._put: one lock, a temp file, then a replace.
        ask\\         where the person may put an ask ({"cmd":"undo","id":N,"ask":"<random>"}) and delete it.
                     The service reads and deletes there; it never writes there.
        answers\\     <ask>.json, the answer. The person may only read it.
    The service never writes into a folder the person can write to. Nothing here can make it refuse or wait
    for anything: a failure in this class is noted once and the watching goes on."""

    def __init__(self, keeper):
        self.k, self.plat = keeper, keeper.plat
        self.root = os.path.join(keeper.cfg.state, 'users')
        self.users = {}
        self.mine = {}
        self.oldest = {}
        self.dirty = set()
        self.off = 0
        self.started = self.plat.now()
        self.scanning = False
        self.next_pump = 0.0
        self.next_profiles = 0.0
        self.written = {}
        self.ok_dirs = set()
        self.last_error = None
        self.root_ready = False
        self.beat = keeper.beat
        self.wlock = threading.RLock()    # one writer of view.json at a time: the loop's pump and the heartbeat thread
        self.cache = {}                   # sid -> (folder, the view last written): what the heartbeat re-stamps
        self.last_put = 0.0
        self.put_busy = None              # the step the last write named

    # ---- the heartbeat: the service says it is alive while a long step keeps the loop away from the pump
    def heartbeat(self, wall=None):
        """Called from its own thread every second or two (serve). While the main loop is inside a long step and has
        stamped it within the step's limit (Beat.vouch), rewrite each person's last view with the time now and
        status.busy = {what, since}, at most every BEAT_EVERY seconds. Outside a long step the loop writes the view
        itself and this does nothing; past the limit it does nothing either, so a hung loop ages the view out and the
        window says the service is not there. -> how many views it wrote."""
        wall = time.time() if wall is None else wall
        with self.wlock:                  # the vouch and the writes are one step: a loop pass that ends the step and writes the
            b = self.beat.vouch(wall)     # plain view cannot be overwritten by a busy view this thread decided on a moment ago
            if b is None:
                return 0
            shown = None if b[0] in QUIET_STEPS else b[0]
            if wall - self.last_put < BEAT_EVERY and self.put_busy == shown:
                return 0                  # (a step the last write did not name yet is said at once)
            n = 0
            for sid, (base, view) in list(self.cache.items()):
                st = dict(view.get('status') or {})
                st.pop('busy', None)
                if shown:
                    st['busy'] = {'what': shown, 'since': b[1], 'at': wall}
                self._put(base, dict(view, t=wall, status=st))
                n += 1
            return n

    def _put(self, base, view):
        """The only place view.json is written. Atomic (a temp file, then a replace) and under one lock, so the loop and
        the heartbeat can never interleave and a reader never sees half a file."""
        with self.wlock:
            # alive.json first, a file of its own (just the time): the window reads it to tell "the service is gone" from "the
            # service cannot write view.json just now" (another program holds it open, n23, real run 12)
            try:
                write_json_atomic(os.path.join(base, 'alive.json'), {'t': view['t']}, separators=(',', ':'))
            except Exception:
                pass
            # a temp file of its own per write, and the replace tried again while the window (or the antivirus) has
            # view.json open: run 9 finding 90 and run 8 finding 84, "[WinError 5] Access is denied: ...\.view.tmp -> ..."
            write_json_atomic(os.path.join(base, 'view.json'), view, separators=(',', ':'))
            self.last_put = view['t']
            self.put_busy = (view.get('status') or {}).get('busy', {}).get('what')

    # ---- one pass
    def pump(self, now=None, force=False):
        now = self.plat.now() if now is None else now
        wall = time.time()
        if not force and wall < self.next_pump and not self._busy_left_over():
            return
        self.next_pump = wall + VIEW_EVERY
        try:
            self._pump(now, wall)
        except Exception as e:      # reporting must never be able to stop the thing it reports on
            msg = '%s: %s' % (e.__class__.__name__, e)
            if msg != self.last_error:
                self.last_error = msg
                try:
                    self.k._note("the window's view could not be updated (%s)" % msg[:160])
                except Exception:
                    pass

    def _busy_left_over(self):
        """True when the view last written still says a long step is running and none is: the line that says so is taken
        back on this pass, not on the next heartbeat or VIEW_EVERY (runs 8 and 10: "Taking a snapshot" long after the copy)."""
        return self.put_busy is not None and self.beat.current() is None

    def _pump(self, now, wall):
        if wall >= self.next_profiles:
            self.next_profiles = wall + 30.0
            prof = dict(self.plat.profiles())
            if prof != self.users:
                self.users = prof
                self.mine = {sid: collections.deque(maxlen=MINE_MAX) for sid in prof}
                self.oldest, self.off = {}, 0
        with self.beat.step('batch'):
            self._ingest(now)
        for sid, folder in self.users.items():
            d = self._dirs(sid)
            if not d:
                continue
            asked = self._asks(sid, folder, d, wall)
            if asked or sid in self.dirty or self._busy_left_over() or wall - self.written.get(sid, 0.0) >= HEARTBEAT:
                if self._write_safe(sid, folder, d, now, wall):
                    self.dirty.discard(sid)

    def asks_now(self):
        """Only the window's asks, and the view of whoever asked, written after (Keeper.between: called between the
        long steps of a tick, run 22). The rest of a pass (the new diary lines, the heartbeat writes) waits for pump."""
        wall = time.time()
        for sid, folder in list(self.users.items()):
            d = self._dirs(sid)
            if d and self._asks(sid, folder, d, wall):
                if self._write_safe(sid, folder, d, self.plat.now(), wall):
                    self.dirty.discard(sid)

    def _write_safe(self, sid, folder, d, now, wall):
        """_write, and a failure is noted (once per kind) and left for the next pass: the view stays dirty and is written
        again then. Never raised: an answer and the other people's views must not wait on it (run 9 finding 90). -> ok"""
        try:
            self._write(sid, folder, d, now, wall)
            return True
        except Exception as e:
            self.dirty.add(sid)
            self.next_pump = 0.0             # the next pass tries again at once, not VIEW_EVERY later
            msg = '%s: %s' % (e.__class__.__name__, e)
            if msg != self.last_error:
                self.last_error = msg
                try:
                    self.k._note("the window's view could not be updated (%s); it is written again on the next pass"
                                 % msg[:160])
                except Exception:
                    pass
            return False

    # ---- the folders
    def _dirs(self, sid):
        base = os.path.join(self.root, sid)
        ask, ans = os.path.join(base, 'ask'), os.path.join(base, 'answers')
        if sid not in self.ok_dirs or not all(os.path.isdir(x) for x in (base, ask, ans)):
            self.ok_dirs.discard(sid)
            if not self.root_ready:
                if not self.plat.secure_dir(self.root):
                    return None
                self.plat.let_pass(os.path.dirname(self.root))
                self.plat.let_pass(self.root)
                self.root_ready = True
            ok = self.plat.secure_dir(base, sid, 'R')
            ok = ok and self.plat.secure_dir(ask, sid, 'M') and self.plat.secure_dir(ans, sid, 'R')
            if not ok:
                return None
            self.ok_dirs.add(sid)
        for x in (base, ask, ans):      # never write through a link
            try:
                if is_reparse(os.lstat(x)):
                    return None
            except OSError:
                return None
        return base, ask, ans

    # ---- reading the diary, only what is new
    def _ingest(self, now):
        path = self.k.diary.path
        try:
            size = os.stat(path).st_size
        except OSError:
            return
        if size < self.off:
            self.off = 0
            self.mine = {sid: collections.deque(maxlen=MINE_MAX) for sid in self.users}
            self.oldest = {}
        chunk = 8 << 20
        with open(path, 'rb') as f:
            while self.off < size:
                f.seek(self.off)
                data = f.read(min(chunk, size - self.off))
                cut = data.rfind(b'\n')
                if cut < 0:
                    if len(data) < chunk:
                        break           # a line still being written
                    cut = len(data) - 1
                self.off += cut + 1
                for raw in data[:cut].split(b'\n'):
                    try:
                        ln = json.loads(raw)
                    except ValueError:
                        continue
                    if isinstance(ln, dict) and isinstance(ln.get('n'), int) and isinstance(ln.get('t'), (int, float)):
                        self._take(ln, now)

    @staticmethod
    def _paths(ln):
        ps = [ln.get('path')]
        if ln.get('from'):
            ps.append(ln['from'])
        return ps

    def owns(self, ln, folder):
        """A change is a person's only when EVERY path it names is inside that person's profile."""
        return ln.get('op') != 'note' and all(isinstance(p, str) and under(p, folder) for p in self._paths(ln))

    # CLOUD LINES IN THE WINDOW (the choice, written here once; it replaces the 2026-11-14 "read only for everyone"):
    # a cloud line is shown in EVERY person's view (the host and the thing's path, never a key, header or body). Whether
    # the window may put it back depends on whose it is: the cloud proxy (cloud.py, SYSTEM) reads the owning process of
    # the calling connection and writes that person's SID on the line as `owner` (Platform.peer_owner; any failure
    # leaves the field off). The line's owner == the asking person: the window puts it back (Views._cloud_undo -> the
    # same Cli._cloud_back / cloud.undo `sk undo N` runs). Another owner: refused, said to be theirs. No owner: read
    # only, and the administrator's `sk undo N` / `sk back` are named. A burst of one owner's calls is one line.
    @staticmethod
    def _cloud_line(ln):
        return cloud_view(ln) is not None or (ln.get('op') == 'note' and isinstance(ln.get('undid_cloud'), int))

    def mine_of(self, ln, sid, folder):
        """A change is a person's when every path is in their profile, or when the file is theirs: the owner the
        service wrote on the line (files on another watched disk). Never the other way round, and never a note."""
        return self.owns(ln, folder) or (ln.get('op') != 'note' and bool(sid) and ln.get('owner') == sid)

    def _sid_of(self, folder):
        return next((s for s, f in self.users.items() if f == folder), None)

    def _take(self, ln, now):
        if self._cloud_line(ln):
            for sid in self.users:
                if ln['t'] >= now - VIEW_SECS:
                    self.mine[sid].append(ln)
                    self.dirty.add(sid)
            return
        for sid, folder in self.users.items():
            if self.mine_of(ln, sid, folder):
                self.oldest.setdefault(sid, ln['t'])
                if ln['t'] >= now - VIEW_SECS:
                    self.mine[sid].append(ln)
                    self.dirty.add(sid)

    # ---- what goes into view.json
    @staticmethod
    def group_of(ln, undone):
        """One diary line as one `list` group (ENGINE-API.md 3.2). No process is known on Windows, so `who`
        is {} and `by` is empty. Lines that belong together are folded first (`fold`) and go through
        `group_of_lines`; this is the one-line case."""
        return Views.group_of_lines([ln], bool(undone))

    @staticmethod
    def _quiet_kind(ln):
        """True for a line that may be the platform's own churn (anything under AppData, *.tmp, ~$*, Thumbs.db,
        desktop.ini). Such lines are never folded together: the room hides churn one line at a time, and a fold of
        them would be a group the room cannot call quiet."""
        p = str(ln.get('path') or '')
        return bool(churn_kind(p)) or '\\appdata\\' in p.replace('/', '\\').lower()

    @staticmethod
    def cloud_owner(ln):
        """The SID the cloud proxy wrote on a cloud line, or None (an old line, or the lookup failed)."""
        o = ln.get('owner')
        return o if isinstance(o, str) and o else None

    @classmethod
    def cloud_runs(cls, clouds):
        """Cloud lines -> bursts. One agent's burst of calls is ONE line in the notebook with ONE Undo: consecutive
        cloud lines of the same owner, each less than CLOUD_GAP seconds after the one before (other people's calls in
        between do not break it). A line with no owner is never folded: nobody can say it belongs with its neighbours,
        and folding it would give one person's Undo a say over a line that may not be theirs."""
        out, by = [], {}
        for x in sorted(clouds, key=lambda x: (x['t'], x['n'])):
            o = cls.cloud_owner(x)
            if o is None:
                out.append([x])
            else:
                by.setdefault(o, []).append(x)
        for items in by.values():
            cur = []
            for x in items:
                if cur and x['t'] - cur[-1]['t'] >= CLOUD_GAP:
                    out.append(cur)
                    cur = []
                cur.append(x)
            if cur:
                out.append(cur)
        # What an agent made and what it deleted or overwrote are never one line (examiner finding 9, 16 Nov): one
        # Undo over both would also take away what the person may want to keep. Each kind is its own run, with its own Undo.
        split = []
        for run in out:
            made = [x for x in run if cloud_view(x)['verb'] == 'made']
            rest = [x for x in run if cloud_view(x)['verb'] != 'made']
            split.extend(r for r in (rest, made) if r)
        return split

    @classmethod
    def fold(cls, lines):
        """Diary lines (no notes) -> a list of lists, one list per `list` group. THE BURST RULE (found on the
        recorded Windows run, 2026-11-14: a script deleted 6 files in one second and the room stayed calm, because
        every line was its own group, so no group ever held the 5 deletes that tip the plant): lines of the
        person's own files on one drive, less than GROUP_GAP seconds apart one after the other, are one group, as on
        Linux (ENGINE-API.md 3.2: gaps under 4 s, 2 s when no actor is known). Never folded: a cloud line, a go-back
        line (`back`), anything that may be churn."""
        out, runs, clouds, backs = [], {}, [], []
        for x in lines:
            if cloud_view(x) is not None:
                clouds.append(x)
            elif x.get('op') == 'back':
                backs.append(x)
            elif x.get('op') == 'note' or cls._quiet_kind(x):
                out.append([x])
            else:
                runs.setdefault(str(x.get('path') or '')[:2].lower(), []).append(x)
        out.extend(cls.cloud_runs(clouds))
        # One put-back is ONE card, not one per file: back lines written one after the other (less than BACK_GAP apart,
        # and of the same go-back bookmark when both name one) are one run. The diary keeps one line per file.
        cur = []
        for x in sorted(backs, key=lambda x: (x['t'], x['n'])):
            if cur and (x['t'] - cur[-1]['t'] >= BACK_GAP
                        or (x.get('mark') is not None and cur[-1].get('mark') is not None and x['mark'] != cur[-1]['mark'])):
                out.append(cur)
                cur = []
            cur.append(x)
        if cur:
            out.append(cur)
        for items in runs.values():
            items.sort(key=lambda x: (x['t'], x['n']))
            cur = []
            for x in items:
                if cur and x['t'] - cur[-1]['t'] >= GROUP_GAP:
                    out.append(cur)
                    cur = []
                cur.append(x)
            if cur:
                out.append(cur)
        return out

    DESTRUCTIVE_OPS = ('delete', 'change', 'replace', 'rename')

    # THE HARD RULE OF A PERSON'S UNDO (since 2026-11-15, after the real run offered "It also puts back 168 of the
    # system's own files"): whatever a person starts from the window (the plant, the books, the notebook's Undo, a
    # group Undo, a go-back to a time) leaves alone every file outside their own folders and the covered disks'
    # person-owned places, and ALSO the system's own files inside their profile (Windows' AppData churn, caches, temp
    # files: churn_kind). Only an administrator's own `sk undo` / `sk back` touch those.
    @staticmethod
    def system_path(p):
        return bool(churn_kind(str(p or '')))

    SYSTEM_FILE = ("That is one of the system's own files, not yours. ScriptKitty keeps it, but only an administrator "
                   "can put it back: open PowerShell as administrator and run: sk undo %d")

    @staticmethod
    def _common_folder(paths):
        parts = [str(p).replace('/', '\\').split('\\')[:-1] for p in paths]
        first, n = parts[0], 0
        while n < len(first) and all(len(q) > n and q[n].lower() == first[n].lower() for q in parts):
            n += 1
        return '\\'.join(first[:n])

    @staticmethod
    def group_of_lines(lns, undone, sid=None, made_before=frozenset()):
        """A run of diary lines as one `list` group (ENGINE-API.md 3.2). `undone`: True, or a set of line numbers
        that were put back (a group is undone when every destructive line in it is). Things made and deleted inside
        the group are netted out of the counts, as the engine does. `sid`: the person this view is for; it only
        decides `cloud_who` on a run of cloud lines (see below). `made_before`: lower-cased paths the diary shows made
        by this person (a `create` line); see `lost` below."""
        lns = sorted(lns, key=lambda x: x['n'])
        if all(cloud_view(x) for x in lns):
            # A run of cloud lines (a burst of one owner's calls, or one line). `cloud_who` is for THIS person's view:
            # 'mine' (the owner the proxy wrote is this person: the window may put it back), 'other' (another
            # person's), 'unknown' (no owner on the line: only an administrator's `sk undo N`, `cloud_admin`).
            # The owner's SID itself is never written to the view.
            owner = Views.cloud_owner(lns[0])
            if any(Views.cloud_owner(x) != owner for x in lns):
                owner = None
            who = 'unknown' if owner is None else ('mine' if sid and owner == sid else 'other')
            if undone is True:
                done = True
            else:
                done = isinstance(undone, (set, frozenset)) and all(x['n'] in undone for x in lns)
            g = {'id': lns[0]['n'], 't0': min(x['t'] for x in lns), 't1': max(x['t'] for x in lns), 'who': {}, 'by': [],
                 'counts': {}, 'where': '', 'paths': [], 'n': len(lns), 'destructive': any(x.get('destructive') for x in lns),
                 'lost': 0, 'undone': bool(done), 'by_sk': False, 'kinds': ['cloud'],
                 'cloud': [cloud_view(x) for x in lns][:20], 'cloud_who': who, 'cloud_verbs': {}}
            for x in lns:
                v = cloud_view(x)['verb']
                g['cloud_verbs'][v] = g['cloud_verbs'].get(v, 0) + 1
            if who == 'unknown':
                g['cloud_admin'] = True
            return g
        made = {str(x.get('path')) for x in lns if x.get('op') == 'create'}
        gone = {str(x.get('path')) for x in lns if x.get('op') == 'delete'} & made
        lns = [x for x in lns if not (str(x.get('path')) in gone and x.get('op') in ('create', 'delete'))] or lns
        # a file written twice in one burst is one changed file: only its earliest destructive line stays (that is the
        # one an undo puts back, so it is also the one that says whether the group is undone)
        seen, once = set(), []
        for x in lns:
            key = str(x.get('path') or '').lower()
            if x.get('op') in Views.DESTRUCTIVE_OPS:
                if key in seen:
                    continue
                seen.add(key)
            once.append(x)
        lns = once
        counts, lost, size = {}, 0, 0
        over = len({str(x.get('path') or '').lower() for x in lns if x.get('op') in ('change', 'replace')} - {str(x.get('path') or '').lower() for x in lns if x.get('op') == 'create'})
        for x in lns:
            op, kept = x.get('op'), x.get('kept') or {}
            cop = {'replace': 'change', 'back': 'change'}.get(op, op)
            counts[cop] = counts.get(cop, 0) + 1
            if op in ('delete', 'change', 'replace') and kept.get('how') == 'none':
                # A file the person's own work made after the last shadow copy and then saved again has no old copy
                # of what it was a moment before, and nothing the person had before is gone: not "could not be saved"
                # (found on the real run, 2026-11-15: mkproj made 10 files on D: and wrote each once more, ten
                # such lines said lost, so the plant fell before any agent ran).
                if op != 'delete' and kept.get('why') == NO_SHADOW_YET and (str(x.get('path') or '').lower() in made_before or str(x.get('path')) in made):
                    pass
                else:
                    lost += 1
            if op == 'delete' and kept.get('how') in ('link', 'copy') and x.get('size'):
                size += x['size']
        dest = [x['n'] for x in lns if x.get('op') in Views.DESTRUCTIVE_OPS]
        if undone is True:
            done = bool(dest) or len(lns) == 1
        else:
            done = bool(dest) and all(n in (undone or ()) for n in dest)
        paths = [str(x.get('path') or '') for x in lns]
        g = {'id': lns[0]['n'], 't0': min(x['t'] for x in lns), 't1': max(x['t'] for x in lns), 'who': {}, 'by': [],
             'counts': counts, 'overwritten': over, 'where': paths[0] if len(lns) == 1 else Views._common_folder(paths),
             'paths': paths[:5], 'n': len(lns),
             'destructive': bool(dest), 'lost': lost, 'undone': bool(done),
             'by_sk': all(x.get('op') == 'back' for x in lns)}
        if g['by_sk']:
            g['put_back'] = len(lns)        # words.line says "I put back N files in <folder>" from this
        if size:
            g['bytes'] = size
        return g

    @classmethod
    def same_change_undone(cls, dq):
        """Line numbers that count as put back because an EARLIER line of the same path, kept from the same shadow copy,
        was put back after them: they are the same change (see _oldest_same_change), so the put-back of the first
        line is the put-back of both. A line made after that put-back is a new change and is not covered."""
        back_n = {x['undid']: x['n'] for x in dq if x.get('op') == 'back' and isinstance(x.get('undid'), int)}
        if not back_n:
            return set()
        done, first = set(), {}
        for x in sorted((x for x in dq if x.get('op') in cls.DESTRUCTIVE_OPS and (x.get('kept') or {}).get('how') == 'shadow'),
                        key=lambda x: x['n']):
            key = str(x.get('path') or '').lower()
            for y in first.get(key, ()):
                if (cls.same_shadow(x, y) or cls.same_write(x, y)) and y['n'] in back_n and back_n[y['n']] > x['n']:
                    done.add(x['n'])
                    break
            first.setdefault(key, []).append(x)
        return done

    @classmethod
    def cap_groups(cls, groups, dq=None):
        """At most VIEW_LINES groups, and the system's own churn never pushes the person's own changes out of them
        (it is QUIET_LINES at most). Found on the real run (2026-11-15): the view kept 1,970 AppData groups of 2,000
        and a wreck an hour old was among the oldest; a busy Edge fills the cap in minutes."""
        def quiet(g):
            ps = [p for p in (g.get('paths') or []) if isinstance(p, str)]
            return bool(ps) and not g.get('cloud') and all(churn_kind(p) for p in ps)
        own = [g for g in groups if not quiet(g)][-VIEW_LINES:]
        room = max(0, VIEW_LINES - len(own))
        q = [g for g in groups if quiet(g)][-min(room, QUIET_LINES):] if room else []
        keep = {id(g) for g in own} | {id(g) for g in q}
        return [g for g in groups if id(g) in keep]

    def _skip_holds(self, vol):
        """n28 (real run 16, finding 137): a "no copy made" record is told only while it is still true, ScriptKitty holding
        its cap of its own copies of vol (make_copy refuses only then). A record left from before (an earlier install, or
        copies of ours Windows removed since) is not told. -> how many of ours on vol, or None when the record no longer holds."""
        have = len(self.k.reg.ours(vol))
        return have if have >= self.k.cfg.cap else None

    def _cleared_status(self, now):
        """Volumes where Windows removed our shadow copies by itself within the keep time: [{vol, n, t, oldest}], `oldest` the
        time of the oldest copy of ours still there (None: none left). Nothing in it when Windows removed nothing. `others`:
        how many copies that are NOT ours (restore points, another program's) Windows removed there in that time; then `n`
        may be 0 (only theirs went)."""
        out = []
        fresh = lambda x: isinstance(x, (int, float)) and x >= now - self.k.cfg.keep      # noqa: E731
        try:
            for vol, c in sorted(self.k.reg.cleared().items()):
                if not isinstance(c, dict):
                    continue
                skipped = c.get('skipped_t') if isinstance(c.get('skipped_t'), (int, float)) else None   # stays until a copy is made
                have = self._skip_holds(vol) if skipped is not None else None
                if have is not None:
                    out.append({'vol': vol, 'n': 0, 't': skipped, 'oldest': None, 'skipped': skipped, 'ours': have})
                mine = fresh(c.get('t')) and int(c.get('n') or 0) > 0
                others = int(c.get('others') or 0) if fresh(c.get('others_t')) else 0     # not ours: a restore point (finding 7)
                if not mine and not others:
                    continue
                ours = self.k.reg.ours(vol)
                e = {'vol': vol, 'n': int(c.get('n') or 0) if mine else 0, 't': c['t'] if mine else c['others_t'],
                     'oldest': ours[0]['t'] if ours else None}
                if mine:     # n28: how many of them Windows' own log says it removed; the rest name nobody
                    e['n_win'] = min(int(c.get('n_win') or 0), e['n'])
                if others:
                    e['others'] = others
                    e['others_win'] = min(int(c.get('others_win') or 0), others)
                out.append(e)
        except Exception:
            return []
        return out

    def _write(self, sid, folder, d, now, wall):
        dq = self.mine.get(sid) or collections.deque()
        cut = now - VIEW_SECS
        while dq and dq[0]['t'] < cut:
            dq.popleft()
        undone = {x['undid'] for x in dq if x.get('op') == 'back' and isinstance(x.get('undid'), int)}
        undone |= {x['undid_cloud'] for x in dq if x.get('op') == 'note' and isinstance(x.get('undid_cloud'), int)}
        undone |= self.same_change_undone(dq)
        made_before = {str(x.get('path') or '').lower() for x in dq if x.get('op') == 'create'}
        groups = sorted((self.group_of_lines(run, undone, sid, made_before) for run in self.fold([x for x in dq if x.get('op') != 'note'])),
                        key=lambda g: (g['t1'], g['id']))
        groups = self.cap_groups(groups, dq)
        bad = [x for x in dq if x.get('op') in ('delete', 'replace', 'change') and (x.get('kept') or {}).get('how') == 'none'
               and not (x.get('op') != 'delete' and (x.get('kept') or {}).get('why') == NO_SHADOW_YET
                        and str(x.get('path') or '').lower() in made_before)]
        st = {'ok': True, 'watching': not self.scanning, 'scanning': self.scanning, 'since': self.started,
              'dry_back': True,    # `back` with `dry` plans the go-back and writes nothing (row 13): the window may ask it
              'keep_hours': self.k.cfg.keep / 3600.0, 'oldest': self.oldest.get(sid), 'held': [],
              'unprotected': [{'t': x['t'], 'path': x['path'], 'why': (x['kept'] or {}).get('why', '')}
                              for x in bad[-20:]]}
        cleared = self._cleared_status(now)
        if cleared:
            st['cleared'] = cleared
        cur = self.beat.current()
        if cur and cur[0] not in QUIET_STEPS:     # the loop itself is writing from inside a step (a go-back's answer): say so
            st['busy'] = {'what': cur[0], 'since': cur[1], 'at': wall}
        view = {'v': 1, 't': wall, 'status': st, 'list': {'ok': True, 'groups': groups}}
        base = d[0]
        self._put(base, view)
        self.cache[sid] = (base, view)
        self.written[sid] = wall

    # ---- asks
    @staticmethod
    def _drop(p):
        for fn in (os.remove, os.rmdir):        # a link or a junction goes, never what it points at
            try:
                fn(p)
                return
            except OSError:
                continue

    @staticmethod
    def _read_ask(p):
        try:
            st = os.lstat(p)
            if is_reparse(st) or not statmod.S_ISREG(st.st_mode) or st.st_size > ASK_MAX:
                return None
            with open(p, 'rb') as f:
                st2 = os.fstat(f.fileno())
                if is_reparse(st2) or (st.st_ino and st2.st_ino and (st.st_ino, st.st_dev) != (st2.st_ino, st2.st_dev)):
                    return None         # swapped between the look and the open
                data = f.read(ASK_MAX + 1)
            if len(data) > ASK_MAX:
                return None
            j = json.loads(data.decode('utf-8'))
        except (OSError, ValueError):
            return None
        if not isinstance(j, dict) or not isinstance(j.get('ask'), str) or not ASK_ID.fullmatch(j['ask']):
            return None
        return j

    def _asks(self, sid, folder, d, wall):
        base, askd, ansd = d
        try:
            with os.scandir(askd) as it:
                names = [e.name for e in it][:1000]
        except OSError:
            return 0
        did = 0
        for i, name in enumerate(sorted(names)):
            p = os.path.join(askd, name)
            if name.startswith('.'):        # a window's file still being written: a minute to finish
                try:
                    if wall - os.lstat(p).st_mtime > 60:
                        self._drop(p)
                except OSError:
                    pass
                continue
            if did >= ASK_PER_PASS:
                if i >= ASK_FLOOD:
                    self._drop(p)
                continue
            did += 1
            try:
                waited = round(time.time() - os.lstat(p).st_mtime, 3)
            except OSError:
                waited = None
            j = self._read_ask(p)
            self._drop(p)
            if j is None:
                continue
            trace('ask', cmd=j.get('cmd'), dry=j.get('dry'), waited=waited)
            t_ask = time.time()
            with self.beat.step('snapshot' if j.get('cmd') == 'mark' else 'goback'):
                reply = self._reply(folder, j)
            trace('replied', cmd=j.get('cmd'), secs=round(time.time() - t_ask, 3))
            # The undo wrote its own `back` lines into the diary. The window reads the list right after the answer
            # and says "back" only when the list says so, so the list must already hold those lines when the answer
            # lands: read them in and write the view first, answer second. (Before: the view written in this same
            # pass was a pass behind, and the cat said "Nothing came back" over files that were back.)
            if isinstance(reply, dict) and (reply.get('restored') or reply.get('held') or reply.get('removed') or reply.get('cloud')
                                            or reply.get('cloud_partly') or reply.get('cloud_removed')
                                            or j.get('cmd') == 'undo' and reply.get('ok') is not False):
                # A view that cannot be written now (Windows: the window has view.json open, "Access is denied") is
                # noted and written on the next pass; the answer goes out regardless. Before, the error left this loop
                # with the answer unwritten, and the window waited 600 s on an undo whose put-back was done (run 9
                # finding 90).
                try:
                    self._ingest(self.plat.now())
                except Exception as e:
                    self.dirty.add(sid)
                    self.k._note("the window's view could not read the newest lines (%s)" % e.__class__.__name__)
                if self._write_safe(sid, folder, d, self.plat.now(), wall):
                    self.dirty.discard(sid)
            self._answer(ansd, j, reply)
            trace('answered', cmd=j.get('cmd'), secs=round(time.time() - t_ask, 3))
        self._sweep(ansd, wall)
        return did

    def _reply(self, folder, j):
        cmd = j.get('cmd')
        try:
            if cmd == 'undo':
                n = j.get('id')
                if isinstance(n, bool) or not isinstance(n, int) or n < 1:
                    return {'ok': False, 'say': 'An undo needs the number of a change.'}
                return self.undo(folder, n)
            if cmd == 'mark':
                return self.mark()
            if cmd == 'back':
                return self.back_ask(folder, j)
            return {'ok': False, 'say': 'ScriptKitty does not know that request.'}
        except Exception as e:
            return {'ok': False, 'say': 'That did not work: %s' % (getattr(e, 'strerror', None) or e.__class__.__name__)}

    def _answer(self, ansd, j, reply):
        tmp = os.path.join(ansd, '.tmp-' + j['ask'])
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(reply, f, separators=(',', ':'))
        replace_retry(tmp, os.path.join(ansd, j['ask'] + '.json'))

    def _sweep(self, ansd, wall):
        """Answers are read within seconds; after ten minutes they go."""
        try:
            with os.scandir(ansd) as it:
                items = [(e.path, e.name) for e in it]
        except OSError:
            return
        for p, name in items:
            try:
                st = os.lstat(p)
                if wall - st.st_mtime > ANSWER_KEEP:
                    self._drop(p)
            except OSError:
                pass

    BACK_ADMIN = 'To go back on Windows, open PowerShell as administrator and type: sk back 10m (or a time like 14:30)'

    def undo(self, folder, n):
        """The same undo `win.py undo N` does, only for a change whose every path is in this person's profile, and
        every write in the profile made through InProfile. The reply has the shape of ENGINE-API.md 3.5."""
        k = self.k
        lines = [x for x in k.diary.read() if x.get('op') != 'note']
        target = [x for x in lines if x.get('n') == n]
        if not target:
            return {'ok': False, 'say': 'There is no change with that number.'}
        if cloud_view(target[0]):
            return self._cloud_undo(folder, [x for x in k.diary.read() if x.get('op') != 'note'], target[0])
        if not self.mine_of(target[0], self._sid_of(folder), folder):
            return {'ok': False, 'say': 'That change is not in your own folders, so it cannot be undone from here.'}
        # the line's own path only, the one _quiet_kind looks at: a save that renames `essay.txt.tmp` over the person's
        # essay.txt has a churn name in `from`, and testing that refused the person's own file (examiner finding 4)
        if self.system_path(target[0].get('path')):
            return {'ok': False, 'say': self.SYSTEM_FILE % n}
        if not WINDOW_UNDO:
            return {'ok': False, 'say': 'To undo this on Windows, open PowerShell as administrator and type: sk undo %d' % n}
        cli = self._cli(folder)
        allev = cli._events(lines)
        members = self._group_members(folder, lines, n)
        # a line already counted as put back, because the same write's earlier line was (same_change_undone), is not
        # put back again: its own copy may hold the change itself (run 24, README finding 183)
        members = set(members) - self.same_change_undone(lines)
        return self._put_back(cli, [e for e in allev if e['n'] in members], allev)

    OTHER_PERSON = 'Another person on this computer made this change; it can be undone from their window.'

    def _cloud_undo(self, folder, lines, target):
        """The window puts a cloud change back (a person's own line, or the whole burst of their own calls the line
        stands for) by the same path `sk undo N` takes: Cli._cloud_back -> cloud.undo, newest call first. WHO MAY:
        only when the owner the cloud proxy wrote on EVERY line of it is this person's SID. No owner on the line
        (an old one, or the lookup failed) is not a yes: the administrator's command is named, as before. Another
        person's line is refused, and said to be theirs. Reply: ENGINE-API.md 3.5 plus the cloud fields
        (cloud, cloud_partly, cloud_removed) the way cloud.undo fills them."""
        n = target['n']
        sid = self._sid_of(folder)
        clouds = [x for x in lines if cloud_view(x)]
        members = [target]
        for run in Views.cloud_runs(clouds):
            if len(run) > 1 and min(x['n'] for x in run) == n:
                members = run
                break
        owners = {Views.cloud_owner(x) for x in members}
        if None in owners:
            return {'ok': False, 'say': 'No one is on record for this cloud change, so only an administrator can put it '
                                        'back: open PowerShell as administrator and run: sk undo %d' % n}
        if owners != {sid} or not sid:
            return {'ok': False, 'say': self.OTHER_PERSON}
        if not WINDOW_UNDO:
            return {'ok': False, 'say': 'To undo this on Windows, open PowerShell as administrator and type: sk undo %d' % n}
        t0 = time.time()
        cli = self._cli(folder)
        ids = {x['n'] for x in members}
        todo = cli._cloud_pick(lambda x: x['n'] in ids)
        if not todo:
            return {'ok': True, 'nothing': True, 'not_restored': [], 'steps': []}
        rep, tried = cli._cloud_back(todo)
        r = {'ok': not rep['not_restored'], 'not_restored': rep['not_restored'], 'steps': rep['steps'],
             'seconds': round(time.time() - t0, 1)}
        for key in ('cloud', 'cloud_partly', 'cloud_removed', 'left'):
            if rep.get(key):
                r[key] = rep[key]
        if r['ok'] and not r.get('cloud_partly') and not r.get('left'):
            r['steps'] = []     # all of it came back: the cloud engine's "put back by ..." lines are not news (the room would add "more I can't show")
        return r

    def _group_members(self, folder, lines, n):
        """The line numbers `n` stands for: the whole burst when n is the id of a folded group in this person's list
        (the same fold the list uses), else just n. A burst's new files are not targets (Windows leaves new files as
        they are), so undoing a burst reports only what could not be put back."""
        sid = self._sid_of(folder)
        mine = [x for x in lines if x.get('op') != 'note' and not cloud_view(x) and self.mine_of(x, sid, folder)]
        for run in self.fold(mine):
            if len(run) > 1 and min(x['n'] for x in run) == n:
                # one line per path, the earliest: a file written twice in the burst has two lines kept from the same
                # old version, and putting both back makes the second one refuse ("changed again after the copy"),
                # which blanked the first one's success (found on the recorded run: 5 files overwritten twice came
                # back, and the answer said nothing did)
                first = {}
                for x in sorted(run, key=lambda x: x['n']):
                    if x.get('op') != 'create':
                        first.setdefault(str(x.get('path') or '').lower(), x['n'])
                return self._oldest_same_change(lines, set(first.values())) or {n}
        return self._oldest_same_change(lines, {n})

    @staticmethod
    def same_shadow(a, b):
        ka, kb = a.get('kept') or {}, b.get('kept') or {}
        return ka.get('how') == kb.get('how') == 'shadow' and ka.get('id') == kb.get('id') and bool(ka.get('id'))

    @staticmethod
    def same_write(a, b):
        """Two change lines of one path that name the SAME write: the file's last-write time (ns) and size are the same on
        both. Found on Windows run 24 (README finding 183): a wreck wrote c.txt once at 21:18:53.95 (line 179, kept from
        the copy of 21:18:51); ScriptKitty made a copy at 21:18:56.06 and wrote c.txt down again at 21:18:56.28 (line 183,
        the same last-write time, kept from that NEW copy, which holds the wrecked c.txt). Putting back the later line
        on its own wrote the wreck back; the tap that put back both, oldest first, ended with the wreck."""
        num = lambda x: isinstance(x, int) and not isinstance(x, bool)      # noqa: E731
        # A copy that keeps the last-write time (robocopy /COPY:T) can write OTHER bytes of the same size under the same
        # last-write time: two writes, and putting back the later one must give the bytes the first wrote. The diary held
        # nothing else to tell them apart (817 change lines of runs 4-24: n t op path size kept mt owner; no hash, and
        # `kept` names another copy for lines 179 and 183 too), so a change line now carries the file's change time `ct`
        # (Platform.ctime): one write, one `ct`. A line without it keeps the old rule. Not covered (run 25, p-ctimes.txt):
        # a copy keeps its SOURCE's ChangeTime, so two copies from sources with the same last-write AND change time and
        # size still read as one write. So a change line also carries the file's USN (`usn`, Platform.ctime_usn): NTFS
        # moves it with every change it records for the file, and two notices of one write read one value (Windows run 26,
        # sandbox/winrec/run-26; round 8). Where both lines carry it, it must be equal too.
        ca, cb = a.get('ct'), b.get('ct')
        ua, ub = a.get('usn'), b.get('usn')
        return (a.get('op') in ('change', 'replace') and b.get('op') in ('change', 'replace') and num(a.get('mt'))
                and a.get('mt') == b.get('mt') and a.get('size') == b.get('size')
                and (not num(ca) or not num(cb) or ca == cb)
                and (not num(ua) or not num(ub) or ua == ub)
                and str(a.get('path') or '').lower() == str(b.get('path') or '').lower())

    @classmethod
    def _oldest_same_change(cls, lines, ns):
        """Each line number in `ns`, moved back to the OLDEST line of the same path that was kept from the SAME shadow
        copy and has not been put back (one write of one file can come as two lines some seconds apart: the real run's
        D:\\proj, lines 714 to 718 at 20:17:48 and 738 to 742 at 20:18:06, one shadow of 20:15:55). The later line is
        not a later change: the shadow holds how the file was before the first of them, so that is the line to put
        back, and putting back the later one on its own is refused ("changed again after the last shadow copy") by
        the very line that is the same change. A line of the same path from ANOTHER shadow, or from no shadow, is not
        moved over: it stays what stops the put-back."""
        put_back = {x.get('undid') for x in lines if x.get('op') == 'back' and isinstance(x.get('undid'), int)}
        by_n = {x['n']: x for x in lines}
        out = set()
        for n in ns:
            x = by_n.get(n)
            best = n
            if x is not None and x.get('op') in cls.DESTRUCTIVE_OPS and (x.get('kept') or {}).get('how') == 'shadow':
                key = str(x.get('path') or '').lower()
                for y in lines:
                    if (y['n'] < best and y.get('op') in cls.DESTRUCTIVE_OPS and str(y.get('path') or '').lower() == key
                            and y['n'] not in put_back and (cls.same_shadow(x, y) or cls.same_write(x, y))):
                        best = y['n']
            out.add(best)
        return out

    def mark(self):
        """A bookmark of now (the window takes one before a go-back, so the go-back can be taken back)."""
        if not WINDOW_UNDO:
            return {'ok': False, 'say': self.BACK_ADMIN}
        return {'ok': True, 'mark': self.k.reg.add_mark(self.plat.now())}

    @staticmethod
    def _back_fields(j):
        """(T or None, bookmark or None, only or None, words when a field is wrong)."""
        t, m, only = j.get('t'), j.get('mark'), j.get('only')
        if (t is None) == (m is None):
            return None, None, None, 'A go-back needs either a time or a bookmark, not both.'
        if t is not None and (isinstance(t, bool) or not isinstance(t, (int, float)) or not math.isfinite(t) or t <= 0):
            return None, None, None, 'That time cannot be read.'
        if m is not None and (isinstance(m, bool) or not isinstance(m, int) or m < 1):
            return None, None, None, 'That bookmark number cannot be read.'
        if only is not None and (not isinstance(only, str) or not only or len(only) > 4096 or '\0' in only
                                 or not os.path.isabs(only)):
            return None, None, None, 'The folder to go back in must be a full path.'
        return t, m, only, None

    def back_ask(self, folder, j):
        """`back` from the window: every change after the time (or the bookmark) whose every path is in this
        person's profile, and under `only` when given, put back through InProfile. Cli.back_to's selection: per
        path, the first change after the time."""
        if not WINDOW_UNDO:
            return {'ok': False, 'say': self.BACK_ADMIN}
        T, m, only, bad = self._back_fields(j)
        if bad:
            return {'ok': False, 'say': bad}
        if m is not None:
            marks = self.k.reg.marks()
            if m not in marks:
                return {'ok': False, 'say': 'There is no bookmark m%d.' % m}
            T = marks[m]
        need = self.plat.now()
        st, b, n = self.k.caught(need - WINDOW_BEHIND)
        if st == 'behind' and self.beat.steps() == ['goback']:
            # this runs inside the loop that writes the diary: it writes down what is queued from before the press first
            # (asked between a tick's steps, it does not: handling changes in the middle of making a copy is not safe)
            self.k.catch_up(need)
            st, b, n = self.k.caught(need - WINDOW_BEHIND)
        self.k.fold_close(force=True)       # a rename flood's stretch is in the diary, with its count, before it is read
        if st == 'walking':         # lane clock-names-3: the first walk is not done, so the diary is not whole
            return {'ok': False, 'say': 'Nothing was put back. ' + behind_words(st, b, n, need)
                    + ' A go-back now would miss them. Try again in a minute.'}
        if st == 'behind':
            # still behind: said, nothing put back (break case 9 said "put back: 0" with exit 0 here)
            return {'ok': False, 'behind': round(need - b, 1), 'say': 'Nothing was put back. ' + behind_words(st, b, n, need)
                    + ' A go-back now would miss them. Try again in a minute.'}
        lines = [x for x in self.k.diary.read() if x.get('op') != 'note']
        cli = self._cli(folder)
        if only is not None:
            inside_folder = under(only, folder) or _norm(only) == _norm(folder)
            cli.loss_area = ([only], []) if inside_folder else ([], [only])
        allev = cli._events(lines)
        first = cli.first_after(allev, T)
        targets, extra, system_left = [], [], 0
        sid = self._sid_of(folder)
        for p, e in sorted(first.items()):
            if not (under(p, folder) or (sid and e['line'].get('owner') == sid and e['line'].get('op') != 'note')):
                continue                                    # not this person's: never named to them
            if self.system_path(p):                         # the system's own files: only an administrator's sk back
                system_left += 1
                continue
            if only is not None and not (under(p, only) or _norm(p) == _norm(only)):
                continue
            if self.mine_of(e['line'], sid, folder):
                targets.append(e)
            else:
                extra.append({'path': p, 'why': 'it was moved here from outside your own folders; an administrator '
                                                'can put it back with sk back'})
        if only is None:            # cloud changes after that time: left alone here, said so (see the choice at _cloud_line)
            done_c = {x.get('undid_cloud') for x in self.k.diary.read() if x.get('op') == 'note'}
            for x in self.k.diary.read():
                cv = cloud_view(x)
                if cv and x['t'] > T and x['n'] not in done_c:
                    o = Views.cloud_owner(x)
                    if o is None:
                        why = ('a cloud change; only an administrator can put it back: open PowerShell as '
                               'administrator and run sk back')
                    elif sid and o == sid:
                        why = 'a cloud change; it is put back with its own Undo in the notebook'
                    else:
                        why = 'a cloud change. ' + self.OTHER_PERSON
                    extra.append({'path': '%s %s' % (cv['host'], cv['path']), 'why': why})
        if j.get('dry') is True:
            # the window's preview (row 13): the same selection and the same plan, nothing written, no bookmark
            actions, problems, left = cli._plan(targets, allev, T)
            notes = cli._name_losses(problems, actions, dry=True)
            r = {'ok': True, 'dry': True, 'plan': cli.dry_plan(actions),
                 'not_restored': [{'path': p, 'why': w} for p, w in problems] + list(extra), 'unplanned': []}
            lw = Views._left_new(left, dry=True)
            if lw:
                r['left'] = [lw]
            if not actions and not problems and not left and not extra:
                r['nothing'] = True
            if system_left:
                r['system_left'] = system_left
            Views._loss_fields(cli, r, notes)
            tok = promise_token(T, only, max([x.get('n', 0) for x in self.k.diary.read()] or [0]), r['plan'],
                                [x['path'] for x in r['not_restored']], left, who=_norm(folder))
            if tok:
                r['promise'] = tok
            return r
        # only a promise this service signed for this person's own preview is read (red-team finding 3)
        pv = promise_read(j.get('promise'), who=_norm(folder))
        unread = pv is None and j.get('promise') is not None
        pv = pv if promise_ties(pv, T, only) else None
        n_press = max([x.get('n', 0) for x in self.k.diary.read()] or [0])
        trace('back-selected', targets=len(targets), lines=len(lines), promise=bool(pv))
        r = self._put_back(cli, targets, allev, extra, new='a new file made after that time: ScriptKitty for '
                                                            'Windows leaves new files as they are', T=T)
        trace('back-put', secs=r.get('seconds'))
        if system_left:
            r['system_left'] = system_left      # counted, never put back and never listed (see system_path)
        if unread:
            r['promise_unchecked'] = PROMISE_UNCHECKED
        if pv:
            d = Cli.promise_check(self.k, pv, {_norm(e['path']): e['path'] for e in targets},
                                  {x['path']: x.get('why') for x in r.get('not_restored') or [] if isinstance(x, dict)}, n_press)
            trace('back-checked', differs=len(d))
            if d:
                r['differs'] = d
        return r

    def _cli(self, folder):
        cli = Cli(self.k, say=lambda *a: None)
        # the person's profile, and any other disk watched whole (their files there): each opened from its own top,
        # never following a link
        more = [r for r in self.k.cfg.roots if not under(folder, r) and not under(r, folder) and _norm(r) != _norm(folder)]
        cli.plat = InRoots(self.k.plat, [folder] + more) if more else InProfile(self.k.plat, folder)
        # a go-back to a bookmark from the window reads this person's profile whole for files lost with no line, and the
        # other disks watched whole too: those hold other people's files, so a file missing there is named only when
        # a line says it is this person's (its owner); any other missing one is NOT CHECKED, unnamed (gate D1, 11-27:
        # they were never read from here and NOT CHECKED was said on every go-back, nothing missing or not)
        cli.loss_area = ([folder], more)
        cli.loss_sid = self._sid_of(folder)
        return cli

    @staticmethod
    def _left_new(paths, dry=False):
        """One `left` entry (the shape ui/words.py report reads) for the new files a put-back leaves as they are.
        dry: said by the preview, before anything is done (run 20 on a real Windows: the preview said "so they were
        left as they are" although nothing had been done yet)."""
        if not paths:
            return None
        names = [os.path.basename(str(p).replace('\\', '/').rstrip('/')) or str(p) for p in paths]
        if len(names) == 1:
            say = '%s was made after that time, so it %s left as it is.' % (names[0], 'will be' if dry else 'was')
        else:
            shown = ', '.join(names[:3]) + (' and %d more' % (len(names) - 3) if len(names) > 3 else '')
            say = '%d files were made after that time, so they %s left as they are: %s.' % (
                len(names), 'will be' if dry else 'were', shown)
        return {'kind': 'new', 'count': len(names), 'names': names[:20], 'say': say}

    @staticmethod
    def _loss_fields(cli, r, notes):
        """The window's reply: a not_restored entry _name_losses counted for a folder carries its `count` (the files it
        stands for), and its NOT CHECKED notes are steps; a check that broke makes the reply not ok."""
        counted = (getattr(cli, '_loss', None) or {}).get('counted') or {}
        for x in r.get('not_restored') or []:
            if isinstance(x, dict) and x.get('path') in counted and str(x.get('why', '')).startswith(
                    '%d files under ' % counted[x['path']]):
                x['count'] = counted[x['path']]
        if notes:
            r['steps'] = list(r.get('steps') or []) + list(notes)
        # files a clock-time go-back found already gone at its time (lane clock-names-2): left as they are, said as a
        # `left` entry of kind gone (not a loss: the reply stays ok)
        before = sorted(p for p, _ws in (getattr(cli, '_loss', None) or {}).get('before') or [])
        if before:
            dry = r.get('dry') is True
            names = [os.path.basename(str(p).replace('\\', '/').rstrip('/')) or str(p) for p in before]
            if len(names) == 1:
                say = ('%s was already gone at that time (it went while ScriptKitty was not running), so it %s left as it '
                       'is.' % (names[0], 'will be' if dry else 'was'))
            else:
                shown = ', '.join(names[:3]) + (' and %d more' % (len(names) - 3) if len(names) > 3 else '')
                say = ('%d files were already gone at that time (they went while ScriptKitty was not running), so they %s '
                       'left as they are: %s.' % (len(names), 'will be' if dry else 'were', shown))
            r['left'] = list(r.get('left') or []) + [{'kind': 'gone', 'count': len(names), 'names': names[:20],
                                                      'say': say}]
        if (getattr(cli, '_loss', None) or {}).get('broken'):
            r['ok'] = False

    @staticmethod
    def _put_back(cli, targets, allev, extra=(),
                  new='a new file made by this change: ScriptKitty for Windows leaves new files as they are', T=None):
        t0 = time.time()
        actions, problems, left = cli._plan(targets, allev, T)
        trace('put-planned', actions=len(actions), problems=len(problems), secs=round(time.time() - t0, 3))
        lone = (getattr(cli, '_loss', None) or {}).get('held')      # folder lines held by _plan: looked at in _do
        whole = (getattr(cli, '_loss', None) or {}).get('roots') or (getattr(cli, '_loss', None) or {}).get('unlooked')
        if not actions and not problems and not left and not extra and not lone and not whole:
            # gate F1 (11-27): a clock-time go-back has no roots to read whole, but files the diary saw made after the
            # copy and lost with no line are still owed a name (the preview and sk back name them). Run the same look;
            # "nothing" only when it finds nothing and nothing broke.
            try:
                notes = cli._name_losses(problems, actions)
            except Exception as ex:      # the look failing is said, never taken for "nothing missing"
                trace('name-losses-failed', why=repr(ex))
                if isinstance(getattr(cli, '_loss', None), dict):
                    cli._loss['broken'] = True
                notes = ['NOT CHECKED: the look for files missing with no line of their own stopped on an error '
                         '(%s), so this go-back may not name every file it could not put back' % type(ex).__name__]
            cli.loss_notes = notes
            if not problems and not notes and not (getattr(cli, '_loss', None) or {}).get('broken') \
                    and not (getattr(cli, '_loss', None) or {}).get('before'):
                return {'ok': True, 'nothing': True, 'not_restored': [], 'steps': []}
            r = {'ok': not problems, 'restored': 0, 'not_restored': [{'path': p, 'why': w} for p, w in problems],
                 'steps': [], 'seconds': round(time.time() - t0, 1)}
            Views._loss_fields(cli, r, notes)
            if notes and not problems:
                r['ok'] = False      # a NOT CHECKED note: the look could not say nothing is missing
            return r
        done, cannot, bm = cli._do(actions, problems, left)
        trace('put-done', secs=round(time.time() - t0, 3))
        failed = {p for p, _ in problems}
        went = [a for a in actions if a[1] not in failed]
        removed = sum(1 for a in went if a[0] == 'remove')
        held = len(getattr(cli, 'held', None) or [])
        nr = [{'path': p, 'why': w} for p, w in problems] + list(extra)
        # New files are left on purpose: that is not a loss, so they go in `left` (said as a note, outcome
        # back_with_notes), never in not_restored ("Not everything is back" means something was really not put back).
        left_say = Views._left_new(left)
        steps = []
        for p in cannot:
            steps.append('%s was put back, but this cannot be taken back: how it was could not be kept.' % p)
        r = {'ok': not nr, 'restored': len(went) - removed - held, 'not_restored': nr, 'steps': steps,
             'seconds': round(time.time() - t0, 1)}
        if held:
            r['held'] = held        # already held the bytes they were put back with (ENGINE-API.md `held`)
        if left_say:
            r['left'] = [left_say]
        if bm and went:
            # the bookmark taken just before this put-back (ENGINE-API.md `before`): the window shows it as its own
            # Take it back button. It used to be a step line, and a step line makes the room say "There is more I
            # can't show yet" after every undo, though nothing was left unsaid.
            r['before'] = bm
        if removed:
            r['removed'] = removed
        Views._loss_fields(cli, r, getattr(cli, 'loss_notes', None))
        return r


# ---- a preview is a promise only if the press says where it was not kept (row 13; Windows run 20 finding 154:
# the preview named 10 places and 3 AppData files, the go-back put back 19, and nothing said so).  The preview hands
# back a `promise`: what it said each place will hold, the time it was for and the last diary line it read.  The press
# carries it (the window keeps it; `sk back T --dry-run` prints it for `--as-tried`), and after the go-back each place
# is read again and set against it: where they differ, or where a place changed after the preview, the reply's
# `differs` says so, and why when the diary shows it.  The same text is in skd/daemon.py, skd/win.py and skd/mac.py.
PROMISE_MAX = 60000          # longer than this is not carried (the window's request must stay small); said so
# Signed, and for one person, when the service makes it for the window (red-team finding 3, the Linux R3 fix of
# skd/daemon.py ported, 27 Nov: an unsigned promise was base64 of zlib JSON, so anyone could write one naming a file in
# another person's profile, and the service, measuring each place as SYSTEM after the go-back, told them whether it was
# there and the first 12 hex digits of its SHA-256).  The key lives only in this process: a preview made before
# ScriptKitty last started is not checked, and the reply says so.  An administrator's own `sk back T --dry-run` and
# `--as-tried` run in a process of their own, so that promise stays unsigned (p1); an administrator can read every file.
PROMISE_KEY = os.urandom(32)
PROMISE_UNCHECKED = ("that preview was not made for you by ScriptKitty since it last started (or could not be read), so "
                     "the go-back was not checked against it. Run the preview again to have it checked")


def _promise_mac(body):
    import hmac
    return hmac.new(PROMISE_KEY, body.encode(), hashlib.sha256).hexdigest()[:32]


def promise_token(t, only, upto, plan, not_paths, left_paths, who=None):
    """-> the preview's promise as one short string, or None when it is too long to carry.  who: the person the
    service made it for (the window's preview): it is then signed (p2) and promise_read takes it from them only;
    None: an administrator's own dry run (p1)."""
    import base64, zlib
    p = {}
    for x in plan:
        a, sha = x.get('after'), x.get('sha256')
        p[str(x.get('path'))] = (('f:' + sha[:16]) if a in ('file', 'moved back') and sha else
                                 'f' if a in ('file', 'moved back') else 'n' if a == 'nothing' else
                                 'd' if a == 'folder' else 'o')
    for q in not_paths:
        p.setdefault(str(q), 'x')
    for q in left_paths:
        p.setdefault(str(q), 'l')
    if who is None:
        raw = json.dumps({'v': 1, 't': float(t), 'only': only, 'u': upto, 'p': p}, separators=(',', ':'),
                         sort_keys=True)
        tok = 'p1.' + base64.urlsafe_b64encode(zlib.compress(raw.encode(), 9)).decode().rstrip('=')
    else:
        raw = json.dumps({'v': 2, 't': float(t), 'only': only, 'u': upto, 'w': who, 'p': p}, separators=(',', ':'),
                         sort_keys=True)
        body = 'p2.' + base64.urlsafe_b64encode(zlib.compress(raw.encode(), 9)).decode().rstrip('=')
        tok = body + '.' + _promise_mac(body)
    return tok if len(tok) <= PROMISE_MAX else None


def promise_read(tok, who=None):
    """-> the promise ({'t', 'only', 'u', 'p'}) or None when it is not one.  who None: an administrator's own
    --as-tried, p1 only.  who given: only a p2 this process signed for that person; one made up by hand, or another
    person's, is never read (red-team finding 3)."""
    import base64, hmac, zlib
    if not isinstance(tok, str) or len(tok) > PROMISE_MAX:
        return None
    if who is None:
        if not tok.startswith('p1.'):
            return None
        b = tok[3:]
    else:
        if not tok.startswith('p2.') or tok.count('.') != 2:
            return None
        body, mac = tok.rsplit('.', 1)
        if not hmac.compare_digest(mac.encode(), _promise_mac(body).encode()):
            return None
        b = body[3:]
    try:
        j = json.loads(zlib.decompress(base64.urlsafe_b64decode(b + '=' * (-len(b) % 4)), bufsize=1 << 20))
    except Exception:
        return None
    if not (isinstance(j, dict) and isinstance(j.get('t'), (int, float)) and isinstance(j.get('u'), int)
            and isinstance(j.get('p'), dict)):
        return None
    if who is not None and j.get('w') != who:
        return None
    return j


def promise_ties(pv, t, only):
    """Is this press the go-back that preview was for (the same time, the same folder)?"""
    return bool(pv) and t is not None and abs(float(pv['t']) - float(t)) < 1.0 and (pv.get('only') or None) == (only or None)


def promise_measure(path):
    """What a place holds now: 'n' nothing, 'd' a folder, 'f:<SHA-256, 16>' a file, 'o' anything else."""
    import hashlib, stat
    try:
        st = os.lstat(path)
    except OSError:
        return 'n'
    if stat.S_ISDIR(st.st_mode):
        return 'd'
    if not stat.S_ISREG(st.st_mode):
        return 'o'
    h = hashlib.sha256()
    try:
        with open(path, 'rb') as f:
            for b in iter(lambda: f.read(1 << 20), b''):
                h.update(b)
    except OSError:
        return 'o'
    return 'f:' + h.hexdigest()[:16]


def _promise_said(c, future):
    if c.startswith('f:'):
        return ('it would hold the version with SHA-256 %s' % c[2:14]) if future else ('it holds a file with SHA-256 %s' % c[2:14])
    return {'f': ('it would be put back' if future else 'it holds a file'),
            'n': ('it would be taken away' if future else 'nothing is there'),
            'd': ('a folder would be made again' if future else 'it is a folder'),
            'x': 'it would not be put back', 'l': 'it would be left as it is'}.get(
        c, 'it would be put back' if future else 'it holds something else')


def promise_differs(pv, sel, nr, later, key=lambda p: p, measure=promise_measure):
    """After the press.  pv: the promise; sel: {key(place): place} the press took in; nr: {place: why} it did not put back;
    later: {place: time} of the first diary line after the preview (pv['u']) up to the press's start (the last line
    before it wrote any).
    -> [{'path', 'say'}], one per place where the press did not do what the preview said, or where the place changed
    after the preview; [] when they agree (then nothing more is said)."""
    def hm(t):
        return time.strftime('%H:%M:%S', time.localtime(t))
    out = []
    nrk = {key(p): w for p, w in nr.items()}
    lk = {key(p): t for p, t in later.items()}
    seen = set()
    for p, c in sorted(pv['p'].items()):
        k = key(p)
        seen.add(k)
        ch = lk.get(k)
        name = os.path.basename(p.replace('\\', '/').rstrip('/')) or p
        why_ch = (' It changed at %s, after the preview.' % hm(ch)) if ch is not None else ''
        if c == 'x':
            if k in sel and k not in nrk:
                out.append({'path': p, 'say': '%s: the preview said it would not be put back; the go-back put it back.%s'
                            % (name, why_ch)})
            elif ch is not None:
                out.append({'path': p, 'say': '%s changed at %s, after the preview; it was not put back, as the preview '
                                              'said.' % (name, hm(ch))})
            continue
        if c == 'l':
            if ch is not None:
                out.append({'path': p, 'say': '%s changed at %s, after the preview; it was left as it is, as the preview '
                                              'said.' % (name, hm(ch))})
            continue
        got = measure(p)
        same = got == c or (c == 'f' and got.startswith('f:'))
        if not same:
            why = why_ch or ((' It was not put back: %s.' % str(nrk[k]).rstrip('.')) if k in nrk else ' Why is not known.')
            out.append({'path': p, 'say': '%s: the preview said %s; now %s.%s' % (
                name, _promise_said(c, True), _promise_said(got, False), why)})
        elif ch is not None:
            out.append({'path': p, 'say': '%s changed at %s, after the preview; the go-back put it back as the preview '
                                          'said, so that later change was undone too.' % (name, hm(ch))})
    for k in sorted(set(sel) - seen):
        ch, q = lk.get(k), sel[k]
        if ch is None and k not in nrk:
            continue                # in the press's selection but not changed since the preview: nothing to say
        name = os.path.basename(str(q).replace('\\', '/').rstrip('/')) or str(q)
        tail = ('the go-back could not put it back: %s.' % str(nrk[k]).rstrip('.')) if k in nrk else 'the go-back took it in too.'
        if ch is not None:
            out.append({'path': q, 'say': '%s was not in the preview: it changed at %s, after the preview; %s' % (name, hm(ch), tail)})
        else:
            out.append({'path': q, 'say': '%s was not in the preview, and why is not known; %s' % (name, tail)})
    return out


def shadow_gone_why(why):
    """Why a file cannot come back from a shadow copy that is gone: who removed it is named only from evidence
    (Registry.note_gone; finding 158: the old words guessed "past the keep time, or Windows removed it" over a copy
    an administrator deleted by hand)."""
    return {'kept': 'the shadow copy that held it is gone: ScriptKitty let it go after the keep time',
            'room': 'the shadow copy that held it is gone: ScriptKitty let it go to make room for newer copies',
            'windows': 'the shadow copy that held it is gone: Windows removed it, by its own log'}.get(
        why, 'the shadow copy that held it is gone; what removed it is not known')


def heartbeat_loop(views, stop):
    """The service's second thread: every couple of seconds, ask Views.heartbeat to speak for a busy loop. It never
    raises: reporting must not be able to stop the thing it reports on."""
    while not stop.wait(PROGRESS_EVERY):
        try:
            views.heartbeat()
        except Exception:
            pass
        try:
            views.k.write_progress()        # how far behind the loop is, even while it is inside one long batch (Lag)
        except Exception:
            pass


# A go-back writes the old version to `.sk-back-<name>-<mark>` beside the file and renames it over the file
# (Cli._restore). A stop between the write and the rename (the process killed, a power cut: nothing is left to clean up)
# leaves that file in the person's folder; only a later go-back to the SAME bookmark that reaches the SAME file used to
# drop it (hosted Mac 4 Dec, mac-worst-1204, showed the same hole on the Mac). The name holds no PID, so the PID lives
# in LEFTOVER_FILE, written before the first write with the folders the go-back will touch. The next go-back (in those
# folders and beside its own places) and the service's start remove a name only when it is exactly that shape, the
# go-back that wrote the record is not running, and it is a plain file (lstat; a link or any reparse point is left).
LEFTOVER_FILE = 'goback-places-%d.json'
LEFTOVER_NAME = re.compile(r'\.sk-back-(.+)-([1-9][0-9]{0,9})', re.S)
LEFTOVER_WORDS = ("removed %d temporary file%s of ScriptKitty's own, left beside the files by a go-back that was "
                  "stopped part way")


def pid_running(pid):
    """True when a process with this PID runs now (any process). On Windows os.kill would END the process, so the
    process is opened and its exit code read instead."""
    if pid == os.getpid():
        return True
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes as wt
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        k.OpenProcess.restype = wt.HANDLE
        k.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
        k.CloseHandle.argtypes = [wt.HANDLE]
        hp = k.OpenProcess(0x1000, False, pid)                           # PROCESS_QUERY_LIMITED_INFORMATION
        if not hp:
            return ctypes.get_last_error() != 87                          # ERROR_INVALID_PARAMETER: no such process
        try:
            code = wt.DWORD(0)
            if not k.GetExitCodeProcess(hp, ctypes.byref(code)):
                return True
            return code.value == 259                                      # STILL_ACTIVE
        finally:
            k.CloseHandle(hp)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (PermissionError, OSError, OverflowError):
        return True
    return True


def _leftover_records(plat):
    """[(pid, dirs, file)] of every go-back that wrote down its folders and has not ended (one file per go-back)."""
    out = []
    try:
        names = os.listdir(plat.state_dir())
    except OSError:
        return out
    for n in sorted(names):
        m = re.fullmatch(r'goback-places-([1-9][0-9]{0,9})\.json', n)
        if not m:
            continue
        path = os.path.join(plat.state_dir(), n)
        try:
            with open(path, encoding='utf-8') as f:
                j = json.load(f)
            dirs = [d for d in j.get('dirs', []) if isinstance(d, str) and os.path.isabs(d)]
        except (OSError, ValueError, AttributeError):
            dirs = []
        out.append((int(m.group(1)), dirs, path))
    return out


def note_goback_places(plat, dirs):
    """Written down before the first write: the folders this go-back will write beside, in a file named by its PID."""
    try:
        write_json_atomic(os.path.join(plat.state_dir(), LEFTOVER_FILE % os.getpid()), {'dirs': sorted(set(dirs))})
    except OSError as e:
        trace('goback-places-not-written', why=repr(e))


def done_goback_places(plat, stopped_only=False):
    """This go-back's record goes when it ends; with stopped_only (the service's start), every record whose go-back
    is not running."""
    for pid, _, path in _leftover_records(plat):
        if (pid != os.getpid()) if not stopped_only else pid_running(pid):
            continue
        with contextlib.suppress(OSError):
            os.remove(path)


def own_leftovers(plat, dirs):
    """[path] of the `.sk-back-` files a stopped go-back left in dirs and in the written-down folders, which may be
    removed: none while another go-back that wrote down its folders runs (the name holds no PID, so its files cannot
    be told apart); else the exact name shape and a plain file."""
    recs = _leftover_records(plat)
    if any(pid != os.getpid() and pid_running(pid) for pid, _, _ in recs):
        return None          # not looked: another go-back is running
    out = []
    for d in sorted(set(dirs).union(*[set(x[1]) for x in recs])):
        try:
            names = os.listdir(d)
        except (OSError, ValueError):
            continue
        for n in sorted(names):
            if not LEFTOVER_NAME.fullmatch(n):
                continue
            path = os.path.join(d, n)
            try:
                st = os.lstat(path)
            except (OSError, ValueError):
                continue
            if statmod.S_ISREG(st.st_mode) and not is_reparse(st):
                out.append(path)
    return out


def drop_goback_leftovers(plat, dirs=()):
    """Remove what own_leftovers finds. -> how many were removed."""
    n, bad = 0, False
    found = own_leftovers(plat, dirs)
    if found is None:
        return 0
    for path in found:
        ok, why = plat.remove(path)
        if ok:
            n += 1
        else:
            trace('goback-leftover-not-removed', path=path, why=why)
            bad = True
    if not bad:         # nothing of theirs is left: the records of go-backs that are not running go
        done_goback_places(plat, stopped_only=True)
    return n


def sweep_at_start(plat):
    """The service's start: a go-back stopped part way left its own `.sk-back-` files beside the places it wrote down."""
    try:
        n = drop_goback_leftovers(plat)
        if n:
            trace('goback-leftovers-removed', n=n)
        done_goback_places(plat, stopped_only=True)
        return n
    except Exception as e:
        trace('goback-leftovers-not-looked-for', why=repr(e))
        return 0


def serve(plat, cfg):
    trace_start(cfg.state)          # first: the sweep below writes its trace line (win-proofs 4 Dec, VM 118: written before it, the line was lost)
    sweep_at_start(plat)
    k = Keeper(plat, cfg)
    was = k.read_progress()         # when the service before this one was last heard (Keeper.up_note), before it is written
    q = queue.Queue()
    k.lag.q = q
    stop = threading.Event()
    # Watchers first: the first walk and the first shadow copy take tens of seconds, and anything changed
    # in that window was never seen (first Windows run: 5 deletes and a save-by-rename in the gap were
    # not logged, so go-back could not put them back). Events queue up and are handled after the walk.
    for r in cfg.roots:
        threading.Thread(target=plat.watch, args=(r, q.put, stop), daemon=True).start()
    views = Views(k)
    k.between = views.asks_now      # the window's asks get a turn between tick's long steps (run 22)
    # The heartbeat is its own thread, so a long step in this loop (a shadow copy, a big batch, a go-back) cannot make
    # the window think the service is gone. It speaks for the loop only while the loop keeps stamping its progress.
    threading.Thread(target=heartbeat_loop, args=(views, stop), daemon=True).start()
    views.scanning = True
    # lane clock-names-3 (gate W1 on 2225854): until the start line is written, caught() says 'walking', never 'caught'
    a = was.get('at') if isinstance(was, dict) else None
    bf = was.get('behind_from') if isinstance(was, dict) else None
    if all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in (a, bf)) and bf < a:
        a = bf
    k.walking = {'from': a if isinstance(a, (int, float)) and not isinstance(a, bool) else None}
    k.write_progress()
    views.pump(force=True)
    k.scan(progress=lambda: views.pump(force=True))
    views.scanning = False
    k.up_note(was)
    k.fold_mend()                   # a rename flood the service before this one stopped in the middle of: its line, cut
    k.walking = None
    k.write_progress()
    views.written.clear()
    k.tick()
    views.pump(force=True)
    try:
        while True:
            batch = []
            try:
                batch.append(q.get(timeout=1.0))
                while len(batch) < 5000:
                    batch.append(q.get_nowait())
            except queue.Empty:
                pass
            t0 = time.time()
            if batch:
                k.lag.start(batch)
                try:
                    with k.beat.step('batch'):
                        k.handle(batch)
                finally:
                    k.lag.done()
            t1 = time.time()
            k.tick()
            t2 = time.time()
            views.pump()
            if batch or time.time() - t0 > 0.5:
                trace('loop', events=len(batch), handle=round(t1 - t0, 3), tick=round(t2 - t1, 3),
                      pump=round(time.time() - t2, 3))
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        try:
            k._writing_before(force=True)       # looks still waiting on a writer get their lines before the service ends
        except Exception:
            pass
        try:
            k.fold_close(force=True)            # a rename flood still going on: its closing line, with its count
        except Exception:
            pass
        try:
            k.down_note()       # lane clock-names-6: the clock held against the monotonic one once more, at the stop
        except Exception:
            pass


# ---------------------------------------------------------------------------------------------
# Windows' and the programs' own churn under AppData. It is all kept and all counted; the answers to `sk back`
# and `sk status` say it as one line (the full list is behind --all, or --json), so that the files a person
# made are not buried under hundreds of paths that are not theirs.
_CHURN_DIRS = ('\\appdata\\local\\temp\\', '\\appdata\\local\\microsoft\\', '\\appdata\\local\\packages\\', '\\appdata\\local\\connecteddevicesplatform\\', '\\appdata\\local\\d3dscache\\', '\\appdata\\locallow\\',
               '\\appdata\\local\\scriptkitty\\', '\\appdata\\roaming\\microsoft\\',
               '\\appdata\\local\\google\\chrome\\user data\\', '\\appdata\\local\\mozilla\\',
               '\\appdata\\roaming\\mozilla\\firefox\\profiles\\', '\\appdata\\local\\bravesoftware\\',
               '\\appdata\\local\\programs\\microsoft vs code\\', '\\appdata\\roaming\\code\\')
_CHURN_NAMES = ('thumbs.db', 'desktop.ini')


def churn_kind(path):
    """'appdata' for the platform's own files under AppData, 'helper' for *.tmp, ~$*, Thumbs.db and desktop.ini
    elsewhere, else None. (Only the answers are shortened; the diary and the go-back are not touched.)"""
    p = str(path).replace('/', '\\').lower()
    if '\\appdata\\' in p and (any(d in p for d in _CHURN_DIRS) or any(x in p for x in _APPDATA_SKIP)):
        return 'appdata'
    b = p.rsplit('\\', 1)[-1]
    if b in _CHURN_NAMES or b.endswith('.tmp') or b.startswith('~$'):
        return 'appdata' if '\\appdata\\' in p else 'helper'
    return None


CHURN_WORDS = {'appdata': "Windows' own files in AppData", 'helper': 'temporary and system helper files (*.tmp, ~$*, Thumbs.db, desktop.ini)'}


# ---- when ScriptKitty was not hearing changes (lane clock-names-2; gate C1 on 8bf9b8b, 11-28, VM 118: files deleted
# while the service was stopped, BEFORE a clock time, were named NOT PUT BACK and the go-back ended exit 1, main 0; they
# were not owed).  A file missing now that the copy (or a line before T) says was there, with no line since, went while
# the service was not hearing changes.  The service's start lines (Keeper.up_note) say when that was: each start line is
# a time span (down_from, t] in which nothing was heard; before the first start line nothing is known, so the first span
# starts at -inf.  A go-back that knows the service is still behind adds (from, +inf).
UNHEARD_INF = float('inf')


def unheard_spans(lines, late=None):
    """-> [(a, b)], the spans in which ScriptKitty did not hear changes, or None when no start line says (an older
    build's diary: nothing can be told).  late: None, or the time from which the service may still not have heard."""
    lines = list(lines)
    ups = sorted((ln for ln in lines if ln.get('op') == 'note' and ln.get('up') is True
                  and isinstance(ln.get('t'), (int, float))), key=lambda x: (x['t'], x.get('n', 0)))
    if not ups:
        return None
    if clock_went_back(ups):
        return None
    # lane clock-names-6: a stop line (Keeper.down_note) that says the clock was set back while that service ran
    if any(ln.get('op') == 'note' and ln.get('down') is True and isinstance(ln.get('clock_back_from'), (int, float))
           and not isinstance(ln.get('clock_back_from'), bool) for ln in lines):
        return None
    out, prev = [], None
    for i, ln in enumerate(ups):
        a = ln.get('down_from')
        if i == 0:
            a = -UNHEARD_INF
        elif not isinstance(a, (int, float)) or isinstance(a, bool):
            a = prev
        out.append((a, ln['t']))
        prev = ln['t']
    if late is not None:
        out.append((late, UNHEARD_INF))
    return out


def clock_went_back(ups):
    """Lane clock-names-4 (gate on 4605bfa, 11-28, FAIL 1, clockback-past): True when a start line shows the clock was
    set back while the service was stopped: its last-heard time (clock_back_from, or a down_from written by hand or by an
    older build) is later than its own time, or, in the order the lines were written, it is earlier than a start line
    before it.  Then a stop's span can end before T although the file went after T (the restart's time is before T, the
    delete after it), and the file was said "already gone at that time; left as it is", exit 0.  The diary's times no
    longer order when a file went, so unheard_spans says nothing can be told (None): every such file is owed, NOT PUT
    BACK, as with an older build's diary."""
    for ln in ups:
        d = ln.get('clock_back_from', ln.get('down_from'))
        if isinstance(d, (int, float)) and not isinstance(d, bool) and d > ln['t']:
            return True
    ns = [ln for ln in ups if isinstance(ln.get('n'), int) and not isinstance(ln.get('n'), bool)]
    if len(ns) == len(ups):
        ts = [ln['t'] for ln in sorted(ns, key=lambda x: x['n'])]
        if any(b < a for a, b in zip(ts, ts[1:])):
            return True
    return False


def gone_when(spans, s, T):
    """A file there at s (the copy's time, or its last line before T) and missing now with no line since: when did it
    go?  -> ('before'|'after'|'span'|'unknown', the spans it could have gone in).  before: only in spans that end by T, so
    it was already gone at T (not owed); after: only after T (owed); span: a span takes in T (cannot tell: owed, said so);
    unknown: no start line, or no span after s (it went while the service was hearing: a change it lost)."""
    if spans is None:
        return 'unknown', []
    ws = [(max(a, s), b) for a, b in spans if b > s]
    if not ws:
        return 'unknown', []
    if all(b <= T for a, b in ws):
        return 'before', ws
    if all(a >= T for a, b in ws):
        return 'after', ws
    return 'span', ws


def span_words(ws, T):
    """The words for when ScriptKitty was not running, for a file gone_when calls 'span' (lane clock-names-3, gate W2 on
    2225854): a stop that takes in T, or, when the verdict comes from stops on both sides of T, the last one before it
    and the first one after it (2225854 named ws[0] and said it took in that time, which it did not)."""
    inside = [(a, b) for a, b in ws if a < T < b]
    if inside:
        return 'ScriptKitty was not running %s, which takes in that time' % not_running_words(*inside[0])
    pre = [(a, b) for a, b in ws if b <= T]
    post = [(a, b) for a, b in ws if a >= T]
    if pre and post:
        return ('ScriptKitty was not running %s, before that time, and %s, after it'
                % (not_running_words(*pre[-1]), not_running_words(*post[0])))
    return 'ScriptKitty was not running %s' % not_running_words(*ws[0])


def not_running_words(a, b):
    """'from 01:02:03 to 01:04:05' for a span of unheard_spans, a or b infinite included."""
    if a == -UNHEARD_INF and b == UNHEARD_INF:
        return 'at any time its diary knows of'
    if a == -UNHEARD_INF:
        return 'until %s (nothing in its diary says it was running before that)' % clock(b)
    if b == UNHEARD_INF:
        return 'from %s until now (it has not caught up)' % clock(a)
    return 'from %s to %s' % (clock(a), clock(b))


def _err_words(ex):
    """An unexpected error in a few words for a problem line: its kind and, when it has one, its own message."""
    msg = str(ex).strip().splitlines()[0][:200] if str(ex).strip() else ''
    return '%s: %s' % (type(ex).__name__, msg) if msg else type(ex).__name__


# Characters a file name may hold that a terminal, or whoever reads a file the output was sent to, would take as an
# instruction or show the wrong way round: C0 and C1 controls, line and paragraph separators, bidirectional marks and
# overrides.  Each is shown as \uXXXX, so a name reads as it is and one line stays one line (two-account Windows 10
# run, 1 Dec: names holding U+009B, U+0085, U+2028 and U+202E were shown raw, and `sk list > file` stopped with a
# UnicodeEncodeError under cp1252).
_ODD = re.compile('[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]')
_ODD_LINE = re.compile('[\x00-\x08\x0b-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]')


def shown_text(s, keep_lines=False):
    """s with every such character written as \\uXXXX.  keep_lines: a tab or a line break our own words put there stays."""
    return (_ODD_LINE if keep_lines else _ODD).sub(lambda m: '\\u%04x' % ord(m.group()), s)


def say_out(line):
    """Cli's own say: a line to the console, or to the file the output was sent to.  A character that file's code page
    cannot hold (cp1252) is written as \\uXXXX instead of stopping the command with an error."""
    line = shown_text(str(line), keep_lines=True)
    try:
        print(line)
    except UnicodeEncodeError:
        enc = getattr(sys.stdout, 'encoding', None) or 'ascii'
        print(line.encode(enc, 'backslashreplace').decode(enc, 'replace'))


class Cli:
    def __init__(self, keeper, say=say_out, show_all=False):
        self.k, self.say = keeper, say
        self.show_all = show_all
        self.plat = InRoots(keeper.plat, keeper.cfg.roots)

    def _fold(self, items, path_of, tail):
        """-> (the items to say one by one, [one line for each kind of churn left out]). tail: what the counted
        line ends with. With show_all nothing is left out."""
        if self.show_all:
            return list(items), []
        shown, n = [], {}
        for x in items:
            kind = churn_kind(path_of(x))
            if kind:
                n[kind] = n.get(kind, 0) + 1
            else:
                shown.append(x)
        return shown, ['and %d of %s%s (--all lists them)' % (c, CHURN_WORDS[kind], tail) for kind, c in sorted(n.items())]

    def when(self, s):
        now = self.plat.now()
        m = re.fullmatch(r'(\d+)([smhd])', s)
        if m:
            return now - int(m.group(1)) * {'s': 1, 'm': 60, 'h': 3600, 'd': 86400}[m.group(2)]
        m = re.fullmatch(r'@(\d+(?:\.\d+)?)', s)      # the moment the cat's notebook names for a cloud change
        if m:
            return float(m.group(1))
        m = re.fullmatch(r'm(\d+)', s)
        if m:
            marks = self.k.reg.marks()
            if int(m.group(1)) not in marks:
                raise ValueError('no bookmark %s' % s)
            return marks[int(m.group(1))]
        m = re.fullmatch(r'(\d{1,2}):(\d{2})', s)
        if m:
            lt = time.localtime(now)
            t = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, int(m.group(1)), int(m.group(2)), 0, 0, 0, -1))
            return t - 86400 if t > now else t
        raise ValueError('cannot read the time %r (use 10m, 2h, 14:32, mN or @seconds)' % s)

    def status(self):
        k, now = self.k, self.plat.now()
        lines = k.diary.read()
        self.say('ScriptKitty for Windows. Keeping old versions on: ' + ', '.join(k.cfg.roots))
        self.say('Diary: %d line%s%s' % (len(lines), '' if len(lines) == 1 else 's',
                                         (', newest %s ago' % ago(now - lines[-1]['t'])) if lines else ''))
        st, b, n = k.caught(now - 2 * PROGRESS_EVERY)
        if st == 'behind':
            self.say('Writing down changes: %s behind (the oldest of the %d not written down yet is from %s)'
                     % (ago(max(0.0, now - b)), n, clock(b)))
        elif st == 'silent':
            self.say("Writing down changes: the service has not reported for %s; it may have stopped" % ago(max(0.0, now - b)))
        elif st == 'walking':
            self.say('Writing down changes: the service has just started and is still taking its first look at your files')
        elif st in ('caught', 'early'):
            self.say('Writing down changes: caught up')
        elif k.plat.is_windows:
            self.say("Writing down changes: the service has not said how far it has got (it may not be running)")
        for vol in k.volumes():
            o = k.reg.ours(vol)
            self.say('Shadow copies of ours on %s: %d of %d%s' % (
                vol, len(o), k.cfg.cap, (', newest %s ago' % ago(now - o[-1]['t'])) if o else ''))
        ld = os.path.join(self.plat.store_dir(k.cfg.roots[0]), 'links')
        try:
            self.say('Links held: %d' % len(os.listdir(ld)))
        except OSError:
            self.say('Links held: 0')
        bad = [x for x in lines if x.get('op') in ('delete', 'replace', 'change')
               and x.get('kept', {}).get('how') == 'none']
        self.say('Changes with no old version kept: %d' % len(bad))
        real, folded = self._fold(bad, lambda x: x['path'], ' with no old version kept')
        for x in (real if self.show_all else real[-10:]):
            self.say('  #%d %s %s: %s' % (x['n'], x['op'], x['path'], x['kept'].get('why', '')))
        for w in folded:
            self.say('  ' + w)
        gaps = [x for x in lines if x.get('op') == 'gap' and x.get('kind') == 'fold']
        if gaps:            # a rename flood (Keeper._fold_move): one line per stretch, the newest few
            self.say('Renames too fast to write down one by one: %d stretch%s' % (len(gaps), '' if len(gaps) == 1 else 'es'))
            for x in (gaps if self.show_all else gaps[-5:]):
                self.say('  #%d %s: %s' % (x['n'], shown_text(str(x.get('path', ''))), (x.get('kept') or {}).get('why', '')))
        watched = [_norm(r) for r in k.cfg.roots]
        for root, kind, fs in self.plat.volumes_present():
            if kind in ('cdrom', 'ram') or _norm(root) in watched or root == self.plat.system_volume():
                continue
            if kind == 'fixed' and fs.lower() in FIXED_FS:
                self.say('Nothing on %s can be undone yet. To include it: sk keep %s' % (root, root))
            elif kind == 'removable' and fs.lower() in FIXED_FS:
                self.say('Nothing on %s (a disk that can be taken out) can be undone yet. To include it: sk keep %s' % (root, root))
        return 0

    def list(self, count=30):
        for x in self.k.diary.read()[-count:]:
            kept = x.get('kept', {})
            how = {'link': 'kept (link)', 'shadow': 'kept (shadow copy)', 'copy': 'kept (copy)',
                   'new': '', 'absent': 'file was not there', 'none': 'NOT KEPT: ' + kept.get('why', '')}.get(
                kept.get('how'), '') if isinstance(kept, dict) else ''
            if x.get('op') == 'adapter':       # the cloud engine's line (cloud.py): the text is already a sentence
                how = ('' if not x.get('destructive') else 'kept' if kept is True
                       else 'NOT KEPT: ' + (x.get('unprotected') or 'no copy was kept'))
            self.say('%5d  %s  %-7s %s  %s' % (x['n'], time.strftime('%m-%d %H:%M:%S', time.localtime(x['t'])),
                                             'cloud' if x.get('op') == 'adapter' else x['op'],
                                             shown_text(str(x.get('text') or x.get('what') or x.get('path', ''))),
                                             shown_text(str(how))))
        return 0

    def _wait_caught(self, need, limit, what):
        """Wait (up to `limit` seconds) until the service has written down every change before `need` (Keeper.caught).
        -> None when it has (or when no service runs here: a check's own fake), else (state, time, waiting)."""
        k = self.k
        end, said = time.time() + limit, False
        while True:
            st = k.caught(need)
            if st[0] == 'caught' or (st[0] == 'unknown' and not k.plat.is_windows):
                return None
            if time.time() >= end:
                return st
            if not said and st[0] == 'behind':
                self.say('ScriptKitty is still writing down changes from %s (%s behind, %d waiting); %s will wait for it to '
                         'catch up, up to %s.' % (clock(st[1]), ago(max(0.0, need - st[1])), st[2], what, ago(limit)))
                said = True
            time.sleep(1.0)

    def mark(self):
        t = self.plat.now()
        late = self._wait_caught(t, MARK_WAIT, 'the bookmark')
        # `sk mark` is a command of its own, not the service's loop: its copy may wait for a whole look, as before W41
        wait = getattr(self.k, 'list_wait', LIST_WAIT)
        self.k.list_wait = max(wait, LOOK_TIMEOUT + 2 * KILL_GRACE + 1)
        try:
            for vol in self.k.volumes():
                ent, why = self.k.make_copy(vol)
                if not ent and BUSY_CODE in why:
                    self.say('Windows was busy making another copy, so this bookmark is only exact for files changed in '
                             'place from now on.')
                elif not ent:
                    self.say('No shadow copy of %s could be made (%s); going back to this bookmark is then only '
                             'as exact as a clock time for files edited in place.' % (vol, why))
        finally:
            self.k.list_wait = wait
        k = self.k.reg.add_mark(self.plat.now())
        self.say('m%d' % k)
        if late:
            self.say(behind_words(late[0], late[1], late[2], t) + ' A file made before this bookmark that ScriptKitty has not '
                     'reached yet comes back from the shadow copy just made, if it is deleted before ScriptKitty reaches it; '
                     'a go-back to this bookmark names any it cannot put back.')
        return 0

    # ---- go-back
    @staticmethod
    def first_after(allev, T):
        """-> {path: the first event after T} (a go-back's selection, the window's and sk back's). A folder whose rename
        flood was cut into stretches (a window go-back during it closes the stretch: VM 118 12-04, 3 stretches) has one
        'fold' event per stretch; its first is kept, with words for every stretch after T together (fold_span_why), so
        the one line that names the folder says the whole flood, not its first stretch (tests/win/check-win-flood-
        stretches.py)."""
        first, folds = {}, {}
        for e in allev:
            if e['t'] > T:
                if e['path'] not in first:
                    first[e['path']] = e
                if e['kind'] == 'fold':
                    folds.setdefault(e['path'], []).append(e)
        for p, fs in folds.items():
            if len(fs) > 1 and first[p]['kind'] == 'fold':
                first[p] = dict(first[p], why=fold_span_why(fs))
        return first

    def _events(self, lines):
        """Virtual events: what each line says about the state of a path BEFORE it. A rename flood's stretch (Keeper.
        _fold_move) is one event for its folder, kind 'fold', at the place of its open line, with the time the stretch
        ended (its closing line's `to`; none written: for ever), so any go-back to a time before that end names it."""
        evs = []
        closes, opens = {}, set()
        for ln in lines:
            if ln.get('op') == 'gap' and ln.get('kind') == 'fold' and isinstance(ln.get('open'), int):
                closes[ln['open']] = ln
            elif ln.get('op') == 'gap' and ln.get('kind') == 'fold-open':
                opens.add(ln.get('n'))
        for ln in lines:
            op, kept, n = ln.get('op'), ln.get('kept') or {}, ln['n']
            base = {'n': n, 't': ln['t'], 'line': ln}
            if op == 'gap':
                kind = ln.get('kind')
                if kind == 'fold-open':
                    c = closes.get(n)
                elif kind == 'fold' and ln.get('open') not in opens:
                    c = ln                  # its open line is gone (past the keep time): the close says it all
                else:
                    continue
                if c is None:
                    end = float('inf')
                    why = FOLD_OPEN % clock(ln.get('frm', ln['t']))
                else:
                    end = c.get('to') if isinstance(c.get('to'), (int, float)) else c['t']
                    why = (c.get('kept') or {}).get('why') or FOLD_WHY % (
                        'an unknown number of times', clock(c.get('frm', ln['t'])), clock(end))
                evs.append(dict(base, t=end, path=ln.get('path') or '', kind='fold', why=why, line=c or ln))
                continue
            if op == 'create':
                evs.append(dict(base, path=ln['path'], kind='absent'))
            elif op in ('delete', 'replace', 'change', 'back', 'rename'):
                if op == 'rename':
                    evs.append(dict(base, path=ln['path'], kind='absent'))
                    p = ln.get('from')
                    if not p or ln.get('from_new'):
                        continue
                else:
                    p = ln['path']
                how = kept.get('how')
                kind = {'link': 'file', 'copy': 'file', 'shadow': 'shadow', 'absent': 'absent-back'}.get(how, 'unknown')
                evs.append(dict(base, path=p, kind=kind, kept=kept))
        return evs

    @staticmethod
    def _folders_of(paths):
        """-> every folder above these places (not the places themselves)."""
        out = set()
        for p in paths:
            d = os.path.dirname(p)
            while d and d not in out:
                out.add(d)
                up = os.path.dirname(d)
                if up == d:
                    break
                d = up
        return out

    # ---- a go-back never says less than it lost (lane name-loss-1127).  Windows break cases 12b and 3 on VM 118, 11-26
    # (the folder-lines-gate notes, kept private): under load, with the service killed in the middle (12b) or far behind (3),
    # files the bookmark's shadow copy held came to have no line in the diary at all, so no go-back knew of them: 12b left
    # 1,048 missing and named 0; case 3's retry left 1,506 missing and named 37.  So when a go-back ends it reads the
    # shadow copy of ours from at or before its time, under the folders it handled, and names every file there that is
    # still missing and that the diary does not say was deleted before that time; past LOSS_NAME_MAX they are counted per
    # folder.  Each is a NOT PUT BACK of its own, so the go-back can never end with exit 0 or "not put back: 0" over them.
    LOSS_NAME_MAX = 50          # more files than this with no line of their own: counted per folder (--all names each)
    LOSS_WALK_MAX = 500000      # names read from shadow copies for one go-back, at most; past it the rest is NOT CHECKED

    def _loss_scope(self, targets, holders, T):
        """Where a go-back to T looks for those files when it ends.  'whole': each top folder above a place it handles that
        is gone before it starts (rmdir /s), read with everything under it; 'flat': the folder of every other place it
        handles, its own files and every folder in it that is gone.  T None (sk undo N, one change): no look."""
        out = {'T': T, 'whole': set(), 'flat': set(), 'targets': {_norm(e['path']) for e in targets}, 'held': [],
               'counted': {}, 'notes': [], 'roots': [], 'unlooked': [], 'before': []}
        if T is None:
            return out
        roots = self.k.cfg.roots
        # every go-back reads every root's whole tree in the copy it looks in (gate R4, 11-27: a folder still there
        # whose files were all lost with no line, or a go-back where every line was lost, was never looked at).  A go-back
        # to a clock time does too (lane clock-names-1127: it read only the folders it put something back in, so a file
        # in the copy lost with no line, in a folder nothing else touched, went unnamed with exit 0).  Its copy can be
        # older than the time, so a file the service never heard deleted between the copy and the time is named as
        # well: that errs toward naming, never toward hiding.  The window says which part of the disk is this
        # person's (loss_area).
        look, unlooked = getattr(self, 'loss_area', None) or (list(roots), [])
        out['roots'] = [r for i, r in enumerate(sorted(look, key=len))
                        if not any(under(r, x) or _norm(r) == _norm(x) for x in sorted(look, key=len)[:i])]
        out['unlooked'] = list(unlooked)
        inside = lambda d: any(under(d, r) or _norm(d) == _norm(r) for r in roots)      # noqa: E731
        there = {}

        def gone(d):
            if d not in there:
                there[d] = self.plat.exists(d)
            return not there[d]
        for e in targets:
            p = e['path']
            if skipped(p):
                continue
            d = p if p in holders else os.path.dirname(p)
            if not inside(d):
                continue
            if not gone(d):
                if p not in holders:
                    out['flat'].add(d)
                continue
            while True:
                up = os.path.dirname(d)
                if up == d or not inside(up) or not gone(up):
                    break
                d = up
            out['whole'].add(d)
        whole = sorted(out['whole'], key=len)
        out['whole'] = [d for i, d in enumerate(whole) if not any(under(d, w) for w in whole[:i])]
        out['flat'] = sorted(d for d in out['flat'] if not any(under(d, w) or _norm(d) == _norm(w) for w in out['whole']))
        return out

    def _gone_by(self, t0, t1):
        """The places the diary says were gone at t1 after being there at t0 (deleted, or renamed away, in between)."""
        st = {}
        for ln in sorted(self.k.diary.read(), key=lambda x: x.get('n', 0)):
            t, op, p = ln.get('t'), ln.get('op'), ln.get('path')
            if not isinstance(t, (int, float)) or t <= t0 or t > t1 or not isinstance(p, str):
                continue
            if op == 'rename':
                if isinstance(ln.get('from'), str):
                    st[_norm(ln['from'])] = True
                st[_norm(p)] = False
            elif op == 'delete':
                st[_norm(p)] = True
            elif op in ('create', 'change', 'replace'):
                st[_norm(p)] = False
            elif op == 'back':
                st[_norm(p)] = str((ln.get('kept') or {}).get('why') or '').startswith('a file this go-back removes')
        return {p for p, g in st.items() if g}

    def _name_losses(self, problems, actions, dry=False):
        """After the go-back (dry: before it, for the preview): every file the shadow copy of ours from at or before its
        time holds under the folders it handled (_loss_scope) that is not there, that the diary does not say was deleted
        before that time, and that no line of this go-back names, goes into problems: one by one, or past LOSS_NAME_MAX
        one entry per folder, its count in self._loss['counted'].  A folder line _plan held is named again when the folder
        is not there.  Every go-back, to a bookmark or to a clock time, reads every root whole as well (the window: the
        person's profile).
        Anything that could not be looked at makes self._loss['broken'] (exit 1, the window's ok false) and a NOT CHECKED
        note: no copy of ours at or before the time on a disk, a copy whose top cannot be read (Windows deleted it), a
        folder anywhere inside that cannot be read, the copy going away mid-read, the name budget, and (the window) a disk
        it does not read.  -> the NOT CHECKED notes."""
        L = getattr(self, '_loss', None)
        if not L or L['T'] is None:
            return []
        T, plat = L['T'], self.plat
        L['before'] = []
        named = {_norm(p) for p, _ in problems}
        acts = [a[1] for a in actions if a[0] != 'remove']
        for p in L['held']:
            if _norm(p) in named:
                continue
            if (any(under(a, p) for a in acts) or plat.exists(p)) if dry else plat.exists(p):
                continue
            problems.append((p, 'it is a folder, and it %s not there when the go-back ends' % ('would be' if dry else 'is')))
            named.add(_norm(p))
        shadows, gone_at, lost, budget = {}, {}, [], [self.LOSS_WALK_MAX]
        # a place a line after T names, as its path or as the place a move left (a file moved over another after the
        # bookmark: check-win-race replace-changed-rename-only), has its change written down: this go-back's own lines
        # decide it, as on main
        lined = set()
        for ln in self.k.diary.read():
            if isinstance(ln.get('t'), (int, float)) and ln['t'] > T:
                for q in (ln.get('path'), ln.get('from')):
                    if isinstance(q, str):
                        lined.add(_norm(q))
        # scopes: each top folder gone whole (deep), the folder of every other handled place (its own files and the
        # folders in it that are gone), then, for a bookmark, every root deep; a folder read deep is not read again
        # the window's other disks (L['unlooked']) last, read whole: a file lost there is this person's only by its owner
        scopes = ([(d, True, False) for d in L['whole']] + [(d, False, False) for d in L['flat']]
                  + [(r, True, False) for r in L['roots']] + [(r, True, True) for r in L['unlooked']])
        sid = getattr(self, 'loss_sid', None)
        owner = {}
        for ln in self.k.diary.read():
            if isinstance(ln.get('path'), str) and ln.get('owner'):
                owner[_norm(ln['path'])] = ln['owner']
        hidden = []         # missing on another disk, with no line saying they are this person's: not named from here
        linked = []         # junctions or links gone, and folders now a junction or link (limits.html line 88)
        def swapped(live, ssrc, t, gone):
            """A folder the copy holds as a folder that is a junction or a link now (limits.html line 88: a folder
            swapped for a junction stayed one, and files of the same name where it points hid the lost ones): never
            looked into, since what is there now is another place; named, with the count of the files the copy holds
            in it that no line of this go-back names (each of them is missing from where it was)."""
            if not plat.is_link(live):
                return False
            n = _norm(live)
            if n in named or n in L['targets'] or skipped(live):
                return True
            files, sub = 0, [(ssrc, live)]
            while sub:
                s2, l2 = sub.pop()
                if budget[0] <= 0:
                    unlooked.append(l2)
                    unlooked.extend(x for _s, x in sub)
                    break
                try:
                    names = plat.shadow_list(s2)
                except OSError as ex:
                    unreadable.append((l2, why_of(ex)))
                    continue
                budget[0] -= len(names)
                for nm, kd in names:
                    lq = os.path.join(l2, nm)
                    if kd == 'dir':
                        sub.append((os.path.join(s2, nm), lq))
                        continue
                    q = _norm(lq)
                    if q in L['targets'] or q in named or q in gone or skipped(lq):
                        continue
                    files += 1
                    named.add(q)
            what = ('it was a folder in the shadow copy from %s and is a junction or link now, so what was in it %s '
                    'put back and is not looked for through it' % (clock(t), 'would not be' if dry else 'was not'))
            if files == 1:
                # one file: its own words, and no count entry (counted holds 2 or more only)
                linked.append((live, '1 file in it %s not be put back and has no line of its own: %s'
                               % ('would' if dry else 'could', what)))
            elif files:
                L['counted'][live] = files
                linked.append((live, '%d files under %s %s not be put back and have no line of their own: %s'
                               % (files, live, 'would' if dry else 'could', what)))
            else:
                linked.append((live, what))
            named.add(n)
            return True
        deep_done, nocopy, unreadable, vanished, unlooked = set(), {}, [], [], []
        vol_ok = {}
        for d, whole, other in scopes:
            if _norm(d) in deep_done:
                continue
            if budget[0] <= 0:
                unlooked.append(d)
                continue
            vol = plat.volume_of(d)
            if vol not in shadows:
                ours = [s for s in self.k.reg.ours(vol) if isinstance(s.get('t'), (int, float)) and s['t'] <= T]
                shadows[vol] = ours[-1] if ours else None
            sh = shadows[vol]
            if not sh:
                # no copy of ours at or before T on this disk (the bookmark's copy failed: busy, 64 copies; or every one
                # was deleted): nothing missing with no line can be looked for, so the go-back cannot say it did all
                nocopy.setdefault(vol, []).append(d)
                continue
            if vol not in vol_ok:
                # Windows deletes a copy by itself to make room and the registry can still list it (gate R1, 11-27): read
                # the copy's top first, so a copy that is gone is never taken for "this folder was made after the copy"
                try:
                    plat.shadow_list(plat.shadow_file(sh, vol))
                    vol_ok[vol] = None
                except OSError as ex:
                    vol_ok[vol] = why_of(ex)
            if vol_ok[vol] is not None:
                nocopy.setdefault(vol, []).append(d)
                continue
            if sh['id'] not in gone_at:
                gone_at[sh['id']] = self._gone_by(sh['t'], T) | lined
            gone = gone_at[sh['id']]
            if whole:
                deep_done.add(_norm(d))
            stack = [(plat.shadow_file(sh, d), d)]
            while stack:
                src, live = stack.pop()
                if budget[0] <= 0:
                    unlooked.append(live)
                    unlooked.extend(lp for _s, lp in stack)
                    break
                if swapped(live, src, sh['t'], gone):
                    continue
                try:
                    names = plat.shadow_list(src)
                except FileNotFoundError as ex:
                    if live == d:
                        continue                # made after the copy: what is in it has lines of its own
                    vanished.append((live, why_of(ex)))     # listed by the copy a moment ago: the copy went away
                    continue
                except OSError as ex:
                    unreadable.append((live, why_of(ex)))   # anywhere in the scope, not only its top (gate R3)
                    continue
                budget[0] -= len(names)
                for name, kind in names:
                    lp = os.path.join(live, name)
                    if kind == 'link':
                        # a junction or link the copy holds and that is gone now (limits.html line 88): a go-back never
                        # makes one, so it is named, as a file that is not put back is
                        n = _norm(lp)
                        if not (n in L['targets'] or n in named or n in gone or skipped(lp) or plat.exists(lp)):
                            linked.append((lp, 'it was a junction or link in the shadow copy from %s and is not there %s; '
                                               'ScriptKitty does not make junctions or links, so the go-back %s it back'
                                           % (clock(sh['t']), 'now' if dry else 'when the go-back ends',
                                              'would not put' if dry else 'did not put')))
                            named.add(n)
                        continue
                    if kind == 'dir' and swapped(lp, os.path.join(src, name), sh['t'], gone):
                        continue
                    if kind == 'dir':
                        # under a folder read deep, every folder; under a folder still there, a folder in it that is
                        # gone (rmdir /s of it with no line left for anything in it), read with all it holds
                        if (whole or not plat.exists(lp)) and not skipped(lp) and _norm(lp) not in deep_done:
                            stack.append((os.path.join(src, name), lp))
                        continue
                    n = _norm(lp)
                    if n in L['targets'] or n in named or n in gone or skipped(lp) or plat.exists(lp):
                        continue
                    if other and not (sid and owner.get(n) == sid):
                        hidden.append(d)
                        continue
                    lost.append((lp, sh['t']))
                    named.add(n)
        problems.extend(sorted(linked))
        # files the diary saw made (or changed, or moved in) after the copy each disk was read from, and before T, with
        # no line after it: no copy holds the newest ones, so the walk above cannot see them (gate D2, 11-27: lost with
        # no line, they went unnamed and the go-back ended exit 0).  Named from their lines, on every disk the go-back
        # may name files on, whatever its scope.  A disk with no copy of ours: every such line up to T.
        fresh = self._made_since(L, T, shadows, vol_ok, named, lined, sid, owner, hidden)
        # lane clock-names-2 (gate C1 on 8bf9b8b): the copy a clock-time go-back reads can be older than its time, so a
        # file in it missing with no line may have gone BEFORE that time, while the service was not running.  When the
        # service's start lines show it can only have gone then (gone_when 'before'), it was already gone at that time:
        # not owed, so it is said as already gone and left as it is (L['before']), never as NOT PUT BACK.  When a time the
        # service was not running takes in the go-back's time, it is still named NOT PUT BACK, and its line says that
        # ScriptKitty cannot tell.  A diary with no start line (an older build's): every one is owed, as before.
        # The start lines trust that the service hears every change while it runs; a copy of ours from after the time
        # that still holds the file proves it was there after it, so such a file is owed whatever the start lines say.
        spans = unheard_spans(self.k.diary.read(), self._late_from())
        later = {}

        def held_later(lp):
            vol = plat.volume_of(lp)
            if vol not in later:
                xs = [s for s in self.k.reg.ours(vol) if isinstance(s.get('t'), (int, float)) and s['t'] > T]
                later[vol] = (xs[0] if xs else None, {})
            sh, dirs = later[vol]
            if sh is None:
                return False
            d = os.path.dirname(lp)
            if d not in dirs:
                try:
                    # files only: a folder or a junction of the same name in the later copy does not hold the lost file
                    dirs[d] = {_norm(os.path.join(d, nm)) for nm, kind in plat.shadow_list(plat.shadow_file(sh, d))
                               if kind == 'file'}
                except OSError:
                    dirs[d] = set()
            return _norm(lp) in dirs[d]
        kinds, keep_lost, keep_fresh = {}, [], []
        for src, dst in ((lost, keep_lost), (fresh, keep_fresh)):
            for lp, t in src:
                cls, ws = gone_when(spans, t, T)
                if cls == 'before' and held_later(lp):
                    cls = 'after'
                if cls == 'before':
                    L['before'].append((lp, ws))
                    continue
                kinds[lp] = (cls, ws)
                dst.append((lp, t))
        lost, fresh = keep_lost, keep_fresh

        def some(xs):
            xs = sorted(set(xs))
            return ', '.join(xs[:3]) + (' and %d more' % (len(xs) - 3) if len(xs) > 3 else '')
        for vol, ds in sorted(nocopy.items()):
            if vol_ok.get(vol) is None:
                L['notes'].append('NOT CHECKED: no shadow copy of ours from before that time holds %s, so files that '
                                  'ScriptKitty has no change written down for could not be looked for under %s'
                                  % (vol, some(ds)))
            else:
                L['notes'].append('NOT CHECKED: the shadow copy of %s from %s could not be read (%s; Windows may have '
                                  'deleted it to make room), so files that ScriptKitty has no change written down for '
                                  'could not be looked for under %s' % (vol, clock(shadows[vol]['t']), vol_ok[vol], some(ds)))
            L['broken'] = True
        if unreadable:
            L['notes'].append('NOT CHECKED: the shadow copy could not be read at %s (%s), so files under %s that '
                              'ScriptKitty has no change written down for could not be looked for'
                              % (some(p for p, _ in unreadable), unreadable[0][1],
                                 'it' if len(unreadable) == 1 else 'them'))
            L['broken'] = True
        if vanished:
            L['notes'].append('NOT CHECKED: the shadow copy went away while it was read (at %s), so files under %s that '
                              'ScriptKitty has no change written down for could not be looked for'
                              % (some(p for p, _ in vanished), 'it' if len(vanished) == 1 else 'them'))
            L['broken'] = True
        if unlooked:
            L['notes'].append('NOT CHECKED: past %d names in the shadow copy, the rest was not looked at: %s'
                              % (self.LOSS_WALK_MAX, some(unlooked)))
            L['broken'] = True
        if hidden:
            L['notes'].append('NOT CHECKED: files are missing on %s that ScriptKitty has no change written down for, and '
                              'nothing says they are yours (other people\'s files can be there), so they are not named '
                              'here; an administrator\'s sk back names them and can put them back' % some(hidden))
            L['broken'] = True
        why2 = ('ScriptKitty saw it made or changed at %s, after the newest shadow copy of ours from before that time, '
                'and it is not there ' + ('now' if dry else 'when the go-back ends') + ', with no change written down '
                'for it since (it was deleted while the service was stopped or far behind); no copy holds it, so the '
                'go-back ' + ('could not put' if dry else 'did not put') + ' it back')
        lost = [(lp, t, False) for lp, t in lost] + [(lp, t, True) for lp, t in fresh]
        if not lost:
            return L['notes']
        why1 = ('it is in the shadow copy from %s and is not there ' + ('now' if dry else 'when the go-back ends') +
                ', and ScriptKitty has no change written down for it (it was deleted while the service was stopped or far '
                'behind), so the go-back ' + ('would not put' if dry else 'did not put') + ' it back')

        def why_of_lost(lp, t, new):
            cls, ws = kinds.get(lp, ('unknown', []))
            if cls != 'span':
                return (why2 if new else why1) % clock(t)
            head = (('ScriptKitty saw it made or changed at %s, after the newest shadow copy of ours from before that '
                     'time, and it' if new else 'it is in the shadow copy from %s and') % clock(t))
            return ('%s is not there %s, with no change written down for it, and %s, so it cannot tell whether the file '
                    'went before that time (then it was already gone, and nothing is owed) or after it (then the go-back '
                    '%s it back)'
                    % (head, 'now' if dry else 'when the go-back ends', span_words(ws, T),
                       'would not put' if dry else 'did not put'))
        if self.show_all or len(lost) <= self.LOSS_NAME_MAX:
            for lp, t, new in sorted(lost):
                problems.append((lp, why_of_lost(lp, t, new)))
            return L['notes']
        per = {}
        for lp, t, new in lost:
            per.setdefault(os.path.dirname(lp), []).append((lp, t, new))
        for folder, xs in sorted(per.items()):
            if len(xs) == 1:
                lp, t, new = xs[0]
                problems.append((lp, why_of_lost(lp, t, new)))
                continue
            n_lost = len(xs)                    # 2 or more: one goes on its own line just above
            L['counted'][folder] = n_lost
            problems.append((folder, '%d files under %s %s not be put back and have no line of their own: they are in the '
                                     'shadow copy from %s and not there %s, and ScriptKitty has no change written down '
                                     'for them (--all names each)'
                             % (n_lost, folder, 'would' if dry else 'could', clock(xs[0][1]),
                                'now' if dry else 'when the go-back ends'))
                            if not any(x[2] for x in xs) else
                            (folder, '%d files under %s %s not be put back and have no line of their own: they are in '
                                     'the shadow copy, or ScriptKitty saw them made before that time, and they are not '
                                     'there %s, with no change written down for them (--all names each)'
                             % (n_lost, folder, 'would' if dry else 'could', 'now' if dry else 'when the go-back ends')))
        return L['notes']

    def _late_from(self):
        """For unheard_spans: None when the service has heard every change up to now (back_to's wait said so, or, inside
        the service, its queue is empty), else the time from which it may not have (-inf when that is not known)."""
        late = getattr(self, '_late', None)
        if late:
            return late[1] if isinstance(late[1], (int, float)) and not isinstance(late[1], bool) else -UNHEARD_INF
        lag = getattr(self.k, 'lag', None)
        if lag is not None and getattr(lag, 'q', None) is not None:
            return lag.behind()[0]
        return None

    def _before_lines(self, dry=False):
        """The lines for the files _name_losses found missing with no line that were already gone at the go-back's time
        (L['before'], lane clock-names-2): never NOT PUT BACK, and they make no exit 1.  Past LOSS_NAME_MAX, one line per
        folder with its count (--all names each)."""
        xs = sorted((getattr(self, '_loss', None) or {}).get('before') or [])
        if not xs:
            return []
        tail = 'would be left as it is' if dry else 'left as it is'

        def one(p, ws):
            a, b = max(ws, key=lambda w: w[1])
            return ('already gone at that time; %s: %s (no change to it was heard, ScriptKitty was not running %s, '
                    'before that time, and it has heard every change since that time, so the file went while it was not '
                    'running)' % (tail, p, not_running_words(a, b)))
        if self.show_all or len(xs) <= self.LOSS_NAME_MAX:
            return [one(p, ws) for p, ws in xs]
        per = {}
        for p, ws in xs:
            per.setdefault(os.path.dirname(p), []).append((p, ws))
        out = []
        for folder, ys in sorted(per.items()):
            if len(ys) == 1:
                out.append(one(*ys[0]))
                continue
            out.append('already gone at that time; %s: %d files under %s (no change to them was heard, and they went '
                       'while ScriptKitty was not running, before that time; --all names each)'
                       % ('would be left as they are' if dry else 'left as they are', len(ys), folder))
        return out

    def _made_since(self, L, T, shadows, vol_ok, named, lined, sid, owner, hidden):
        """_name_losses, gate D2: the places the diary says were there at T (made, changed, replaced, moved in, or put
        back by a go-back), whose last line up to T is later than the copy of ours their disk was read from (any line
        up to T when that disk has no copy of ours, or its copy could not be read), that are not there now, that no line
        after T names, and that this go-back may name (under the area it looks at; on the window's other disks, only
        this person's by their owner, else counted in hidden).  A place another such place is under is a folder: left
        out (what is in it is named).  -> [(path, time of its last line)]"""
        plat, roots = self.plat, self.k.cfg.roots
        look = list(L['roots']) or [r for r in roots]
        area = getattr(self, 'loss_area', None)
        if area is not None:
            look = list(area[0])
        others = list(L['unlooked'])
        st = {}
        for ln in sorted(self.k.diary.read(), key=lambda x: x.get('n', 0)):
            t, op, p = ln.get('t'), ln.get('op'), ln.get('path')
            if not isinstance(t, (int, float)) or t > T or not isinstance(p, str):
                continue
            if op == 'rename':
                if isinstance(ln.get('from'), str):
                    st[_norm(ln['from'])] = (None, t)
                st[_norm(p)] = (p, t)
            elif op == 'delete':
                st[_norm(p)] = (None, t)
            elif op in ('create', 'change', 'replace'):
                st[_norm(p)] = (p, t)
            elif op == 'back':
                gone_back = str((ln.get('kept') or {}).get('why') or '').startswith('a file this go-back removes')
                st[_norm(p)] = (None if gone_back else p, t)
        there = {n: v for n, v in st.items() if v[0] is not None}
        dirs = set()
        for n in there:
            d = os.path.dirname(n)
            while d and d not in dirs and os.path.dirname(d) != d:
                dirs.add(d)
                d = os.path.dirname(d)
        out = []
        for n, (p, t) in sorted(there.items()):
            if n in dirs or n in named or n in L['targets'] or n in lined or skipped(p):
                continue
            mine = any(under(p, a) or _norm(p) == _norm(a) for a in look)
            other = not mine and any(under(p, a) or _norm(p) == _norm(a) for a in others)
            if not mine and not other:
                continue
            vol = plat.volume_of(p)
            sh = shadows.get(vol, False)
            if sh is False:
                ours = [s for s in self.k.reg.ours(vol) if isinstance(s.get('t'), (int, float)) and s['t'] <= T]
                sh = shadows[vol] = ours[-1] if ours else None
            t0 = sh.get('t0', sh['t']) if sh and vol_ok.get(vol, None) is None else float('-inf')   # gate F2: before the call
            if t <= t0:
                continue                    # the copy holds it: the walk decides it
            if any(_norm(x) in st and st[_norm(x)][0] is None and st[_norm(x)][1] >= t for x in self._ups(p)):
                continue                    # a folder above it was deleted or moved away, with a line, before T
            if plat.exists(p):
                continue
            if other and not (sid and owner.get(n) == sid):
                hidden.append(next(a for a in others if under(p, a) or _norm(p) == _norm(a)))
                continue
            out.append((p, t))
            named.add(n)
        return out

    @staticmethod
    def _ups(p):
        d = os.path.dirname(p)
        while d and os.path.dirname(d) != d:
            yield d
            d = os.path.dirname(d)

    def _lost_count(self, problems):
        """How many places problems stands for: a folder entry _name_losses counted stands for its files."""
        c = getattr(self, '_loss', None) or {}
        counted = c.get('counted') or {}
        return len(problems) + sum(n - 1 for p, n in counted.items() if any(q == p for q, _ in problems))

    def _plan(self, targets, allev, T=None):
        by_path = {}
        for e in allev:
            by_path.setdefault(e['path'], []).append(e)
        # A folder the loop reached only after it was gone has lines of its own: _seen cannot tell a gone folder from a
        # gone file, so it got the create and delete of a thing made while ScriptKitty was behind, kept by no link (or
        # by a shadow copy, where it is a folder, not a file).  Its files were seen and are put back here, and putting
        # them back makes it again (Windows break case 3, 11-26: 20,001 of 20,001 files back exact, and 139 folders
        # named NOT PUT BACK; case 12b: 46, one of them "not a plain file").  Such a line is not a loss of its own: what
        # was in the folder is what this go-back puts back or names, file by file (tests/win/check-win-folder-lines.py).
        # It is held, not dropped: the folder is named after all when it is not there when the go-back ends, and every
        # file the bookmark's shadow copy holds under it that is still missing is named or counted (_name_losses).
        holders = self._folders_of([e['path'] for e in targets])
        self._loss = self._loss_scope(targets, holders, T)
        actions, problems, left = [], [], []
        # a rename flood's folder (kind 'fold'): named once; the renames written in it before the flood was folded are
        # left as they are with it (the names in it are as they are now), never put back one by one over the flood
        folded = {_norm(e['path']) for e in targets if e['kind'] == 'fold' and e['path']}
        for e in targets:
            p, kind, kept = e['path'], e['kind'], e.get('kept', {})
            if kind == 'fold':
                problems.append((p, e.get('why') or FOLD_WHY % ('an unknown number of times', '?', '?')))
                continue
            if folded and (e.get('line') or {}).get('op') == 'rename' and _norm(os.path.dirname(p)) in folded:
                continue
            if p in holders and (e.get('line') or {}).get('unseen'):
                self._loss['held'].append(p)
                continue
            if kind == 'absent':
                if self.plat.exists(p) and self.plat.stat_file(p):
                    left.append(p)
            elif kind == 'file':
                if self.k.plat.store_links(kept['ref'])[0] is None:
                    problems.append((p, self.k.plat.store_links(kept['ref'])[1]))
                elif self.plat.exists(kept['ref']):
                    actions.append(('file', p, kept['ref'], e))
                else:
                    problems.append((p, 'the kept copy is gone (past the keep time, or removed)'))
            elif kind == 'shadow':
                sh = self.k.reg.get(kept['id'])
                if not sh:
                    problems.append((p, shadow_gone_why(self.k.reg.gone_why(kept['id']))))
                    continue
                m = kept.get('match') if isinstance(kept.get('match'), dict) else None
                # a shadow chosen at the delete for holding the version last seen (Keeper._late_check) is that version:
                # the late line's own time is unknown, and with a last-write time to match nothing else can be in between
                late = [] if m and m.get('mt') is not None else [
                    x for x in by_path.get(p, []) if x['n'] < e['n'] and x['t'] > kept['st'] and not (m and x['line'].get('late'))]
                src = self.plat.shadow_file(sh, p)
                if late:
                    # not "a program was changing it": the copy is only older than the version wanted (race10 phase 1
                    # printed the old words for 300 files the test itself wrote at setup)
                    made = any(x['kind'] == 'absent' for x in late)
                    problems.append((p, 'it was made after the last shadow copy, so that copy has no version of it '
                                        'from that time' if made else
                                        'it changed again after the last shadow copy and before that time (a program '
                                        'wrote to it), so that copy holds an older version, not the exact one'))
                elif not self.plat.exists(src):
                    problems.append((p, 'it was not in the shadow copy (made after the copy)'))
                else:
                    actions.append(('shadow', p, src, e))
            elif kind == 'absent-back':
                if self.plat.exists(p):
                    st = self.plat.stat_file(p)
                    if st and st[0] == kept.get('key'):
                        actions.append(('remove', p, None, e))
                    else:
                        problems.append((p, 'it was put back by an earlier go-back and changed since; left as it is'))
            else:
                problems.append((p, 'no old version was kept: ' + kept.get('why', 'unknown reason')))
        return actions, problems, left

    def _drop_tmp(self, tmp, problems):
        """Remove a go-back's own temporary `.sk-back-` file when it is there. False, with the file named in problems,
        when it is there and could not be removed."""
        plat = self.plat
        if not plat.exists(tmp):
            return True
        ok, why = plat.remove(tmp)
        if not ok and plat.exists(tmp):
            problems.append((tmp, "ScriptKitty's own temporary file could not be removed: " + why))
            return False
        return True

    def _restore(self, kind, path, src, e, bm, problems, cannot_take_back):
        plat, k = self.plat, self.k
        store = plat.store_dir(path)
        n = e['n']
        if kind == 'remove':
            kept = {'how': 'none', 'why': 'a file this go-back removes: put back by an earlier go-back'}
            ok, why = plat.remove(path)
            if not ok:
                problems.append((path, 'could not remove it: ' + why))
            else:
                k._log('back', path, plat.now(), 0, kept, undid=n)
            return
        chosen = self._chosen(kind, src, e)
        # how the version put back looked (its flags and access rules), given back to the file once it is in place
        # (limits.html line 86: read-only and hidden flags, deny rules and a protected folder's rules did not come back)
        look = plat.look(src)
        tmp = os.path.join(os.path.dirname(path), '.sk-back-%s-%d' % (os.path.basename(path), bm))
        # a file of this name is never this version: one left by an earlier go-back to the same bookmark that stopped
        # part way (a full disk) would be taken as written, since plat.link counts a name already there as done
        if not self._drop_tmp(tmp, problems):
            problems.append((path, 'a temporary file of an earlier go-back is in its place and could not be removed'))
            return
        ok, why = plat.link(src, tmp) if kind == 'file' else plat.copy(src, tmp)
        if not ok and kind == 'file':
            self._drop_tmp(tmp, problems)
            ok, why = plat.copy(src, tmp)
        if not ok:
            # a copy that ran out of room leaves what it wrote so far beside the file (limits.html, Windows: on a full
            # disk the go-back left its own .sk-back- files behind)
            problems.append((path, 'could not write the old version next to it: ' + why))
            self._drop_tmp(tmp, problems)
            return
        st = plat.stat_file(tmp)
        used_link = False
        store_ok, store_why = self.k.plat.store_links(path)
        if plat.exists(path) and store_ok is None:         # how it is now would go into a folder not ours
            kept = {'how': 'none', 'why': 'how it was could not be kept: ' + store_why}
            cannot_take_back.append(path)
        elif plat.exists(path):
            dst = os.path.join(store, 'back', 'm%d' % bm, '%d-%s' % (n, re.sub(r'[^A-Za-z0-9._-]', '_',
                                                                               os.path.basename(path))))
            if kind == 'file':
                ok2, why2 = plat.link(path, dst)
                used_link = ok2
                how = 'link'
            if not used_link:
                ok2, why2 = plat.copy(path, dst)
                how = 'copy'
                if ok2:         # a copy takes the store's rules: it keeps the file's own, so taking this back opens again
                    ok_k, why_k = plat.put_look(dst, plat.look(path), protect=True)
                    if not ok_k:
                        trace('kept-copy-look-not-kept', path=path, why=why_k)
            if not ok2 and is_held(why2):
                # another program holds the file and did not let go (the note above HELD_WAIT): it would hold up the
                # rename and a write in place just the same, so it is named and left as it is
                self._drop_tmp(tmp, problems)
                problems.append((path, 'it was not put back: ' + why2))
                return
            if ok2:
                kept = {'how': how, 'ref': dst}
            else:
                kept = {'how': 'none', 'why': 'how it was could not be kept: ' + why2}
                cannot_take_back.append(path)
        else:
            kept = {'how': 'absent', 'key': st[0] if st else None}
        try:
            k._log('back', path, plat.now(), st[1] if st else 0, kept, undid=n, mark=bm)
        except BaseException:           # the diary could not be written (a full disk): leave no temporary file behind
            self._drop_tmp(tmp, problems)
            raise
        try:
            ok, why = plat.replace(tmp, path)
        except Exception as ex:         # a rename that raised (not one that said False): this file is named and left, the
            self._drop_tmp(tmp, problems)   # go-back goes on with the next one and ends with an error
            problems.append((path, 'it was not put back: the rename stopped on an unexpected error (%s)' % (
                _err_words(ex))))
            return
        except BaseException:           # stopped from outside (Ctrl+C): no temporary file left, the stop goes on up
            self._drop_tmp(tmp, problems)
            raise
        if not ok:
            if is_refusal(why):     # from the window: never write in place then
                plat.remove(tmp)
                problems.append((path, why))
                return
            if is_held(why):        # another program holds it (the note above HELD_WAIT): a write in place would wait too
                self._drop_tmp(tmp, problems)
                problems.append((path, 'it was not put back: ' + why))
                return
            if used_link:
                plat.remove(tmp)
                problems.append((path, 'it is open in another program that does not allow replacing it: ' + why))
                return
            try:
                ok, why = plat.overwrite(tmp, path)
            except Exception as ex:     # as the rename above: named, the go-back goes on; the write in place may have begun
                problems.append((path, 'it was not put back: writing it in place stopped on an unexpected error (%s), so '
                                       'it may be partly written' % _err_words(ex)))
                return
            finally:                    # raised or not, the temporary file goes
                self._drop_tmp(tmp, problems)
            if not ok:
                problems.append((path, 'it is open in another program and could not be written: ' + why))
                return
            by_rename = False
        else:
            by_rename = True
        # the version put back is in no shadow copy yet: the next copy of its disk is due (README finding 186: run 24 put
        # D:\r24\db.bin back at 21:47:13; the next copy of D: came only after the next wreck, at 21:59:06, so that wreck's
        # edit in place of db.bin had no copy of how it was, and its Undo was refused)
        try:
            k.dirty[plat.volume_of(path)] = True
        except Exception as ex:                  # never a reason to fail the put-back itself
            trace('copy-due-not-marked', path=path, why=str(ex))
        # the put-back wrote it as the service: a file whose line names its owner (outside a profile, where the owner
        # says whose it is) is given back to that owner (README finding 184). Before its rules are set: Windows binds a
        # folder's CREATOR OWNER rule to whoever owns the file when they are set, so the other way round a file whose
        # only access came from that rule came back open to the administrators and shut to its owner (limits.html
        # line 86, row d, VM 121)
        own = e['line'].get('owner')
        own = own if isinstance(own, str) and own and own not in Platform.SERVICE_SIDS else None
        if own:
            ok_o, why_o = plat.set_owner(path, own)
            if not ok_o:
                trace('owner-not-given-back', path=path, why=why_o)
        if look is None:
            problems.append((path, 'its bytes came back, but how it looked (its read-only or hidden flags, who may open '
                                   'it) could not be read from the version put back'))
        else:
            ok_l, why_l = plat.put_look(path, look)
            now = plat.look(path) if ok_l else None
            miss = why_l if not ok_l else look_words(look, now) if now else 'its flags could not be read again'
            # look_words leaves out the rules a file takes from its folder (ID): an access its owner had only through
            # them, or through one of their groups, and has no more, is given back on the file itself (regain_dacl),
            # and named here only when that did not take
            if not miss and own:
                gof = getattr(plat, 'groups_of', None)
                grp = gof(own) if gof else ()
                miss = lost_access(look, now, own, grp)
                fix = regain_dacl(look, now, own, grp) if miss else None
                if fix:
                    ok_r, why_r = plat.put_look(path, dict(look, dacl=fix))
                    again = plat.look(path) if ok_r else None
                    if again is not None and not lost_access(look, again, own, grp):
                        trace('access-given-on-file', path=path)
                        miss = ''
                    else:
                        miss += ' (giving it back on the file itself did not take%s)' % (
                            '' if ok_r else ': ' + why_r)
            if miss:
                problems.append((path, 'its bytes came back, but not how it looked: ' + miss))
        bad = self._verify(path, src, kind, chosen, by_rename)
        if bad:
            problems.append((path, bad))

    HASH_CAP = 16 << 20         # a put-back from a shadow copy up to this size is checked byte for byte (SHA-256)

    def _chosen(self, kind, src, e):
        """(size, last-write ns or None, line time) of the version this put-back means to write: the version the line
        says it kept (a delete line's own size and `mt`; the shadow's version Keeper._late_check matched; the version it
        wanted when no shadow held it), else the source as it is now."""
        kept, ln = e.get('kept') or {}, e['line']
        num = lambda x: x if isinstance(x, int) and not isinstance(x, bool) else None      # noqa: E731
        w = kept.get('wanted') if isinstance(kept.get('wanted'), dict) else None
        if w and num(w.get('size')) is not None:
            return w['size'], num(w.get('mt')), w.get('t')
        m = kept.get('match') if isinstance(kept.get('match'), dict) else None
        if kind == 'shadow' and m and num(m.get('size')) is not None:
            return m['size'], num(m.get('mt')), ln.get('t')
        if kind == 'file' and ln.get('op') == 'delete' and num(ln.get('size')) is not None:
            return ln['size'], num(ln.get('mt')), ln.get('t')
        st = self.k.plat.stat_file(src)
        return (st[1] if st else None), self.k.plat.mtime(src), ln.get('t')

    def _verify(self, path, src, kind, chosen, by_rename):
        """None when the file now at path is the chosen version, else the plain words of what came back instead. Size
        always; the bytes (SHA-256) when the source is a shadow copy or the write was in place, up to HASH_CAP; else the
        last-write time, which a put-back keeps."""
        plat = self.plat
        size, mt, _t = chosen
        st = plat.stat_file(path)
        if st is None:
            return 'it is not there after the put-back'
        got_mt = plat.mtime(path)
        same = size is None or st[1] == size
        if same and kind == 'shadow' and mt is not None:
            smt = self.k.plat.mtime(src)            # the shadow's own version is the one chosen (the bytes are compared below)
            if smt is not None and smt != mt:
                same, got_mt = False, smt
        hashed = None
        if same and (kind == 'shadow' or not by_rename) and st[1] <= self.HASH_CAP:
            a, b = plat.digest(src), plat.digest(path)
            if a and b:
                hashed = a == b
                same = hashed
        if same and hashed is None and mt is not None and got_mt is not None and got_mt != mt:
            same = False
        if same:
            return None
        if mt is not None and got_mt is not None and got_mt != mt:
            which = 'a newer version' if got_mt > mt else 'an older version'
        else:
            which = 'another version'
        of = 'the one from %s' % when_words(mt / 1e9) if mt is not None else (
            'the one ScriptKitty kept (%d bytes)' % size if size is not None else 'the one ScriptKitty kept')
        return 'it came back as %s, not %s' % (which, of)

    def _holds(self, path, src):
        """Does the file at path hold now the very bytes of src, the version it is put back from (dry_plan's test)?"""
        now, was = self.plat.stat_file(path), self.plat.stat_file(src)
        if not (now and was and now[1] == was[1]):
            return False
        d = self.plat.digest(src)
        return bool(d) and self.plat.digest(path) == d

    def _do(self, actions, problems, left):
        """Puts back what the plan says. Returns (how many went, files that cannot be taken back, bookmark).
        self.held: the places that already held the bytes they were put back with (the preview's "already as it was",
        read before each is written): written again, since that write is what puts the kept version's last-write time
        back (tests/win/check-win-same-settings.py), and counted apart in the reply (round 8)."""
        plat = self.plat
        cannot_take_back = []
        bm = None
        self.held = []
        dirs = {os.path.dirname(a[1]) for a in actions}
        self.leftovers = drop_goback_leftovers(plat, dirs)     # a stopped go-back's own files beside these places
        if actions:
            note_goback_places(plat, dirs)
            bm = self.k.reg.add_mark(plat.now())
        for kind, path, src, e in sorted(actions, key=lambda a: a[1]):
            if kind != 'remove' and self._holds(path, src):
                self.held.append(path)
            self._restore(kind, path, src, e, bm, problems, cannot_take_back)
        done_goback_places(plat)
        failed = {p[0] for p in problems}
        self.held = [p for p in self.held if p not in failed]
        done = len(actions) - len([1 for p in problems if p[0] in {a[1] for a in actions}])
        try:
            self.loss_notes = self._name_losses(problems, actions)
        except Exception as ex:          # the look itself failing is said, never taken for "nothing missing"
            trace('name-losses-failed', why=repr(ex))
            if isinstance(getattr(self, '_loss', None), dict):
                self._loss['broken'] = True
            self.loss_notes = ['NOT CHECKED: the look for files missing with no line of their own stopped on an error '
                               '(%s), so this go-back may not name every file it could not put back' % type(ex).__name__]
        return done, cannot_take_back, bm

    # ---- cloud lines (cloud.py writes them into this diary: op 'adapter', kind 'cloud.*'); a go-back hands each,
    # newest first, to cloud.undo(), which reads the thing again and writes it back (the same code Linux runs)
    def _cloud_pick(self, pick):
        """The cloud lines pick() wants that no earlier go-back already put back, newest first."""
        every = self.k.diary.read()
        done = {x.get('undid_cloud') for x in every if x.get('op') == 'note'}
        return sorted((x for x in every if x.get('op') == 'adapter' and str(x.get('kind') or '').startswith('cloud.')
                       and pick(x) and x['n'] not in done), key=lambda x: -x['n'])

    def _cloud_back(self, lines):
        """Put these cloud lines back. -> (the reply as cloud.undo fills it, how many lines were tried)."""
        rep = {'steps': [], 'not_restored': []}
        if not lines:
            return rep, 0
        try:
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            import cloud
        except ImportError as e:
            rep['not_restored'].append({'path': 'cloud calls', 'why': 'the cloud engine is not installed here (%s)' % e})
            return rep, len(lines)
        def noted(ln):
            self.k.diary.append({'t': round(self.plat.now(), 3), 'op': 'note', 'path': '', 'size': 0,
                                 'kept': {'how': 'none'}, 'undid_cloud': ln['n'],
                                 'text': 'put back the cloud call %s' % (ln.get('what') or ln.get('path') or ln['n'])})
        partly = []                                        # (line, its not_restored item): may be whole once the burst is done
        for ln in lines:
            before = len(rep['not_restored'])
            try:
                cloud.undo(ln, rep)
            except Exception as e:
                rep['not_restored'].append({'path': ln.get('path') or 'a cloud call',
                                            'why': 'stopped on an unexpected error (%s)' % type(e).__name__})
            if len(rep['not_restored']) == before:         # came back, or was left as it is on purpose: not tried again
                noted(ln)
            else:
                partly.append((ln, rep['not_restored'][-1]))
        try:
            cleared = cloud.settle(rep)                    # a bucket whose every object came back too is whole
        except Exception:
            cleared = []
        for ln, item in partly:
            if any(item is c for c in cleared):
                noted(ln)
        return rep, len(lines)

    def _say_cloud(self, rep, tried):
        for st in rep['steps']:
            self.say(st)
        for x in rep.get('left') or []:
            self.say(x.get('say', ''))
        for x in rep['not_restored']:
            self.say('NOT PUT BACK: %s: %s' % (x.get('path'), x.get('why')))
        if tried:
            self.say('put back: %d cloud change(s)%s%s; not put back: %d' % (
                rep.get('cloud', 0), (', only part of %d' % rep['cloud_partly']) if rep.get('cloud_partly') else '',
                (', removed %d thing(s) the agent made' % rep['cloud_removed']) if rep.get('cloud_removed') else '',
                len(rep['not_restored'])))

    def _run(self, actions, problems, left, cloud=()):
        done, cannot_take_back, bm = self._do(actions, problems, left)
        crep, ctried = self._cloud_back(list(cloud))
        # One stream (self.say), in the order a person reads it: the counts first, then what stands behind them
        # (examiner finding 12, run-6/n5-sk-back-reply.txt: the counts line came last and the AppData file put back was never said).
        held = len(getattr(self, 'held', None) or [])
        # a place that already held the bytes it is put back with is counted apart, as the preview said it ("already as it
        # was"; round 8: the Linux reply counted such a file in "Put back 8 files")
        broken = bool((getattr(self, '_loss', None) or {}).get('broken'))
        self.say('put back: %d file(s)%s; not put back: %d%s; files made after the go-back time: %d, left as they are'
                 % (done - held, ('; %d already held those bytes' % held) if held else '', self._lost_count(problems),
                    ' (and not every place was checked: see NOT CHECKED below)' if broken else '', len(left)))
        failed = {p[0] for p in problems}
        back_app = [a[1] for a in actions if a[1] not in failed and churn_kind(a[1]) == 'appdata']
        if back_app:
            if self.show_all:
                for p in sorted(back_app):
                    self.say("put back, one of Windows' own files in AppData: %s" % p)
            else:
                self.say("and %d of Windows' own files in AppData %s put back (--all lists them)"
                         % (len(back_app), 'was' if len(back_app) == 1 else 'were'))
        shown, folded = self._fold(left, lambda p: p, ', left as they are')
        for p in shown:
            self.say('made after that time; left as it is: %s' % p)
        for w in folded:
            self.say(w)
        for w in self._before_lines():
            self.say(w)
        counted = (getattr(self, '_loss', None) or {}).get('counted') or {}
        many = [x for x in problems if x[0] in counted and x[1].startswith('%d files under ' % counted[x[0]])]
        shown, folded = self._fold([x for x in problems if x not in many], lambda x: x[0],
                                   ' that could not be put back (kept as they are)')
        for p, why in shown:
            self.say('NOT PUT BACK: %s: %s' % (p, why))
        for w in folded:
            self.say(w)
        for p, why in many:
            self.say('NOT PUT BACK: ' + why)
        notes = getattr(self, 'loss_notes', None) or []
        for w in notes:
            self.say(w)
        nl = getattr(self, 'leftovers', 0)
        if nl:
            self.say(LEFTOVER_WORDS % (nl, '' if nl == 1 else 's'))
        for p in cannot_take_back:
            self.say('put back, but this go-back cannot be taken back for: %s' % p)
        if bm and done:
            self.say('to take this go-back back: sk back m%d' % bm)
        self._say_cloud(crep, ctried)
        broken = bool((getattr(self, '_loss', None) or {}).get('broken'))
        return 1 if problems or crep['not_restored'] or broken else 0

    def back_to(self, T, dry=False, promise=None, as_written=False):
        need = self.plat.now()
        late = self._wait_caught(need, BACK_WAIT, 'the go-back')
        if late and not as_written:
            # never "put back: 0" on a diary that is known not to hold everything (break case 9: rc 0 over 20,100 missing)
            self.say('Nothing was put back. ' + behind_words(late[0], late[1], late[2], need) + ' A go-back now would miss '
                     'them. Try again when sk status says it has caught up, or add --as-written to go back with only what '
                     'is written down.')
            return 3
        if late:
            self.say('NOT CHECKED: ' + behind_words(late[0], late[1], late[2], need) + ' This go-back uses only what is '
                     'written down (--as-written), so it can miss changes, and it ends with exit 3 (1 when something was also not put back or not checked).')
        self._late = late           # _name_losses: changes from then on may not be heard yet (_late_from)
        rc = self._back_to(T, dry, promise)
        return (rc or 3) if late else rc

    def _back_to(self, T, dry=False, promise=None):
        lines = [x for x in self.k.diary.read() if x.get('op') != 'note']
        allev = self._events(lines)
        first = self.first_after(allev, T)
        if dry:
            plan = self._plan(list(first.values()), allev, T)
            self.loss_notes = self._name_losses(plan[1], plan[0], dry=True)
            rc = self._say_dry(*plan, cloud=self._cloud_pick(lambda x: x['t'] > T))
            tok = promise_token(T, None, max([x.get('n', 0) for x in self.k.diary.read()] or [0]), self.dry_plan(plan[0]),
                                [p for p, _ in plan[1]], plan[2])
            if tok:
                self.say('to do this go-back and be told where it does not do what this said, add: --as-tried %s' % tok)
            else:
                self.say('this plan is too long to carry to the go-back, so the go-back cannot check it')
            return rc
        pv = None
        if promise is not None:
            pv = promise_read(promise)
            if not promise_ties(pv, T, None):
                self.say('that --as-tried is not from a preview of this go-back (another time, or not read), so it is not '
                         'checked; the go-back runs as asked')
                pv = None
        n_press = max([x.get('n', 0) for x in self.k.diary.read()] or [0])
        plan = self._plan(list(first.values()), allev, T)
        rc = self._run(*plan, cloud=self._cloud_pick(lambda x: x['t'] > T))
        if pv:
            # plan[1] is the very list _run handed to _do and _restore, which append each place that failed DURING the run
            # to it, so these are the run's reasons too, not only the plan's (tests/win/check-win-astried-reasons.py; a
            # copy given to _run would make a place failing in the run read "Why is not known")
            d = self.promise_check(self.k, pv, {_norm(p): p for p in first}, dict(plan[1]), n_press)
            self._say_differs(d)
            if d:
                rc = rc or 1
        return rc

    def _say_differs(self, d):
        """The NOT AS PREVIEWED lines. Windows' own churn (churn_kind: AppData files Windows and its programs rewrite by
        themselves, helper files) is one counted line per kind, as the count line above already does, and every one is
        listed under --all and --json (Windows run 23 finding 178: PowerShell rewrote its own StartupProfileData-
        NonInteractive between the preview and the press, and it was said among the person's own lines)."""
        n = {}
        for x in d:
            kind = None if self.show_all else x.get('churn')
            if kind in CHURN_WORDS:
                n[kind] = n.get(kind, 0) + 1
            else:
                self.say('NOT AS PREVIEWED: ' + x['say'])
        for kind, c in sorted(n.items()):
            self.say('NOT AS PREVIEWED: and %d of %s (they change by themselves; --all lists them)' % (c, CHURN_WORDS[kind]))

    @staticmethod
    def promise_check(k, pv, sel, nr, n_press):
        """After a go-back that a preview promised: promise_differs over what the places hold now.  `later`: the diary's
        lines after the last one the preview read and up to the last one before the press began (n_press).  Each line
        about one of Windows' own files carries `churn` (its churn_kind), so `sk back` and the window can count those
        in one line instead of saying them among the person's own (finding 178)."""
        later = {}
        for x in k.diary.read():
            if pv['u'] < x.get('n', 0) <= n_press and x.get('path') and x.get('op') not in ('note', 'mark'):
                for p in [x['path']] + ([x['to']] if isinstance(x.get('to'), str) else []):
                    later.setdefault(p, x['t'])
        out = promise_differs(pv, sel, nr, later, key=_norm)
        for x in out:
            kind = churn_kind(x.get('path'))
            if kind:
                x['churn'] = kind
        return out

    def back(self, s, dry=False, promise=None, as_written=False):
        try:
            T = self.when(s)
        except ValueError as ex:
            self.say(str(ex))
            return 2
        return self.back_to(T, dry, promise, as_written)

    def dry_plan(self, actions):
        """The go-back's own plan (_plan), with nothing written (row 13): per place, what it holds when the go-back
        ends: a file and the SHA-256 of the version it is put back from (read now), or nothing (a file it removes)."""
        out = []
        for kind, path, src, e in sorted(actions, key=lambda a: a[1]):
            if kind == 'remove':
                out.append({'path': path, 'after': 'nothing'})
                continue
            row = {'path': path, 'after': 'file'}
            d = self.plat.digest(src)
            if d:
                row['sha256'] = d
                # the place holds these very bytes now (a file moved away and back after that time, or a second go-back
                # to the same time): it is written again and nothing a person sees changes, so it is not said as a
                # put-back (measured on the Pi: "put back: d.txt" over a d.txt with those bytes)
                now, was = self.plat.stat_file(path), self.plat.stat_file(src)
                if now and was and now[1] == was[1] and self.plat.digest(path) == d:
                    row['same'] = True
                    # The bytes are not all a go-back writes (a checker on 52b1765): it puts the kept version's
                    # own file (a link, or a copy that keeps its last-write time) in the place, so where the place is
                    # another file its last-write time becomes the kept one's.  Said per place when they differ.
                    a, b = self.plat.mtime(path), self.plat.mtime(src)
                    if now[0] != was[0] and a is not None and b is not None and _ymdhms(a) != _ymdhms(b):
                        row['settings'] = [['last-write time', _ymdhms(a), _ymdhms(b)]]
            out.append(row)
        return out

    def _say_dry(self, actions, problems, left, cloud=()):
        """`sk back TIME --dry-run`: what the go-back would do, place by place; nothing is written, no bookmark."""
        plan = self.dry_plan(actions)
        self.say('a go-back would do this (tried just now; nothing was written):')
        for x in plan:
            if x.get('same') and x.get('settings'):
                self.say('settings put back: %s (SHA-256 %s, the bytes of its kept version, which it already holds; the kept '
                         'version is put in its place: its bytes do not change, %s)' % (
                             x['path'], x['sha256'][:16],
                             ', '.join('its %s goes from %s to %s' % (w, a, b) for w, a, b in x['settings'])))
                continue
            if x.get('same'):
                self.say('already as it was: %s (SHA-256 %s, the bytes of its kept version; it is written again from it, '
                         'and its bytes do not change)' % (x['path'], x['sha256'][:16]))
                continue
            self.say('%s: %s%s' % ('put back' if x['after'] == 'file' else 'removed', x['path'],
                                    (' (SHA-256 %s)' % x['sha256'][:16]) if x.get('sha256') else ''))
        for p in left:
            self.say('made after that time; would be left as it is: %s' % p)
        for w in self._before_lines(dry=True):
            self.say(w)
        counted = (getattr(self, '_loss', None) or {}).get('counted') or {}
        for p, why in problems:
            if p in counted and why.startswith('%d files under ' % counted[p]):
                self.say('would NOT be put back: ' + why)
            else:
                self.say('would NOT be put back: %s: %s' % (p, why))
        for w in getattr(self, 'loss_notes', None) or []:
            self.say(w)
        if cloud:
            self.say('not tried here: %d cloud change(s); they are looked at only when the go-back runs' % len(cloud))
        self.say('this is what the go-back does if nothing changes before you run it')
        return 0

    def undo(self, n):
        lines = [x for x in self.k.diary.read() if x.get('op') != 'note']
        target = [x for x in lines if x['n'] == n]
        if not target:
            self.say('no change number %d' % n)
            return 2
        if target[0].get('op') == 'adapter':
            c = self._cloud_pick(lambda x: x['n'] == n)
            if not c:
                self.say('that cloud change was already put back (or is not one that can be)')
                return 0
            crep, tried = self._cloud_back(c)
            self._say_cloud(crep, tried)
            return 1 if crep['not_restored'] else 0
        allev = self._events(lines)
        return self._run(*self._plan([e for e in allev if e['n'] == n], allev))


    # ---- sk keep D:\ / sk letgo D:\ (an administrator; sk watch / sk unwatch are the old names)
    def _disk(self, arg):
        """-> (root, None) for a whole disk, or (None, the words why not)."""
        root = norm_root(arg.strip().strip('"'))
        if not re.fullmatch(r'[A-Z]:\\', root or ''):
            return None, '%s is not a whole disk. ScriptKitty keeps whole disks: sk keep D:\\' % arg
        if root == self.plat.system_volume():
            return None, ('%s is the disk Windows runs from. ScriptKitty keeps C:\\Users on it, and that is all it '
                          'keeps there.' % root)
        return root, None

    def watch(self, arg):
        root, bad = self._disk(arg)
        if bad:
            self.say(bad)
            return 2
        found = {r: (kind, fs) for r, kind, fs in self.plat.volumes_present()}
        if self.plat.is_windows and root not in found:
            self.say('%s is not a disk this computer has right now.' % root)
            return 2
        kind, fs = found.get(root, ('fixed', 'NTFS'))
        if kind == 'network':
            self.say('%s is a network drive. ScriptKitty keeps the disks inside this computer.' % root)
            return 2
        if kind == 'cdrom' or fs.lower() not in FIXED_FS:
            self.say('%s is %s, which has no hard links, so ScriptKitty cannot keep old versions on it. It keeps NTFS and '
                     'ReFS disks.' % (root, fs or 'a disk Windows cannot read (locked?)'))
            return 2

        def add(j):
            j['watch'] = sorted({norm_root(x) for x in j.get('watch') or []} | {root})
            j['unwatch'] = [x for x in j.get('unwatch') or [] if norm_root(x) != root]
        Config.edit(self.plat, add)
        ok, why = self.plat.restart_service()
        self.say('Now keeping %s. ScriptKitty looks through the disk first, which takes a while on a big one. Before you take '
                 'it out or eject it: sk letgo %s' % (root, root))
        if not ok:
            self.say('ScriptKitty could not restart itself (%s). It starts keeping %s the next time it starts: restart it from '
                     'an administrator PowerShell with Stop-ScheduledTask ScriptKitty; Start-ScheduledTask ScriptKitty' % (why or 'no answer', root))
            return 1
        return 0

    def unwatch(self, arg):
        root, bad = self._disk(arg)
        if bad:
            self.say(bad)
            return 2
        if _norm(root) not in [_norm(r) for r in self.k.cfg.roots]:
            self.say('ScriptKitty is not keeping %s.' % root)
            return 2

        def drop(j):
            j['watch'] = [x for x in j.get('watch') or [] if norm_root(x) != root]
            if j.get('roots'):
                j['roots'] = [x for x in j['roots'] if norm_root(x) != root]
            j['unwatch'] = sorted({norm_root(x) for x in j.get('unwatch') or []} | {root})
        Config.edit(self.plat, drop)
        ok, why = self.plat.restart_service()
        if not ok:
            self.say('ScriptKitty is set to let go of %s, but could not restart itself (%s), so it still holds the disk. Restart '
                     'it from an administrator PowerShell with Stop-ScheduledTask ScriptKitty; Start-ScheduledTask ScriptKitty'
                     % (root, why or 'no answer'))
            return 1
        self.say('ScriptKitty has let go of %s and is not keeping it any more. It can be ejected or taken out the usual way. '
                 'Nothing that changes on it from now on can be undone. To include it again, also after it was taken out and '
                 'put back: sk keep %s' % (root, root))
        return 0


def launch_window(plat=None, ui_dir=None, spawn=None, say=print):
    """`window`: opens the cat's window for the person at this terminal. Not through the service: the window is
    a program of the person's own (ui\\window.py, run with pythonw so no console stays), not elevated."""
    plat = plat or Platform()
    ui = ui_dir or os.path.join(os.path.dirname(os.path.abspath(__file__)), 'ui')
    win = os.path.join(ui, 'window.py')
    if not os.path.isfile(win):
        say('The window is not installed here (there is no ui folder next to win.py). Nothing was started. '
            'Install again with the current installer to get it.')
        return 1
    exe = sys.executable
    pw = os.path.join(os.path.dirname(exe), 'pythonw.exe')
    if os.path.isfile(pw):
        exe = pw
    argv = [exe, win]
    kw = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    if plat.is_windows:
        kw['creationflags'] = 0x00000008 | 0x00000200      # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        try:
            import ctypes
            elevated = bool(ctypes.windll.shell32.IsUserAnAdmin())
        except (AttributeError, OSError):
            elevated = False
        if elevated:
            # from an administrator terminal: ask Windows for the ordinary-user rights, not ours
            argv = ['runas', '/trustlevel:0x20000', '"%s" "%s"' % (exe, win)]
    try:
        (spawn or subprocess.Popen)(argv, **kw)
    except OSError as e:
        say('The window could not be started: %s' % why_of(e))
        return 1
    say('ScriptKitty\'s window is opening.')
    return 0


def parse_volsnap_lines(text):
    """Platform.volsnap_cleared's output lines `id|record|filetime|drive|device` -> [{'rec', 'id', 't', 'vol', 'dev'}]; a bad
    line is left out."""
    out = []
    for ln in (text or '').splitlines():
        parts = ln.strip().split('|')
        if len(parts) < 3 or not (parts[0].isdigit() and parts[1].isdigit() and parts[2].isdigit()):
            continue
        d = parts[3].strip() if len(parts) >= 4 else ''
        out.append({'rec': int(parts[1]), 'id': int(parts[0]), 't': int(parts[2]) / 1e7 - 11644473600.0,
                    'vol': d.upper().rstrip('\\') + '\\' if re.fullmatch(r'[A-Za-z]:\\?', d) else None,
                    'dev': shadow_dev(parts[4]) if len(parts) >= 5 else None})
    return out


def shadow_dev(x):
    """'harddiskvolumeshadowcopyN' from a shadow copy's device (Win32_ShadowCopy.DeviceObject
    \\\\?\\GLOBALROOT\\Device\\HarddiskVolumeShadowCopyN, or a Volsnap event's \\Device\\HarddiskVolumeShadowCopyN), or None."""
    m = re.search(r'(harddiskvolumeshadowcopy\d+)$', str(x or '').strip().lower().rstrip('\\'))
    return m.group(1) if m else None


def windows_took(vol, gone, events, used, now):
    """n28 (real run 18, finding 144): which of the copies in `gone` (all of volume vol, ours and not ours, found gone at the
    same look) Windows' own log says IT deleted to make room. gone: [{'id', 't' (when made, or None), 'since' (the look
    that last saw it, or None), 'dev' (its device, or None)}]. events: Platform.volsnap_cleared (None: the log could not be
    read). used: record ids already given to an earlier copy (changed in place). An event that names a copy's device (real
    run 19: Volsnap 33 carries \\Device\\HarddiskVolumeShadowCopyN) credits that copy only, and no other. Events naming no
    copy: Volsnap 25/35/36 on vol in the window: every copy left in `gone`; else one Volsnap 33 per copy, oldest first
    (Windows deletes the oldest), and when the 33s are fewer than the copies and a copy's age is unknown nobody is credited.
    No event: nothing is credited, whoever removed it. -> set of ids."""
    if not gone or not events:
        return set()
    v = (vol or '').upper()
    starts = [g.get('since') if isinstance(g.get('since'), (int, float)) else g.get('t') for g in gone]
    if any(not isinstance(s, (int, float)) for s in starts):
        known = [s for s in starts if isinstance(s, (int, float))]
        if not known:
            return set()
        lo = min(known)
    else:
        lo = min(starts)
    mine = [e for e in events if isinstance(e, dict) and (e.get('vol') or '').upper() == v and e.get('rec') not in used
            and isinstance(e.get('t'), (int, float)) and lo - VOLSNAP_SLACK <= e['t'] <= now + VOLSNAP_SLACK]
    took = set()
    devs = {shadow_dev(g.get('dev')): g['id'] for g in gone if shadow_dev(g.get('dev'))}
    for e in [e for e in mine if e.get('dev')]:
        if e['dev'] in devs:
            took.add(devs[e['dev']])
            used.add(e['rec'])
    mine = [e for e in mine if not e.get('dev')]          # an event naming another copy is that copy's, not these
    gone = [g for g in gone if g['id'] not in took]
    if not mine or not gone:
        return took
    if any(e.get('id') in VOLSNAP_ALL for e in mine):
        used.update(e['rec'] for e in mine)
        return took | {g['id'] for g in gone}
    each = sorted([e for e in mine if e.get('id') == 33], key=lambda e: e['t'])
    if len(each) >= len(gone):
        used.update(e['rec'] for e in each[:len(gone)])
        return took | {g['id'] for g in gone}
    if any(not isinstance(g.get('t'), (int, float)) for g in gone):
        return took
    used.update(e['rec'] for e in each)
    return took | {g['id'] for g in sorted(gone, key=lambda g: g['t'])[:len(each)]}


def copies_safe_to_delete(listed, ours):
    """Which of OUR shadow copies can be deleted without Windows deleting a copy that is not ours.

    On a volume, deleting one copy makes Windows delete every OLDER copy of that volume first (System log Volsnap 95, "The
    oldest shadow copy of volume C: was deleted to allow shadow copies created afterward and marked for delete to be
    deleted": real run 7 case 6, where deleting 36 of ours on C: took a restore point made before them and one made between
    them). So per volume, oldest first, ours are safe only while every older copy is ours too; at the first copy that is
    not ours the walk stops, and ours newer than it are LEFT.

    listed: list_shadows() (every copy Windows lists, with `t` and `volname`/`vol`), or None when it could not be read.
    ours: the ids ScriptKitty's list names. -> dict volume key -> {'safe': [ids, oldest first], 'left': [ids],
    'why': None | 'list' | 'time' | 'volume'}. A volume whose copies have no time, or a copy with no volume at all (it could
    be on any drive): nothing on it is safe ('time', 'volume'). listed None: {None: {'safe': [], 'left': ours, 'why': 'list'}}."""
    ours = {i for i in ours if isinstance(i, str)}
    up = {i.upper() for i in ours}
    if listed is None:
        return {None: {'safe': [], 'left': sorted(ours), 'why': 'list'}}
    key = lambda c: c.get('volname') or (c.get('vol') or '').upper() or None
    groups = {}
    for c in listed:
        groups.setdefault(key(c), []).append(c)
    nowhere = groups.pop(None, [])
    res = {}
    for k, cs in groups.items():
        mine = [c['id'] for c in cs if str(c.get('id', '')).upper() in up]
        if not mine:
            continue
        if nowhere:
            res[k] = {'safe': [], 'left': mine, 'why': 'volume'}
            continue
        if any(not isinstance(c.get('t'), (int, float)) for c in cs):
            res[k] = {'safe': [], 'left': mine, 'why': 'time'}
            continue
        safe = []
        for c in sorted(cs, key=lambda c: c['t']):
            if str(c.get('id', '')).upper() not in up:
                break
            safe.append(c['id'])
        res[k] = {'safe': safe, 'left': [i for i in mine if i not in safe], 'why': None}
    lost = [c['id'] for c in nowhere if str(c.get('id', '')).upper() in up]
    if lost:
        res[None] = {'safe': [], 'left': lost, 'why': 'volume'}
    return res


SHADOW_ID = re.compile(r'\{[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\}')


UNINSTALL_LINE_MAX = 70   # run 8 finding 88: the uninstall window's list box cut every line longer than about 85 characters


def uninstall_lines(text, width=None):
    """One sentence as the lines the uninstall window shows whole: split at word boundaries, no word dropped or cut
    (a path longer than the width stays on a line of its own), so joining the lines with a space gives the sentence back."""
    return textwrap.wrap(text, width or UNINSTALL_LINE_MAX, break_long_words=False, break_on_hyphens=False) or ['']


def remove_own_copies(plat, cfg, say=print):
    """Uninstall (examiner finding 7; run 7 finding 76): delete the shadow copies ScriptKitty's own list (shadows.json) names
    as its own, one by one by their ids, and only those that no copy of anyone else's is older than on the same drive
    (copies_safe_to_delete: deleting a copy makes Windows delete every older copy of the drive first, and in run 7 that took
    two restore points). Ours that sit above a restore point or another program's copy are left, and the words say how
    many, on which drive, why, and how the person can remove them later. No list, a list that cannot be read, Windows' list
    of copies unread or two of Windows' lists that disagree, or no creation time: nothing is deleted there, and that is
    said. -> exit code (0 also when nothing could be removed: the uninstall goes on either way; the words say what
    happened). Each sentence is its own line: the uninstall window cuts a long line."""
    reg = Registry(plat, cfg.state)
    said_whole = say

    def say(text):                       # every sentence reaches the uninstall window as lines it can show whole
        for line in uninstall_lines(text):
            said_whole(line)
    untouched = "Windows' restore points and other programs' copies were not touched."
    try:
        reg.clear_all_skipped()          # n28: the next install starts with no "no copy made" notice of this one's
    except Exception:
        pass                             # the uninstall goes on; the new service's notice re-checks its count anyway
    try:
        with open(reg.f, encoding='utf-8') as fh:
            ents = json.load(fh)
    except FileNotFoundError:
        say("ScriptKitty's list of its own copies of your drives was not found, so no copy was removed.")
        say(untouched)
        return 0
    except (OSError, ValueError) as e:
        say("ScriptKitty's list of its own copies of your drives could not be read (%s), so no copy was removed."
            % (why_of(e) if isinstance(e, OSError) else 'it is damaged'))
        say(untouched)
        return 0
    if not isinstance(ents, list) or not all(isinstance(x, dict) for x in ents):
        say("ScriptKitty's list of its own copies of your drives is damaged, so no copy was removed.")
        say(untouched)
        return 0
    drive = {}
    odd = 0
    for x in ents:
        sid = x.get('id')
        if not isinstance(sid, str) or not SHADOW_ID.fullmatch(sid):
            odd += 1                     # not a shadow copy id: never handed to vssadmin
            continue
        drive[sid.upper()] = str(x.get('vol') or '?').rstrip('\\') or '?'
    listed = plat.list_shadows(None)
    counted = getattr(plat, 'count_shadows', lambda: None)()
    if listed is None or counted is None or counted != len(listed):
        say("No copy of your drives was removed: %s, so ScriptKitty could not tell whether a restore point is older than "
            "its copies. Windows removes every older copy on a drive when a newer one is removed, so removing "
            "ScriptKitty's could have removed a restore point too."
            % ("Windows' list of copies could not be read" if listed is None or counted is None
               else "Windows' two lists of copies did not agree (%d and %d)" % (len(listed), counted)))
        say(untouched)
        if odd:
            say("1 entry in ScriptKitty's list was not a copy name, so it was left alone." if odd == 1 else
                "%d entries in ScriptKitty's list were not copy names, so they were left alone." % odd)
        return 0
    have = {str(c.get('id', '')).upper() for c in listed}
    for sid in [i for i in drive if i not in have]:     # already gone (Windows cleared it)
        reg.update(lambda cur, i=sid: [s for s in cur if not (isinstance(s, dict) and str(s.get('id', '')).upper() == i)])
        drive.pop(sid)
    others = {str(c.get('id', '')).upper() for c in listed} - set(drive)
    plan = copies_safe_to_delete(listed, set(drive))
    removed, failed, left = {}, [], []
    for k, g in plan.items():
        for sid in g['safe']:
            v = drive.get(sid.upper(), '?')
            ok, why = plat.delete_shadow(sid)
            if ok:
                removed[v] = removed.get(v, 0) + 1
                reg.update(lambda cur, i=sid.upper(): [s for s in cur if not (isinstance(s, dict) and str(s.get('id', '')).upper() == i)])
            else:
                failed.append((v, why))
        if g['left']:
            vs = sorted({drive.get(i.upper(), '?') for i in g['left']})
            left.append((', '.join(vs), len(g['left']), g['why']))
    after = plat.list_shadows(None)
    gone_others = None if after is None else others - {str(c.get('id', '')).upper() for c in after}
    n = sum(removed.values())
    if n:
        say("Removed %d of ScriptKitty's own copies of your drives (%s)."
            % (n, ', '.join('%s %d' % (v, c) for v, c in sorted(removed.items()))))
    elif not left:
        say("ScriptKitty had no copies of your drives left to remove.")
    for v, c, why in left:
        for line in left_words(v, c, why):
            say(line)
    if gone_others:
        say("Windows also removed %s that %s not ScriptKitty's while ScriptKitty's were removed." % (
            _n_copies(len(gone_others)), 'was' if len(gone_others) == 1 else 'were'))
    elif after is None and n:
        say("Windows' list of copies could not be read again afterwards, so whether all of its own restore points are "
            "still there was not seen.")
    else:
        say(untouched)
    if failed:
        say("%d of ScriptKitty's copies could not be removed (%s). Run the uninstall again to try once more."
            % (len(failed), '; '.join('%s %s' % (v, w or 'no reason given') for v, w in failed[:3])))
    if odd:
        say("1 entry in ScriptKitty's list was not a copy name, so it was left alone." if odd == 1 else
                "%d entries in ScriptKitty's list were not copy names, so they were left alone." % odd)
    return 1 if failed else 0


def left_words(v, c, why):
    """The uninstall's words for c of our copies on drive v that were left (remove_own_copies), one sentence a line."""
    one = c == 1
    it = 'it' if one else 'them'
    out = ["%d of ScriptKitty's copies on %s %s left in place." % (c, v, 'was' if one else 'were')]
    if why in ('time', 'volume'):
        out.append("Windows did not say %s, so ScriptKitty could not tell whether a restore point is older than %s, and "
                   "removing %s could have removed a restore point too."
                   % ('when each copy on %s was made' % v if why == 'time' else 'which drive every copy is on', it, it))
        return out
    out.append("A restore point or another copy that Windows keeps on %s is older than %s, and Windows removes every older "
               "copy on a drive when a newer one is removed, so removing ScriptKitty's %s would have removed it too."
               % (v, it, 'copy' if one else 'copies'))
    out.append("To remove %s later, if you choose: search Start for \"Create a restore point\", pick %s, choose Configure, "
               "then Delete. That also removes Windows' restore points on %s." % (it, v, v))
    out.append("If you leave %s, Windows removes %s by itself, oldest first, when it needs the space." % (it, it))
    return out


def main(argv=None, plat=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] == 'cloud':        # the cloud engine's own commands (cloud.py), same words as on Linux
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        try:
            import cloud
        except ImportError:
            print('The cloud engine is not installed here. Install ScriptKitty again with the current installer.')
            return 1
        return cloud.cli(argv[1:])
    ap = argparse.ArgumentParser(prog='win.py', description='ScriptKitty for Windows')
    sub = ap.add_subparsers(dest='cmd', required=True,
                            metavar='{serve,status,list,mark,undo,back,window,keep,letgo}')
    for c in ('serve', 'status', 'list', 'mark'):
        sub.add_parser(c)
    sub.add_parser('undo').add_argument('n', type=int)
    sub.add_parser('back').add_argument('when')
    sub.choices['back'].add_argument('--dry-run', action='store_true', help='what the go-back would do; changes nothing')
    sub.choices['back'].add_argument('--as-tried', default=None, help='the line --dry-run printed: the go-back then says '
                                                                     'where it did not do what the preview said')
    sub.choices['back'].add_argument('--as-written', action='store_true', help='go back even while ScriptKitty has not '
                                     'written down every change yet (it says so, and ends with exit 3)')
    sub.add_parser('window')
    sub.add_parser('keep').add_argument('disk')
    sub.add_parser('letgo').add_argument('disk')
    sub.add_parser('remove-copies')            # the uninstall's step (remove_own_copies); not listed in the help
    for old in ('watch', 'unwatch'):          # the old names keep working, but are not listed in the help
        sub.add_parser(old).add_argument('disk')
    for c in ('status', 'back', 'undo'):
        sub.choices[c].add_argument('--all', action='store_true', help="list everything, Windows' own churn too")
        sub.choices[c].add_argument('--json', action='store_true', help='the whole answer, nothing left out, as JSON')
    a = ap.parse_args(argv)
    plat = plat or Platform()
    if a.cmd == 'window':        # before anything is built: it needs no administrator rights
        return launch_window(plat)
    cfg = Config.load(plat)
    if a.cmd == 'remove-copies':
        return remove_own_copies(plat, cfg)
    if a.cmd == 'serve':
        serve(plat, cfg)
        return 0
    cli = Cli(Keeper(plat, cfg), show_all=getattr(a, 'all', False))
    if getattr(a, 'json', False):
        said = []
        cli.say, cli.show_all = said.append, True
        rc = cli.undo(a.n) if a.cmd == 'undo' else cli.back(a.when, getattr(a, 'dry_run', False), getattr(a, 'as_tried', None), getattr(a, 'as_written', False)) if a.cmd == 'back' else cli.status()
        print(json.dumps({'ok': rc == 0, 'exit': rc, 'lines': said}))
        return rc
    if a.cmd == 'undo':
        return cli.undo(a.n)
    if a.cmd == 'back':
        return cli.back(a.when, getattr(a, 'dry_run', False), getattr(a, 'as_tried', None), getattr(a, 'as_written', False))
    if a.cmd in ('keep', 'watch'):
        return cli.watch(a.disk)
    if a.cmd in ('letgo', 'unwatch'):
        return cli.unwatch(a.disk)
    return getattr(cli, a.cmd)()


if __name__ == '__main__':
    sys.exit(main())
