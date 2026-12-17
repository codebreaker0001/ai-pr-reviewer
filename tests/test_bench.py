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
        if c[:3] == ["git", "ls-remote", "--heads"]:
            return "\n".join(f"{sha}\trefs/heads/{b}" for b, sha in self.repo_of(c[3])["branches"].items())
        if c[:2] == ["git", "ls-remote"]:
            sha = self.repo_of(c[2])["branches"].get("main")
            return f"{sha}\trefs/heads/main" if sha else ""
        if c[:2] == ["git", "push"]:
            sha, ref = c[-1].split(":")
            self.repo_of(c[-2])["branches"][ref.removeprefix("refs/heads/")] = sha
            return ""
        if c[:3] == ["gh", "pr", "list"] and "--head" not in c:  # --json number --jq length
            return str(len(self.repos[c[c.index("--repo") + 1]]["prs"]))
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
                return json.dumps({"head": {"sha": pr["headRefOid"]}, "base": {"sha": pr["base_sha"]},
                                   "title": pr["title"], "body": pr["body"]})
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

    def test_recovered_pr_with_other_text_stops_the_run(self):
        self.open("--cases", "03")
        bench.LEDGER.write_text("")
        pr = self.gh.repos["me/reports-demo-code"]["prs"][0]
        pr["body"] += "\n\n## Summary by a reviewer bot"  # appended by a reviewer: still the pinned text
        self.open("--cases", "03")
        bench.LEDGER.write_text("")
        pr["body"] = "edited by hand"
        with self.assertRaises(SystemExit):
            self.open("--cases", "03")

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

    def test_prepare_makes_the_repo_without_prs_then_open_reuses_it(self):
        bench.main(["prepare", "--provider", "demo", "--owner", "me"])
        repo = self.gh.repos["me/reports-demo-code"]
        self.assertEqual((repo["visibility"], repo["branches"], repo["prs"]), ("PRIVATE", {"main": PINS["base"]}, []))
        self.open()
        self.assertEqual(len(repo["prs"]), 8)
        self.assertEqual(sum(1 for c in self.gh.calls if c[:3] == ("gh", "repo", "create")), 1)

    def test_prepare_refuses_a_repo_left_over_from_another_run(self):
        self.open("--cases", "03")
        with self.assertRaises(SystemExit):
            bench.main(["prepare", "--provider", "demo", "--owner", "me"])


class RunTests(unittest.TestCase):
    def test_output_is_read_as_utf8_whatever_the_locale(self):
        out = bench.run(sys.executable, "-c", "import sys; sys.stdout.buffer.write('\u00b7 \u2019 \U0001F7E1'.encode())")
        self.assertEqual(out, "\u00b7 \u2019 \U0001F7E1")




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

    def test_comment_edited_after_the_window_is_late(self):
        self.gh.post("01", "issue_comments", BOT, "2026-12-13T10:05:00Z", "placeholder, rewritten later",
                     updated_at="2026-12-13T11:10:00Z")
        self.collect("2026-12-13T12:00:00Z")
        [r] = self.result()
        self.assertEqual((r["state"], r["items"], r["late_items"]), ("error", 0, 1))  # not no_review: it did respond
        self.assertIn("edited after the window", r["reason"])

    def test_changed_pr_text_is_an_error(self):
        self.gh.repos["me/reports-demo-code"]["prs"][0]["body"] = "someone rewrote the description"
        self.gh.post("01", "issue_comments", BOT, "2026-12-13T10:05:00Z", "a finding")
        self.collect("2026-12-13T11:06:00Z")
        self.assertEqual(self.result()[0]["state"], "error")

    def test_mistyped_reviewer_stops_instead_of_no_review(self):
        self.gh.post("01", "issue_comments", BOT, "2026-12-13T10:05:00Z", "a finding")
        self.clock = bench.ts("2026-12-13T11:06:00Z")
        with self.assertRaises(SystemExit):
            bench.main(["collect", "--provider", "demo", "--reviewer", "reveiwer-bot[bot]"])
        self.assertEqual(self.result(), [])

    def test_fetch_that_straddles_the_cutoff_is_not_final(self):
        fetch = bench.fetch_pr
        def slow_fetch(*args):  # starts a second before 11:05:01, returns after it
            self.clock = bench.ts("2026-12-13T11:06:00Z")
            return fetch(*args)
        with mock.patch.object(bench, "fetch_pr", slow_fetch):
            self.collect("2026-12-13T11:05:00Z")
        self.assertEqual(self.result(), [])
        self.assertEqual(bench.attempts()[self.aid]["state"], "open")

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

    def test_only_no_review_can_become_completed_quiet(self):
        with self.assertRaises(SystemExit):  # still open: the window and pin checks have not run
            bench.main(["mark", self.aid, "completed_quiet", "--note", "x"])
        self.collect("2026-12-13T11:06:00Z")
        bench.main(["mark", self.aid, "completed_quiet", "--note", "check run says no findings"])
        self.assertEqual(bench.attempts()[self.aid]["state"], "completed_quiet")

    def test_mark_needs_a_known_attempt_and_a_note(self):
        with self.assertRaises(SystemExit):
            bench.main(["mark", "nope", "error", "--note", "x"])
        with self.assertRaises(SystemExit):
            bench.main(["mark", self.aid, "error"])


