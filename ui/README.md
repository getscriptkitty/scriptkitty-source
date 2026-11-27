# ui/: the window, the cat and the plain words

Piece W of the full build. Nothing here is called working: only `exam/VERDICT.md` says that.
This folder talks to the engine only through its socket (`ENGINE-API.md`); it holds no engine code.

## The page the window opens: the room (since 2026-11-12)

By the owner's word ("replace the dashboard look entirely") the window opens `web/room.html`: one canvas of
drawn pixels, a room with a cat in it. The old page (a timeline with buttons) left the tree and is in git
history only (last at commit 61c2048). Everything below this section that speaks of "the page" lines, chips,
Files, Go back or fonts describes that old page and the server requests it used. The server still answers
those requests; the room does not send them.

What the room is made of: `room/draw.py` draws every pixel from one palette of 24 colours, `room/export.py`
writes `web/room/` (the room at each hour in two shapes, `room.json`, `icon.png`), `web/room.js` shows it at a
whole-number scale. `moments.py` holds the rule for what counts as a moment and how big it is, with the
provisional number in it.

| the person does | the room asks its server | the server sends the engine |
|---|---|---|
| looks at the room (every 2 s) | `GET api/room` | `status`, `list` (`all` true, `since` 24 hours ago, `limit` 2000): reads only |
| taps the plant or the books lying on the floor | `POST api/undo {"id": N}` | `undo` (`id`) |
| rolls the ball of wool along the thread, opens the drawer | nothing | nothing |

What the room says: at a big delete, how many files and folders, and which thing to tap; after the tap, that
they are back, or that only part came back, or the engine's own refusal; at small changes, how many. No sizes,
timings or paths.

What the old page did and the room does not do yet (measured by reading `room.js`, 2026-11-12):

- ~~undo of a small change~~ (2026-11-14: the cat's notebook, `notes.html`, has Undo on every line, Go back to before this
  with its preview, Take it back, and the cloud lines read-only with the engine's administrator words; the room offers
  "Go back to here" on a rolled thread and a notebook button in its top corner);
- more than two big deletes not undone in one moment (the third waits until one of the two is put back);
- "Files": which files a change touched, and where;
- ~~go back to a time, with its preview, and taking a go-back back~~ (room: the sign on the rolled thread; notebook: each line);
- what is being held (the `holding` look) and letting it through or not;
- the standing lines: what ScriptKitty does not keep, databases, the one command when it is not keeping old versions
  (the room shows the headline sentence only);
- a partly undone change shown with what did not come back and the command for it (the room says
  "Only part of it came back." and no more);
- something that could not be saved (`lost`): the model's line says so, the room still offers the tap.

