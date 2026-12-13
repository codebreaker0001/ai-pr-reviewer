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
                             "body": Path(c[c.index("--body-file") + 1]).read_text()})
            return ""
        raise AssertionError(f"unexpected command {c}")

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


if __name__ == "__main__":
    unittest.main()
