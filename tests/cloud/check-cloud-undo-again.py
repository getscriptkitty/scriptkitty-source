# sk cloud undo by hand must not write an old copy over a newer save (break test sk-break-1126 finding 2), and a call
# that overwrote ANOTHER address must say so when it is left (finding 3).  On the Pi, no network.
# REAL: cloud.undo_cli, changed_since, mark_undone, restore, the generic recipe, read_back_diff, cloud.undo, left_why.
# STAND-IN: own_request (a dict store that answers GET/PUT/PATCH/DELETE like a small REST API and sets updated_at itself).
import sys, os, json, io, time, tempfile, base64
sys.dont_write_bytecode = True
W = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp()
os.environ["SK_CLOUD_HOME"] = os.path.join(W, "home")
os.environ["SK_CLOUD_PUBLIC"] = os.path.join(W, "pub")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "skd"))
import cloud as C
os.makedirs(C.P("kept"), exist_ok=True)
ok = bad = 0
def chk(name, cond, extra=""):
    global ok, bad
    ok, bad = ok + bool(cond), bad + (not cond)
    print("%s  %s %s" % ("ok  " if cond else "FAIL", name, extra), flush=True)

store = {}
def stub(c, call, step, ctx, sw, meta=None):
    path = C.render(step["path"], ctx)
    path = path.decode("latin-1") if isinstance(path, bytes) else path
    m = step["method"].upper()
    if m == "GET":
        return (200, {}, store[path]) if path in store else (404, {}, b"{}")
    if m in ("PUT", "PATCH"):
        b = C.render(step["body"], ctx) if step.get("body") is not None else b""
        b = b.encode() if isinstance(b, str) else b
        try:
            j = json.loads(b)
            if m == "PATCH" and path in store:
                j = dict(json.loads(store[path]), **j)
            j["updated_at"] = "T%d" % (len(store) + 1)
            b = json.dumps(j).encode()
        except ValueError:
            pass
        store[path] = b
        return 200, {}, b"{}"
    if m == "DELETE":
        return (204 if store.pop(path, None) is not None else 404), {}, b""
    return 405, {}, b""
C.own_request = stub

def line(i, method, path, agent_body, kept_body):
    """A kept line as the engine writes it after the agent's call, and the agent's call already done in the store."""
    call = {"method": method, "scheme": "https", "host": "api.example.test", "path": path, "query": "", "headers": [],
            "hosthdr": "api.example.test", "port": 443, "body_b64": base64.b64encode(agent_body).decode()}
    if kept_body is not None:
        open(C.P("kept", "u%d.body" % i), "wb").write(kept_body)
    k = {"id": "u%d" % i, "t": time.time() - 600, "class": "destructive", "call": call,
         "recipe": C.generic(method, path, "", "k%d" % i), "kept": {"present": kept_body is not None}}
    C.save_json(C.P("kept", "u%d.json" % i), k)
    return "u%d" % i

def run(argv):
    o_, so = io.StringIO(), sys.stdout
    sys.stdout = o_
    try:
        code = C.undo_cli(argv)
    finally:
        sys.stdout = so
    return code, o_.getvalue()

OLD = b'{"name":"seven","n":7,"updated_at":"T0"}'
AGENT = b'{"name":"SEVEN BY THE AGENT","n":7}'
NEWER = b'{"name":"seven, saved again by the person","n":8,"updated_at":"T9"}'

# 1. the break test's steps: the agent's PUT, undo (right), the person saves a newer version, undo of the same ID again
store.clear(); store["/items/c7"] = AGENT
r = line(1, "PUT", "/items/c7", AGENT, OLD)
c1, o1 = run([r])
chk("first undo of the agent's PUT puts the old version back, exit 0", c1 == 0 and json.loads(store["/items/c7"])["name"] == "seven", o1)
chk("  ... and the line is marked undone on disk (the copy in memory is not what is saved)",
    C.load_json(C.P("kept", r + ".json"), {}).get("undone") and isinstance(C.load_json(C.P("kept", r + ".json"), {})["call"].get("body_b64"), str))
store["/items/c7"] = NEWER
c2, o2 = run([r])
chk("finding 2: undo of the same ID again refuses (exit 1), says it was already undone, the newer save stays",
    c2 == 1 and "already undone" in o2 and "--anyway" in o2 and store["/items/c7"] == NEWER, o2)
c3, o3 = run([r, "--anyway"])
chk("  ... --anyway does it on purpose: the old version again, exit 0", c3 == 0 and json.loads(store["/items/c7"])["name"] == "seven", o3)

# 2. the first undo of a line after the person saved something newer (also seen in the break test)
store.clear(); store["/items/c8"] = NEWER
r = line(2, "PUT", "/items/c8", AGENT, OLD)
c4, o4 = run([r])
chk("finding 2: a first undo after a newer save refuses (exit 1), names what differs, the newer save stays, not marked undone",
    c4 == 1 and "Not put back" in o4 and "changed after the agent's call" in o4 and "name" in o4 and store["/items/c8"] == NEWER
    and not C.load_json(C.P("kept", r + ".json"), {}).get("undone"), o4)
