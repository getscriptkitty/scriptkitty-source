#!/usr/bin/env bash
# ADP-CASE: run INSIDE the sandbox VM as root (never on a real machine). Drives skd/adapters.py directly:
# a Docker volume, a Docker container (running, and a stopped one) and a systemd unit are destroyed, the
# files are put back by hand (standing in for the file layer), then adapters.undo() must make docker and
# systemd know about them again. Touches only things named adp_* / adp-*. Safe to run twice in a row.
#   sbx sync && sbx run -t 600 <<<'bash /opt/scriptkitty-src/tests/adapters_case.sh'
set -u
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
W=/tmp/adp_work
UNIT=/etc/systemd/system/adp-demo.service

cleanup() {
  docker rm -f adp_web adp_stopped >/dev/null 2>&1
  docker volume rm -f adp_vol >/dev/null 2>&1
  systemctl disable --now adp-demo.service >/dev/null 2>&1
  rm -f "$UNIT" /etc/systemd/system/multi-user.target.wants/adp-demo.service
  systemctl daemon-reload >/dev/null 2>&1
  rm -f /var/lib/scriptkitty/adapters/docker/container/adp_*.json /var/lib/scriptkitty/adapters/docker/volume/adp_*.json
  rm -rf "$W"
}
[ "$(id -u)" = 0 ] || { echo "ADP-CASE FAIL: must run as root in the sandbox"; exit 1; }
command -v docker >/dev/null && command -v systemctl >/dev/null || { echo "ADP-CASE FAIL: docker or systemctl missing"; exit 1; }
cleanup
mkdir -p "$W"

cat > "$W/harness.py" <<'PYEOF'
import json, os, shutil, subprocess, sys, time
sys.path.insert(0, os.environ["SRC"] + "/skd")
import adapters

W = "/tmp/adp_work"
UNIT = "/etc/systemd/system/adp-demo.service"
entries, bad = [], []

def emit(e):
    entries.append(e)
    return len(entries)

def log(s):
    print("  log:", s)

def check(name, ok, detail=""):
    print("ADP-CHECK %s %s %s" % (name, "PASS" if ok else "FAIL", detail))
    if not ok:
        bad.append(name)

def sh(*argv, t=90):
    return subprocess.run(list(argv), capture_output=True, text=True, timeout=t)

def out(*argv):
    return sh(*argv).stdout.strip()

def wait_entry(kind, key, pred=lambda e: True, timeout=25):
    end = time.time() + timeout
    while time.time() < end:
        for e in entries:
            if e["kind"] == kind and e["key"] == key and pred(e):
                return e
        time.sleep(0.3)
    return None

def newrep():
    return {"steps": [], "not_restored": []}

def show(rep):
    for s in rep["steps"]:
        print("  step:", s)
    for n in rep["not_restored"]:
        print("  NOT RESTORED:", n)

