"""Benchmark harness for AI pull request reviewers.

    python bench.py open --provider NAME --owner GITHUB_USER [--condition code|snapshot] [--cases 01 02 ...]
                         [--repeat N] [--settings "plan, model, learning off"]
    python bench.py collect --provider NAME --reviewer 'BOT_LOGIN[bot]' [--condition code|snapshot]
    python bench.py mark ATTEMPT_ID quota_stop|error|completed_quiet --note "why"

Every action is appended to ledger/events.jsonl. Re-running a command is safe: finished work is skipped.
Rules: docs/protocol.md. Decisions: decision.md.
"""

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LEDGER = ROOT / "ledger" / "events.jsonl"
PINS = ROOT / "cases" / "pins.json"
EVIDENCE = ROOT / "evidence"
SNAPSHOT_CASES = ("04", "05", "06")
WINDOW_MIN = 60   # review window, from the PR's creation time on GitHub
GRACE_MIN = 5     # wait this long after the window before finalizing, so GitHub's API has caught up
MARK_STATES = ("quota_stop", "error", "completed_quiet")


class Stop(Exception):
    """A condition that must stop the run before anything unfair or unrecoverable happens."""


def run(*cmd, input=None, check=True):
    p = subprocess.run(cmd, input=input, capture_output=True, text=True, cwd=ROOT)
    if check and p.returncode:
        raise Stop(f"command failed: {' '.join(cmd)}\n{p.stderr.strip()}")
    return p.stdout.strip() if check else (p.returncode, p.stdout.strip())


def utcnow():
    return datetime.now(timezone.utc)


def now():
    return utcnow().isoformat(timespec="seconds")


def ts(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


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


def attempts():
    """attempt_id -> its 'opened' event plus 'state' (latest terminal event, or 'open')."""
    out = {}
    for e in events():
        if e["event"] == "opened":
            out[e["attempt"]] = {**e, "state": "open"}
        elif e["event"] in ("collected", "marked") and e["attempt"] in out:
            out[e["attempt"]]["state"] = e["state"]
    return out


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


# ---------- collect: save everything, score only the reviewer's own items inside the window ----------

def gh_list(path):
    pages = json.loads(run("gh", "api", "--paginate", "--slurp", path) or "[]")
    return [item for page in pages for item in page]


def fetch_pr(repo, number):
    base = f"repos/{repo}"
    return {"pull": json.loads(run("gh", "api", f"{base}/pulls/{number}")),
            "issue_comments": gh_list(f"{base}/issues/{number}/comments"),
            "review_comments": gh_list(f"{base}/pulls/{number}/comments"),
            "reviews": gh_list(f"{base}/pulls/{number}/reviews")}


def reviewer_items(raw, reviewer, deadline=None):
    """The reviewer's posted comments and submitted reviews, oldest first; only those created by `deadline` if given."""
    items = []
    for kind, key, when in (("comment", "issue_comments", "created_at"),
                            ("inline", "review_comments", "created_at"),
                            ("review", "reviews", "submitted_at")):
        for x in raw[key]:
            if (x.get("user") or {}).get("login") != reviewer or not x.get(when):
                continue  # someone else, or a draft review that was never submitted
            if deadline and ts(x[when]) > deadline:
                continue
            items.append({"kind": kind, "id": x["id"], "at": x[when], "body": x.get("body") or "",
                          "path": x.get("path"), "line": x.get("line"), "state": x.get("state")})
    return sorted(items, key=lambda i: (i["at"], i["id"]))


def cmd_collect(a):
    todo = [x for x in attempts().values()
            if x["provider"] == a.provider and x["condition"] == a.condition and x["state"] == "open"]
    if not todo:
        print("nothing open for this provider and condition")
    for x in sorted(todo, key=lambda x: x["case"]):
        deadline = ts(x["opened_at"]) + timedelta(minutes=WINDOW_MIN)
        raw = fetch_pr(x["repo"], x["pr"])
        items = reviewer_items(raw, a.reviewer, deadline)
        label = f"{x['case']} ({x['attempt']})"
        if utcnow() < deadline + timedelta(minutes=GRACE_MIN):
            final_at = (deadline + timedelta(minutes=GRACE_MIN)).isoformat(timespec="minutes")
            print(f"{label}: {len(items)} reviewer item(s) so far; final after {final_at}")
            continue
        pull = raw["pull"]
        if pull["head"]["sha"] != x["head"] or pull["base"]["sha"] != x["base"]:
            state, reason = "error", f"PR is head {pull['head']['sha'][:12]} / base {pull['base']['sha'][:12]}, not the pinned commits"
        else:
            state, reason = ("completed" if items else "no_review"), ""
        folder = EVIDENCE / x["attempt"]
        folder.mkdir(parents=True, exist_ok=True)
        data = json.dumps(raw, indent=1, sort_keys=True) + "\n"
        (folder / "raw.json").write_text(data, newline="\n")
        late = len(reviewer_items(raw, a.reviewer)) - len(items)
        log(event="collected", attempt=x["attempt"], state=state, reviewer=a.reviewer, items=len(items),
            late_items=late, first_response_at=items[0]["at"] if items else None, deadline=deadline.isoformat(),
            raw=f"evidence/{x['attempt']}/raw.json", raw_sha256=sha256(data), reason=reason)
        print(f"{label}: {state}, {len(items)} item(s){f', {late} after the window (not scored)' if late else ''}"
              f"{f' -- {reason}' if reason else ''}")


def cmd_mark(a):
    all_attempts = attempts()
    if a.attempt not in all_attempts:
        raise Stop(f"no attempt {a.attempt} in the ledger")
    log(event="marked", attempt=a.attempt, state=a.state, previous=all_attempts[a.attempt]["state"], note=a.note)
    print(f"{a.attempt}: {all_attempts[a.attempt]['state']} -> {a.state}")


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
    c = s.add_parser("collect", help="save reviews; finalize attempts whose window has ended")
    c.add_argument("--provider", required=True, type=str.lower)
    c.add_argument("--reviewer", required=True, help="the reviewer bot's GitHub login, e.g. 'name[bot]'")
    c.add_argument("--condition", choices=["code", "snapshot"], default="code")
    c.set_defaults(f=cmd_collect, cases=[])
    m = s.add_parser("mark", help="record a terminal state by hand")
    m.add_argument("attempt")
    m.add_argument("state", choices=MARK_STATES)
    m.add_argument("--note", required=True)
    m.set_defaults(f=cmd_mark, cases=[])
    a = p.parse_args(argv)
    if a.cases is None:
        a.cases = list(SNAPSHOT_CASES) if a.condition == "snapshot" else [f"{i:02d}" for i in range(1, 9)]
    try:
        a.f(a)
    except Stop as e:
        sys.exit(f"STOPPED: {e}")


if __name__ == "__main__":
    main()
