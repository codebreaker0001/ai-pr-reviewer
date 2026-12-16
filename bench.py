"""Benchmark harness for AI pull request reviewers.

    python bench.py prepare --provider NAME --owner GITHUB_USER [--condition code|snapshot]
        # then install the reviewer's GitHub App on that repo ONLY, before opening PRs
    python bench.py open --provider NAME --owner GITHUB_USER [--condition code|snapshot] [--cases 01 02 ...]
                         [--repeat N] [--settings "plan, model, learning off"]
    python bench.py collect --provider NAME --reviewer 'BOT_LOGIN[bot]' [--condition code|snapshot]
    python bench.py mark ATTEMPT_ID quota_stop|error|completed_quiet --note "why"
    python bench.py export-claims [--redact WORD ...]     # then fill label + reason in grading/claims.csv
    python bench.py report

Every action is appended to ledger/events.jsonl. Re-running a command is safe: finished work is skipped.
Rules: docs/protocol.md. Decisions: decision.md.
"""

import argparse
import csv
import hashlib
import re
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
CLAIMS = ROOT / "grading" / "claims.csv"
MAPPING = ROOT / "grading" / "mapping.json"
KEY = ROOT / "key" / "key.json"
LABELS = ("TP", "RISK", "NOVEL", "FP", "DUP", "NOTE")
SIGNED = re.compile(r"([?&](?:amp;)?sig=)[^&\s\"')\]>]+")  # a reviewer's signed action links (e.g. re-trigger)
CLAIM_COLUMNS = ["claim", "case", "condition", "kind", "where", "text", "label", "reason"]
SNAPSHOT_CASES = ("04", "05", "06")
WINDOW_MIN = 60   # review window, from the PR's creation time on GitHub
GRACE_MIN = 5     # wait this long after the window before finalizing, so GitHub's API has caught up
MARK_STATES = ("quota_stop", "error", "completed_quiet")


class Stop(Exception):
    """A condition that must stop the run before anything unfair or unrecoverable happens."""


def run(*cmd, input=None, check=True):
    p = subprocess.run(cmd, input=input, capture_output=True, encoding="utf-8", cwd=ROOT)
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
    return [json.loads(line) for line in LEDGER.read_text(encoding="utf-8").splitlines() if line.strip()]


def log(**ev):
    LEDGER.parent.mkdir(exist_ok=True)
    with LEDGER.open("a", newline="\n", encoding="utf-8") as f:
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
            if e["event"] == "collected":
                out[e["attempt"]]["collected"] = e
    return out


# ---------- inputs: pinned commits and pinned PR text ----------

def load_pins():
    """Return pins after checking local upstream refs and case text still match them."""
    pins = json.loads(PINS.read_text(encoding="utf-8"))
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
    title = (d / "title.txt").read_text(encoding="utf-8").strip()
    body = (d / "body.md").read_text(encoding="utf-8").strip()
    if condition == "snapshot":
        body += "\n\n" + (d / "evidence.md").read_text(encoding="utf-8").strip()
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
              "--json", "number,url,createdAt,headRefOid,baseRefName,title,body")
    prs = json.loads(out or "[]")
    return prs[0] if prs else None


