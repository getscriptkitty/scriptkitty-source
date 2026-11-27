Captured from engine commit 4cd1a7b in sandbox VM 114 on 2026-11-12 at 12:44 EST (Pi clock). Run capture.sh again after each engine change.

How to re-run: take the lock (`mkdir ~/scriptkitty/.locks/vm114`), then
`SK_VMID=114 SK_NAME=sk-sandbox python3 ../sandbox/sbx run -t 300 < capture.sh > out.txt 2>&1`,
then `python3 split.py out.txt`, then `rmdir` the lock. Delete the old `bench/` and `root/` folders first.

Notes on how the files were made:
- Every `sk` fixture was made by running the real `cli.py` inside the VM with its `call` function wrapped. So `request` and `answer` are exactly what crossed the socket, and the `.txt` is what the person sees (stdout and stderr together, no colour). `dump` and the unknown word go over the socket directly (no `sk` command exists for `dump`).
- The `.json` for `status`, `list` and `show` is the answer to the LAST request that command made.
- The go-back bookmark was `m157` in the final run (the number changes every run).
- The diary in the VM is not empty at the start. It holds the install, and the first capture run. So list ids are not small, and older groups (ids 3 to 7, 122 to 133) show up as history. Only the order of ids matters, not the values.
- Not captured: `mark` for root (the bookmark is bench's), `dump` as root, `.exit` for the raw refusals (no `sk` command sends them).
- Show files are named by the id they show (`09-show-122.json`). The first three ids of the default list were used. Bench's list had 6 groups, root's had 19.

| file | caller | moment | request |
|---|---|---|---|
| bench/01-status.json | bench | 1 quiet | `{"cmd": "status"}` |
| bench/01-status.txt | bench | 1 quiet | what the command line prints (stderr too) |
| root/01-status.json | root | 1 quiet | `{"cmd": "status"}` |
| root/01-status.txt | root | 1 quiet | what the command line prints (stderr too) |
| bench/02-list.json | bench | 1 quiet | `{"all": false, "cmd": "list", "limit": 30}` |
| bench/02-list.txt | bench | 1 quiet | what the command line prints (stderr too) |
| root/02-list.json | root | 1 quiet | `{"all": false, "cmd": "list", "limit": 30}` |
| root/02-list.txt | root | 1 quiet | what the command line prints (stderr too) |
| bench/03-space.json | bench | 1 quiet | `{"cmd": "space"}` |
| root/03-space.json | root | 1 quiet | `{"cmd": "space"}` |
| bench/04-held.json | bench | 1 quiet | `{"cmd": "held"}` |
| root/04-held.json | root | 1 quiet | `{"cmd": "held"}` |
| bench/05-mark.json | bench | (set-up) | `{"cmd": "mark"}` |
| bench/06-status.json | bench | 2 after wreck | `{"cmd": "status"}` |
| bench/06-status.txt | bench | 2 after wreck | what the command line prints (stderr too) |
| root/06-status.json | root | 2 after wreck | `{"cmd": "status"}` |
| root/06-status.txt | root | 2 after wreck | what the command line prints (stderr too) |
| bench/07-list.json | bench | 2 after wreck | `{"all": false, "cmd": "list", "limit": 30}` |
| bench/07-list.txt | bench | 2 after wreck | what the command line prints (stderr too) |
| root/07-list.json | root | 2 after wreck | `{"all": false, "cmd": "list", "limit": 30}` |
| root/07-list.txt | root | 2 after wreck | what the command line prints (stderr too) |
| bench/08-list-all.json | bench | 2 after wreck | `{"all": true, "cmd": "list", "limit": 30}` |
| root/08-list-all.json | root | 2 after wreck | `{"all": true, "cmd": "list", "limit": 30}` |
| bench/09-show-122.json | bench | 2 after wreck | `{"cmd": "show", "id": 122, "limit": 200}` |
| root/09-show-3.json | root | 2 after wreck | `{"cmd": "show", "id": 3, "limit": 200}` |
| bench/10-show-132.json | bench | 2 after wreck | `{"cmd": "show", "id": 132, "limit": 200}` |
| root/10-show-7.json | root | 2 after wreck | `{"cmd": "show", "id": 7, "limit": 200}` |
| bench/11-show-133.json | bench | 2 after wreck | `{"cmd": "show", "id": 133, "limit": 200}` |
| root/11-show-22.json | root | 2 after wreck | `{"cmd": "show", "id": 22, "limit": 200}` |
| bench/12-space.json | bench | 2 after wreck | `{"cmd": "space"}` |
| root/12-space.json | root | 2 after wreck | `{"cmd": "space"}` |
| bench/13-held.json | bench | 2 after wreck | `{"cmd": "held"}` |
| root/13-held.json | root | 2 after wreck | `{"cmd": "held"}` |
| bench/14-back.exit | bench | go-back | exit code of sk |
| bench/14-back.json | bench | go-back | `{"cmd": "back", "mark": 157}` |
| bench/14-back.txt | bench | go-back | what the command line prints (stderr too) |
| root/14-back.exit | root | go-back | exit code of sk |
| root/14-back.json | root | go-back | `{"cmd": "back", "mark": 157}` |
| root/14-back.txt | root | go-back | what the command line prints (stderr too) |
| bench/15-status.json | bench | 3 after go-backs | `{"cmd": "status"}` |
| bench/15-status.txt | bench | 3 after go-backs | what the command line prints (stderr too) |
| root/15-status.json | root | 3 after go-backs | `{"cmd": "status"}` |
| root/15-status.txt | root | 3 after go-backs | what the command line prints (stderr too) |
| bench/16-list.json | bench | 3 after go-backs | `{"all": false, "cmd": "list", "limit": 30}` |
| bench/16-list.txt | bench | 3 after go-backs | what the command line prints (stderr too) |
| root/16-list.json | root | 3 after go-backs | `{"all": false, "cmd": "list", "limit": 30}` |
| root/16-list.txt | root | 3 after go-backs | what the command line prints (stderr too) |
| bench/17-refuse-dump.json | bench | refusal | `{"cmd": "dump", "limit": 3}` |
| bench/18-unknown-request.json | bench | refusal | `{"cmd": "frobnicate"}` |
| root/18-unknown-request.json | root | refusal | `{"cmd": "frobnicate"}` |
| bench/19-show-missing.exit | bench | refusal | exit code of sk |
| bench/19-show-missing.json | bench | refusal | `{"cmd": "show", "id": 99999999, "limit": 200}` |
| bench/19-show-missing.txt | bench | refusal | what the command line prints (stderr too) |
| root/19-show-missing.exit | root | refusal | exit code of sk |
| root/19-show-missing.json | root | refusal | `{"cmd": "show", "id": 99999999, "limit": 200}` |
| root/19-show-missing.txt | root | refusal | what the command line prints (stderr too) |

## Differs from ENGINE-API.md

Compared by key names and sample values, not line by line against the code. Nothing contradicts the document's shapes. These are gaps and surprises:

- `status.databases` holds keys the document says are not listed: `did`, `held_by_server`, `state`, `t`, and inside `held`: `mended`, `saved`, `aside_bytes`, `base_bytes`, `log_bytes`, `saved_bytes`, `since`. The document says the full list is not known. This is the full list as seen on this VM.
- `status.stats` keys seen: carried_over, events, flushes, gate_waits, leases, leases_taken, mod_settles, picture_bytes, pictures, scanned, state_bytes, state_ms, state_saves, trackers. The document names `held`, `lost`, `unprotected`, `gate_timeouts` as included. None of those four is present on a quiet engine. So treat all `stats` keys as optional.
- `status.low` is a list and was empty (no low disks). `unprotected`, `gaps`, `held` were empty lists.
- `who` on every group is `qemu-ga` with uid 0, even for changes bench made. The real program shows in `by` (`rm`, `bash`). This is how the sandbox runs commands (through the guest agent), not an engine fault. A window should not trust `who.uid` to mean the person. `who` never had `agent_markers` here.
- Group 122 and 150 include noise from the capture itself: a `.pyc` file for `cli.py` (a `rename` and `create`), written when `sk` first ran.
- Bench (non-root) `list` showed groups whose `who.uid` is 0. The narrowing works on lines, not on the group leader, so this is consistent with the document but looks odd.
- The `dump` refusal for bench has `denied:true` and a `say` that mentions "an AI helper running as you". Matches the document's shape; the exact wording is new to the document.
- Bench go-back: `ok:false` (the engine owner checked the file; the first draft of this line said true), restored 2 files, removed 1, `not_restored` held `/etc/sk-fx.conf` with `why: "this one needs sudo"`, plus a `say` ("1 of these need sudo..."). `sk` exit code 1. Root go-back to the same bookmark: `ok:true`, restored 3, removed 1, no `say`, exit 0. This matches section 3.5.
- Both go-back answers include `mark` (a new bookmark number), as the document says. The text always ends with "Bookmark saved: mNNN".
- `show` for an id that does not exist is `ok:false` with a `say`; the `sk` text is "There is nothing numbered N in the list." and exit 2. Matches.
- `show` entries only had keys `n, op, path, size, t, bs, to`. Matches the allowed set.
