# ScriptKitty installer for macOS (.pkg)

Build (on the Pi; needs `xar` and `cpio`, plus git, make and g++ the first time, for `mkbom`):
`bash packaging/mac-pkg/build.sh` -> `dist/ScriptKitty-<version>.pkg` (about 50 MB, unsigned: a Developer ID is a purchase).
Version: `0.2.<commit count>`, as the Windows build (`--version X.Y.Z` to choose).
The two pinned macOS Pythons (python-build-standalone, Apple silicon and Intel) are read from `install-mac.sh` (version and SHA256: one
place), downloaded once into `~/.cache/scriptkitty-build` (outside git) and checked against that SHA256 on every build.
`mkbom` (bomutils, pinned commit) is built into the same cache the first time. Neither the .pkg nor the cache is in git.

## What is inside

A flat package: `Distribution` + `component.pkg/{PackageInfo, Bom, Payload, Scripts}`, identifier `com.scriptkitty.mac.pkg`,
install location `/`, macOS 11 or later, Apple silicon and Intel.
The Payload (gzip cpio, odc) holds one folder, `/Library/Application Support/ScriptKitty-pkg`: `install-mac.sh` (the very script the one-line
install serves), `mac.py`, `ui/` and both Python tarballs. `postinstall` runs that `install-mac.sh` from the folder: it uses the files
next to it (no download), puts everything where the one-line install puts it, writes and loads the service and the cat's LaunchAgent,
then `postinstall` removes the folder. Its output is in `/var/log/scriptkitty-pkg.log`. Under Installer the Full Disk Access pane is not
opened during the install (it would cover Installer's last page, row m5): a launchd job of the person at the screen (`fda-pane.sh`) opens it
once Installer has quit, at most 30 minutes later; its log is `/private/tmp/scriptkitty-fda-pane.log`. `preinstall` only refuses a Mac older than macOS 11.

The one-line form is unchanged: `curl -fsSL <url>/install-mac.sh | sudo bash`.

## Python

The Mac needs no Python of its own: the package brings CPython 3.13 (universal in effect: both processors' builds are inside,
`install-mac.sh` picks the right one) into `/Library/Application Support/ScriptKitty/python`. `/usr/bin/python3` on a Mac is a stub that
opens the Command Line Tools install dialog and is never used.

## Opening an unsigned package

macOS refuses to open a package from an unidentified developer on a double-click. Once, per file:

macOS 15 (Sequoia): double-click the .pkg; the "can't be opened" box appears, press Done. Open System Settings > Privacy & Security,
scroll to Security, press "Open Anyway" next to "ScriptKitty-<version>.pkg", type your password, press "Open Anyway" again.
(Right-click > Open no longer bypasses it on macOS 15.)

macOS 14 (Sonoma): right-click (or Control-click) the .pkg > Open > Open in the box. If there is no Open button, do as on macOS 15:
Privacy & Security > "Open Anyway".

A file downloaded in a browser carries a quarantine mark; from Terminal `xattr -d com.apple.quarantine ScriptKitty-<version>.pkg`
removes it. Or skip the package and use the one-line install, which Gatekeeper does not look at.

After the install: System Settings > Privacy & Security > Full Disk Access, add `/Library/Application Support/ScriptKitty/ScriptKitty` (ScriptKitty's own launcher, row x13; it shows as ScriptKitty),
then `sudo sk restart`. Without it nothing in Documents, Desktop, Downloads or iCloud Drive is kept.

## Remove

`sudo sk uninstall` (it is installed with the program: `/Library/Application Support/ScriptKitty/uninstall.sh`, which also forgets the
package receipt). The diary in `/var/db/scriptkitty` and the kept old versions in `/System/Volumes/Data/.scriptkitty` stay, on purpose.

## Check on the Pi

`tests/install/check-mac-pkg-extra.sh` builds the package and opens it on Linux. Not run on a Mac by its author.
Unproven until it runs on a real one: that Installer.app accepts the unsigned bomutils-made package, that Gatekeeper's steps are as written
above, that `postinstall` runs with the PATH Installer gives it, that the service and the cat start, and the Full Disk Access step.