def scenario_volume():
    sh("docker", "volume", "create", "--label", "adp=vol", "adp_vol")
    sh("docker", "run", "--rm", "-v", "adp_vol:/d", "alpine:3.20", "sh", "-c", "echo hello-vol > /d/f; mkdir /d/sub; echo deep > /d/sub/g")
    mp = json.loads(out("docker", "volume", "inspect", "adp_vol"))[0]["Mountpoint"]
    folder = os.path.dirname(mp)  # /var/lib/docker/volumes/adp_vol
    shutil.copytree(folder, W + "/vol_aside", symlinks=True)
    adapters.start(emit, log)
    time.sleep(3)
    t0 = time.time()
    sh("docker", "volume", "rm", "adp_vol")
    e = wait_entry("docker.volume", "adp_vol")
    check("volume-entry", e is not None and e["destructive"] and e["before"] and e["before"]["inspect"]["Labels"] == {"adp": "vol"},
          "entry=%s" % (e and e["what"]))
    check("volume-entry-time", e is not None and abs(e["t"] - t0) < 15, "t-t0=%s" % (e and round(e["t"] - t0, 2)))
    check("volume-gone-from-docker", sh("docker", "volume", "inspect", "adp_vol").returncode != 0)
    print("ADP-NOTE folder after docker volume rm exists:", os.path.exists(folder))
    shutil.copytree(W + "/vol_aside", folder, symlinks=True, dirs_exist_ok=True)
    print("ADP-NOTE before undo, docker knows volume:", sh("docker", "volume", "inspect", "adp_vol").returncode == 0,
          "; folder holds:", sorted(os.listdir(mp)))
    rep = newrep()
    adapters.undo(e, rep)
    show(rep)
    insp = sh("docker", "volume", "inspect", "adp_vol")
    lab = json.loads(insp.stdout)[0]["Labels"] if insp.returncode == 0 else None
    check("volume-registered", insp.returncode == 0)
    check("volume-label", lab == {"adp": "vol"}, str(lab))
    f = open(mp + "/f").read().strip() if os.path.exists(mp + "/f") else None
    g = open(mp + "/sub/g").read().strip() if os.path.exists(mp + "/sub/g") else None
    print("ADP-NOTE after docker volume create: folder holds", sorted(os.listdir(mp)) if os.path.isdir(mp) else "NOTHING", "f=%r g=%r" % (f, g))
    check("volume-data-kept-on-disk", f == "hello-vol" and g == "deep", "f=%r g=%r" % (f, g))
    via = out("docker", "run", "--rm", "-v", "adp_vol:/d", "alpine:3.20", "cat", "/d/f")
    check("volume-data-via-docker", via == "hello-vol", via)
    check("volume-report-clean", not rep["not_restored"] and rep["steps"], str(rep))

