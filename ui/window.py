#!/usr/bin/env python3
"""ui/window.py: the one window. A thin shell around the local page.

It shows the page that ui/server.py serves. If the cat (ui/tray.py) is running, its server is
used; if not (a desktop with no tray, or the cat was hidden), this process serves the page itself
for as long as the window is open.

On Windows the page opens as an app window of Microsoft Edge (msedge --app), which every Windows 10 and 11 has;
on macOS as a Chrome app window when Chrome is installed, else in the default browser. Same page, same server.

On Linux the shell is WebKitGTK from the distribution's own packages (python3-gi, gir1.2-gtk-3.0,
gir1.2-webkit2-4.1 or -4.0). Where those are missing the page opens in the user's own browser
instead: same page, same server.
"""

import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import server         # noqa: E402

APP_ID = "scriptkitty.Window"


def running_url():
    """The address of a window server that is already running for this user, or None."""
    try:
        with open(server.url_file(), encoding="utf-8") as f:
            url = f.read().strip()
    except OSError:
        return None
    if not url.startswith("http://127.0.0.1:"):
        return None
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url + "api/state", timeout=5) as r:
            json.loads(r.read(1 << 22))
    except (OSError, ValueError, urllib.error.URLError):
        return None
    return url


OWN_APP = []          # the App of the server this process started, when it did (window_idle reads it)


def own_server():
    httpd, app, url = server.serve()
    OWN_APP[:] = [app]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, url


def edge_path():
    """msedge.exe under Program Files (x86) or Program Files, or None."""
    for var in ("ProgramFiles(x86)", "ProgramFiles"):
        base = os.environ.get(var)
        if base:
            p = os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe")
            if os.path.isfile(p):
                return p
    return None


# The window's own Edge profile folder, under %LOCALAPPDATA%\ScriptKitty (run 9 finding 95). With a profile of its own the
# window is an Edge of its own: the person's browser never joins it, and the uninstall can close exactly this one, found by
# this folder on its command line (packaging/install-win.ps1, Close-SkWindow), never another Edge window.
EDGE_PROFILE = "edge-window"


def edge_profile():
    return os.path.join(server.app_dir(), EDGE_PROFILE)


def neutral_dir():
    """A working folder outside the install folder. A process's working folder is held open by Windows, so a window
    started in C:\\Program Files\\ScriptKitty\\ui (the Start menu link's own) kept the uninstall from removing it."""
    d = server.app_dir() if sys.platform in ("win32", "darwin") else os.path.expanduser("~")
    try:
        os.makedirs(d, exist_ok=True)
        return d
    except OSError:
        return os.path.expanduser("~")


def app_window_command(url, platform=None, edge=None, chrome=None, profile=None):
    """The command that opens the page as an app window, or None when the platform has no such way and the
    default browser should be used. Windows: Edge's --app, in its own profile folder (edge_profile). macOS: Chrome's
    --app through `open`, else `open`."""
    platform = platform or sys.platform
    if platform == "win32":
        edge = edge if edge is not None else edge_path()
        if not edge:
            return None
        return [edge, "--user-data-dir=" + (profile or edge_profile()), "--no-first-run", "--app=" + url]
    if platform == "darwin":
        chrome = chrome if chrome is not None else os.path.isdir("/Applications/Google Chrome.app")
        return ["open", "-na", "Google Chrome", "--args", "--no-first-run", "--no-default-browser-check", "--app=" + url] if chrome else ["open", url]
    return None


def window_idle():
    """Seconds since the page last asked this process's own server for anything (0 when there is none)."""
    return time.time() - OWN_APP[0].last_seen if OWN_APP else 0.0


def main_app_window(argv=None):
    """Windows and macOS: start the server (or use the cat's), open the app window, and, when this process
    is the server, stay while the page is still asking (it asks every couple of seconds while it is open)."""
    here = neutral_dir()
    try:
        os.chdir(here)              # never hold the install folder open (run 9 finding 95)
    except OSError:
        pass
    url = running_url()
    httpd = None
    if not url:
        httpd, url = own_server()
    cmd = app_window_command(url)
    opened = False
    if cmd:
        kw = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=here)
        if sys.platform == "win32":
            kw["creationflags"] = 0x00000008 | 0x00000200      # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        try:
            subprocess.Popen(cmd, **kw)
            opened = True
        except OSError:
            opened = False
    if not opened:
        import webbrowser
        opened = bool(webbrowser.open(url))
    if not opened:
        print("No browser could be opened here. ScriptKitty keeps protecting.", file=sys.stderr)
        return 1
    if httpd:
        time.sleep(30)                  # a browser takes a while to show the first page
        try:
            while window_idle() < 300:
                time.sleep(5)
        except KeyboardInterrupt:
            pass
        try:
            os.unlink(server.url_file())
        except OSError:
            pass
    return 0