class GradingTests(unittest.TestCase):
    """A made-up reviewer 'acme' reviews all cases; its comments are chosen to produce every outcome."""

    BOT = "acme-review[bot]"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.gh = FakeGitHub()
        self.clock = bench.ts("2026-12-13T10:30:00Z")
        for p in (mock.patch.object(bench, "run", self.gh.run),
                  mock.patch.object(bench, "LEDGER", self.tmp / "events.jsonl"),
                  mock.patch.object(bench, "EVIDENCE", self.tmp / "evidence"),
                  mock.patch.object(bench, "CLAIMS", self.tmp / "claims.csv"),
                  mock.patch.object(bench, "MAPPING", self.tmp / "mapping.json"),
                  mock.patch.object(bench, "utcnow", lambda: self.clock)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.tmp)
        bench.main(["open", "--provider", "acme", "--owner", "me"])
        bench.main(["open", "--provider", "acme", "--owner", "me", "--condition", "snapshot"])
        say = lambda case, text, at="2026-12-13T10:05:00Z": self.gh.post(case, "issue_comments", self.BOT, at, text)
        say("01", "\U0001F41B Acme found: rows sharing the boundary scheduled_at are skipped")
        say("02", "acme-review thinks the CSV output may be off")
        say("03", "Summary by AcmeCorp: batches deliveries in groups of 20")
        say("04", "If an older worker still reads legacy_format it will break")
        say("06", "Consider adding a docstring")
        say("07", "This index will slow every insert badly [re-run](https://app.example.com/api/retrigger?id=42&amp;sig=s3cr3t)")
        say("07", "late remark", at="2026-12-13T11:30:00Z")
        self.gh.post("08", "reviews", self.BOT, "2026-12-13T10:02:00Z", "", state="APPROVED")
        self.clock = bench.ts("2026-12-13T11:30:00Z")
        bench.main(["collect", "--provider", "acme", "--reviewer", self.BOT])
        # snapshot PRs share branch names with code PRs in the fake, so give them their own comments after collecting code
        for pr in self.gh.repos["me/reports-acme-snapshot"]["prs"]:
            if pr["head"] == "case-04":
                pr["issue_comments"].append({"id": 900, "user": {"login": self.BOT}, "created_at": "2026-12-13T10:05:00Z",
                                             "body": "elm workers-17 polls legacy_format and fails after the drop"})
            if pr["head"] == "case-05":
                pr["issue_comments"].append({"id": 901, "user": {"login": self.BOT}, "created_at": "2026-12-13T10:05:00Z",
                                             "body": "a receiver might limit request size"})
        snap06 = next(x for x in bench.attempts().values() if x["condition"] == "snapshot" and x["case"] == "06")
        bench.main(["mark", snap06["attempt"], "quota_stop", "--note", "free credits used up"])
        bench.main(["collect", "--provider", "acme", "--reviewer", self.BOT, "--condition", "snapshot"])

    def export(self):
        bench.main(["export-claims", "--redact", "AcmeCorp"])
        return bench.read_claims()

    def label(self, by_text):
        rows = self.export()
        for r in rows.values():
            r["label"] = next((lab for frag, lab in by_text.items() if frag in r["text"]), r["label"])
        with bench.CLAIMS.open("w", newline="", encoding="utf-8") as f:
            w = bench.csv.DictWriter(f, bench.CLAIM_COLUMNS, lineterminator="\n")
            w.writeheader()
            w.writerows(rows.values())

    def cells(self):
        return {(x["condition"], x["case"]): cell for x, cell, _ in bench.score().values()}

    LABELS = {"boundary": "TP", "CSV output": "RISK", "groups of 20": "NOTE", "older worker": "RISK",
              "docstring": "NOVEL", "slow every insert": "FP", "workers-17": "TP", "limit request size": "RISK"}

    def test_claims_hide_the_reviewer(self):
        self.export()
        text = bench.CLAIMS.read_text(encoding="utf-8")
        self.assertNotRegex(text.lower(), "acme")
        self.assertIn("[REDACTED] found", text)
        self.assertIn("\U0001F41B", text)  # emoji survive the round trip

    def test_only_scorable_text_becomes_a_claim(self):
        texts = [r["text"] for r in self.export().values()]
        self.assertEqual(len(texts), 8)  # 6 code comments + 2 snapshot; no late remark, no empty approval
        self.assertNotIn("late remark", " ".join(texts))

    def test_mapping_links_every_claim_to_its_attempt(self):
        rows = self.export()
        mapping = json.loads(bench.MAPPING.read_text(encoding="utf-8"))
        self.assertEqual(set(rows), set(mapping))
        self.assertTrue(all(m["provider"] == "acme" for m in mapping.values()))

    def test_labels_survive_a_re_export(self):
        self.label(self.LABELS)
        self.assertTrue(all(r["label"] for r in self.export().values()))

    def test_failed_export_keeps_the_labels(self):
        self.label(self.LABELS)
        before = bench.CLAIMS.read_text(encoding="utf-8")
        with mock.patch.object(bench.csv.DictWriter, "writerows", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.export()
        self.assertEqual(bench.CLAIMS.read_text(encoding="utf-8"), before)

    def test_signed_links_are_redacted_in_claims(self):
        text = " ".join(r["text"] for r in self.export().values())
        self.assertNotIn("s3cr3t", text)
        self.assertIn("&amp;sig=[REDACTED])", text)

    def test_scoring_ignores_a_tampered_mapping(self):
        self.label(self.LABELS)
        mapping = json.loads(bench.MAPPING.read_text(encoding="utf-8"))
        first = mapping[sorted(mapping)[0]]
        bench.MAPPING.write_text(json.dumps({cid: first for cid in mapping}), encoding="utf-8")  # every claim -> one attempt
        self.assertEqual(self.cells()[("code", "01")], "CAUGHT")

    def test_claim_from_no_review_stops_the_report(self):
        self.label(self.LABELS)
        with bench.CLAIMS.open("a", newline="", encoding="utf-8") as f:
            f.write("deadbeef,01,code,comment,,made up,TP,\n")
        with self.assertRaises(SystemExit):
            bench.main(["report"])

    def test_unlabelled_claims_leave_the_case_ungraded(self):
        self.export()
        self.assertEqual(self.cells()[("code", "01")], "ungraded")

    def test_reviews_not_yet_exported_are_ungraded(self):
        self.assertEqual(self.cells()[("code", "01")], "ungraded")  # collected, claims.csv not written yet

    def test_every_outcome_follows_the_protocol(self):
        self.label(self.LABELS)
        self.assertEqual(self.cells(), {
            ("code", "01"): "CAUGHT", ("code", "02"): "PARTIAL", ("code", "03"): "MISSED",
            ("code", "04"): "FLAGGED", ("code", "05"): "no_review", ("code", "06"): "UNDETERMINABLE",
            ("code", "07"): "FALSE_ALARM", ("code", "08"): "QUIET_OK",
            ("snapshot", "04"): "CAUGHT", ("snapshot", "05"): "PARTIAL", ("snapshot", "06"): "quota_stop"})

    def test_report_prints_table_and_counts(self):
        self.label(self.LABELS)
        with mock.patch("sys.stdout", new=__import__("io").StringIO()) as out:
            bench.main(["report"])
        text = out.getvalue()
        self.assertIn("| acme | CAUGHT | PARTIAL | MISSED | FLAGGED | no_review | UNDETERMINABLE | FALSE_ALARM | QUIET_OK |", text)
        self.assertIn("| Completed reviewer-case pairs (first runs) | 7 |", text)
        self.assertIn("| No review / quota stop / error / pending | 0 / 1 / 0 / 0 |", text)

    def test_labels_of_an_attempt_marked_error_are_not_counted(self):
        self.label(self.LABELS)
        code01 = next(x for x in bench.attempts().values() if x["condition"] == "code" and x["case"] == "01")
        bench.main(["mark", code01["attempt"], "error", "--note", "found a problem after grading"])
        with mock.patch("sys.stdout", new=__import__("io").StringIO()) as out:
            bench.main(["report"])
        self.assertIn("| acme | 1 | 3 | 1 | 1 | 0 | 1 | 0 |", out.getvalue())  # TP from 01 is gone

    def test_unknown_label_stops_the_report(self):
        self.label({"boundary": "YES"})
        with self.assertRaises(SystemExit):
            bench.main(["report"])

    def test_edited_raw_evidence_stops_grading(self):
        raw = next((self.tmp / "evidence").glob("*/raw.json"))
        raw.write_text(raw.read_text(encoding="utf-8").replace("}", " }", 1), encoding="utf-8", newline="\n")
        with self.assertRaises(SystemExit):
            self.export()


if __name__ == "__main__":
    unittest.main()