def scenario_container():
    sh("docker", "create", "--name", "adp_stopped", "-e", "ADP=2", "alpine:3.20", "sleep", "100000")
    adapters.start(emit, log)
    time.sleep(3)
    r = sh("docker", "run", "-d", "--name", "adp_web", "--restart", "unless-stopped", "-e", "ADP=1", "-l", "adp=yes",
           "alpine:3.20", "sleep", "100000")
    check("container-run", r.returncode == 0, r.stderr.strip()[:200])
    sh("docker", "exec", "adp_web", "sh", "-c", "echo hello > /hello; mkdir -p /srv/x; echo deep > /srv/x/y; rm /bin/ls")
    upper = out("docker", "inspect", "-f", "{{.GraphDriver.Data.UpperDir}}", "adp_web")
    old_id = out("docker", "inspect", "-f", "{{.Id}}", "adp_web")
    print("ADP-NOTE docker version:", out("docker", "version", "-f", "{{.Server.Version}}"), "driver:", out("docker", "info", "-f", "{{.Driver}}"),
          "UpperDir=%r" % upper)
    check("container-has-upperdir", bool(upper) and os.path.isdir(upper), upper)
    time.sleep(2)
    if upper:
        subprocess.run(["cp", "-a", upper, W + "/upper_aside"], check=True)
    t0 = time.time()
    sh("docker", "rm", "-f", "adp_web")
    e = wait_entry("docker.container", "adp_web")
    check("container-entry", e is not None and e["destructive"], "entry=%s" % (e and e["what"]))
    check("container-entry-time", e is not None and abs(e["t"] - t0) < 15, "t-t0=%s" % (e and round(e["t"] - t0, 2)))
    check("container-was-running", e is not None and e["before"]["was_running"] is True,
          "was_running=%s" % (e and e["before"]["was_running"]))
    check("container-upper-recorded", e is not None and e["before"]["upper_dir"] == upper, "%s" % (e and e["before"]["upper_dir"]))
    if upper:
        os.makedirs(os.path.dirname(upper), exist_ok=True)
        subprocess.run(["cp", "-a", W + "/upper_aside", upper], check=True)
    rep = newrep()
    adapters.undo(e, rep)
    show(rep)
    q = lambda f: out("docker", "inspect", "-f", f, "adp_web")
    new_id = q("{{.Id}}")
    check("container-exists-new-id", bool(new_id) and new_id != old_id, "old=%s new=%s" % (old_id[:12], new_id[:12]))
    check("container-image", q("{{.Config.Image}}") == "alpine:3.20", q("{{.Config.Image}}"))
    check("container-env", "ADP=1" in q("{{json .Config.Env}}"), q("{{json .Config.Env}}")[:80])
    check("container-label", q('{{index .Config.Labels "adp"}}') == "yes", q('{{index .Config.Labels "adp"}}'))
    check("container-restart-policy", q("{{.HostConfig.RestartPolicy.Name}}") == "unless-stopped", q("{{.HostConfig.RestartPolicy.Name}}"))
    check("container-running", q("{{.State.Running}}") == "true", q("{{.State.Running}}"))
    hello = sh("docker", "exec", "adp_web", "cat", "/hello")
    check("container-hello-file", hello.stdout.strip() == "hello", hello.stdout.strip() + hello.stderr.strip()[:100])
    deep = sh("docker", "exec", "adp_web", "cat", "/srv/x/y")
    check("container-deep-file", deep.stdout.strip() == "deep", deep.stdout.strip() + deep.stderr.strip()[:100])
    ls = sh("docker", "exec", "adp_web", "busybox", "ls", "/bin/ls")
    new_upper = out("docker", "inspect", "-f", "{{.GraphDriver.Data.UpperDir}}", "adp_web")
    wo = sh("stat", "-c", "%F", new_upper + "/bin/ls")
    check("container-whiteout-kept", ls.returncode != 0 and "No such file" in ls.stderr and "character special" in wo.stdout,
          "busybox ls /bin/ls rc=%s %r; upper bin/ls is %r (rm /bin/ls was done in the old layer)" % (ls.returncode, ls.stderr.strip()[:60], wo.stdout.strip()))
    check("container-report-clean", not rep["not_restored"] and rep["steps"], str(rep["not_restored"]))
    # again: a container that already exists is left alone
    rep2 = newrep()
    adapters.undo(e, rep2)
    check("container-undo-twice-harmless", any("already exists" in s for s in rep2["steps"]) and not rep2["not_restored"], str(rep2))
    # the stopped container (found by the start-up listing, never started)
    st_upper = out("docker", "inspect", "-f", "{{.GraphDriver.Data.UpperDir}}", "adp_stopped")
    subprocess.run(["cp", "-a", st_upper, W + "/upper_aside2"], check=True)
    sh("docker", "rm", "adp_stopped")
    s = wait_entry("docker.container", "adp_stopped")
    check("stopped-entry", s is not None and s["before"]["was_running"] is False, "entry=%s" % (s and s["what"]))
    os.makedirs(os.path.dirname(st_upper), exist_ok=True)
    subprocess.run(["cp", "-a", W + "/upper_aside2", st_upper], check=True)
    rep3 = newrep()
    adapters.undo(s, rep3)
    show(rep3)
    check("stopped-report-clean", not rep3["not_restored"] and rep3["steps"], str(rep3["not_restored"]))
    check("stopped-remade-not-started", out("docker", "inspect", "-f", "{{.State.Status}}|{{.Config.Image}}", "adp_stopped") == "created|alpine:3.20",
          out("docker", "inspect", "-f", "{{.State.Status}}", "adp_stopped"))
    n_before = len(entries)
    time.sleep(2)
    check("container-no-echo", len([x for x in entries if x["kind"] == "docker.container"]) == 2, "container entries=%d" % len([x for x in entries if x["kind"] == "docker.container"]))
    check("cache-files-private", oct(os.stat("/var/lib/scriptkitty/adapters/docker").st_mode & 0o777) == "0o700"
          and oct(os.stat("/var/lib/scriptkitty/adapters/docker/container/adp_web.json").st_mode & 0o777) == "0o600",
          oct(os.stat("/var/lib/scriptkitty/adapters/docker/container").st_mode & 0o777))

