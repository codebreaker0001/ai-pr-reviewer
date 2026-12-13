"""Tests for bench.py. GitHub and git are replaced by an in-memory fake; nothing real is touched.

Run: python -m unittest discover -s tests -v
"""

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import bench  # noqa: E402

PINS = json.loads((ROOT / "cases" / "pins.json").read_text())


class FakeGitHub:
    """Just enough of git + gh for bench.py: repos, branches, PRs, and local upstream refs."""

    def __init__(self):
        self.repos = {}
        self.refs = {"base": PINS["base"], **{n: c["head"] for n, c in PINS["cases"].items()}}
        self.calls = []
        self.clock = 0

    def run(self, *cmd, input=None, check=True):
        self.calls.append(cmd)
        out = self.handle(list(cmd))
        code, text = out if isinstance(out, tuple) else (0, out)
        if check and code:
            raise bench.Stop(f"fake failure: {cmd}")
        return text if check else (code, text)

    def handle(self, c):
        if c[:2] == ["git", "rev-parse"]:
            sha = self.refs.get(c[-1].rsplit("/", 1)[-1])
            return (0, sha) if sha else (1, "")
        if c[:2] == ["git", "fetch"]:
            return ""
        if c[:3] == ["gh", "repo", "view"]:
            r = self.repos.get(c[3])
            return (0, r["visibility"]) if r else (1, "")
        if c[:3] == ["gh", "repo", "create"]:
            self.repos[c[3]] = {"visibility": "PRIVATE" if "--private" in c else "PUBLIC", "branches": {}, "prs": []}
            return ""
        if c[:2] == ["git", "ls-remote"]:
            sha = self.repo_of(c[2])["branches"].get("main")
            return f"{sha}\trefs/heads/main" if sha else ""
        if c[:2] == ["git", "push"]:
            sha, ref = c[-1].split(":")
            self.repo_of(c[-2])["branches"][ref.removeprefix("refs/heads/")] = sha
            return ""
        if c[:3] == ["gh", "pr", "list"]:
            r, head = self.repos[c[c.index("--repo") + 1]], c[c.index("--head") + 1]
            return json.dumps([p for p in r["prs"] if p["head"] == head])
        if c[:3] == ["gh", "pr", "create"]:
            repo, head = c[c.index("--repo") + 1], c[c.index("--head") + 1]
            r = self.repos[repo]
            self.clock += 1
            n = len(r["prs"]) + 1
            r["prs"].append({"number": n, "url": f"https://github.com/{repo}/pull/{n}", "head": head,
                             "createdAt": f"2026-12-13T10:00:{self.clock:02d}Z", "headRefOid": r["branches"][head],
                             "baseRefName": c[c.index("--base") + 1], "title": c[c.index("--title") + 1],
                             "body": Path(c[c.index("--body-file") + 1]).read_text(),
                             "base_sha": r["branches"]["main"], "issue_comments": [], "review_comments": [], "reviews": []})
            return ""
        if c[:2] == ["gh", "api"]:
            parts = c[-1].split("/")  # repos/OWNER/NAME/(pulls|issues)/N[/kind]
            pr = self.repos["/".join(parts[1:3])]["prs"][int(parts[4]) - 1]
            if len(parts) == 5:
                return json.dumps({"head": {"sha": pr["headRefOid"]}, "base": {"sha": pr["base_sha"]}})
            key = {"issues/comments": "issue_comments", "pulls/comments": "review_comments", "pulls/reviews": "reviews"}
            return json.dumps([pr[key[f"{parts[3]}/{parts[5]}"]]])  # --slurp: a list of pages
        raise AssertionError(f"unexpected command {c}")

    def post(self, case, kind, login, at, body="", **extra):
        pr = next(p for r in self.repos.values() for p in r["prs"] if p["head"] == f"case-{case}")
        when = "submitted_at" if kind == "reviews" else "created_at"
        pr[kind].append({"id": len(pr[kind]) + 100, "user": {"login": login}, when: at, "body": body, **extra})

    def repo_of(self, url):
        return self.repos[url.removeprefix("https://github.com/").removesuffix(".git")]


class OpenTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.gh = FakeGitHub()
        for p in (mock.patch.object(bench, "run", self.gh.run),
                  mock.patch.object(bench, "LEDGER", self.tmp / "events.jsonl")):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.tmp)

    def open(self, *args):
        bench.main(["open", "--provider", "demo", "--owner", "me", *args])

    def opened(self):
        return [e for e in bench.events() if e["event"] == "opened"]

    def test_opens_eight_prs_in_a_new_private_repo(self):
        self.open()
        repo = self.gh.repos["me/reports-demo-code"]
        self.assertEqual(repo["visibility"], "PRIVATE")
        self.assertEqual(repo["branches"]["main"], PINS["base"])
        self.assertEqual(len(repo["prs"]), 8)
        self.assertEqual(len(self.opened()), 8)
        pr3 = next(p for p in repo["prs"] if p["head"] == "case-03")
        self.assertEqual(pr3["headRefOid"], PINS["cases"]["03"]["head"])
        self.assertEqual(pr3["title"], "Batch queued deliveries")

    def test_main_is_pushed_before_any_case_branch(self):
        self.open()
        pushes = [c[-1] for c in self.gh.calls if c[:2] == ("git", "push")]
        self.assertTrue(pushes[0].endswith(":refs/heads/main"))

    def test_rerun_opens_nothing_new(self):
        self.open()
        self.gh.calls.clear()
        self.open()
        self.assertFalse([c for c in self.gh.calls if c[:3] == ("gh", "pr", "create")])
        self.assertEqual(len(self.opened()), 8)

    def test_interrupted_run_recovers_existing_pr_instead_of_duplicating(self):
        self.open("--cases", "03")
        bench.LEDGER.write_text("")  # PR exists on GitHub, but the ledger line was lost
        self.open("--cases", "03")
        self.assertEqual(len(self.gh.repos["me/reports-demo-code"]["prs"]), 1)
        self.assertTrue(self.opened()[0]["recovered"])

    def test_public_repo_stops_the_run(self):
        self.gh.repos["me/reports-demo-code"] = {"visibility": "PUBLIC", "branches": {}, "prs": []}
        with self.assertRaises(SystemExit):
            self.open()
        self.assertEqual(self.opened(), [])

    def test_upstream_moved_stops_the_run(self):
        self.gh.refs["05"] = "f" * 40
        with self.assertRaises(SystemExit):
            self.open()
        self.assertNotIn("me/reports-demo-code", self.gh.repos)

    def test_changed_case_text_stops_the_run(self):
        pins = json.loads(json.dumps(PINS))
        pins["cases"]["02"]["body_sha256"] = "0" * 64
        fake = self.tmp / "pins.json"
        fake.write_text(json.dumps(pins))
        with mock.patch.object(bench, "PINS", fake), self.assertRaises(SystemExit):
            self.open()

    def test_snapshot_adds_evidence_and_only_runs_04_to_06(self):
        self.open("--condition", "snapshot")
        prs = self.gh.repos["me/reports-demo-snapshot"]["prs"]
        self.assertEqual(sorted(p["head"] for p in prs), ["case-04", "case-05", "case-06"])
        self.assertIn('"max_rows_per_request": 40', next(p for p in prs if p["head"] == "case-05")["body"])
        with self.assertRaises(SystemExit):
            self.open("--condition", "snapshot", "--cases", "01")

    def test_code_condition_never_contains_evidence(self):
        self.open("--cases", "05")
        self.assertNotIn("max_rows_per_request", self.gh.repos["me/reports-demo-code"]["prs"][0]["body"])

    def test_repeat_is_a_separate_attempt_and_pr(self):
        self.open("--cases", "03")
        self.open("--cases", "03", "--repeat", "1")
        ids = {e["attempt"] for e in self.opened()}
        self.assertEqual(len(ids), 2)
        self.assertEqual(sorted(p["head"] for p in self.gh.repos["me/reports-demo-code"]["prs"]), ["case-03", "case-03-r1"])

    def test_wrong_main_in_existing_repo_stops_the_run(self):
        self.gh.repos["me/reports-demo-code"] = {"visibility": "PRIVATE", "branches": {"main": "a" * 40}, "prs": []}
        with self.assertRaises(SystemExit):
            self.open()




BOT = "reviewer-bot[bot]"