real_cs = C.changed_since
C.changed_since = lambda k, c=None: (None, None)
c4b, o4b = run([r])
C.changed_since = real_cs
chk("CONTROL: with the check cut out, the same undo writes the old copy over the newer save (the check is what stops it)",
    c4b == 0 and json.loads(store["/items/c8"])["name"] == "seven", o4b)

# 3. only the service's own field moved since the agent's PUT: not a newer save, the undo goes on
store.clear(); store["/items/c9"] = b'{"name":"SEVEN BY THE AGENT","n":7,"updated_at":"T5"}'
r = line(3, "PUT", "/items/c9", AGENT, OLD)
c5, o5 = run([r])
chk("CONTROL: only updated_at (set by the service) moved: the undo goes on, exit 0", c5 == 0 and json.loads(store["/items/c9"])["name"] == "seven", o5)

# 4. PATCH: a partial body; other fields untouched by the agent may differ, the patched field may not
store.clear(); store["/items/p1"] = b'{"name":"renamed","n":7,"updated_at":"T4","rev":3}'
r = line(4, "PATCH", "/items/p1", b'{"name":"renamed"}', OLD)
c6, o6 = run([r])
chk("CONTROL: PATCH, and since then only the service's own fields moved or were added: the undo goes on, exit 0",
    c6 == 0 and json.loads(store["/items/p1"])["name"] == "seven", o6)
store.clear(); store["/items/p3"] = b'{"name":"renamed","n":42,"updated_at":"T4"}'
r = line(9, "PATCH", "/items/p3", b'{"name":"renamed"}', OLD)
c6b, o6b = run([r])
chk("PATCH: a field the agent did NOT touch was changed since (the put-back writes the whole copy, so it would be lost): refused",
    c6b == 1 and "Not put back" in o6b and "n" in o6b and json.loads(store["/items/p3"])["n"] == 42, o6b)
store.clear(); store["/items/p2"] = b'{"name":"renamed again by the person","n":7}'
r = line(5, "PATCH", "/items/p2", b'{"name":"renamed"}', OLD)
c7, o7 = run([r])
chk("PATCH: the field the agent patched was changed again since: refused, exit 1", c7 == 1 and "Not put back" in o7
    and store["/items/p2"] == b'{"name":"renamed again by the person","n":7}', o7)

# 5. DELETE: something made at that address since; already back (the go-back did it); still gone
store.clear(); store["/items/d1"] = b'{"name":"a new item the person made there","n":1}'
r = line(6, "DELETE", "/items/d1", b"", OLD)
c8, o8 = run([r])
chk("DELETE: a different thing is at that address now: refused, exit 1, it stays", c8 == 1 and "again" in o8
    and b"new item" in store["/items/d1"], o8)
store.clear()
r = line(7, "DELETE", "/items/d2", b"", OLD)
c9, o9 = run([r])
chk("CONTROL: DELETE and it is still gone: put back, exit 0", c9 == 0 and json.loads(store["/items/d2"])["name"] == "seven", o9)
store["/items/d3"] = OLD
r = line(8, "DELETE", "/items/d3", b"", OLD)
c10, o10 = run([r])
chk("CONTROL: DELETE already back as the copy (a go-back did it): not refused as 'changed' (check-cloud.py's PocketBase case relies on this)",
    "Not put back" not in o10 and c10 == 0, o10)

# 6. finding 3: POST .../move {to: c9dst} overwrote another address; the go-back and the by-hand undo name it
mv = {"method": "POST", "scheme": "https", "host": "api.example.test", "path": "/items/c9src/move", "query": "",
      "headers": [], "hosthdr": "api.example.test", "port": 443, "body_b64": base64.b64encode(b'{"to":"c9dst"}').decode()}
C.save_json(C.P("kept", "mv1.json"), {"id": "mv1", "t": time.time() - 60, "class": "create", "call": mv, "recipe": {},
                                      "kept": None, "made": {"status": 200, "location": None,
                                                             "body_b64": base64.b64encode(b'{"ok":true}').decode()}})
rep = {"steps": [], "not_restored": []}
C.undo({"ref": "mv1", "path": "POST https://api.example.test/items/c9src/move"}, rep)
say = (rep.get("left") or [{}])[0].get("say", "")
chk("finding 3: the go-back's 'Left as it is' names the other address the call pointed at, and that its old content was not kept",
    "/items/c9dst" in say and "not kept" in say and "no address and no id" in say, say)
c11, o11 = run(["mv1"])
chk("  ... and sk cloud undo of it says the same", c11 == 1 and "/items/c9dst" in o11, o11)
mv2 = dict(mv, path="/items", body_b64=base64.b64encode(b'{"name":"plain create"}').decode())
chk("CONTROL: a plain create whose body names no other address: nothing added", C.other_addresses(dict(mv2)) == [], "")
mv3 = dict(mv, body_b64=base64.b64encode(b'{"to":"https://elsewhere.example/x"}').decode())
chk("CONTROL: an address on another host is not named as this host's", C.other_addresses(dict(mv3)) == [], "")

print("%d ok, %d FAIL" % (ok, bad))
sys.exit(1 if bad else 0)