def scenario_unit():
    open(UNIT, "w").write("[Unit]\nDescription=adp demo\n[Service]\nExecStart=/bin/sleep 100000\n[Install]\nWantedBy=multi-user.target\n")
    sh("systemctl", "daemon-reload")
    sh("systemctl", "enable", "--now", "adp-demo.service")
    adapters.start(emit, log)
    time.sleep(4)
    check("unit-baseline", out("systemctl", "is-active", "adp-demo.service") == "active" and out("systemctl", "is-enabled", "adp-demo.service") == "enabled")
    shutil.copy(UNIT, W + "/unit_aside")
    sh("systemctl", "disable", "--now", "adp-demo.service")
    os.unlink(UNIT)
    sh("systemctl", "daemon-reload")
    e = wait_entry("systemd.unit", "adp-demo.service", lambda e: e["before"]["active"] == "active" and e["before"]["file_state"] == "enabled")
    time.sleep(7)
    mine = [x for x in entries if x["kind"] == "systemd.unit" and x["key"] == "adp-demo.service"]
    print("ADP-NOTE entries for the unit: %d -> %s" % (len(mine), [x["what"] for x in mine]))
    check("unit-entry", e is not None and e["destructive"] and e["before"]["unit"] == "adp-demo.service", "entry=%s" % (e and e["what"]))
    check("unit-only-adp-entries", all(x["key"].startswith("adp-") for x in entries if x["kind"] == "systemd.unit"),
          str([x["key"] for x in entries if x["kind"] == "systemd.unit"]))
    check("unit-gone", out("systemctl", "is-active", "adp-demo.service") != "active")
    # without the file back: undo must say so, not pretend
    repx = newrep()
    adapters.undo(e, repx)
    check("unit-undo-without-file-says-so", bool(repx["not_restored"]) and "not back on disk" in repx["not_restored"][0]["why"], str(repx["not_restored"]))
    shutil.copy(W + "/unit_aside", UNIT)
    n0 = len(entries)
    rep = newrep()
    for x in reversed(mine):
        adapters.undo(x, rep)
    show(rep)
    check("unit-enabled", out("systemctl", "is-enabled", "adp-demo.service") == "enabled", out("systemctl", "is-enabled", "adp-demo.service"))
    check("unit-active", out("systemctl", "is-active", "adp-demo.service") == "active", out("systemctl", "is-active", "adp-demo.service"))
    time.sleep(8)
    check("unit-no-echo", len(entries) == n0, "new entries after undo: %s" % [x["what"] for x in entries[n0:]])
    check("unit-report-clean", not rep["not_restored"] and rep["steps"], str(rep["not_restored"]))

try:
    {"volume": scenario_volume, "container": scenario_container, "unit": scenario_unit}[sys.argv[1]]()
except Exception as ex:
    import traceback
    traceback.print_exc()
    check("scenario-crashed-" + sys.argv[1], False, "%s: %s" % (type(ex).__name__, ex))
finally:
    adapters.stop()
sys.exit(1 if bad else 0)
PYEOF

FAILS=0
for sc in volume container unit; do
  echo "--- scenario $sc ---"
  SRC="$SRC" python3 "$W/harness.py" "$sc" 2>&1 | tee "$W/$sc.out"
  grep -q '^ADP-CHECK .* FAIL' "$W/$sc.out" && FAILS=$((FAILS+1))
  [ "$(grep -c '^ADP-CHECK .* PASS' "$W/$sc.out")" -gt 0 ] || FAILS=$((FAILS+1))
done
cleanup
if [ "$FAILS" = 0 ]; then echo "ADP-CASE PASS"; else echo "ADP-CASE FAIL ($FAILS scenario(s) with a failed or missing check)"; exit 1; fi
