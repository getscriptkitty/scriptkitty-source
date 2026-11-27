#!/usr/bin/env python3
"""ui/win_tray.py: the cat in the Windows notification area. One small process per signed-in user, pure ctypes
(user32, shell32, kernel32; no package to install). Started by ui/tray.py on Windows, which the installer
registers to run at every sign-in.

It does what ui/tray.py does on Linux:
  1. asks the engine every few seconds (ui/engine.py reads the service's folder for this user) and picks the
     cat's look (ui/cat.py);
  2. shows that look as a notification-area icon, with a tooltip: the look's title and its sentence;
  3. runs the window's local server (ui/server.py) so the window opens at once.
A double-click, or "Open ScriptKitty" in the menu, runs ui/window.py with pythonw. "Quit" removes the icon and
stops this process; the service keeps protecting.

The pictures are the same pixel-art SVGs the Linux tray uses (ui/web/looks/cat/cat-<look>-<16|32>-<dark|light>.svg).
Windows wants an icon, so each is drawn here, by script, into a PNG and wrapped into an .ico (an ICO file may hold
PNG images directly) in %LOCALAPPDATA%\\ScriptKitty\\icons, with a 16 and a 32 pixel picture in one file.

NOT TESTED ON WINDOWS. The parts that need no Windows (drawing the SVG, the .ico bytes, which picture for which
look, what a message does) are checked on a Pi by tests/win/check-win-tray.py against a fake of the API.
The ctypes signatures, the window class, the message loop and the menu were written from memory.
"""
import os
import re
import struct
import subprocess
import sys
import threading
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import cat            # noqa: E402

POLL = 3.0
CAT_DIR = os.path.join(HERE, "web", "looks", "cat")
SIZES = (16, 32)

# window messages and flags (winuser.h, shellapi.h)
WM_NULL, WM_DESTROY, WM_COMMAND, WM_USER = 0x0000, 0x0002, 0x0111, 0x0400
WM_LBUTTONUP, WM_LBUTTONDBLCLK, WM_RBUTTONUP, WM_CONTEXTMENU = 0x0202, 0x0203, 0x0205, 0x007B
WM_TRAY, WM_POLLED = WM_USER + 1, WM_USER + 2
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 0x1, 0x2, 0x4
ID_OPEN, ID_STATUS, ID_QUIT = 1, 2, 3


# ---------------------------------------------------------------- the picture: SVG pixel art -> PNG -> ICO

def parse_svg(text):
    """(width, height, [(rgb, polygons)]) from the cat's SVGs: <path fill="#RRGGBB" d="M x y h w v h h -w z ..."/>.
    Only the commands those files use (M, h, v, z) are read; anything else raises, so a new drawing that needs
    more is noticed instead of drawn wrong."""
    m = re.search(r'<svg[^>]*\bwidth="(\d+)"[^>]*\bheight="(\d+)"', text)
    if not m:
        raise ValueError("no width and height in the SVG")
    w, h = int(m.group(1)), int(m.group(2))
    paths = []
    for fill, d in re.findall(r'<path[^>]*\bfill="#([0-9A-Fa-f]{6})"[^>]*\bd="([^"]*)"', text):
        polys, cur, x, y = [], None, 0.0, 0.0
        for tok in re.findall(r'[A-Za-z]|-?\d+(?:\.\d+)?', d):
            if tok.isalpha():
                if tok not in "MhvzZ":
                    raise ValueError("the SVG uses the path command %r, which this does not draw" % tok)
                if tok in "zZ" and cur:
                    polys.append(cur)
                    cur = None
                cmd, need, got = tok, {"M": 2, "h": 1, "v": 1}.get(tok, 0), []
                continue
            got.append(float(tok))
            if len(got) == need:
                if cmd == "M":
                    x, y = got
                    cur = [(x, y)]
                elif cmd == "h":
                    x += got[0]
                    cur.append((x, y))
                else:
                    y += got[0]
                    cur.append((x, y))
                got = []
        if cur:
            polys.append(cur)
        paths.append((tuple(int(fill[i:i + 2], 16) for i in (0, 2, 4)), polys))
    return w, h, paths


