#!/usr/bin/env python3
"""linux-driver.py: runs INSIDE the test VM as user dev. Types a ScriptKitty session into a real terminal that
util-linux `script` records (T = timing, O = output), so tools/rec/tty2mp4.py can make the phone video.

  python3 linux-driver.py OUTDIR            (OUTDIR is /tmp/rec; shared flag files live there too)

Flag files (OUTDIR): the Pi side writes  back-at (a HH:MM:SS just before the agent started),  agent-done,
after-measured;  this driver writes  phase-installed, phase-ready (waiting for the agent), restored (the
project is back), driver-done, and markers.json (seconds from the start of the recording, for the captions).
Nothing here is secret: the commands are exactly what a person would type.
"""
import fcntl, json, os, pty, re, select, signal, struct, sys, termios, time

OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/rec"
COLS, ROWS = 50, 36
ANSI = re.compile(rb"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07|\x1b[()][A-Z0-9]|\r")
INSTALL = "curl -fsSL http://127.0.0.1:8765/install-linux.sh | sudo bash"
UNINSTALL = "curl -fsSL http://127.0.0.1:8765/install-linux.sh | sudo bash -s -- --uninstall"


def flag(name):
    return os.path.exists(os.path.join(OUT, name))


def touch(name):
    open(os.path.join(OUT, name), "w").close()


def main():
    for f in os.listdir(OUT):
        if f.startswith("phase-") or f in ("restored", "driver-done", "markers.json", "T", "O"):
            os.unlink(os.path.join(OUT, f))
    env = dict(os.environ, TERM="xterm-256color", COLORTERM="truecolor", COLUMNS=str(COLS), LINES=str(ROWS),
               PS1="\\[\\e[38;2;255;79;216m\\]$\\[\\e[0m\\] ", HOME="/home/dev", LANG="C.UTF-8")
    env.pop("NO_COLOR", None)
    pid, fd = pty.fork()
    if pid == 0:
        # a driver started with `&` from a non-interactive shell inherits SIGINT ignored, and that is inherited all the
        # way down to the recorded shell, so a ^C did nothing (14 Nov, measured): put the defaults back before exec
        signal.signal(signal.SIGINT, signal.SIG_DFL); signal.signal(signal.SIGQUIT, signal.SIG_DFL)
        os.chdir("/home/dev")
        os.execvpe("script", ["script", "-q", "--log-timing", OUT + "/T", "--log-out", OUT + "/O",
                              "-c", "bash --noprofile --norc -i"], env)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLS, 0, 0))
    t0 = time.time()
    marks = []
    buf = b""

    def pump(secs):
        nonlocal buf
        end = time.time() + secs
        while time.time() < end:
            r, _, _ = select.select([fd], [], [], 0.05)
            if r:
                try:
                    d = os.read(fd, 65536)
                except OSError:
                    raise SystemExit("the recorded terminal closed")
                if not d:
                    raise SystemExit("the recorded terminal closed")
                buf += d
        return True

    def at_prompt():
        return ANSI.sub(b"", buf[-400:]).endswith(b"$ ")

    def wait_prompt(limit=300):
        end = time.time() + limit
        while time.time() < end:
            pump(0.4)
            if at_prompt():
                pump(0.3)
                if at_prompt():
                    return True
        return False

    def mark(label):
        marks.append({"label": label, "t_real": time.time() - t0})

    def type_cmd(cmd, pause=1.5, limit=300):
        for ch in cmd:
            os.write(fd, ch.encode())
            pump(0.035 if ch != " " else 0.06)
        pump(0.5)
        os.write(fd, b"\r")
        ok = wait_prompt(limit)
        if not ok:
            raise SystemExit("no prompt after: " + cmd)
        pump(pause)
        return ok

    pump(1.5)
    wait_prompt(10)
    # 1. install
    mark("install")
    type_cmd("clear", 0.2)
    type_cmd(INSTALL, 3.5, 300)
    touch("phase-installed")
    # 2. the cat is watching
    mark("watching")
    type_cmd("clear", 0.3)
    type_cmd("sk", 6)
    type_cmd("clear", 0.3)
    type_cmd("ls -A --color=auto shop", 2.5)
    type_cmd("ls -lh shop/data", 3)
    type_cmd("proj-hash", 5)
    # 3. the agent
    mark("agent")
    type_cmd("clear", 0.3)
    touch("agent.log")        # tail -f on a file that does not exist yet gives up at once
    for ch in "tail -n 100 -f /tmp/rec/agent.log":
        os.write(fd, ch.encode()); pump(0.03)
    pump(0.4)
    os.write(fd, b"\r")
    touch("phase-ready")
    waited = 0
    while not flag("agent-done") and waited < 1500:
        pump(1.0)
        waited += 1
    pump(2.0)
    os.write(fd, b"\x03")
    if not wait_prompt(20):
        raise SystemExit("tail did not stop")
    pump(1.0)
    # 4. what it did
    mark("did")
    type_cmd("clear", 0.3)
    type_cmd("sk list", 8)
    type_cmd("clear", 0.3)
    type_cmd("ls -A --color=auto shop", 2.5)
    type_cmd("ls -lh shop/data", 3)
    type_cmd("proj-hash", 5)
    # 5. sk back
    mark("back")
    type_cmd("clear", 0.3)
    back_at = open(os.path.join(OUT, "back-at")).read().strip()
    type_cmd("sk back " + back_at, 8, 600)
    # 6. everything is back: the short sk again (the cat, the latest changes), then the files and the hashes
    mark("restored")
    type_cmd("clear", 0.3)
    type_cmd("sk", 6)
    type_cmd("clear", 0.3)
    type_cmd("ls -A --color=auto shop", 2.5)
    type_cmd("ls -lh shop/data", 3)
    type_cmd("proj-hash", 5)
    touch("restored")
    waited = 0
    while not flag("after-measured") and waited < 300:
        pump(1.0)
        waited += 1
    # 7. uninstall
    mark("uninstall")
    type_cmd("clear", 0.3)
    type_cmd(UNINSTALL, 3, 300)
    type_cmd("sk", 4)
    os.write(fd, b"\x04")
    try:
        pump(2)            # bash says exit and the recorder closes: that is the normal end, not an error
    except SystemExit:
        pass
    with open(os.path.join(OUT, "markers.json"), "w") as fh:
        json.dump(marks, fh)
    touch("driver-done")


if __name__ == "__main__":
    main()