Run once in the sandbox VM (114, Debian 13, WebKitGTK 4.1 on a virtual display, the real engine, user bench),
on 2026-11-12 at 17:12: a script deleted the contents of a small folder (4 files, 2 folders); the room showed the
plant on the floor and the line; one tap rolled the ball to that moment, a second tap put them back; the engine's
own list then said "undone" and the six things were there again (one file's words read back). Found there and
mended: WebKitGTK smoothed the stretched canvas (3,533 colours on the screen; after the mend 22), and the
drawing stack wrote 154 shader-cache files under `~/.cache` that the engine recorded as changes (after the mend
0 new files in the home in 40 seconds). Pictures: `shots/room-vm114-*.png` (not in git). Not run: the upright
shape in the shell, a real finger, a real phone, a real login session, two deletes at one moment on the real engine.

Checks of my own (not grades): `python3 ui/dev/room_smoke.py` (7 checks) and `python3 ui/check_offline.py`.
`python3 ui/dev/room_demo.py --record FILE` makes a labelled recording from the fixtures.

## words.py: the engine's answers in plain words, by script

No model, no network, no clock unless given one. Input is the JSON the engine answered; output is the
JSON the window shows. Every sentence is `{"text": ..., "from": [...]}`; `from` names the fields of the
answer it was built from.

    python3 ui/words.py window --status status.json --list list.json [--held held.json] [--now EPOCH] [--down] [--no-fold]
    python3 ui/words.py line   --group group.json [--now EPOCH]
    python3 ui/words.py report --reply reply.json [--kind undo|back] [--before-mark N]
    python3 ui/words.py show   --reply show.json

Each file holds one engine answer as `sk ... --json` prints it (`-` reads standard input). `--list` wants the
answer to `list` with `all` true: with `all` false the engine leaves out the smaller changes.

What comes out of `window`:

- `sentence`: the one sentence, with `tone` (alarm, wait, look, calm).
- `cat`: `look` is one of `asleep`, `watching`, `holding`, `not_protecting`, with the sentence that says why.
- `timeline`: newest first. A row is a `line` (major) or a `fold` of minor lines. Every line has `undo`:
  `{"can": true, "request": {"cmd": "undo", "id": N}}`, the same request `sk undo N` sends.
  Each line says what happened first (`sentence`), then who did it (`by`). Undo is on every line at all times.
  A click or Enter on a line opens it and shows who did it, the command, the small print and the Files button;
  another click closes it. All lines are closed when the window opens. Opening a line never undoes anything.
- `level` is `major` when `why_major` is not empty: the line removed or changed a file (`counts.delete`,
  `counts.rmdir`, `counts.change`), could not save something (`lost`), touched a service, container or volume
  the engine calls destructive (`kinds`, or `what`/`also` on an engine that has no `kinds`), or is a put-back
  of ours (`by_sk`). Everything else is `minor`.
- `notices`, `held`, `settings`: from `status` and `held`.

What comes out of `report` (the reply of `undo` or `back`): `outcome` is `all_back`, `back_with_notes`,
`partly`, `nothing` or `refused`. `looks_complete` is true for `all_back` only. A reply with anything in
`not_restored` is `partly`. A reply with `left` (what the go-back left alone), with `say`, or with any key
this file does not know is `back_with_notes`, and each of those is shown as the engine gave it.

Time words ("2 min ago", "14:32") depend on `--now` and on the machine's time zone.

## The rules a checker needs, written down

**Rounding and time words** (for W1). Sizes: under 1,000 bytes as `N B`; above that in steps of 1,000 (KB, MB,
GB, TB), one decimal below 100 of the unit and none from 100 up (`hsize`, the same rule as `sk`). Counts are
whole numbers with a comma every three digits. A time is "just now" under 10 seconds, "N s ago" under a minute,
"N min ago" under an hour (whole minutes, rounded down), then a clock time `HH:MM` in the machine's own time
zone, with "yesterday" or the date in front when it is not today. A line's time is the group's `t1`. The
number each line is built from is its `id`: the engine's group number, the one `sk show` and `sk undo` take.

**Text from the engine is shown as its characters.** A path, a program name and the engine's own sentences
(`say`, `steps`, `why`, `what`, `also`, `left[].say`) are put into the sentence unchanged: nothing is cut,
joined or tidied. The page puts every string on screen as text, never as markup.

**The cat's look**, first match wins:

1. `not_protecting`: no answer from the socket; or `status.watching` is false (also while `scanning`); or
   `status.databases.gap` is set; or `status.not_kept` has an entry of kind `disk`, `volume` or `asked`.
   Other kinds (the default left-out places, the system's own memory disks) do not move the cat; they are
   listed in the window under "What ScriptKitty does not keep".
2. `holding`: `held` has an item that was not let through.
3. `watching`: `status.backlog` is not empty, or the newest group's `t1` is at most 60 seconds old.
4. `asleep`: none of the above.

The tray item says it over D-Bus: `IconName` is `scriptkitty-asleep`, `scriptkitty-watching`,
`scriptkitty-holding` or `scriptkitty-not-protecting` (four different pictures, in `web/looks/tray/dark/` for a dark bar and `web/looks/tray/light/` for a light one; `IconThemePath` names the folder in use), and
`ToolTip` holds the look's title and sentence. `python3 ui/tray.py --look` prints the same without a desktop.

**How fast the cat notices**: the tray asks the engine every 2 seconds and the page every 2 seconds.
Stated bound: a changed state shows within 5 seconds of the moment
the engine's own answer changes. "Keeping" then lasts 60 seconds after the last change, by rule 3.

**Every request the window can send to the engine** (for G8), and what sends it:

| the person does | the page asks its server | the server sends the engine |
|---|---|---|
| looks at the window (every 2 s) | `GET api/state` | `status`, `list` (`all` true, `limit` 200), `held` |
| Files (on a line) | `GET api/show?id=N` | `show` (`id`, `limit` 200) |
| Undo on a line | `POST api/undo {"id": N}` | `undo` (`id`) |
| picks a chip and presses Go back | `POST api/back {"ago": S}` or `{"t": EPOCH}` or `{"mark": N}`, optional `"only": "/path"` | `mark`, then `back` (`t` or `mark`, `only`) |
| picks a chip, a time or a folder | `POST api/preview {"ago": S}` or `{"t": EPOCH}`, optional `"only": "/path"` | `status`, then `back` with `dry` true when status says `dry_back` (the engine plans the go-back and writes nothing); an older service: `list` (`all` true, `limit` 2000, `since`), reads only |
| the cat (every 2 s) | none | `status`, `list` (`all`, `limit` 5, `since`), `held` |

Things only root may do never go over the socket from here. The server runs `pkexec /usr/local/bin/sk ...`,
so the system's password prompt decides each time: `sk release N` and `sk free PATH`. The page asks for
them with `POST api/admin {"do": "release", "id": N}` and `{"do": "free", "path": "/..."}`. Any other `do`
is refused as an unknown action.

The go-back part of the page is a row of chips (10 min, 30 min, 1 hour, 3 hours ago, or Pick a time).
A chip asks for the preview at once. `api/preview` answers with `preview.at`, the clock time the go-back
would return to, and the confirm button says "Go back to " and that time.

Every address starts with `http://127.0.0.1:PORT/s/SECRET/`; the whole address is in the file
`$XDG_RUNTIME_DIR/scriptkitty-window/url` (mode 0600). A `POST` needs the headers
`Content-Type: application/json` and `X-SK-Window: 1`. Adding `"raw": true` to an undo or go-back, or `?raw=1`
to `api/state`, puts the engine's own answers beside the words, so both can be compared in one read.

When ScriptKitty is not keeping old versions, the page shows one sentence of why (`fix.why`) and, when there is something to type,
the one command in mono (`fix.command`) with a Copy button. The page itself never starts the service.
There is a command in one case only: no answer from the service for a minute and 3 asks in a row (`words.no_reach`, `cat.DOWN_ESCALATE`). One ask
without an answer is a pause (tone `wait`, "Can't reach ScriptKitty's service right now; trying again.", nothing to type): the window
calls the service down when its view is 30 s old, and a shadow copy or a go-back can take that long. The command fits the machine
(`words.restart_fix`): `sudo systemctl start scriptkitty` on Linux, `Start-ScheduledTask -TaskName ScriptKitty` in an administrator
PowerShell (or restart the computer) on Windows, `sudo launchctl kickstart -k system/com.scriptkitty.mac` on macOS. The first answer
afterwards clears it. On Windows the service no longer looks stopped while it is busy: a heartbeat thread keeps `view.json` fresh and
sets `status.busy = {what, since}` during a shadow copy, a go-back, a big batch, a scan or the pruning of old copies, and the window says
"Taking a snapshot; one moment." / "I'm busy putting things back; one moment." (tone `wait`, `words.busy_sentence`). The heartbeat speaks
for the loop only while the loop stamps its progress (limits in `skd/win.py` `BEAT_LIMITS`, 10 minutes for a go-back), so a hung step still
ages the view out and shows as down. When the engine
answers with `watching` false it is starting (with or without `scanning`), and the page says that it finishes by itself.

Fonts: none ship now. The room's letters are drawn in `room/draw.py` (see `ui/licences/README.txt`).

## What is not there, and what was not run

- Database changes have no line: the engine's `list` does not hold them yet. The window says so in one
  standing line wherever a database is looked after.
- The go-back preview is the engine's dry run of that go-back (row 13, 22 Nov): it says what each place will hold and what will not come back, and only that. It cannot foresee a change made between the preview and the press, or a write that fails once begun; it says so. Against a service from before the dry run it falls back to counting what the diary recorded, and says that count is not a promise. Pi checks: `tests/win/check-win-dry-run.py`, `tests/mac/check-mac-dry-run.py`; not run on a real Windows or Mac.
- The tray (`tray.py`), the window shell (`window.py`) and the install hook were each run once, on 2026-11-12, in the
  sandbox VM (Debian 13, an Xfce panel on a virtual display, the real engine). Seen there: the four looks over D-Bus and
  drawn on the panel, the menu, the window opened from the cat, a second open handed to the first window, the password
  path with no prompt available (it gives the terminal command), install and uninstall of the two desktop files.
  Not run: a real login session (autostart), GNOME, KDE, Wayland, a light bar, a real password prompt.
- The bar's pictures are SVG. A desktop with no SVG loader for GTK (the package librsvg2-common) shows no cat; every
  full desktop has it, a bare install does not (seen in the sandbox).
- On Xfce's default panel, which is dark while the theme is light, the cat picks the drawings made for a light bar.
  They still read there (seen in the sandbox). Picking by the panel's own setting is not built.
- Stock GNOME shows tray items only with an extension (from general knowledge, not checked). There the window is
  in the application menu as ScriptKitty.

## Later (not in this version)

- A model for wording.
- Settings in the window. How long copies are kept and which folders are kept are set in a terminal
  with `sk keep` and `sk protect` for now.
- Window preferences. For now the window asks every 2 seconds, shows the last 200 changes, calls a change
  "happening now" for 60 seconds and folds the smaller changes.
- "What takes room".
- A light theme.

## The platform's own churn is quiet (2026-11-14)

`moments.QUIET` is one table of what the system does to its own files (Windows' AppData Temp, Microsoft, Packages,
ScriptKitty, Roaming Microsoft, browser profiles and caches, `*.tmp`, `~$` files, Thumbs.db, desktop.ini; `~/.cache`, the
trash, browser profiles on Linux; Library/Caches, `.DS_Store` on macOS). A change whose every listed path is in it is
never a moment, never big, never tips the plant or the books, never wakes the cat, and does not count in the headline or
in "could not be saved". The notebook shows it last, as one line that opens ("Windows tidied 214 of its own files in
AppData"). The engine lists only a few paths of a big change; when it lists fewer than the change holds, the change is
quiet only if the folder it names is quiet too, so a big delete that merely starts among cache files is still the person's.
Checks: `ui/dev/room_smoke.py` i, p and `tests/win/check-win-ui.py` (each with a control that can fail).