def rasterise(w, h, paths):
    """RGBA rows. A pixel is a path's colour when its centre is inside one of the path's outlines (even-odd);
    later paths cover earlier ones, as in SVG. Straight edges only, so no antialiasing is needed."""
    px = [[(0, 0, 0, 0)] * w for _ in range(h)]
    for rgb, polys in paths:
        for j in range(h):
            yc = j + 0.5
            xs = []
            for poly in polys:
                n = len(poly)
                for i in range(n):
                    (x0, y0), (x1, y1) = poly[i], poly[(i + 1) % n]
                    if x0 == x1 and min(y0, y1) <= yc < max(y0, y1):
                        xs.append(x0)
            xs.sort()
            for a, b in zip(xs[0::2], xs[1::2]):
                for i in range(w):
                    if a <= i + 0.5 < b:
                        px[j][i] = rgb + (255,)
    return px


def png_bytes(px):
    h, w = len(px), len(px[0])

    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + b"".join(bytes(p) for p in row) for row in px)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def ico_bytes(images):
    """An ICO holding PNG images: [(width, height, png bytes)]. 6 byte header, then 16 bytes per image."""
    head = struct.pack("<HHH", 0, 1, len(images))
    off = 6 + 16 * len(images)
    entries, data = b"", b""
    for w, h, png in images:
        entries += struct.pack("<BBBBHHII", w % 256, h % 256, 0, 0, 1, 32, len(png), off + len(data))
        data += png
    return head + entries + data


def build_ico(look, kind, svg_dir=None):
    svg_dir = svg_dir or CAT_DIR
    images = []
    for n in SIZES:
        with open(os.path.join(svg_dir, "cat-%s-%d-%s.svg" % (look.replace("_", "-"), n, kind)), encoding="utf-8") as f:
            w, h, paths = parse_svg(f.read())
        images.append((w, h, png_bytes(rasterise(w, h, paths))))
    return ico_bytes(images)


def app_dir():
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    return os.path.join(base, "ScriptKitty")


def icon_file(look, kind, svg_dir=None, out_dir=None):
    """The .ico for this look, drawn on first use (and again when the drawing is newer)."""
    out_dir = out_dir or os.path.join(app_dir(), "icons")
    svg_dir = svg_dir or CAT_DIR
    dest = os.path.join(out_dir, "cat-%s-%s.ico" % (look.replace("_", "-"), kind))
    newest = max(os.path.getmtime(os.path.join(svg_dir, "cat-%s-%d-%s.svg" % (look.replace("_", "-"), n, kind))) for n in SIZES)
    if not os.path.exists(dest) or os.path.getmtime(dest) < newest:
        os.makedirs(out_dir, exist_ok=True)
        data = build_ico(look, kind, svg_dir)
        tmp = dest + ".new"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, dest)
    return dest


def bar_kind(read=None):
    """'dark' (the cat in light ink, for a dark taskbar) or 'light'. The taskbar follows SystemUsesLightTheme
    (0 = dark); when it cannot be read the answer is 'dark', as on Linux."""
    try:
        if read is None:
            import winreg

            def read():
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                    r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
                    return winreg.QueryValueEx(k, "SystemUsesLightTheme")[0]
        return "light" if read() else "dark"
    except (OSError, ImportError):
        return "dark"


# ---------------------------------------------------------------- what the cat says

def tooltip(state):
    """The notification-area tooltip: at most 127 characters, and one line."""
    text = "ScriptKitty: %s. %s" % (state["title"], state["sentence"]["text"])
    text = " ".join(text.split())
    return text if len(text) <= 127 else text[:124] + "..."


def menu_status(state):
    text = " ".join(("%s. %s" % (state["title"], state["sentence"]["text"])).split())
    return text if len(text) <= 100 else text[:97] + "..."


