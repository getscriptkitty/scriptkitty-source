#!/usr/bin/env python3
"""ui/tray.py: the cat in the tray. One small process per logged-in user.

It does three things:
  1. asks the engine every few seconds and picks the cat's look (ui/cat.py);
  2. shows that look as a tray item over D-Bus (the StatusNotifierItem interface that KDE, XFCE,
     Cinnamon, MATE, LXQt and others show; stock GNOME shows such items only with an extension);
  3. runs the window's local server (ui/server.py) so the window opens at once.

It protects nothing itself. With this process gone, the service keeps protecting and `sk` works.
A click opens the window (ui/window.py). On a desktop that shows no tray items the window is still
in the application menu.

The look can be read over D-Bus from the item itself: IconName is "scriptkitty-<look>" and ToolTip
holds the look's title and its sentence. How fast it notices: it asks every POLL seconds (2), so a
changed state shows at most POLL + the engine's answer time later (stated bound: 5 seconds).
"""

import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import cat            # noqa: E402
import engine         # noqa: E402

POLL = 2.0
LOOKS_DIR = os.path.join(HERE, "web", "looks", "tray")


def bar_kind():
    """'dark' or 'light': which drawing of the cat suits this desktop's bar. 'dark' is the cat in
    light ink for a dark bar. GNOME's top bar is dark whatever the theme; elsewhere the desktop's
    own colour setting decides, and with no setting to read it is 'dark'. (Written from general
    knowledge of these desktops; see README, "not run".)"""
    desk = (os.environ.get("XDG_CURRENT_DESKTOP") or "").lower()
    if "gnome" in desk or "unity" in desk:
        return "dark"
    try:
        from gi.repository import Gio
        src = Gio.SettingsSchemaSource.get_default()
        schema = src.lookup("org.gnome.desktop.interface", True) if src else None
        if schema:
            st = Gio.Settings.new("org.gnome.desktop.interface")
            if schema.has_key("color-scheme") and st.get_string("color-scheme") == "prefer-light":
                return "light"
            if schema.has_key("color-scheme") and st.get_string("color-scheme") == "prefer-dark":
                return "dark"
            if schema.has_key("gtk-theme"):
                return "dark" if "dark" in st.get_string("gtk-theme").lower() else "light"
    except Exception:       # no library, no schema, no session: the default below
        pass
    return "dark"


def icon_dir():
    return os.path.join(LOOKS_DIR, bar_kind())


ITEM_PATH = "/StatusNotifierItem"
MENU_PATH = "/MenuBar"

SNI_XML = """
<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="WindowId" type="u" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconThemePath" type="s" access="read"/>
    <property name="IconPixmap" type="a(iiay)" access="read"/>
    <property name="OverlayIconName" type="s" access="read"/>
    <property name="OverlayIconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionIconName" type="s" access="read"/>
    <property name="AttentionIconPixmap" type="a(iiay)" access="read"/>
    <property name="AttentionMovieName" type="s" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <method name="ContextMenu"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
    <method name="Activate"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
    <method name="SecondaryActivate"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
    <method name="Scroll"><arg name="delta" type="i" direction="in"/><arg name="orientation" type="s" direction="in"/></method>
    <signal name="NewTitle"/>
    <signal name="NewIcon"/>
    <signal name="NewAttentionIcon"/>
    <signal name="NewOverlayIcon"/>
    <signal name="NewToolTip"/>
    <signal name="NewStatus"><arg name="status" type="s"/></signal>
  </interface>
</node>
"""

MENU_XML = """
<node>
  <interface name="com.canonical.dbusmenu">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconThemePath" type="as" access="read"/>
    <method name="GetLayout">
      <arg name="parentId" type="i" direction="in"/><arg name="recursionDepth" type="i" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="revision" type="u" direction="out"/><arg name="layout" type="(ia{sv}av)" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg name="ids" type="ai" direction="in"/><arg name="propertyNames" type="as" direction="in"/>
      <arg name="properties" type="a(ia{sv})" direction="out"/>
    </method>
    <method name="GetProperty">
      <arg name="id" type="i" direction="in"/><arg name="name" type="s" direction="in"/>
      <arg name="value" type="v" direction="out"/>
    </method>
    <method name="Event">
      <arg name="id" type="i" direction="in"/><arg name="eventId" type="s" direction="in"/>
      <arg name="data" type="v" direction="in"/><arg name="timestamp" type="u" direction="in"/>
    </method>
    <method name="EventGroup">
      <arg name="events" type="a(isvu)" direction="in"/><arg name="idErrors" type="ai" direction="out"/>
    </method>
    <method name="AboutToShow">
      <arg name="id" type="i" direction="in"/><arg name="needUpdate" type="b" direction="out"/>
    </method>
    <method name="AboutToShowGroup">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="updatesNeeded" type="ai" direction="out"/><arg name="idErrors" type="ai" direction="out"/>
    </method>
    <signal name="ItemsPropertiesUpdated">
      <arg name="updatedProps" type="a(ia{sv})"/><arg name="removedProps" type="a(ias)"/>
    </signal>
    <signal name="LayoutUpdated"><arg name="revision" type="u"/><arg name="parent" type="i"/></signal>
    <signal name="ItemActivationRequested"><arg name="id" type="i"/><arg name="timestamp" type="u"/></signal>
  </interface>
</node>
"""