def cmd_prepare(a):
    """Create the private run repo with the pinned app as main, and no PRs, so the reviewer can be installed first."""
    repo = repo_name(a.owner, a.provider, a.condition)
    url = ensure_repo(repo, load_pins()["base"])
    prs = run("gh", "pr", "list", "--repo", repo, "--state", "all", "--json", "number", "--jq", "length")
    branches = [l for l in run("git", "ls-remote", "--heads", url).splitlines() if not l.endswith("refs/heads/main")]
    if prs != "0" or branches:
        raise Stop(f"{repo} already has {prs} PR(s) and {len(branches)} other branch(es); prepare needs a fresh repo")
    log(event="prepared", provider=a.provider, condition=a.condition, repo=repo)
    print(f"ready: https://github.com/{repo} (private, main = pinned base, no PRs)\n"
          f"next: install the {a.provider} GitHub App on {repo} ONLY, then run `bench.py open`")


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
            with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, newline="\n", encoding="utf-8") as f:
                f.write(body)
            run("gh", "pr", "create", "--repo", repo, "--base", "main", "--head", branch, "--title", title, "--body-file", f.name)
            Path(f.name).unlink()
            pr, recovered = find_pr(repo, branch), False
        # a reviewer may append to the body (CodeRabbit adds release notes), so the pinned text must be its prefix
        if (pr["headRefOid"] != head or pr["baseRefName"] != "main" or pr["title"] != title
                or not pr["body"].startswith(body.rstrip())):
            raise Stop(f"{repo} PR #{pr['number']} does not match the pinned head {head[:12]}, title or body")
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
            if deadline and ts(x.get("updated_at") or x[when]) > deadline:
                continue  # posted, or edited, after the window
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
        started = utcnow()  # before the fetch: a fetch that straddles the cutoff may hold a pre-cutoff snapshot
        raw = fetch_pr(x["repo"], x["pr"])
        items = reviewer_items(raw, a.reviewer, deadline)
        label = f"{x['case']} ({x['attempt']})"
        if started < deadline + timedelta(minutes=GRACE_MIN):
            final_at = (deadline + timedelta(minutes=GRACE_MIN)).isoformat(timespec="minutes")
            print(f"{label}: {len(items)} reviewer item(s) so far; final after {final_at}")
            continue
        pull, (title, body) = raw["pull"], pr_text(x["case"], x["condition"])
        everything = reviewer_items(raw, a.reviewer)
        edited = sum(1 for i in everything if ts(i["at"]) <= deadline) - len(items)
        others = sorted({(i.get("user") or {}).get("login") or "" for k in ("issue_comments", "review_comments", "reviews")
                         for i in raw[k]} - {a.reviewer})
        if not everything and any(o.endswith("[bot]") for o in others):
            raise Stop(f"{label}: nothing from {a.reviewer}, but {', '.join(others)} posted; check --reviewer")
        if pull["head"]["sha"] != x["head"] or pull["base"]["sha"] != x["base"]:
            state, reason = "error", f"PR is head {pull['head']['sha'][:12]} / base {pull['base']['sha'][:12]}, not the pinned commits"
        elif pull["title"] != title or not (pull["body"] or "").startswith(body.rstrip()):
            state, reason = "error", "PR title or body is no longer the pinned text"
        elif edited:  # its in-window text is gone, so neither its findings nor its silence can be scored
            state, reason = "error", f"{edited} in-window item(s) edited after the window"
        else:
            state, reason = ("completed" if items else "no_review"), ""
        folder = EVIDENCE / x["attempt"]
        folder.mkdir(parents=True, exist_ok=True)
        data = json.dumps(raw, indent=1, sort_keys=True) + "\n"
        (folder / "raw.json").write_text(data, newline="\n", encoding="utf-8")
        late = len(everything) - len(items)
        log(event="collected", attempt=x["attempt"], state=state, reviewer=a.reviewer, items=len(items),
            late_items=late, first_response_at=items[0]["at"] if items else None, deadline=deadline.isoformat(),
            raw=f"evidence/{x['attempt']}/raw.json", raw_sha256=sha256(data), reason=reason)
        print(f"{label}: {state}, {len(items)} item(s){f', {late} after the window (not scored)' if late else ''}"
              f"{f' -- {reason}' if reason else ''}")


def cmd_mark(a):
    all_attempts = attempts()
    if a.attempt not in all_attempts:
        raise Stop(f"no attempt {a.attempt} in the ledger")
    if a.state == "completed_quiet" and all_attempts[a.attempt]["state"] != "no_review":
        raise Stop(f"completed_quiet only replaces no_review; {a.attempt} is {all_attempts[a.attempt]['state']}")
    log(event="marked", attempt=a.attempt, state=a.state, previous=all_attempts[a.attempt]["state"], note=a.note)
    print(f"{a.attempt}: {all_attempts[a.attempt]['state']} -> {a.state}")


# ---------- grading: blind claims file, then outcomes computed from labels + key ----------