def pythonw():
    exe = sys.executable
    pw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    return pw if os.path.isfile(pw) else exe


def open_window(spawn=None):
    """Show the window. A separate process, so a stuck page can never stop the cat."""
    try:
        (spawn or subprocess.Popen)([pythonw(), os.path.join(HERE, "window.py")], stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True,
                                    cwd=os.path.expanduser("~"),     # not the install folder: it would be held open
                                    creationflags=0x00000008 | 0x00000200)      # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    except OSError:
        pass


# ---------------------------------------------------------------- the icon and what a message does

class Tray:
    """The logic, with every call into Windows going through `api` (the real one below, or a fake in the check)."""

    def __init__(self, api, kind="dark", opener=open_window):
        self.api, self.kind, self.opener = api, kind, opener
        self.state = cat.look(None, [], [], reach=False)
        self.state["sentence"] = {"text": "Asking ScriptKitty.", "from": []}
        self.hwnd = None
        self.icons = {}           # look -> icon handle

    def icon(self, look):
        if look not in self.icons:
            self.icons[look] = self.api.load_icon(icon_file(look, self.kind))
        return self.icons[look]

    def add(self):
        self.api.notify(NIM_ADD, self.hwnd, self.icon(self.state["look"]), tooltip(self.state))

    def refresh(self):
        self.api.notify(NIM_MODIFY, self.hwnd, self.icon(self.state["look"]), tooltip(self.state))

    def remove(self):
        self.api.notify(NIM_DELETE, self.hwnd, None, "")

    def on_message(self, msg, wparam, lparam):
        """Returns (handled, result)."""
        if msg == WM_TRAY:
            ev = lparam & 0xFFFF
            if ev in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):      # one click opens it; a double-click must not open it twice
                now = time.time()
                if now - getattr(self, '_opened_at', 0) > 1.5:
                    self._opened_at = now
                    self.opener()
            elif ev in (WM_RBUTTONUP, WM_CONTEXTMENU):
                cmd = self.api.popup(self.hwnd, [(ID_OPEN, "Open ScriptKitty", True), (ID_STATUS, menu_status(self.state), False),
                                                 None, (ID_QUIT, "Quit", True)])
                self.command(cmd)
            return True, 0
        if msg == WM_COMMAND:
            self.command(wparam & 0xFFFF)
            return True, 0
        if msg == WM_POLLED:
            self.refresh()
            return True, 0
        if msg == self.api.taskbar_created:        # explorer restarted: its tray is empty again
            self.add()
            return True, 0
        if msg == WM_DESTROY:
            self.remove()
            self.api.quit()
            return True, 0
        return False, 0

    def command(self, cmd):
        if cmd == ID_OPEN:
            self.opener()
        elif cmd == ID_QUIT:
            self.api.destroy(self.hwnd)

    def set_state(self, new):
        """Called from the poll thread: remember the look, ask the window thread to redraw."""
        self.state = new
        self.api.post(self.hwnd, WM_POLLED)


# ---------------------------------------------------------------- the real API (ctypes)

