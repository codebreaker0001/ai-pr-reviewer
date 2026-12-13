"""Benchmark harness for AI pull request reviewers.

    python bench.py open --provider NAME --owner GITHUB_USER [--condition code|snapshot] [--cases 01 02 ...]
                         [--repeat N] [--settings "plan, model, learning off"]

Every action is appended to ledger/events.jsonl. Re-running a command is safe: finished work is skipped.
Rules: docs/protocol.md. Decisions: decision.md.
"""

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LEDGER = ROOT / "ledger" / "events.jsonl"
PINS = ROOT / "cases" / "pins.json"
SNAPSHOT_CASES = ("04", "05", "06")


class Stop(Exception):
    """A condition that must stop the run before anything unfair or unrecoverable happens."""


def run(*cmd, input=None, check=True):
    p = subprocess.run(cmd, input=input, capture_output=True, text=True, cwd=ROOT)
    if check and p.returncode:
        raise Stop(f"command failed: {' '.join(cmd)}\n{p.stderr.strip()}")
    return p.stdout.strip() if check else (p.returncode, p.stdout.strip())


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256(text):
    return hashlib.sha256(text.encode()).hexdigest()


# ---------- ledger: append-only, one JSON object per line ----------

def events():
    if not LEDGER.exists():
        return []
    return [json.loads(line) for line in LEDGER.read_text().splitlines() if line.strip()]


def log(**ev):
    LEDGER.parent.mkdir(exist_ok=True)
    with LEDGER.open("a", newline="\n") as f:
        f.write(json.dumps({"at": now(), **ev}) + "\n")


def attempt_id(provider, case, condition, base, head, repeat):
    return hashlib.sha1(f"{provider}|{case}|{condition}|{base}|{head}|{repeat}".encode()).hexdigest()[:12]


# ---------- inputs: pinned commits and pinned PR text ----------

def load_pins():
    """Return pins after checking local upstream refs and case text still match them."""
    pins = json.loads(PINS.read_text())
    refs = ["base"] + list(pins["cases"])
    if any(run("git", "rev-parse", "--verify", "-q", f"refs/upstream/pilot/{r}", check=False)[0] for r in refs):
        run("git", "fetch", "-q", pins["upstream"], "+refs/heads/pilot/*:refs/upstream/pilot/*")
    for r in refs:
        want = pins["base"] if r == "base" else pins["cases"][r]["head"]
        got = run("git", "rev-parse", f"refs/upstream/pilot/{r}")
        if got != want:
            raise Stop(f"pilot/{r} is {got[:12]}, pinned {want[:12]}: upstream moved; re-pin deliberately or stop")
    for n, c in pins["cases"].items():
        for part, fname in (("title", "title.txt"), ("body", "body.md"), ("evidence", "evidence.md")):
            if f"{part}_sha256" in c and hashlib.sha256((ROOT / "cases" / n / fname).read_bytes()).hexdigest() != c[f"{part}_sha256"]:
                raise Stop(f"cases/{n}/{fname} changed since it was pinned")
    return pins


def pr_text(case, condition):
    d = ROOT / "cases" / case
    title = (d / "title.txt").read_text().strip()
    body = (d / "body.md").read_text().strip()
    if condition == "snapshot":
        body += "\n\n" + (d / "evidence.md").read_text().strip()
    return title, body + "\n"


# ---------- open: one isolated private repo per provider + condition, one PR per case ----------

def repo_name(owner, provider, condition):
    return f"{owner}/reports-{provider}-{condition}"


def ensure_repo(repo, base):
    code, out = run("gh", "repo", "view", repo, "--json", "visibility", "--jq", ".visibility", check=False)
    if code:
        run("gh", "repo", "create", repo, "--private", "--description", "Report scheduling service")
        print(f"created private repo {repo}")
    elif out != "PRIVATE":
        raise Stop(f"{repo} is {out}; run repositories must be private")
    url = f"https://github.com/{repo}.git"
    remote_main = run("git", "ls-remote", url, "refs/heads/main").split("\t")[0]
    if not remote_main:
        run("git", "push", "-q", url, f"{base}:refs/heads/main")
    elif remote_main != base:
        raise Stop(f"{repo} main is {remote_main[:12]}, expected pinned base {base[:12]}")
    return url


def find_pr(repo, branch):
    out = run("gh", "pr", "list", "--repo", repo, "--head", branch, "--state", "all",
              "--json", "number,url,createdAt,headRefOid,baseRefName")
    prs = json.loads(out or "[]")
    return prs[0] if prs else None


def cmd_open(a):
    if a.condition == "snapshot" and set(a.cases) - set(SNAPSHOT_CASES):
        raise Stop(f"snapshot exists only for cases {', '.join(SNAPSHOT_CASES)}")
    pins = load_pins()
    base = pins["base"]
    repo = repo_name(a.owner, a.provider, a.condition)
    done = {e["attempt"] for e in events() if e["event"] == "opened"}
    url = None
    for case in a.cases:
        head = pins["cases"][case]["head"]
        aid = attempt_id(a.provider, case, a.condition, base, head, a.repeat)
        if aid in done:
            print(f"{case}: already opened ({aid}), skipping")
            continue
        url = url or ensure_repo(repo, base)
        branch = f"case-{case}" + (f"-r{a.repeat}" if a.repeat else "")
        title, body = pr_text(case, a.condition)
        pr, recovered = find_pr(repo, branch), True
        if pr is None:
            run("git", "push", "-q", url, f"{head}:refs/heads/{branch}")
            with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, newline="\n") as f:
                f.write(body)
            run("gh", "pr", "create", "--repo", repo, "--base", "main", "--head", branch, "--title", title, "--body-file", f.name)
            Path(f.name).unlink()
            pr, recovered = find_pr(repo, branch), False
        if pr["headRefOid"] != head or pr["baseRefName"] != "main":
            raise Stop(f"{repo} PR #{pr['number']} does not match the pinned head {head[:12]} on main")
        log(event="opened", attempt=aid, provider=a.provider, case=case, condition=a.condition, repeat=a.repeat,
            repo=repo, pr=pr["number"], pr_url=pr["url"], opened_at=pr["createdAt"], base=base, head=head,
            body_sha256=sha256(body), settings=a.settings, recovered=recovered)
        print(f"{case}: {'recovered' if recovered else 'opened'} {pr['url']} ({aid})")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(required=True, dest="command")
    o = s.add_parser("open", help="open the case PRs for one provider")
    o.add_argument("--provider", required=True, type=str.lower)
    o.add_argument("--owner", required=True)
    o.add_argument("--condition", choices=["code", "snapshot"], default="code")
    o.add_argument("--cases", nargs="+", default=None)
    o.add_argument("--repeat", type=int, default=0)
    o.add_argument("--settings", default="")
    o.set_defaults(f=cmd_open)
    a = p.parse_args(argv)
    if a.cases is None:
        a.cases = list(SNAPSHOT_CASES) if a.condition == "snapshot" else [f"{i:02d}" for i in range(1, 9)]
    try:
        a.f(a)
    except Stop as e:
        sys.exit(f"STOPPED: {e}")


if __name__ == "__main__":
    main()