def open_in_browser(url):
    """The fallback: the user's own browser. The address holds the secret, so it is not put on a
    command line: the browser is given a small file only the user can read, which leads on."""
    import webbrowser
    path = os.path.join(server.run_dir(), "open.html")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write('<!doctype html><meta charset="utf-8"><title>ScriptKitty</title>'
                '<p>Opening the ScriptKitty window.</p><script>location.replace(%s)</script>' % json.dumps(url))
    return webbrowser.open("file://" + path)


def webkit():
    """(Gtk, Gio, WebKit2) or None when the packages are not there or no display is."""
    try:
        import gi
        gi.require_version("Gtk", "3.0")
        try:
            gi.require_version("WebKit2", "4.1")
        except ValueError:
            gi.require_version("WebKit2", "4.0")
        from gi.repository import Gtk, Gio, WebKit2
    except (ImportError, ValueError):
        return None
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return None
    return Gtk, Gio, WebKit2


def main(argv=None):
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        print("Open the window as yourself, not as root.", file=sys.stderr)
        return 2
    if sys.platform in ("win32", "darwin"):
        return main_app_window(argv)
    # The drawing stack under the page keeps compiled shaders in ~/.cache unless told not to: 154 files
    # in the first minute, each recorded by the engine as a change made on the machine, so the room
    # showed the window's own traces (seen in the sandbox on 2026-11-12, Mesa). Nothing of the window
    # is kept on disk.
    for key, value in (("MESA_SHADER_CACHE_DISABLE", "true"), ("MESA_GLSL_CACHE_DISABLE", "true"),
                       ("__GL_SHADER_DISK_CACHE", "0")):
        os.environ.setdefault(key, value)
    kit = webkit()
    url = running_url()
    httpd = None
    if kit is None:
        if not url:
            httpd, url = own_server()
        if not open_in_browser(url):
            print("No browser could be opened here. ScriptKitty keeps protecting; use: sk", file=sys.stderr)
            return 1
        if httpd:                       # we are the server: stay until the user is done (Ctrl-C)
            print("The window is open in your browser. Leave this running while you use it.", flush=True)
            try:
                threading.Event().wait()
            except KeyboardInterrupt:
                pass
        return 0
    Gtk, Gio, WebKit2 = kit
    state = {"url": url, "httpd": None, "win": None}

    def activate(app):
        if state["win"]:                # a second launch shows the window that is already open
            state["win"].present()
            return
        if not state["url"]:
            state["httpd"], state["url"] = own_server()
        base = state["url"]
        win = Gtk.ApplicationWindow(application=app, title="ScriptKitty")
        win.set_default_size(960, 720)
        # Nothing of the page is kept on disk. A cache under ~/.cache would be a change on the
        # machine made by the window itself: the engine recorded it as one and the cat stayed awake
        # for as long as the window was open (seen in the sandbox on 2026-11-12).
        try:
            view = WebKit2.WebView.new_with_context(WebKit2.WebContext.new_ephemeral())
        except (AttributeError, TypeError):
            view = WebKit2.WebView()
        s = view.get_settings()
        s.set_enable_developer_extras(False)
        s.set_enable_java(False) if hasattr(s, "set_enable_java") else None
        s.set_javascript_can_open_windows_automatically(False)

        def decide(v, decision, kind):
            # the window shows its own page and goes nowhere else
            if kind in (WebKit2.PolicyDecisionType.NAVIGATION_ACTION, WebKit2.PolicyDecisionType.NEW_WINDOW_ACTION):
                uri = decision.get_navigation_action().get_request().get_uri() or ""
                if not uri.startswith(base):
                    decision.ignore()
                    return True
            return False

        view.connect("decide-policy", decide)
        view.connect("context-menu", lambda *a: True)
        win.add(view)
        view.load_uri(base)
        win.show_all()
        state["win"] = win

    app = Gtk.Application(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)
    app.connect("activate", activate)
    code = app.run([sys.argv[0]])
    if state["httpd"]:
        try:
            os.unlink(server.url_file())
        except OSError:
            pass
    return code


if __name__ == "__main__":
    sys.exit(main())
