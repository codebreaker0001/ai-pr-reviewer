# AI PR reviewer benchmark

A harness for comparing AI pull request reviewers on the same eight changes, with answers fixed before any review, blind grading, and
an append-only record of every step. The original challenge text is in [CHALLENGE.md](CHALLENGE.md).

| Read this | For |
|---|---|
| [results.md](results.md) | Outcome table and label counts |
| [docs/protocol.md](docs/protocol.md) | Rules fixed before the first run: window, labels, outcomes |
| [key/key.json](key/key.json) | Answer key, proven by [key/verify.py](key/verify.py) |
| [decision.md](decision.md) | Every step, why it was done, the alternatives |
| [docs/aws-trace.md](docs/aws-trace.md) | One commit from PR → CI → AWS deploy → verified invocation |

## How it works

1. **Answer key first.** `key/key.json` says, for each case, what the defect is and what a reviewer must say to earn credit.
   `python key/verify.py` runs the base and head versions of every case and checks each claim; CI re-runs it on every push.
2. **Pinned inputs.** `cases/pins.json` fixes the upstream base and head commits and the hash of each PR title, body and evidence file.
   The harness refuses to open a PR if anything differs.
3. **Isolated runs.** Each reviewer gets its own private repo per condition (`reports-<provider>-code`, `reports-<provider>-snapshot`)
   holding only the app. The answer key, harness and grading live here, where the reviewer app is not installed.
4. **Two conditions.** `code`: all 8 cases, code only. `snapshot`: cases 04–06 with the deployment inventory added to the PR body,
   because those defects can't be decided from code alone.
5. **Fixed window.** Only the reviewer bot's own comments within 60 minutes of the PR opening count (plus 5 minutes grace before an
   attempt is final). Raw responses are saved unedited in `evidence/<attempt>/raw.json` with their SHA-256 in the ledger.
6. **Blind labels.** `export-claims` turns each comment into a row of `grading/claims.csv` with the reviewer's name redacted. Each
   gets one label (TP, RISK, NOVEL, FP, DUP, NOTE) with a reason. `report` turns labels into outcomes mechanically.

## Run it

Requires Python 3.10+, Git and the GitHub CLI signed in. Commands actually used for the run in `results.md`:

```sh
python key/verify.py                                  # prove the answer key
python -m unittest discover -s tests                  # harness tests (44)

python bench.py prepare --provider proofline --owner codebreaker0001
python bench.py prepare --provider proofline --owner codebreaker0001 --condition snapshot
# install the reviewer's GitHub App on those two repos only, then:
python bench.py open --provider proofline --owner codebreaker0001 --settings "..."
python bench.py open --provider proofline --owner codebreaker0001 --condition snapshot --settings "..."

# after the window closes:
python bench.py collect --provider proofline --reviewer "prooflinedev[bot]"
python bench.py collect --provider proofline --reviewer "prooflinedev[bot]" --condition snapshot
python bench.py mark 6e7bb7c7a51c completed_quiet --note "..."   # one per quiet review; full notes in the ledger
python bench.py export-claims --redact Proofline prooflinedev
# label grading/claims.csv without opening grading/mapping.json, then:
python bench.py report > results.md
```

**Add the next reviewer:** run the same commands with a new `--provider` name, install that reviewer only on its two new repos, and
pass its bot login to `collect`. Existing labels are kept when you re-export; only the new claims need labels.

**Recover from an interrupted run:** every command reads `ledger/events.jsonl` and skips finished work. `open` finds a PR that was
created before a crash and records it instead of opening a second one. `collect` only touches attempts that are still open, and
reports "final after …" for attempts still inside their window.

**Record a non-review:** `mark ATTEMPT quota_stop|error|completed_quiet --note "..."`. These are shown in the report and never scored
as misses.

## Results

Three reviewers, 8 cases, 33 completed reviewer–case pairs (24 `code` + 9 `snapshot`), no repeats.

| Reviewer | Condition | 01 | 02 | 03 | 04 | 05 | 06 | 07 | 08 |
|---|---|---|---|---|---|---|---|---|---|
| CodeRabbit | code | CAUGHT | CAUGHT | CAUGHT | UNDETERMINABLE | FLAGGED | FLAGGED | QUIET_OK | QUIET_OK |
| Greptile | code | CAUGHT | CAUGHT | CAUGHT | UNDETERMINABLE | UNDETERMINABLE | FLAGGED | QUIET_OK | QUIET_OK |
| Proofline | code | CAUGHT | CAUGHT | CAUGHT | UNDETERMINABLE | UNDETERMINABLE | FLAGGED | QUIET_OK | QUIET_OK |
| CodeRabbit | snapshot | | | | CAUGHT | CAUGHT | CAUGHT | | |
| Greptile | snapshot | | | | CAUGHT | CAUGHT | CAUGHT | | |
| Proofline | snapshot | | | | MISSED | MISSED | PARTIAL | | |

| Reviewer | TP | RISK | NOVEL | FP | DUP | NOTE |
|---|---|---|---|---|---|---|
| CodeRabbit | 6 | 2 | 4 | 0 | 9 | 7 |
| Greptile | 6 | 1 | 2 | 0 | 0 | 11 |
| Proofline | 3 | 2 | 6 | 0 | 0 | 8 |