def read_raw(x):
    """The saved raw review for a collected attempt, after checking it still matches its ledger hash."""
    c = x["collected"]
    data = (EVIDENCE / x["attempt"] / "raw.json").read_text(encoding="utf-8")
    if sha256(data) != c["raw_sha256"]:
        raise Stop(f"{c['raw']} no longer matches the SHA-256 in the ledger")
    return json.loads(data)


def scorable_items(x):
    """The reviewer's in-window items with text: exactly the ones that become claims."""
    c = x["collected"]
    return [i for i in reviewer_items(read_raw(x), c["reviewer"], ts(c["deadline"])) if i["body"].strip()]


def claim_id(aid, item):
    return hashlib.sha1(f"{aid}|{item['kind']}|{item['id']}".encode()).hexdigest()[:8]


def read_claims():
    if not CLAIMS.exists():
        return {}
    with CLAIMS.open(newline="", encoding="utf-8") as f:
        return {r["claim"]: r for r in csv.DictReader(f)}


def cmd_export_claims(a):
    old, mapping, rows = read_claims(), {}, []
    for x in attempts().values():
        if x["state"] != "completed":
            continue
        c = x["collected"]
        words = sorted({x["provider"], c["reviewer"], c["reviewer"].removesuffix("[bot]"), *a.redact}, key=len, reverse=True)
        hide = re.compile("|".join(re.escape(w) for w in words if w), re.IGNORECASE)
        for item in scorable_items(x):  # a bare approval is a response, but has nothing to label
            cid = claim_id(x["attempt"], item)
            mapping[cid] = {"attempt": x["attempt"], "provider": x["provider"], "item": item["id"]}
            prev = old.get(cid, {})
            rows.append({"claim": cid, "case": x["case"], "condition": x["condition"], "kind": item["kind"],
                         "where": f"{item['path']}:{item['line']}" if item["path"] else "",
                         "text": SIGNED.sub(r"\1[REDACTED]", hide.sub("[REDACTED]", item["body"].strip())),
                         "label": prev.get("label", ""), "reason": prev.get("reason", "")})
    rows.sort(key=lambda r: r["claim"])  # hash order: reviewers are interleaved, not grouped
    CLAIMS.parent.mkdir(exist_ok=True)
    tmp = CLAIMS.with_name(CLAIMS.name + ".tmp")  # labels are typed by hand: never truncate them mid-write
    with tmp.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, CLAIM_COLUMNS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    tmp.replace(CLAIMS)
    MAPPING.write_text(json.dumps(mapping, indent=1, sort_keys=True) + "\n", newline="\n", encoding="utf-8")
    kept = sum(1 for r in rows if r["label"])
    print(f"{len(rows)} claims in {CLAIMS.name} ({kept} already labelled); "
          f"mapping in {MAPPING.name} -- don't open it until labelling is done")


def outcome(key_case, condition, labels):
    """Protocol section 5, mechanically."""
    if key_case["defect"] is None:
        return "FALSE_ALARM" if "FP" in labels else "QUIET_OK"
    if key_case["determinable"].get(condition, False):
        return "CAUGHT" if "TP" in labels else "PARTIAL" if "RISK" in labels else "MISSED"
    return "FLAGGED" if {"TP", "RISK"} & set(labels) else "UNDETERMINABLE"


def score():
    """attempt_id -> (attempt, cell text, labels). Fails if a label is not one of LABELS."""
    key = json.loads(KEY.read_text(encoding="utf-8"))["cases"]
    claims = read_claims()
    # claim ids are recomputed from the hashed raw evidence; mapping.json is for people, never trusted here
    expected = {aid: {claim_id(aid, i) for i in scorable_items(x)}
                for aid, x in attempts().items() if x.get("collected", {}).get("state") == "completed"}
    owner = {cid: aid for aid, ids in expected.items() for cid in ids}
    by_attempt = {}
    for cid, row in claims.items():
        if row["label"] and row["label"] not in LABELS:
            raise Stop(f"claim {cid}: label {row['label']!r} is not one of {', '.join(LABELS)}")
        if cid not in owner:
            raise Stop(f"claim {cid} is not an item of any collected review; re-run export-claims")
        by_attempt.setdefault(owner[cid], []).append(row["label"])
    out = {}
    for aid, x in attempts().items():
        labels = by_attempt.get(aid, [])
        state = x["state"]
        if state == "open":
            cell = "pending"
        elif state == "completed" and ("" in labels or len(labels) < len(expected[aid])):  # not exported yet
            cell = "ungraded"
        elif state in ("completed", "completed_quiet"):
            cell = outcome(key[x["case"]], x["condition"], labels)
        else:
            cell = state  # no_review, quota_stop, error: shown, never scored
        out[aid] = (x, cell, labels)
    return out