def read_look(watching_seconds=None):
    """Ask the engine and pick the look. No D-Bus, no display: usable and testable anywhere."""
    now = time.time()
    st = engine.ask({"cmd": "status"}, 10)
    down_for, tries = cat.down_clock(st is not None and bool(st.get("ok")), now)
    if st is None or not st.get("ok"):
        return cat.look(None, [], [], now, reach=False, down_for=down_for, tries=tries)
    groups, held = [], st.get("held") or []
    if st.get("watching"):
        # only the newest change matters for "watching"; `all` so that a quiet build counts too
        lst = engine.ask({"cmd": "list", "all": True, "limit": 5, "since": now - 3600}, 10) or {}
        groups = lst.get("groups") if lst.get("ok") else []
        h = engine.ask({"cmd": "held"}, 10) or {}
        if h.get("ok"):
            held = h.get("held") or []
    return cat.look(st, groups, held, now, reach=True,
                    watching_seconds=watching_seconds or cat.WATCHING_SECONDS)


def open_window():
    """Show the window. A separate process, so a stuck page can never stop the cat."""
    try:
        subprocess.Popen([sys.executable, os.path.join(HERE, "window.py")], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        pass


class Tray:
    def __init__(self, Gio, GLib):
        self.Gio, self.GLib = Gio, GLib
        self.state = cat.look(None, [], [], reach=False)
        self.state["sentence"]["text"] = "Asking ScriptKitty."
        self.conn = None
        self.icons = icon_dir()
        self.revision = 1
        self.bus_name = "org.kde.StatusNotifierItem-%d-1" % os.getpid()
        self.loop = GLib.MainLoop()

    # -- what the item says about itself

    def status_word(self):
        # hosts may hide a "Passive" item; the cat is always shown. The two looks that want the
        # person's eye ask for it.
        return "NeedsAttention" if self.state["look"] in ("holding", "not_protecting") else "Active"

    def icon_name(self):
        return "scriptkitty-" + self.state["look"].replace("_", "-")

    def get_item_prop(self, conn, sender, path, iface, name):
        V = self.GLib.Variant
        s = self.state
        if name == "Category":
            return V("s", "SystemServices")
        if name == "Id":
            return V("s", "scriptkitty")
        if name == "Title":
            return V("s", "ScriptKitty: " + s["title"])
        if name == "Status":
            return V("s", self.status_word())
        if name == "WindowId":
            return V("u", 0)
        if name in ("IconName", "AttentionIconName"):
            return V("s", self.icon_name())
        if name == "IconThemePath":
            return V("s", self.icons)
        if name in ("IconPixmap", "OverlayIconPixmap", "AttentionIconPixmap"):
            return V("a(iiay)", [])
        if name in ("OverlayIconName", "AttentionMovieName"):
            return V("s", "")
        if name == "ToolTip":
            return V("(sa(iiay)ss)", (self.icon_name(), [], "ScriptKitty: " + s["title"], s["sentence"]["text"]))
        if name == "ItemIsMenu":
            return V("b", False)
        if name == "Menu":
            return V("o", MENU_PATH)
        return None

    def item_call(self, conn, sender, path, iface, method, params, invocation):
        if method in ("Activate", "SecondaryActivate"):
            open_window()
        invocation.return_value(None)

    # -- the small menu

    def menu_items(self):
        V = self.GLib.Variant
        return [
            (1, {"label": V("s", "Open the window"), "enabled": V("b", True), "visible": V("b", True)}),
            (2, {"label": V("s", self.state["title"] + ". " + self.state["sentence"]["text"]),
                 "enabled": V("b", False), "visible": V("b", True)}),
            (3, {"type": V("s", "separator"), "visible": V("b", True)}),
            (4, {"label": V("s", "Hide the cat (protection keeps running)"), "enabled": V("b", True), "visible": V("b", True)}),
        ]

    def menu_call(self, conn, sender, path, iface, method, params, invocation):
        V = self.GLib.Variant
        args = params.unpack()
        items = self.menu_items()
        if method == "GetLayout":
            kids = [V("(ia{sv}av)", (i, props, [])) for i, props in items]
            root = (0, {"children-display": V("s", "submenu")}, kids if args[0] == 0 else [])
            invocation.return_value(V("(u(ia{sv}av))", (self.revision, root)))
        elif method == "GetGroupProperties":
            # the root (0) is asked for too: a host that gets no answer for it complains (xfce4-panel
            # 4.20 did, seen in the sandbox on 2026-11-12)
            want = set(args[0])
            everything = [(0, {"children-display": V("s", "submenu")})] + items
            invocation.return_value(V("(a(ia{sv}))", ([(i, p) for i, p in everything if not want or i in want],)))
        elif method == "GetProperty":
            props = dict([(0, {"children-display": V("s", "submenu")})] + items).get(args[0], {})
            invocation.return_value(V("(v)", (props.get(args[1], V("s", "")),)))
        elif method == "Event":
            self.menu_event(args[0], args[1])
            invocation.return_value(None)
        elif method == "EventGroup":
            for ev in args[0]:
                self.menu_event(ev[0], ev[1])
            invocation.return_value(V("(ai)", ([],)))
        elif method == "AboutToShow":
            invocation.return_value(V("(b)", (False,)))
        elif method == "AboutToShowGroup":
            invocation.return_value(V("(aiai)", ([], [])))
        else:
            invocation.return_value(None)

    def get_menu_prop(self, conn, sender, path, iface, name):
        V = self.GLib.Variant
        return {"Version": V("u", 3), "TextDirection": V("s", "ltr"), "Status": V("s", "normal"),
                "IconThemePath": V("as", [])}.get(name)

    def menu_event(self, item, event):
        if event != "clicked":
            return
        if item == 1:
            open_window()
        elif item == 4:
            self.loop.quit()

    # -- the bus

    def on_bus(self, conn, name):
        Gio = self.Gio
        self.conn = conn
        item = Gio.DBusNodeInfo.new_for_xml(SNI_XML).interfaces[0]
        menu = Gio.DBusNodeInfo.new_for_xml(MENU_XML).interfaces[0]
        conn.register_object(ITEM_PATH, item, self.item_call, self.get_item_prop, None)
        conn.register_object(MENU_PATH, menu, self.menu_call, self.get_menu_prop, None)

    def on_name(self, conn, name):
        # tell the tray host about us now, and again whenever a host appears
        self.Gio.bus_watch_name_on_connection(conn, "org.kde.StatusNotifierWatcher", self.Gio.BusNameWatcherFlags.NONE,
                                              self.register, None)

    def register(self, conn, name, owner):
        conn.call("org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher", "org.kde.StatusNotifierWatcher",
                  "RegisterStatusNotifierItem", self.GLib.Variant("(s)", (self.bus_name,)), None,
                  self.Gio.DBusCallFlags.NONE, 5000, None, None, None)

    def emit(self, iface, signal, variant=None, path=ITEM_PATH):
        if self.conn:
            try:
                self.conn.emit_signal(None, path, iface, signal, variant)
            except self.GLib.Error:
                pass

    def apply(self, new):
        """Runs on the main loop: take a freshly read look and tell the host what changed."""
        old, self.state = self.state, new
        V = self.GLib.Variant
        if old["look"] != new["look"]:
            self.emit("org.kde.StatusNotifierItem", "NewIcon")
            self.emit("org.kde.StatusNotifierItem", "NewAttentionIcon")
            self.emit("org.kde.StatusNotifierItem", "NewTitle")
            self.emit("org.kde.StatusNotifierItem", "NewStatus", V("(s)", (self.status_word(),)))
        if old["look"] != new["look"] or old["sentence"]["text"] != new["sentence"]["text"]:
            self.emit("org.kde.StatusNotifierItem", "NewToolTip")
            self.revision += 1
            self.emit("com.canonical.dbusmenu", "LayoutUpdated", V("(ui)", (self.revision, 0)), MENU_PATH)
        return False

    def poll_forever(self):
        import server
        while True:
            try:
                new = read_look(server.WATCHING_SECONDS)
            except Exception:                       # the cat must not die of one bad answer
                new = cat.look(None, [], [], reach=False)
            self.GLib.idle_add(self.apply, new)
            time.sleep(POLL)

    def run(self):
        Gio = self.Gio
        Gio.bus_own_name(Gio.BusType.SESSION, self.bus_name, Gio.BusNameOwnerFlags.NONE,
                         self.on_bus, self.on_name, lambda conn, name: self.loop.quit())
        threading.Thread(target=self.poll_forever, daemon=True).start()
        self.loop.run()


def start_server():
    """The window's server lives in this process, so the window opens at once."""
    import server
    try:
        httpd, app, url = server.serve()
    except OSError:
        return None
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if sys.platform == "win32":          # no D-Bus, no os.geteuid: the notification area, in ui/win_tray.py
        import win_tray
        return win_tray.main(argv)
    if sys.platform == "darwin":         # the menu bar, in ui/mac_tray.py
        import mac_tray
        return mac_tray.main(argv)
    if "--look" in argv:                 # print the look once and leave: for a terminal, needs no desktop
        import json
        print(json.dumps(read_look()))
        return 0
    if os.geteuid() == 0:
        print("The cat runs as you, not as root.", file=sys.stderr)
        return 2
    if not os.environ.get("DBUS_SESSION_BUS_ADDRESS") and not os.path.exists("/run/user/%d/bus" % os.getuid()):
        print("No desktop session here, so there is no tray to sit in. ScriptKitty keeps protecting; use: sk", file=sys.stderr)
        return 0
    try:
        import gi
        gi.require_version("Gio", "2.0")
        from gi.repository import Gio, GLib
    except (ImportError, ValueError):
        print("The cat needs the package python3-gi. ScriptKitty keeps protecting without it; use: sk", file=sys.stderr)
        return 0
    start_server()
    Tray(Gio, GLib).run()
    try:
        import server
        os.unlink(server.url_file())
    except OSError:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