class RealApi:
    def __init__(self, tray_ref):
        import ctypes
        from ctypes import wintypes
        self.ct, self.wt = ctypes, wintypes
        self.tray = tray_ref
        u, s, k = (ctypes.WinDLL(n, use_last_error=True) for n in ("user32", "shell32", "kernel32"))
        self.u, self.s, self.k = u, s, k
        LRESULT = ctypes.c_ssize_t
        self.WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", self.WNDPROC), ("cbClsExtra", ctypes.c_int),
                        ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HANDLE), ("hIcon", wintypes.HANDLE),
                        ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HANDLE),
                        ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                        ("Data4", ctypes.c_ubyte * 8)]

        class NOTIFYICONDATAW(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT),
                        ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HANDLE),
                        ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD),
                        ("szInfo", wintypes.WCHAR * 256), ("uVersion", wintypes.UINT),
                        ("szInfoTitle", wintypes.WCHAR * 64), ("dwInfoFlags", wintypes.DWORD),
                        ("guidItem", GUID), ("hBalloonIcon", wintypes.HANDLE)]

        class MSG(ctypes.Structure):
            _fields_ = [("hwnd", wintypes.HWND), ("message", wintypes.UINT), ("wParam", wintypes.WPARAM),
                        ("lParam", wintypes.LPARAM), ("time", wintypes.DWORD), ("pt", wintypes.POINT)]

        self.WNDCLASSW, self.NID, self.MSG = WNDCLASSW, NOTIFYICONDATAW, MSG
        u.RegisterClassW.argtypes, u.RegisterClassW.restype = [ctypes.POINTER(WNDCLASSW)], wintypes.ATOM
        u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int,
                                      ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HANDLE,
                                      wintypes.HANDLE, wintypes.LPVOID]
        u.CreateWindowExW.restype = wintypes.HWND
        u.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.DefWindowProcW.restype = LRESULT
        u.GetMessageW.argtypes = [ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        u.GetMessageW.restype = ctypes.c_int
        u.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
        u.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
        u.DispatchMessageW.restype = LRESULT
        u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        u.PostMessageW.restype = wintypes.BOOL
        u.PostQuitMessage.argtypes = [ctypes.c_int]
        u.DestroyWindow.argtypes = [wintypes.HWND]
        u.RegisterWindowMessageW.argtypes, u.RegisterWindowMessageW.restype = [wintypes.LPCWSTR], wintypes.UINT
        u.LoadImageW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        u.LoadImageW.restype = wintypes.HANDLE
        u.GetSystemMetrics.argtypes, u.GetSystemMetrics.restype = [ctypes.c_int], ctypes.c_int
        u.CreatePopupMenu.restype = wintypes.HANDLE
        u.AppendMenuW.argtypes = [wintypes.HANDLE, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
        u.AppendMenuW.restype = wintypes.BOOL
        u.TrackPopupMenu.argtypes = [wintypes.HANDLE, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                     wintypes.HWND, wintypes.LPVOID]
        u.TrackPopupMenu.restype = wintypes.BOOL
        u.DestroyMenu.argtypes = [wintypes.HANDLE]
        u.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        u.SetForegroundWindow.argtypes = [wintypes.HWND]
        u.DestroyIcon.argtypes = [wintypes.HANDLE]
        s.Shell_NotifyIconW.argtypes, s.Shell_NotifyIconW.restype = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)], wintypes.BOOL
        k.GetModuleHandleW.argtypes, k.GetModuleHandleW.restype = [wintypes.LPCWSTR], wintypes.HANDLE
        k.CreateMutexW.argtypes, k.CreateMutexW.restype = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR], wintypes.HANDLE
        self.taskbar_created = u.RegisterWindowMessageW("TaskbarCreated")
        self.proc = self.WNDPROC(self._wndproc)       # kept: Windows holds only a pointer to it

    def single_instance(self):
        self.k.CreateMutexW(None, False, "Local\\ScriptKittyTray")
        return self.ct.get_last_error() != 183        # ERROR_ALREADY_EXISTS

    def _wndproc(self, hwnd, msg, wparam, lparam):
        handled, result = self.tray.on_message(msg, wparam, lparam)
        return result if handled else self.u.DefWindowProcW(hwnd, msg, wparam, lparam)

    def create_window(self):
        inst = self.k.GetModuleHandleW(None)
        wc = self.WNDCLASSW()
        wc.lpfnWndProc, wc.hInstance, wc.lpszClassName = self.proc, inst, "ScriptKittyTray"
        if not self.u.RegisterClassW(self.ct.byref(wc)):
            raise OSError("RegisterClassW failed (%d)" % self.ct.get_last_error())
        hwnd = self.u.CreateWindowExW(0, "ScriptKittyTray", "ScriptKitty", 0, 0, 0, 0, 0,
                                      self.wt.HWND(-3), None, inst, None)       # HWND_MESSAGE: no window to see
        if not hwnd:
            raise OSError("CreateWindowExW failed (%d)" % self.ct.get_last_error())
        return hwnd

    def load_icon(self, path):
        cx, cy = self.u.GetSystemMetrics(49), self.u.GetSystemMetrics(50)       # SM_CXSMICON, SM_CYSMICON
        h = self.u.LoadImageW(None, path, 1, cx, cy, 0x10)                      # IMAGE_ICON, LR_LOADFROMFILE
        if not h:
            raise OSError("LoadImageW could not load %s (%d)" % (path, self.ct.get_last_error()))
        return h

    def notify(self, op, hwnd, icon, tip):
        nid = self.NID()
        nid.cbSize = self.ct.sizeof(self.NID)
        nid.hWnd, nid.uID = hwnd, 1
        if op != NIM_DELETE:
            nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            nid.uCallbackMessage, nid.hIcon, nid.szTip = WM_TRAY, icon, tip[:127]
        return self.s.Shell_NotifyIconW(op, self.ct.byref(nid))

    def popup(self, hwnd, items):
        menu = self.u.CreatePopupMenu()
        for it in items:
            if it is None:
                self.u.AppendMenuW(menu, 0x800, 0, None)                         # MF_SEPARATOR
            else:
                ident, label, enabled = it
                self.u.AppendMenuW(menu, 0x0 if enabled else 0x1, ident, label)  # MF_STRING / MF_GRAYED
        pt = self.wt.POINT()
        self.u.GetCursorPos(self.ct.byref(pt))
        self.u.SetForegroundWindow(hwnd)                  # without it the menu does not close on a click elsewhere
        # TPM_RIGHTBUTTON | TPM_BOTTOMALIGN | TPM_RETURNCMD: the chosen id comes back, no WM_COMMAND
        cmd = self.u.TrackPopupMenu(menu, 0x0002 | 0x0020 | 0x0100, pt.x, pt.y, 0, hwnd, None)
        self.u.PostMessageW(hwnd, WM_NULL, 0, 0)
        self.u.DestroyMenu(menu)
        return int(cmd)

    def post(self, hwnd, msg):
        self.u.PostMessageW(hwnd, msg, 0, 0)

    def destroy(self, hwnd):
        self.u.DestroyWindow(hwnd)

    def quit(self):
        self.u.PostQuitMessage(0)

    def loop(self):
        msg = self.MSG()
        while self.u.GetMessageW(self.ct.byref(msg), None, 0, 0) > 0:
            self.u.TranslateMessage(self.ct.byref(msg))
            self.u.DispatchMessageW(self.ct.byref(msg))


