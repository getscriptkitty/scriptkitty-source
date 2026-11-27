#!/usr/bin/env python3
"""ui/dev/watcher.py: a stand-in tray host, for trying ui/tray.py on a machine with no desktop.

It owns the name a tray host owns (org.kde.StatusNotifierWatcher) on the session bus, accepts a
tray item's registration and writes that item's bus name to --out, one per line. It shows nothing.
With the name in hand, the item's properties can be read with gdbus (see vmtry.sh).
Not part of the window: it is never installed and the window never talks to it by this file.
"""
import argparse
import sys

from gi.repository import Gio, GLib

XML = """<node><interface name="org.kde.StatusNotifierWatcher">
<method name="RegisterStatusNotifierItem"><arg type="s" direction="in"/></method>
<method name="RegisterStatusNotifierHost"><arg type="s" direction="in"/></method>
<property name="RegisteredStatusNotifierItems" type="as" access="read"/>
<property name="IsStatusNotifierHostRegistered" type="b" access="read"/>
<property name="ProtocolVersion" type="i" access="read"/>
<signal name="StatusNotifierItemRegistered"><arg type="s"/></signal>
</interface></node>"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    items = []

    def call(conn, sender, path, iface, method, params, inv):
        if method == "RegisterStatusNotifierItem":
            (name,) = params.unpack()
            svc = sender if name.startswith("/") else name
            items.append(svc)
            with open(a.out, "a", encoding="utf-8") as f:
                f.write(svc + "\n")
            print("item registered:", svc, flush=True)
            conn.emit_signal(None, "/StatusNotifierWatcher", "org.kde.StatusNotifierWatcher",
                             "StatusNotifierItemRegistered", GLib.Variant("(s)", (svc,)))
        inv.return_value(None)

    def get(conn, sender, path, iface, prop):
        return {"RegisteredStatusNotifierItems": GLib.Variant("as", items),
                "IsStatusNotifierHostRegistered": GLib.Variant("b", True),
                "ProtocolVersion": GLib.Variant("i", 0)}.get(prop)

    def on_bus(conn, name):
        conn.register_object("/StatusNotifierWatcher", Gio.DBusNodeInfo.new_for_xml(XML).interfaces[0],
                             call, get, None)

    def lost(conn, name):
        print("could not own the tray host's name", file=sys.stderr, flush=True)
        loop.quit()

    loop = GLib.MainLoop()
    Gio.bus_own_name(Gio.BusType.SESSION, "org.kde.StatusNotifierWatcher", Gio.BusNameOwnerFlags.NONE,
                     on_bus, None, lost)
    loop.run()
    return 1


if __name__ == "__main__":
    sys.exit(main())