class CollectTests(unittest.TestCase):
    """PR for case 01 is created at 10:00:01, so its window ends at 11:00:01 and it finalizes after 11:05:01."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.gh = FakeGitHub()
        self.clock = bench.ts("2026-12-13T10:30:00Z")
        for p in (mock.patch.object(bench, "run", self.gh.run),
                  mock.patch.object(bench, "LEDGER", self.tmp / "events.jsonl"),
                  mock.patch.object(bench, "EVIDENCE", self.tmp / "evidence"),
                  mock.patch.object(bench, "utcnow", lambda: self.clock)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.tmp)
        bench.main(["open", "--provider", "demo", "--owner", "me", "--cases", "01"])
        self.aid = next(iter(bench.attempts()))

    def collect(self, at):
        self.clock = bench.ts(at)
        bench.main(["collect", "--provider", "demo", "--reviewer", BOT])

    def result(self):
        return [e for e in bench.events() if e["event"] == "collected"]

    def test_nothing_is_final_before_the_window_ends(self):
        self.gh.post("01", "issue_comments", BOT, "2026-12-13T10:05:00Z", "a finding")
        self.collect("2026-12-13T10:50:00Z")
        self.assertEqual(self.result(), [])
        self.assertEqual(bench.attempts()[self.aid]["state"], "open")

    def test_only_the_reviewers_items_inside_the_window_count(self):
        self.gh.post("01", "issue_comments", "me", "2026-12-13T10:01:00Z", "please review")         # a person
        self.gh.post("01", "review_comments", BOT, "2026-12-13T10:04:00Z", "skips ties", path="reports.py", line=45)
        self.gh.post("01", "reviews", BOT, None, "draft", state="PENDING")                          # never submitted
        self.gh.post("01", "issue_comments", BOT, "2026-12-13T11:20:00Z", "late thought")          # after the window
        self.collect("2026-12-13T12:00:00Z")
        [r] = self.result()
        self.assertEqual((r["state"], r["items"], r["late_items"]), ("completed", 1, 1))
        self.assertEqual(r["first_response_at"], "2026-12-13T10:04:00Z")
        raw = (self.tmp / "evidence" / self.aid / "raw.json").read_text()
        self.assertEqual(bench.sha256(raw), r["raw_sha256"])
        self.assertIn("please review", raw)  # everything is saved, even what isn't scored

    def test_silence_is_no_review(self):
        self.collect("2026-12-13T11:06:00Z")
        self.assertEqual(self.result()[0]["state"], "no_review")

    def test_text_free_approval_is_a_completed_review(self):
        self.gh.post("01", "reviews", BOT, "2026-12-13T10:03:00Z", "", state="APPROVED")
        self.collect("2026-12-13T11:06:00Z")
        self.assertEqual((self.result()[0]["state"], self.result()[0]["items"]), ("completed", 1))

    def test_result_does_not_depend_on_when_collect_runs(self):
        self.gh.post("01", "issue_comments", BOT, "2026-12-13T10:59:00Z", "just inside")
        self.collect("2026-12-16T09:00:00Z")  # three days later
        self.assertEqual(self.result()[0]["items"], 1)

    def test_moved_head_is_an_error_not_a_review(self):
        self.gh.repos["me/reports-demo-code"]["prs"][0]["headRefOid"] = "b" * 40
        self.gh.post("01", "issue_comments", BOT, "2026-12-13T10:05:00Z", "a finding")
        self.collect("2026-12-13T11:06:00Z")
        self.assertEqual(self.result()[0]["state"], "error")

    def test_final_attempts_are_not_collected_again(self):
        self.collect("2026-12-13T11:06:00Z")
        self.gh.post("01", "issue_comments", BOT, "2026-12-13T10:05:00Z", "appeared later in the API")
        self.collect("2026-12-13T11:30:00Z")
        self.assertEqual(len(self.result()), 1)

    def test_mark_records_a_manual_state(self):
        bench.main(["mark", self.aid, "quota_stop", "--note", "free credits used up"])
        self.assertEqual(bench.attempts()[self.aid]["state"], "quota_stop")
        self.collect("2026-12-13T11:06:00Z")  # no longer open, so collect leaves it alone
        self.assertEqual(self.result(), [])

    def test_mark_needs_a_known_attempt_and_a_note(self):
        with self.assertRaises(SystemExit):
            bench.main(["mark", "nope", "error", "--note", "x"])
        with self.assertRaises(SystemExit):
            bench.main(["mark", self.aid, "error"])


if __name__ == "__main__":
    unittest.main()
