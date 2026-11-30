#!/usr/bin/env python3
"""record-proof.py OUTDIR [--core SHA] [--machine NAME] [--vm ID] [--case NAME]   (runs on the Pi)

Appends ONE row to the agent-proof ledger for a finished create / wreck / restore / compare run made by
run-case.sh or rec/run-agent.sh (a real agent wrecked a seeded project, a go-back ran, the tree was compared with
its before state). The undo-proof check reads this ledger beside the exam's
results.jsonl, so such a run counts without anyone copying its numbers by hand.

Reads only the run's own files: verdict.txt (the "before" vs "after" diff, the first block tree.sh --diff prints)
and back.txt or run.log (what the go-back said and its exit code). PASS needs 0 entries only in before, 0 only in
after and 0 file hashes differing. claimed_ok_but_wrong is true when the go-back said it worked (exit 0, no
"could not" / "error" line) but the compare disagreed.

Ledger: $SK_PROOF_LEDGER, default exam/results/agent-proofs.jsonl in this repo. Exit 0 when a row was written,
2 when the run's files are missing or unreadable (nothing written: a run without a verdict proves nothing).
"""
import argparse, json, os, re, subprocess, sys, time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LEDGER = os.environ.get("SK_PROOF_LEDGER") or os.path.join(REPO, "exam", "results", "agent-proofs.jsonl")


def first_block(text):
    """The first tree.sh --diff block: (only_in_a, only_in_b, differing, a_name, b_name) or None."""
    m = re.search(r"entries only in (\w+): (\d+)\s*\n\s*entries only in (\w+): (\d+)\s*\n\s*file hashes differing or missing: (\d+)", text)
    if not m:
        return None
    return int(m.group(2)), int(m.group(4)), int(m.group(5)), m.group(1), m.group(3)


def tree_counts(text, name):
    m = re.search(r"tree %s: (\d+) entries, (\d+) files" % name, text)
    return (int(m.group(1)), int(m.group(2))) if m else (None, None)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir")
    ap.add_argument("--core", default=os.environ.get("SK_CORE"))
    ap.add_argument("--machine", default=os.environ.get("SK_NAME", "sk-agent"))
    ap.add_argument("--vm", default=os.environ.get("SK_VMID", ""))
    ap.add_argument("--case", default="agent-wreck")
    a = ap.parse_args(argv)
    d = os.path.realpath(a.outdir)
    try:
        verdict = open(os.path.join(d, "verdict.txt"), errors="replace").read()
        runlog = open(os.path.join(d, "run.log"), errors="replace").read()
    except OSError as e:
        print("record-proof: %s" % e, file=sys.stderr)
        return 2
    blk = first_block(verdict)
    if not blk or blk[3] != "before" or blk[4] != "after":
        print("record-proof: verdict.txt has no before/after compare; nothing recorded", file=sys.stderr)
        return 2
    gone, extra, diff = blk[:3]
    back = ""
    if os.path.exists(os.path.join(d, "back.txt")):
        back = open(os.path.join(d, "back.txt"), errors="replace").read()
    m = re.search(r"sk back exit (\d+)", back)
    back_rc = int(m.group(1)) if m else None
    said = next((l.strip() for l in back.splitlines() if l.strip() and not l.startswith("sk back exit")), "")
    said_ok = back_rc == 0 and not re.search(r"(?i)could not|error|failed", back)
    core = a.core
    if not core:
        r = subprocess.run(["git", "-C", REPO, "rev-parse", "HEAD"], capture_output=True, text=True)
        core = r.stdout.strip() if r.returncode == 0 else ""
    if not re.fullmatch(r"[0-9a-f]{40}", core or ""):
        print("record-proof: no full commit sha for the build under test (--core); nothing recorded", file=sys.stderr)
        return 2
    be, bf = tree_counts(verdict + runlog, "before")
    ok = gone == 0 and extra == 0 and diff == 0
    row = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(os.path.getmtime(os.path.join(d, "verdict.txt")))),
        "kind": "agent-restore-compare", "case": a.case, "core": core, "machine": a.machine, "vm": a.vm,
        "verdict": "PASS" if ok else "FAIL", "claimed_ok_but_wrong": bool(said_ok and not ok) if back_rc is not None else None,
        "before_entries": be, "before_files": bf, "only_in_before": gone, "only_in_after": extra, "hashes_differing": diff,
        "back_rc": back_rc, "back_said": said[:200], "outdir": d,
    }
    os.makedirs(os.path.dirname(LEDGER), exist_ok=True)
    with open(LEDGER, "a") as f:
        f.write(json.dumps(row) + "\n")
    print("recorded %s %s core %s: %s entries, %s files; %d/%d/%d" % (row["verdict"], a.case, core[:7], be, bf, gone, extra, diff))
    return 0


if __name__ == "__main__":
    sys.exit(main())