def poll_forever(tray, stop):
    import tray as linux_tray                      # ui/tray.py: read_look() is plain Python, no desktop needed
    import server
    while not stop.is_set():
        try:
            new = linux_tray.read_look(server.WATCHING_SECONDS)
        except Exception:                          # the cat must not die of one bad answer
            new = cat.look(None, [], [], reach=False)
        if new["look"] != tray.state["look"] or new["sentence"]["text"] != tray.state["sentence"]["text"]:
            tray.set_state(new)
        stop.wait(POLL)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if "--look" in argv:
        import json
        import tray as linux_tray
        print(json.dumps(linux_tray.read_look()))
        return 0
    if os.name != "nt":
        print("This is the Windows tray. On this system run ui/tray.py.", file=sys.stderr)
        return 1
    tray = Tray(None, bar_kind())
    api = RealApi(tray)
    tray.api = api
    if not api.single_instance():
        return 0                                   # the cat is already in the tray
    try:
        import tray as linux_tray
        linux_tray.start_server()                  # the window's server lives here, so the window opens at once
    except Exception:
        pass
    tray.hwnd = api.create_window()
    tray.add()
    stop = threading.Event()
    threading.Thread(target=poll_forever, args=(tray, stop), daemon=True).start()
    api.loop()
    stop.set()
    try:
        import server
        os.unlink(server.url_file())
    except OSError:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
