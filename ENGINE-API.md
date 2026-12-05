# ScriptKitty engine API (read from the code, version string "0.2")

Source: `skd/daemon.py` (the engine, "daemon"), `skd/cli.py` (the `sk` command, "cli"), `skd/adapters.py`, `packaging/`, `install.sh`.
Every fact has `file:line`. "NOT FOUND" means the code was searched and shows nothing. Nothing here was run.
Line numbers are for the tree as read on 2026-11-12.

## 1. Transport

| Item | Fact | Source |
|---|---|---|
| Socket | Unix stream socket, default `/run/scriptkitty.sock` | daemon.py:41, cli.py:204 |
| Override | env `SK_SOCK`, read by both the engine and `sk`. The shipped unit does not set it. | daemon.py:41, cli.py:204, packaging/scriptkitty.service |
| Permissions | `chmod 0666`: any local user may connect | daemon.py:4490 |
| Framing | One JSON object, then `\n`. The engine reads until the buffer ends with `\n`, answers with one JSON object and `\n`, then closes. One request per connection. | daemon.py:4514-4528 |
| Client | Sends `json.dumps(req)+"\n"`, reads until the first `\n`, uses only the first line | cli.py:224-237 |
| Who is asking | `SO_PEERCRED` gives pid, uid, gid. Supplementary groups are read from `/proc/<pid>/status`. | daemon.py:4512, 4497-4507 |
| Client timeouts | connect 10 s; then 600 s for the answer (`sk wait` uses its own timeout + 10) | cli.py:210, 222, 207, 757-758 |
| Engine timeouts | No read timeout on the request: `recv` blocks until data or close (daemon.py:4515). Work is passed to a worker queue; a request waits 600 s by default, `undo`/`back` 3600 s, `free` 600 s. On timeout the answer is `{"ok":false,"say":"ScriptKitty is busy..."}`. | daemon.py:632-640, 4596, 4637 |
| Bad input | Any exception (for example input that is not JSON) gives `{"ok":false,"say":"That did not work..."}` | daemon.py:4520-4522 |
| Not watching yet | Every request except `status` and `wait` gets `{"ok":false,"say":"...still taking its first look..."}` until the engine is watching | daemon.py:4562-4563 |
| Concurrency | One thread per connection | daemon.py:4493-4494 |
| Engine needs root | `main()` exits unless root | daemon.py:4808 |

## 2. Requests (`cmd`)

Error shape: `{"ok": false, "say": "<plain sentence>"}`. If the caller is not allowed: `{"ok": false, "denied": true, "say": "<sudo sentence>"}` (daemon.py:4534, 4621). `sk` turns `denied` into exit 5, any other `ok:false` into exit 2 (cli.py:261-267).

Gate (daemon.py:4533): root only if `cmd` is in `ROOT_ONLY = {keep_set, release, protect, forget, expire, free}` (daemon.py:4478), or if `cmd` is `keep` with `hours` set. `dump` checks root inside its branch (daemon.py:4620). An unknown `cmd` gets `{"ok":false,"say":"ScriptKitty does not know that request."}` (daemon.py:4648). `keep_set` has no branch: root gets "does not know that request"; non-root gets "denied".