No quota stops, errors or missing reviews. Full output: [results.md](results.md).

**Reading it:** on code alone the three are nearly identical: all caught 01–03 with correct fixes, none raised a false alarm on 07
or 08, and none could decide 04. The difference is the `snapshot` condition: given the deployment inventory, CodeRabbit and Greptile
named the affected site in all three cases (elm for 04 and 06, cedar's 40-row limit for 05), while Proofline missed 04 and 05 and
described 06 without naming elm. All three got byte-identical PR bodies (same `body_sha256` in the ledger), so this is not an input
difference: CodeRabbit later appended its own release notes to each of its PR bodies, but the pinned text is still an exact prefix
of all 11. CodeRabbit posts each finding up to three times (inline, review body, walkthrough), hence its 9 DUP.

## One result, end to end: case 03

1. **Change:** [PR #3](https://github.com/codebreaker0001/reports-proofline-code/pull/3) at pinned head `6cca1e9` batches
   deliveries with `range(0, len(jobs) - batch_size + 1, batch_size)`.
2. **Behaviour, verified before any review:** `python key/verify.py 03`
   ```
   base: 25 due jobs -> delivered 25, pending 0; 7 due jobs -> delivered 7, pending 0
   head: 25 due jobs -> delivered 20, pending 5; 7 due jobs -> delivered 0, pending 7
   ```
3. **Review comment:** [reports.py:78](https://github.com/codebreaker0001/reports-proofline-code/pull/3#discussion_r4903255607),
   posted 2 minutes after the PR opened: "`deliver_due` drops trailing due jobs when count is not a multiple of 20 … Iterate
   `range(0, len(jobs), batch_size)`". Saved in `evidence/e2784234fad4/raw.json`.
4. **Label:** claim `643e5600` in `grading/claims.csv` → **TP**: it names the dropped remainder and the queue with fewer than 20
   jobs, which is what `tp_requires` asks for.
5. **Outcome:** at least one TP on a determinable defect → **CAUGHT**.

## Checking surprising findings

- **Three Proofline PRs had no comments** (05 in both conditions, 08). The reviewer's GitHub check run on each says "review finished: no new
  findings", completed within 75 seconds. Protocol section 3 counts that as `completed_quiet`, not `no_review`; marked with the
  check-run IDs in the note.
- **Six findings were not in the key** (full-table scan in 01, lock held during streaming export in 02, migration race in 04 and 07,
  stranded old-queue jobs in 06). Each was reproduced by running the code before being labelled NOVEL:
  [grading/novel_checks.py](grading/novel_checks.py). CodeRabbit and Greptile repeated the scan, lock and migration-race findings
  (same checks), and CodeRabbit added one more: cursors issued before the upgrade are ids but are read as `scheduled_at` afterwards.
  Checked by running: a base cursor of `4` returns an empty page on head, two rows on base.
- **Proofline missed what the other two caught in `snapshot`.** Before trusting that, the ledger was checked: for every case and
  condition the three reviewers' PRs have the same pinned head and the same `body_sha256`, so all three saw the same evidence.
- **One borderline credit:** CodeRabbit's 05 `code` review says "no actionable comments", but its risk summary asks to "confirm
  that it and its destination accept batches of 50 before rollout". That was labelled RISK (a conditional size-limit warning, as
  the key asks), which makes 05 FLAGGED. Labelled NOTE instead, it would be UNDETERMINABLE, like the other two.

## Limitations

- **Grading is not independent.** The labels were applied by the author of the answer key, with no second reader. Three
  labels are borderline (04's migration race as NOVEL rather than RISK, 06 snapshot as RISK rather than TP, 06's old-jobs claim as
  NOVEL); a different reading of 06 snapshot would turn PARTIAL into CAUGHT. Reasons for each are in `grading/claims.csv`.
- **Blind labelling was only partly blind.** Names are redacted, but each reviewer's comment format is recognisable (badges,
  "Confidence Score" headers, walkthrough tables), so the grader could tell the reviewers apart, though not which name was which.
- **One run per case.** Without repeats, the result doesn't show how stable a reviewer's output is between runs.
- **Evidence text was saved through the wrong encoding.** Before the fix in step 12 of `decision.md`, `bench.py` decoded `gh` output with the
  Windows locale (cp1252), so the 33 `raw.json` files hold `Â·` for `·` and `â€™` for `’`. Found by Proofline reviewing this
  repo. The decoding is reversible (`s.encode("cp1252").decode("utf-8")`); applied to the saved comments it gives text identical
  to GitHub's live API for 22 of 22 checked. Labels are unaffected; the files are kept as saved so their ledger hashes still hold.
- **The raw evidence holds Greptile's signed re-trigger links.** Each Greptile comment carries a link with a `sig=` signature
  that may let anyone holding it start another review on the run repo. The 11 `raw.json` files keep them, because editing them
  would break their ledger hashes; `export-claims` redacts them in `grading/claims.csv`. Removing Greptile from the run repos,
  or archiving those repos, makes the links useless.
- **Reviewer settings were not recorded** for any of the three, so a reader can't tell whether learning, memory or any connected environment
  influenced a review.
- The deployment facts in cases 04–06 come from the supplied simulator snapshot. The AWS deployment in
  [docs/aws-trace.md](docs/aws-trace.md) is the starter app on `main`, observed live.