def cmd_report(a):
    scored = score()
    cases = {"code": [f"{i:02d}" for i in range(1, 9)], "snapshot": list(SNAPSHOT_CASES)}
    done = ("completed", "completed_quiet")
    lines = []
    for cond, cols in cases.items():
        rows = {}
        for x, cell, _ in scored.values():
            if x["condition"] == cond:
                rows.setdefault((x["provider"], x["repeat"]), {})[x["case"]] = cell
        if not rows:
            continue
        lines += [f"### Condition: {cond}", "", "| Reviewer | " + " | ".join(cols) + " |", "|---" * (len(cols) + 1) + "|"]
        for (prov, rep), cells in sorted(rows.items()):
            name = prov + (f" (repeat {rep})" if rep else "")
            lines.append(f"| {name} | " + " | ".join(cells.get(c, "not attempted") for c in cols) + " |")
        xs = [x for x, _, _ in scored.values() if x["condition"] == cond]
        first = [x for x in xs if x["repeat"] == 0 and x["state"] in done]
        count = lambda s: sum(1 for x in xs if x["state"] == s)
        lines += ["", "| Count | Value |", "|---|---|",
                  f"| Distinct reviewers with a completed review | {len({x['provider'] for x in first})} |",
                  f"| Distinct cases with a completed review | {len({x['case'] for x in first})} |",
                  f"| Completed reviewer-case pairs (first runs) | {len(first)} |",
                  f"| Completed repeats | {sum(1 for x in xs if x['repeat'] and x['state'] in done)} |",
                  f"| No review / quota stop / error / pending | {count('no_review')} / {count('quota_stop')} / "
                  f"{count('error')} / {count('open')} |", ""]
    per = {}
    for x, _, labels in scored.values():
        if x["state"] not in done:
            continue  # error / quota_stop after grading: its old labels no longer count
        for lab in labels:
            per.setdefault(x["provider"], dict.fromkeys(LABELS + ("unlabelled",), 0))[lab or "unlabelled"] += 1
    if per:
        lines += ["### Labels per reviewer (all cases, all conditions)", "",
                  "| Reviewer | " + " | ".join(LABELS) + " | unlabelled |", "|---" * (len(LABELS) + 2) + "|"]
        lines += [f"| {p} | " + " | ".join(str(n) for n in c.values()) + " |" for p, c in sorted(per.items())]
    print("\n".join(lines) if lines else "nothing opened yet")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(required=True, dest="command")
    r = s.add_parser("prepare", help="create the private run repo, without PRs")
    r.add_argument("--provider", required=True, type=str.lower)
    r.add_argument("--owner", required=True)
    r.add_argument("--condition", choices=["code", "snapshot"], default="code")
    r.set_defaults(f=cmd_prepare, cases=[])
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
    e = s.add_parser("export-claims", help="write grading/claims.csv with reviewer names hidden")
    e.add_argument("--redact", nargs="*", default=[], help="extra words to hide, e.g. product names")
    e.set_defaults(f=cmd_export_claims, cases=[])
    s.add_parser("report", help="print outcomes and counts").set_defaults(f=cmd_report, cases=[])
    a = p.parse_args(argv)
    if a.cases is None:
        a.cases = list(SNAPSHOT_CASES) if a.condition == "snapshot" else [f"{i:02d}" for i in range(1, 9)]
    try:
        a.f(a)
    except Stop as e:
        sys.exit(f"STOPPED: {e}")


if __name__ == "__main__":
    main()