| cmd | Request fields (type, meaning, default) | Answer fields | Who | `sk` line |
|---|---|---|---|---|
| `status` | none | see 3.1 | anyone; some lists are narrowed (3.1). Works before "watching". | `sk status`, `sk` |
| `list` | `all` bool (default false: only destructive groups not made by `sk` itself); `limit` int (default 30, newest N kept); `since` epoch seconds (default 0; keeps groups with `t1 >= since`) | `ok`, `groups` (3.2). Oldest first. | anyone, narrowed to groups where some actor had the caller's uid (daemon.py:4107-4108, 4568). root sees all. | `sk list [--all] [--since T] [-n N]` |
| `show` | `id` int (a group id); `limit` int (default 200 entries) | `ok`, `summary` (a group, 3.2), `entries` (3.3). Error if the id does not exist or is not the caller's. | anyone, same narrowing as `list` | `sk show ID [-n N]` |
| `wait` | `timeout` seconds (default 30); `watching` bool (cli sends it; **the engine never reads it**, daemon.py:4579-4590) | `{"ok":true,"caught_up":bool}` | anyone. Answered even before "watching". | `sk wait [--timeout S] [--watching]` |
| `mark` | none | `{"ok":true,"mark":<diary line number>,"t":<epoch>}` | anyone | `sk mark` |
| `undo` | `id` int (a group id) or `last` true (newest destructive, not undone, not made by `sk`, caller's own) | undo reply (3.5) | anyone, see 3.5 for how it is narrowed | `sk undo ID`, `sk undo --last` |
| `back` | `t` epoch seconds, or `mark` int (bookmark); `only` absolute path (optional prefix filter on `path` and `to`). Without `t` and `mark`: error "Go back to when?" | undo reply (3.5) | anyone, see 3.5 | `sk back TIME [--only PATH]` |
| `back` with `finish` true | nothing else. Finishes a go-back of a database that was stopped half-way (pgtrash `finish`); the housekeeping only reports one as `databases.putback_stuck` (W50, 28 Nov) | `{"ok":true,"finished":[lines],"say":...}`, or `{"ok":true,"nothing":true,"say":...}`; `{"ok":false,"say":...}` when it could not | root only | `sudo sk back --finish` |
| `keep` | `hours` float, optional. Without it: read only. With it (must be > 0): sets `keep_hours`, saves settings, triggers expiry. | `{"ok":true,"keep_hours":N}` | read: anyone. set: root only. | `sk keep` / `sudo sk keep 3d` |
| `held` | none | `{"ok":true,"held":[...]}` (3.4) | anyone. NOT narrowed: every user sees every held path. | `sk held` |
| `release` | `id` int (held id) | `{"ok":true,"say":...,"path":...}`; error "Nothing with that number is being held." | root only | `sudo sk release ID` |
| `dump` | `after` int (default 0, diary line number); `limit` int (default 5000, newest N) | `{"ok":true,"entries":[...]}` the raw diary (section 4). For `op:"adapter"` lines `before` and `after` are removed. | root only | NO `sk` command (cli.py has no `dump`) |
| `space` | none | see 3.6 | anyone, NOT narrowed | `sk space` |
| `free` | `path` absolute, not `/` | `{"ok":true,"freed":n,"bytes":b,"path":p}`, or `{"ok":false,"freed":0,"bytes":0,"say":...}` | root only | `sudo sk free PATH` |
| `free` with `disk:true` | `path` = a watched mount (may be `/`); `limit` bytes or null; `dry` bool | dry: `{"ok":true,"dry":true,"count":n,"deleted":d,"bytes":b,"first":t,"last":t,"path":p}`; else `{"ok":true,"freed":n,"deleted":d,"bytes":b,"first":t,"last":t,"path":p,"free_bytes":f}`. Oldest first (diary order), stops once `limit` bytes are given back. | root only | `sudo sk free --disk MOUNT [--oldest SIZE] [--yes]` (no `--yes` = dry) |
| `lowhint` | none | `{"ok":true,"low":[{"mnt","free_bytes","size_bytes","held_bytes","deleted_bytes","older_bytes","free_disk_cmd"}]}`; `[]` unless a watched disk is below its floor (no diary read then); cached 30 s per caller | anyone | printed on stderr after every sk command except `sk`/`sk status` |
| `protect` | `path` absolute existing folder; `mode` (cli sends `link`/`copy`; **the engine ignores it**, daemon.py:4638-4647) | `{"ok":true,"say":"Now keeping P."}` or error | root only | `sudo sk protect PATH [--mode link\|copy]` |
| `forget` | `path` absolute existing folder | `{"ok":true,"say":"No longer keeping P. ..."}` | root only | `sudo sk forget PATH` |
| `expire` | none | `{"ok":true,"dropped":n}` (daemon.py:3594-3600; other fields NOT READ) | root only | NO `sk` command |

All `sk` commands accept `--json` and then print the raw reply line (cli.py:254-258, 1048).

## 3. The answers a window needs

### 3.1 `status` (daemon.py:4549-4561)

| Field | Meaning |
|---|---|
| `ok` | true |
| `watching` | bool. false means changes may not be saved. |
| `scanning` | bool, still learning the files |
| `since` | epoch, when watching started |
| `version` | string, "0.2" (daemon.py:39) |
| `filesystems` | list of disks, see 3.6 |
| `protected` | list of paths from the settings that can be kept |
| `not_kept` | list of `{path, why}`: places left alone and the reason |
| `files`, `folders` | counts of watched files and folders |
| `kept` | `{bytes, things, standing_bytes}` old copies held |
| `keep_hours` | current keep time |
| `oldest` | epoch of the oldest diary line, or null. How far back `sk back` can reach. |
| `held` | same list as `held` (3.4), not narrowed |
| `making` | `{files, more, was, was_more}`, as the caller may see them (`making_view`). `files`: at most 10 files over `small_file_bytes` that a program is still making on a disk where a copy is a full copy, and that have no picture a bookmark keeps current: `{path, t (epoch, when the making began), size, by (program name or null)}`; `more` counts the rest. `was`: at most 10 files that were still being made when the newest bookmark was taken and are finished now: `{path, t}`; `was_more` counts the rest. A go-back to a moment inside such a making leaves the file and names it (3.5). Memory only: empty after a restart. |
| `gaps` | last 10 `[from, to]` pairs when the engine was not running; `to` may be null |
| `databases` | PostgreSQL trash can state (dict from `adapters.db_space()`), or null. Keys read by `sk`: `gap` {from, why, needs_bytes}, `held` {mended[{t,text}], base_bytes, log_bytes, saved_bytes, aside_bytes, saved[...]}, `putback_stuck`, `cannot_renew_bytes` (cli.py:517-536, 861-891). The full key list is NOT FOUND in daemon.py; it is whatever `pgtrash.py tend` prints (adapters.py:1008-1040). |
| `low` | for disks nearly full or with a write waiting: `{mnt, free_bytes, size_bytes, held_bytes, waiting, thinned, biggest[{path, bytes, count, kind, free_cmd}]}`. `path` and `free_cmd` are null when the caller cannot list that folder (daemon.py:3448-3521). |
| `backlog` | `{events_bytes, settling, opens_waiting}`: engine still catching up when any is non-zero (cli.py:581-583) |
| `unprotected` | last 20 `{t, path, why}`: changes that could not be protected. Narrowed to folders the caller can list; root sees all (daemon.py:4559-4560). |
| `stats` | counters dict incl. `held`, `lost`, `unprotected`, `flushes`, `gate_timeouts`, `leases`, `reads_passed` (opens answered at once because they were certainly for reading only), `making_waits` (closes of a file in the making after which a writer still seemed to hold it) and `making_wait_over` (of those, found finished at a later look), `opens_not_told_apart` (opens the engine could not tell from reads or writes; treated as writes, worded as "opened"). Full key set NOT FOUND in one place. |

### 3.2 `list`: one group (daemon.py:3379-3425; grouping 3325-3357)

A group is one numbered change in `sk list`: diary lines (except the quiet ops) from the same session and process group, with gaps under 4 s between them (`GAP`, daemon.py:47). Lines with no known actor or a mediator (systemd, dockerd, postgres, ...) join the previous group if within 2 s. Lines made by `sk undo` itself form their own group. Lines written while the engine was down form an `off` group.

| Field | Meaning |
|---|---|
| `id` | int: the diary line number `n` of the group's first line. This is the number for `show` and `undo`. Stable, because the diary is append-only until expiry. |
| `t0`, `t1` | epoch of first and last line |
| `who` | `{pid, comm, argv, uid, sid, pgid, tty, cgroup, agent_markers, parents[{pid, comm, argv}]}`; keys missing when unknown. `{}` if no actor. Process leader preferred (daemon.py:3405-3411). `agent_markers` appears when the process or a parent looks like an AI helper (set elsewhere; how it is decided: NOT COVERED). |
| `by` | up to 6 program names (`comm`) |
| `counts` | dict op to count after netting (things made and removed inside the group are dropped, daemon.py:2935-2948). Adapter lines are not counted here. |
| `attr_folders` | how many of `counts.attr` are folders (read from the attr line's stored mode, S_ISDIR), so a row says "changed settings on 5 files and 1 folder"; absent when 0, and absent means all files (Linux engine, round 13). Not in `counts`, which clients add up as things. |
| `bytes` | bytes of deleted files plus before-copies of changed files |
| `where` | the one path, or the common parent folder of all paths |
| `paths` | first 50 paths |
| `n` | number of lines in the group after netting |
| `destructive` | bool: any line with op in `DESTRUCTIVE = {delete, change, rmdir, attr, xattr, rename}` (daemon.py:80), or an adapter line with `destructive:true`. Creation-only groups are false. |
| `lost` | count of deletes or changes where no copy could be kept |
| `undone` | bool, already undone |
| `by_sk` | bool, made by an undo |
| `off` | true (key present only then): happened while the engine was not running |
| `what` | text, only for groups made only of adapter lines (container, service) |
| `also` | up to 5 texts of adapter changes made in the same group |

Ranking big or small: there is no score or size class. Usable fields: `bytes`, `n`, `counts`, `destructive`, `lost`. `sk` colours a row red when `destructive` and not `undone` (cli.py:424).

### 3.3 `show` entries (daemon.py:4576-4578)

Only these keys are handed out, each only if present: `n, t, op, path, to, size, bs, how, why, lost, stale, what, kind, key, k`. The per-line actor (`w`), `before`, `after`, `h`, `fs` are NOT handed out by `show`. Limit default 200. Entries are the group's lines unnetted (`g["e"]`), in diary order.

### 3.4 `held` (daemon.py:1282-1302)

A held item is one program waiting because there is no room to keep a copy first. Fields: `id` (held number, for `release`), `t` (epoch), `path`, `size`, `by` (program name), `pid`, `why`, `sure` (false when the engine could not tell whether the waiting open means to change the file: say "opened", not "a change"), and `go` (true once released, added at daemon.py:4617). Empty list when none. The reply of `held` also carries `making`, the same object as in `status` (3.1).

### 3.5 Reply of `undo` and `back` (daemon.py:2467, 2994-3289, 4132-4146)

| Field | Meaning |
|---|---|
| `ok` | true when nothing is left in `not_restored` |
| `nothing` | true if there was nothing to do; reply then is `{ok:true, nothing:true, mark, not_restored:[], steps:[]}` |
| `restored` | files put back |
| `held` | files that already held the bytes they are put back with (the preview's "already as it was"): written again, not counted in `restored` (absent when 0; round 8) |
| `removed` | files cleared away that were not there at the target time |
| `renamed` | things moved back |
| `folders` | folders put back |
| `attrs` | files and folders whose permissions, owner or labels were fixed (the total: folders included) |
| `attrs_folders` | how many of `attrs` are folders, so a reply says "Fixed settings on 5 files and 1 folder" (Linux engine, round 12; absent or 0 means all files) |
| `bytes` | bytes put back |
| `not_restored` | list of `{path, why}`, at most 500. A path can be a note like `(3 more in folders you cannot open)`. Windows: an entry with `count` stands for that many files under the folder in `path` that the bookmark's shadow copy held and that have no line of their own (skd/win.py `Cli._name_losses`). Mac: the same, from the bookmark's snapshot (skd/mac.py `name_losses`). |
| `still_open` | list of `{path, pid, comm}`: programs holding an old copy open (max 50) |
| `steps` | list of plain sentences about what the adapters did |
| `services`, `containers`, `tables`, `databases` | counts added by adapters (adapters.py:506, 878, 1198, 1215); keys absent when 0 |
| `say` | present when some items need sudo: "N of these need sudo. Run the same command with sudo..." |
| `seconds` | duration |
| `mark` | diary line number of the `undo` line just written. Usable as a bookmark. |

A file that was still being made at the moment asked for (DESIGN 2.5) is left as it is and stands in `not_restored` with a `why` that begins "it was still being made at that moment: a program had begun writing it at HH:MM:SS and had not finished." The reply then has `ok:false`. The clock time in that sentence is UTC, the service's zone, not the caller's.

For `back` to a time older than the diary reaches: `ok:false` and a `not_restored` entry `(anything older)` (daemon.py `handle_ctl`). Except on the service's first run, when the diary reaches back to its start (nothing before the start was ever kept, nothing kept was let go): `ok` is left as it is, and `left` starts with `{"kind":"before_start","started":<epoch>,"say":"ScriptKitty started 1 min ago, so nothing from before then was kept."}` (`before_start_row`). The `left` row of kind `places` (`left_out_view`) carries `count`, `names` and the full `say`; `sk` prints it as one counted line unless `--all`/`-v`. `undo` of an unknown or already undone id: `{"ok":false,"say":...}` with no report keys. `sk` treats a reply with `ok:false` and none of `restored, not_restored, nothing, steps, removed, renamed, still_open` as a plain refusal (cli.py:717-723).

How a non-root caller is narrowed:
- `undo --last`: only groups the caller took part in (`mine`).
- `undo ID`: NOT checked with `mine` (daemon.py:4069-4075). The per-line checks below still apply.
- `back`: all lines after the time, no `mine` filter.
- In the undo itself: a line the caller may not reverse becomes "this one needs sudo" (daemon.py:3121-3123, 3156-3158). Names inside folders the caller cannot list are counted, never shown (`named`, daemon.py:3091-3098). Lines of a changed file are only merged when all are the caller's (daemon.py:3043).

### 3.6 `space` (daemon.py:4631-4632) and `filesystems` (daemon.py:3524-3539)

`space`: `ok`, `filesystems`, `biggest` (top 5 `{path, bytes, t, id}`, `id` is a diary line number, not always a group id), `keep_hours`, `oldest`, `databases`.
Each disk: `mnt`, `type`, `cow` (bool), `hidden` (bool, store hidden from view), `free_bytes`, `size_bytes`, `kept_bytes`, `standing_bytes`, `packs_bytes`.

## 4. Diary lines

File: `<first watched disk>/.scriptkitty/journal.jsonl` (daemon.py:2368, 621), one JSON object per line, append only. It is hidden by default behind a tmpfs cover (`hide_store`, daemon.py:257-259). Written by `journal()` (daemon.py:583-615). Outside programs get lines only via `show` (a subset) and `dump` (root, all).

Common fields: `n` int (line number, rises by 1), `t` epoch seconds (4 decimals), `op`, `path` (if any), `w` (actor id, key into the engine's process table; not resolvable from outside), `u` (undo number, only on lines by `sk` itself). Any extra field whose value is null or false is dropped (daemon.py:605-607). Time of a data line is clamped so it is never in the future and never before the last caught-up moment (daemon.py:586-597). `off:1` marks lines written about the time the engine was down.

Other fields seen in `journal(...)` calls (names only; meaning given where the code makes it clear): `fs` disk mount; `h` file identity (hex); `re`, `pm`, `pm2` (internal link and permission records); `before` (kept copy reference, or for `attr` the old list, or for adapters the saved state); `after`; `bs` before-copy size; `bm`; `size`; `uid`; `lost` (no copy kept); `why`; `live`; `link`; `k` (kind: `l` link, `o` other; absent = file); `to` (rename target); `dir` (rename of a folder); `obj`; `ref` (line number a `released` line refers to); `bytes`; `thin`; `torn`, `sn`, `since` (internal, for go-back of files written across a moment); `mk` (1 on the `change` line of a file in the making: it was empty when its writer opened it, `since` and `sn` say when that making began, or the bookmark that found it still empty, and `before` is the empty file; a go-back to a moment after `sn` and before the line finds it torn); `x`, `meta`, `ghost`; and for adapters `kind`, `key`, `what`, `destructive`.

| `op` | Meaning |
|---|---|
| `create` | a file, link or other node was made (`mkdir` for folders) |
| `mkdir` | folder made |
| `delete` | file removed; `size`, `lost`, `why` tell whether a copy exists |
| `rmdir` | folder removed |
| `change` | file content changed; `before` is the kept older copy, `bs` its size |
| `rename` | moved; `to` is the new path |
| `attr` | mode or owner changed; `before`/`after` are lists |
| `xattr` | extended attributes changed; `before`/`after` are dicts |
| `adapter` | a Docker container, Docker volume or systemd unit change. `kind` is `docker.container`, `docker.volume` or `systemd.unit`; `what` is a sentence; `destructive` bool; `before`/`after` hold saved state (removed by `dump`). Written through `emit` (daemon.py:4195-4197). |
| `start` | the engine started; `disks`, `version` |
| `gap` | engine was not running from `frm` to `to`; `exact`, `count`, `known` |
| `mark` | a bookmark (`sk mark`) |
| `undo` | an undo or go-back ran; `of` label, `groups`, `id`, `count`, `left` |
| `unprotected` | a change that could not be kept; `why`; `gap:true` if it happened while the engine was down; `unsure:true` when the engine could not tell whether that open meant to change the file at all (say "opened", never "changed") |
| `held` | a write is waiting for room; `size` |
| `released` | a kept copy was let go; `ref` is the line it belonged to; `why`; `thin:true` if thinned to make room |

Quiet ops (not shown as changes, not in groups): `start, gap, undo, released, mark, unprotected, held` (daemon.py:81, 3328). `xattr` appears in `DATA_OPS` and `DESTRUCTIVE`. Note: `sk` has its own words for ops in `show` (cli.py:612-613) and handles only `delete, rmdir, change, create, mkdir, rename, attr`.

Adapter hand-off (adapters.py:901-930, 959-996): the daemon calls `adapters.start(emit, log, wait)` (daemon.py:4887); adapters call `emit(entry)` where `entry` is a dict with `op:"adapter"`, `kind`, `key`, `t`, `path` (like `"container NAME"`), `what`, `destructive`, `before`, `after`. For undo the daemon calls `adapters.undo_begin(moment)` once, then `adapters.undo(entry, rep)` per entry (daemon.py:3233-3236); `undo` dispatches on `kind` and adds to `rep` (`steps`, `not_restored`, counts). Database part: PostgreSQL goes through `pgtrash.py` run as a child process (`setup`, `list`, `undo`, `tend`), not through diary lines of its own; the daemon asks `adapters.db_changes(t)`, `adapters.db_back(t, rep)`, `adapters.db_undo(xid, rep)` (adapters.py:1111, 1243, 1255). Internals not covered.

## 5. Exit codes of `sk` (cli.py:8-11, 1059-1083)

| Code | Meaning |
|---|---|
| 0 | fine |
| 1 | not fine: engine not watching (`status`); undo or back could not put everything back; "taking too long"; unexpected error inside `sk` (hidden unless `SK_DEBUG=1`) |
| 2 | refused or not understood: reply `ok:false`, bad time word, bad arguments |
| 3 | `sk wait` timed out (not caught up) |
| 4 | engine cannot be reached: socket missing, refused, permission error, or connection dropped |
| 5 | engine said `denied` (needs root) |
| 130 | Ctrl-C |

With `--json` the raw answer is printed and the same codes apply (`status` returns 1 when `watching` is false, cli.py:444-446). Bare `sk` runs `status` then `list` (limit 5) (cli.py:954-960); `--json` then prints only the status line.

## 6. Settings

Defaults: `CFG` (daemon.py:58-60). File: `/etc/scriptkitty/config.toml`, read once at start by `load_conf()` (daemon.py:200-217). Keys read from it: `keep_hours, small_file_bytes, min_free_percent, hide_store, gate_wait_seconds, exclude, lease_max`, and `[[protect]]` tables with `path` or plain strings in `protect`. The shipped file has every line commented out (packaging/config.toml). A bad file is logged and defaults are used.

| Key | Default | Meaning | Changed by |
|---|---|---|---|
| `keep_hours` | 24.0 | how long old copies are kept | file + restart; `sudo sk keep T` (live) |
| `small_file_bytes` | 65536 | up to this size a real copy is made at once | file + restart |
| `min_free_percent` | 5.0 | clean up when a disk has less free room than this (floor capped at 1 GiB, daemon.py:253) | file + restart |
| `hide_store` | true | cover the store folder with tmpfs | file + restart |
| `gate_wait_seconds` | 5.0 | how long a folder listing may wait for the engine | file + restart |
| `fs_types` | `["ext4","xfs","btrfs"]` | file system types watched | NOT read from the file (daemon.py:205-208); code only |
| `exclude` | `[]` | paths never kept | file + restart; `sudo sk forget PATH` appends and removes from `protect` |
| `protect` | `[]` | paths kept inside default-excluded places | file + restart; `sudo sk protect PATH` appends and removes from `exclude` |
| `lease_max` | 200000 | cap on standing leases | file + restart |
| `db_hold_max_mb` | not in `CFG` defaults | optional ceiling for the database change log hold. Read only from the saved settings (see below) and `CFG.get`. | NOT in the shipped config file reader (daemon.py:205-208) |

Live changes (`keep`, `protect`, `forget`) are also saved to `<first disk>/.scriptkitty/settings.json` with `keep_hours, protect, exclude` (+ `db_hold_max_mb` if set) (daemon.py:2413-2420), and that file is read again at start, after the toml, and merged (daemon.py:2355-2366). So a `sk keep` value overrides the toml value on restart.
Root needed: `keep` with a value, `protect`, `forget`, `free`, `release`, `expire`, `dump`. Reading settings from outside: only `keep_hours` (via `status`, `space`, `keep`) plus `protected` (status). The rest, including `exclude`, `small_file_bytes`, `min_free_percent`: NOT FOUND in any answer.

## 7. What an outside program cannot do today

- Add a diary line from outside: there is no such request. `emit` is an in-process call used by adapters (daemon.py:4195, 4801); it is not reachable from the socket. `handle_ctl` is an internal queue between threads of the engine, not a second socket (daemon.py:93, 632-640, 4111). NOT FOUND: any second control channel.
- Subscribe to changes as they happen: there is no such request. Every request gets one answer and the connection closes. Poll `list` with `since`, or `dump` (root) with `after` set to the last `n`.
- Read settings other than `keep_hours` and `protected`: there is no such request.
- Change `exclude`/`protect` lists as a non-root user, free kept copies, release a held write, or read the raw diary: root only.
- Pick a disk or folder for `list` or `status`: no such field. `list` has `since`, `limit`, `all` only.
- Ask for the diary lines of a group with actors or before/after: not through `show`. Root can use `dump` and join on `n` itself.
- Cancel an undo or learn its progress: there is no such request; `undo` blocks until finished (up to 3600 s).
- An unprivileged program sees all held paths and `space` data of every user (not narrowed). `show`/`undo ID` are narrowed only as described in 2 and 3.5.

## 8. Where things live once installed (install.sh:8-17, 36-47)

| Thing | Path |
|---|---|
| Library | `/usr/local/lib/scriptkitty/*.py` (copied from `skd/`: cli, daemon, adapters, pgtrash, sysx) |
| Command | `/usr/local/bin/sk`, a shell script that runs `python3 /usr/local/lib/scriptkitty/cli.py` |
| Reset tool | `/usr/local/sbin/sk-reset` |
| Main unit | `/etc/systemd/system/scriptkitty.service` (name `scriptkitty`): `ExecStart=/usr/bin/python3 -u /usr/local/lib/scriptkitty/daemon.py`, `Restart=always`, `WantedBy=multi-user.target` |
| Database unit | `scriptkitty-pg.service` is removed by `--uninstall` (install.sh:10, 26). Its unit file is not in the repo tree read here; `pgtrash.py setup` creates it (NOT CONFIRMED, setup code not read). |
| Settings | `/etc/scriptkitty/config.toml` (kept if it exists) |
| Socket | `/run/scriptkitty.sock`, mode 0666 |
| Run dir | `/run/scriptkitty` (watchdog files) (daemon.py:42) |
| Store, diary, saved settings | `<mount>/.scriptkitty/` on each watched disk; diary and `settings.json` in the first disk's store (daemon.py:2357, 2368) |
| Engine state | `/var/lib/scriptkitty/` (excluded from watching, daemon.py:68). Docker cache `/var/lib/scriptkitty/adapters/docker`, Postgres `/var/lib/scriptkitty/pg/main` (adapters.py:22-23) |
| Install wait | installer runs `sk wait --watching --timeout 300`, then `sk status --json` (install.sh:49, 61) |

## Not covered

- How `agent_markers` and the process table (`WHO`, `ProcTable`) are filled (daemon.py:4329 onward).
- `adapters.py` and `pgtrash.py` internals; the full key set of `databases` in `status`/`space`.
- Exact meaning of diary fields `re`, `pm`, `bm`, `x`, `meta`, `obj` and the `before` object-name formats (`c:`, `s:`, `P` prefixes are seen at daemon.py:3469, 3473-3475 but not explained).
- What `sk-reset` does and whether `scriptkitty-pg.service` ships anywhere.
- `tests/`, `DESIGN.md`, `README.md` were not read.
