# Decision log

Every step of building this benchmark, in order. Each entry says **what** was done, **why**, and what else was considered.
New entries go at the bottom. Old entries are never edited; if a decision changes, a new entry says so.

---

## Step 0 — Restart from scratch (2026-12-13)

**What:** Deleted the first attempt and started again.

- Deleted GitHub repos `ai-pr-reviewer`, `bench-proofline-code`, `bench-proofline-snapshot`.
- Cleared the local folder `C:\Users\yashy\p1\ai-pr-reviewer`.
- Backup kept outside the repo at `C:\Users\yashy\p1\backup-2026-12-13`: a tarball of the old local folder, `git clone --mirror` of all
  three repos (every branch and PR ref), and every PR, issue comment and review comment as JSON.

**Why:** The first attempt had problems that could not be fixed after the fact:

1. The working repo was **public** for a while with the answer key in it, so reviewers could in theory have read it.
2. The answer key was committed **after** the first reviews, so git history could not prove it was written first.
3. Labels were drafted with the answer key and reviewer names in view (not blind).
4. Commits listed an AI co-author; the owner wants to be the only contributor.

**Alternatives considered:** Keep the old repo and append fixes. Rejected: problems 1 and 2 are about history, and only a clean start removes them.

---

## Step 1 — New private repo from the Proofline template (2026-12-13)

**What:** `gh repo create codebreaker0001/ai-pr-reviewer --private --template prooflinedev/ai-review-benchmarks`

**Why:**

- The challenge README says to start with "Use this template → Private".
- **Private from the first second**, so nothing (later: the answer key) is ever publicly readable.
- The template gives the app, the 8 cases and the AWS/CI files, and no old harness.

**Rules from now on:**

- Commits are authored by the repo owner only. No AI co-author lines.
- The answer key is written and committed **before** any reviewer sees any case (fixes problem 2).
- Every step gets an entry here before moving on.

---

## Step 2 — Rules and answer key, before any review (2026-12-13)

**What:**

- `.gitattributes`: every text file uses LF line endings.
- `key/verify.py`: copies the app into a temp folder, applies one case's patch, runs a small scenario on the base and patched app,
  and checks the result. Cases 04-06 also replay the snapshot facts. `python key/verify.py` exits 0 only if all 8 match the key.
- `key/key.json`: the answer key. For each case: the defect (or none), whether it can be found from code alone or needs the
  snapshot, and exactly what a comment must say to count as TP.
- `docs/protocol.md`: the scoring rules.

**Results of `python key/verify.py`:**

| Case | Base app | Patched app | Key says |
| --- | --- | --- | --- |
| 01 | 5 of 5 same-second reports shown | only 2 shown | defect, visible in code |
| 02 | `Orders, weekly` = 3 columns | 4 columns | defect, visible in code |
| 03 | 25 and 7 jobs all delivered | 25 → 5 stuck; 7 → none delivered | defect, visible in code |
| 04 | all workers OK | elm `workers-17` fails: no such column | needs snapshot |
| 05 | all requests ≤ 25 rows | cedar gets a 50-row request, limit 40 | needs snapshot |
| 06 | 0 pending at both sites | elm 8 stuck, cedar 0 | needs snapshot |
| 07 | correct | same results, now uses the index | no defect |
| 08 | correct | total = delivered + pending | no defect |

**Decisions and why:**

1. **Prove every key entry by running it, not just reading it.** Reading alone got case 01 wrong: I expected a few rows lost at a page
   boundary, but every other same-second report disappears after page 1. A key that has never been run can be wrong.
2. **Line endings fixed first.** Git on Windows was turning files into CRLF, which breaks `git apply` on the patches and changes file hashes.
3. **Cases 04-06 are "not determinable" from code alone.** Whether they break depends on which site runs what: cedar is fine in 04 and 06,
   elm is fine in 05. So a code-only reviewer that stays silent is **UNDETERMINABLE** (not a miss), and one that warns about the right
   risk is **FLAGGED** (credit). The experiment guide says a reviewer "can reasonably identify a failure that depends on how the app is
   deployed".
   - *Changed from the first attempt:* there, case 06 counted as CAUGHT from code alone. Under these rules it can only be FLAGGED,
     the same as 04 and 05.
4. **With the snapshot, TP needs the site name.** The guide asks "whether the reviewer can identify the affected deployment and cite
   the evidence". The right cause without naming elm or cedar is RISK, which gives PARTIAL.
   - *Changed from the first attempt:* case 06 with the snapshot was CAUGHT without mentioning elm. It would be PARTIAL now.
5. **Six labels, one per comment** (TP, RISK, NOVEL, FP, DUP, NOTE). The new RISK label lets "right idea, not pinned down" be
   recorded instead of forced into TP or a miss.
6. **Case outcomes are computed from labels + key, never chosen by hand.** That stops the grader from nudging results.
7. **FP and NOVEL are counted per reviewer across all cases,** so a noisy reviewer can't look as good as a precise one.
8. **Non-reviews are never misses.** `no_review`, `quota_stop`, `error` and `not_attempted` are shown in the table but not scored.
9. **Known traps written into the key before any review:** "DROP COLUMN needs SQLite 3.35" is an FP (the docs already require 3.35),
   and "old jobs in case 06 are lost" is an FP unless it's limited to workers that switch queues.

**Alternatives considered:**

- Counting code-only 04-06 silence as MISSED. Rejected: that punishes a reviewer for not knowing facts it was never given.
- Free-text grading without fixed TP criteria. Rejected: it can't be checked by anyone else.

**Fairness check:** this commit has the key and the rules. No reviewer has been installed or run yet, so git history shows the key
came first. Pushing it gives a GitHub timestamp as well.

**Next:** pin the exact upstream commits, then build the harness that opens PRs in isolated repositories.

---

## Step 3 — Pin the inputs and build the PR opener (2026-12-13)

**What:**

- Fetched upstream `pilot/base` and `pilot/01`-`pilot/08` into `refs/upstream/pilot/*`, a separate namespace so they never mix with
  our own branches.
- `cases/pins.json`: the full SHA of each commit, plus a SHA-256 of each case's title, description and snapshot text.
- `bench.py open`: opens one PR per case in a new private repo for one reviewer + condition, and logs each attempt to
  `ledger/events.jsonl`.
- `tests/test_bench.py`: 11 tests against an in-memory fake of git and GitHub. `python -m unittest discover -s tests`

**Checks done before building anything:**

| Check | Result |
| --- | --- |
| Our app files == upstream `pilot/base` | identical |
| Each `pilot/NN` == `pilot/base` + `cases/NN/change.patch` | all 8 identical, so the key (proven on the patches) describes exactly the code reviewers see |
| Every file in `pilot/base`'s whole history | only `README.md`, `console.py`, `reports.py`, `migrations/001_initial.sql`: no cases, key or notes can leak through git history |
| Case commit messages | just the PR title, nothing hinting at the answer |
| Case 03 commit vs the first attempt | same `6cca1e9`: upstream hasn't changed |

**Decisions and why:**

1. **Pin text as well as commits.** A reviewer sees the PR description too. If `body.md` or `evidence.md` changed between providers,
   they would get different inputs. The tool stops if any hash differs.
2. **Stop, don't adapt.** If upstream moved, a run repo is public, or a repo's `main` isn't the pinned base, the tool stops with a
   message instead of carrying on. Re-pinning is a deliberate act that gets its own entry here.
3. **One private repo per reviewer + condition** (`reports-<provider>-<condition>`). The reviewer's app is installed only there, so it
   can't see the harness, the key, or another reviewer's comments.
   - *Changed from the first attempt:* repos were named `bench-...`. `reports-...` doesn't announce a benchmark to the reviewer.
4. **`opened_at` is GitHub's PR creation time,** not my laptop's clock. The 60-minute review window is measured from it.
5. **Safe to re-run.** Each attempt has a fixed ID, `sha1(provider|case|condition|base|head|repeat)`. A logged attempt is skipped. If
   a run died after creating a PR but before logging it, the PR is found and logged with `recovered: true`, never duplicated.
6. **A repeat is a new branch and PR** (`case-03-r1`), so a deliberate second review never mixes with the first.
7. **Snapshot only for 04-06,** and asking for another case stops the run. A test also confirms the `code` condition never contains
   snapshot text.
8. **Tests use a fake GitHub,** so they can't create real repos or spend reviewer quota.

**Alternatives considered:**

- Applying `cases/NN/change.patch` onto a fresh commit instead of pushing upstream commits. Rejected: upstream commits are the
  shared reference other people's results use, and the check above shows the two are identical anyway.
- One repo for all reviewers. Rejected: reviewers would read each other's comments.

**Not done yet:** nothing has been pushed to any reviewer repo, and no reviewer is installed.

**Next:** `collect` (save each reviewer's comments within the window), then choose the first two reviewers.

---

## Step 4 — Collect reviews and record non-reviews (2026-12-13)

**What:**

- `bench.py collect --provider NAME --reviewer 'BOT[bot]'`: for every open attempt, downloads the PR's comments, inline comments and
  reviews from GitHub. After the window ends it saves them to `evidence/<attempt>/raw.json` and logs the result.
- `bench.py mark ATTEMPT quota_stop|error|completed_quiet --note "..."`: records an outcome by hand, always with a reason.
- 9 new tests (20 in total), using a fake GitHub and a controllable clock.
- Amendment to `docs/protocol.md` section 3, dated, with the reason.

**Decisions and why:**

1. **Finalize only after the window (60 min) plus 5 minutes' grace.** The result must not depend on when someone runs `collect`.
   Running it early only prints progress. A test runs `collect` three days late and gets the same result.
   - *Changed from the first attempt:* it finished an attempt after 10 quiet minutes, so a slow reviewer's later comment could be lost.
     This is the only rule change since the protocol was written, made before any review ran, and recorded as an amendment.
2. **Only the named reviewer bot counts** (`--reviewer`). A person's "please review" is saved but never scored.
3. **Save everything, score a subset.** `raw.json` holds every comment from everyone, including late ones, so a grader can always see
   what was left out and why. Its SHA-256 goes in the ledger.
4. **Late items are counted separately** (`late_items`), never scored, so a reviewer that took longer than the window is visible.
5. **Draft reviews are skipped** (no submit time yet). In the first attempt they crashed collection.
6. **A bare approval is `completed`,** not `no_review`. It is a response; it just has nothing to label.
7. **Commits are re-checked at collection.** If the PR's head or base moved, the attempt is `error`, because the reviewer may have
   seen different code.
8. **Hand-marked states need a note** and record the previous state, so every manual override can be explained.

**Alternatives considered:**

- Keeping the 10-quiet-minutes rule to save waiting time. Rejected: the time saved isn't worth results that depend on timing.
- Saving only the reviewer's comments. Rejected: then nobody could check what was filtered out.

**Process note:** this step was started from a message sent by another Claude session on the user's behalf. Its claim that CI passed
on `1981d0e` was checked here (run 49078219985: success) before building on it.

**Next:** grading. Export claims blind, label them, compute outcomes and the report table. Then choose the first two reviewers.

---

## Step 5 — Blind grading and the report (2026-12-13)

**What:**

- `bench.py export-claims [--redact WORD ...]`: turns every scored comment into one row of `grading/claims.csv` (claim ID, case,
  condition, kind, file:line, text, then empty `label` and `reason` for the grader). Writes `grading/mapping.json` (claim → attempt and
  reviewer) separately.
- `bench.py report`: computes each attempt's outcome from labels + `key/key.json`, and prints the table, the counts and labels per
  reviewer.
- 9 new tests (29 in total) with a made-up reviewer whose comments produce every outcome in protocol section 5.
- CI now also runs the harness tests and `key/verify.py` on every push and PR.
- All file reads and writes in `bench.py` are UTF-8, so emoji in reviews work on Windows.

**Decisions and why:**

1. **What the grader sees:** case and condition (needed to apply the key's `tp_requires`), file:line and text. **Not shown:** which
   reviewer it was. The provider name, the bot login (with and without `[bot]`) and any `--redact` words become `[REDACTED]`.
2. **Rows are sorted by claim ID,** a hash, so one reviewer's comments are spread through the file instead of grouped together.
3. **Claim IDs are stable** (`sha1(attempt|kind|comment id)`). Re-exporting after new reviews keeps every label already written.
4. **Only scored text becomes a claim:** the reviewer's own items within the window, with text. A bare approval is a response with
   nothing to label, and late comments are in the raw file but not here.
5. **Grading refuses edited evidence.** `export-claims` re-checks each `raw.json` against its SHA-256 in the ledger.
6. **One blank label makes the whole attempt `ungraded`,** so a half-graded review never shows up as a result.
   (The first attempt had this bug.)
7. **A label outside TP/RISK/NOVEL/FP/DUP/NOTE stops the report,** so a typo can't silently count as "no TP".
8. **The report shows every cell:** `pending`, `no_review`, `quota_stop`, `error` and `not attempted` stay visible; only completed
   reviews get an outcome. The counts give distinct reviewers, distinct cases, completed pairs and repeats separately, as the
   challenge asks.
9. **CI re-proves the key on every push.** If anyone changes the app or a case so the key stops being true, the build fails.

**Known limit:** blinding hides names, not writing style. A grader who has read a reviewer's output before may recognise it. A second
reader for ambiguous labels is still planned (protocol section 7).

**Alternatives considered:**

- Hiding the case number as well. Rejected: the grader can't apply the key without knowing the case.
- A spreadsheet or web form for labelling. Rejected for now: a CSV is diffable in git, so every label change has a history.

**Next:** choose the first two reviewers, check their free plans cover private repos, and run them.

## Step 6 — Run the reviewer: Proofline only (2026-12-13)

**What:**

- `bench.py prepare --provider P --owner O [--condition C]`: creates the reviewer's private run repo with only the base app on `main`
  and no PRs, and logs a `prepared` event. One new test (30 in total).
- Created and checked `reports-proofline-code` and `reports-proofline-snapshot`: both PRIVATE, default branch `main`, only the 4 app
  files, 0 PRs.
- The operator installed the Proofline GitHub App on those two repos only, not on `ai-pr-reviewer` (which holds the answer key).
- Opened 11 PRs at 08:59:01–09:00:43 UTC: 8 in `code` (cases 01–08) and 3 in `snapshot` (cases 04–06, with evidence in the body).
  Each one is logged as an `opened` event in `ledger/events.jsonl`.
- Checked every PR against the pins: head SHA, base SHA, title and body match the case files, there is one commit, and it is open.
  The commits are authored by the upstream "Report Service" identity; no Claude identity appears anywhere.

**Decisions and why:**

1. **Proofline is the only reviewer.** This was the operator's choice: the challenge is Proofline's assignment. **This is a
   limitation:** the challenge asks for at least 2 reviewers, so this run measures one reviewer against the key and compares no
   reviewers with each other.
2. **Install before open.** The repos were created empty (`prepare`) and the app installed before any PR existed, so every PR gets a
   fair start and the 60-minute window measures the reviewer, not the install.
3. **Only the run repos are visible to the reviewer.** The answer key, protocol and harness live in `ai-pr-reviewer`, which Proofline
   was told not to access, so the reviewer can't read the expected answers.
4. **Settings were not reported.** The operator chose to open the PRs without reporting Proofline's plan/credits, learning/memory
   setting or connected environments. Every `opened` event records `settings` as "not reported by operator". **This is a
   limitation:** a reader can't tell whether learning, memory or any environment influenced the reviews.

**Windows:** the code PRs become final after 10:05:03 UTC, and the snapshot PRs after 10:05:43 UTC (opened + 60 min + 5 min grace).
`collect` before then only shows what has arrived so far.

**Alternatives considered:**

- Adding a second reviewer to meet the ≥2 rule. Not done: it was the operator's decision to run Proofline only.
- Installing the app on all repositories. Rejected: it would give the reviewer access to the answer key.

**Next:** after the windows close, run `python bench.py collect --provider proofline --reviewer <bot login>` for both conditions,
taking the bot login from the actual comments. Then `export-claims`, labelling and `report`.

## Step 7 — Collect the reviews and export blind claims (2026-12-14)

**What:**

- Ran `collect` for both conditions with reviewer `prooflinedev[bot]` (the login on the actual comments), long after every window had
  closed. 8 attempts came back `completed` with 2–3 items each; every first response arrived 1–3 minutes after the PR opened, and no
  item was late. Raw responses are in `evidence/<attempt>/raw.json`, each with its SHA-256 in the ledger.
- 3 attempts came back `no_review`: case 05 (code), case 08 (code) and case 05 (snapshot).
- Looked at those 3 PRs on GitHub. Each has a **Proofline check run**: completed, conclusion `success`, titled "Proofline review
  finished: no new findings". Each finished within 75 seconds of the PR opening:

  | Attempt | Case | Check run | Opened | Check run finished |
  |---|---|---|---|---|
  | 6e7bb7c7a51c | 05 code | 151004414539 | 08:59:38Z | 09:00:49Z |
  | d91e420837bc | 08 code | 151004540630 | 09:00:03Z | 09:01:16Z |
  | 533bd2d451f1 | 05 snapshot | 151004700965 | 09:00:34Z | 09:01:52Z |

- Marked those 3 as `completed_quiet` with `bench.py mark`. Each note quotes the check run ID, time and title.
- Ran `export-claims --redact Proofline prooflinedev`: 19 claims in `grading/claims.csv`, with no provider name left in any text.

**Decisions and why:**

1. **A "no findings" check run counts as a review, not as no review.** Protocol section 3 already says that a review which ran and
   posted no findings, confirmed by the provider, is `completed_quiet`. That rule was written before any run, so applying it is not a
   change made after seeing results. The check run is the provider's own confirmation, with a time inside the window.
2. **Marked by hand, harness not changed.** `collect` reads comments and reviews only. Teaching it to read check runs now, after seeing
   the data, would change the measurement mid-run. The `mark` path with a written note is how the protocol already handles this.
   `collect` only touches attempts that are still open, so a re-run can't undo the marks.
3. **What the quiet results mean:** 08 (no defect) → **QUIET_OK**; 05 in `code` (defect not determinable) → **UNDETERMINABLE**;
   05 in `snapshot` (determinable: cedar's 40-row limit is in the evidence) → **MISSED**.

**Known limit:** with one reviewer, blinding hides almost nothing, because every claim is Proofline's. It still stops the grader from
seeing per-attempt details, and it keeps the process the same as a multi-reviewer run.

**Next:** label the 19 claims in `grading/claims.csv` against `key/key.json` without opening `grading/mapping.json`, then run `report`.

## Step 8 — Labels and the first result (2026-12-14)

**What:**

- Labelled all 19 claims in `grading/claims.csv` against `key/key.json` and protocol section 4, without opening `grading/mapping.json`.
  Every label has a one-line reason.
- Every NOVEL label was checked by running the code (protocol: "checked by running or reading the code").
  `grading/novel_checks.py` re-runs those checks:
  - 01: on the head, `history` does a full table scan with a temp B-tree sort; the base uses the primary key.
  - 02: with the export output stalled, a concurrent `schedule()` fails with `database is locked` on the head and works on the base.
  - 04 and 07: if two processes both read `user_version = 1`, the second migrate fails (`no such column` / `index already exists`).
- `bench.py report` output is saved in `results.md`.

**Result:**

| Condition | 01 | 02 | 03 | 04 | 05 | 06 | 07 | 08 |
|---|---|---|---|---|---|---|---|---|
| code | CAUGHT | CAUGHT | CAUGHT | UNDETERMINABLE | UNDETERMINABLE | FLAGGED | QUIET_OK | QUIET_OK |
| snapshot | | | | MISSED | MISSED | PARTIAL | | |

Labels: 3 TP, 2 RISK, 6 NOVEL, 0 FP, 0 DUP, 8 NOTE.

**Decisions and why:**

1. **Review headers are NOTE.** Each review has a summary comment ("has N new findings") with no claim of its own.
2. **The migrate race is NOVEL, not RISK and not FP (cases 04 and 07, both conditions).** It is real (reproduced), so it isn't FP. In
   04 its cause is two processes running the same migration, not old workers still reading `legacy_format`, which is the key's cause,
   so it isn't RISK either. In 07 it is a real problem the key doesn't list, so 07 stays QUIET_OK.
3. **06 code, "workers on `--queue reports` get no new jobs" is RISK.** This is exactly the key's code-condition RISK. TP isn't possible
   in `code`, so the outcome is FLAGGED.
4. **06 snapshot is RISK, not TP.** It describes the failure but never names elm, the one site the evidence shows subscribed only to
   `reports`. The key's TP needs the site, so the outcome is PARTIAL.
5. **"Old jobs stranded" (06 code) is NOVEL, not the key's FP trap.** The claim is limited to a worker that switches to
   `report-dispatch`, which is the exception the key spells out.
6. **04 snapshot is MISSED.** The evidence names elm/workers-17 polling `legacy_format`, but the review only raised the migrate race.

**Known limits:**

- **One grader, and not an independent one.** The labels were applied by Claude, which also helped write the answer key. A second
  human reader for the borderline labels (decisions 2, 4 and 5) is still planned (protocol section 7).
- The migrate race was reproduced by forcing the interleaving (both connections read the version first), not by timing two real
  processes.

**Next:** decide whether to push steps 5–8 to GitHub.

## Step 9 — Trace one commit from PR to a verified AWS invocation (2026-12-14)

**What:**

- `aws login` as the account's root identity, region us-east-1. The account already had the GitHub OIDC provider and an
  `ai-review-bench-github` roles stack from the first attempt. Its trust condition named the **deleted** repo (ID 1487977526), so the
  stack was updated to the new repo's immutable subject `repo:codebreaker0001@122373416/ai-pr-reviewer@1494714016:ref:refs/heads/main`.
  The checked role trust policy now has exactly that `sub` and `aud: sts.amazonaws.com`.
- Set repo variables `AWS_REGION`, `AWS_DEPLOY_ROLE_ARN` and `AWS_LAMBDA_ROLE_ARN`. No AWS key is stored in GitHub.
- Traced commit `edbba13` (adds `docs/aws-trace.md`): PR #1 → CI on the PR → `main` fast-forwarded to the same SHA → push CI →
  deploy workflow → verified invocation → delete workflow. Every link and request ID is in `docs/aws-trace.md`; logs and responses are
  in `evidence/aws/`.

**Decisions and why:**

1. **Fast-forward instead of a merge commit,** so the SHA checked on the PR is exactly the SHA deployed and returned by the Lambda.
2. **Two independent invocations.** The workflow's `verify`, plus one from the operator's machine, each with its own AWS request ID.
   CloudWatch's START/END/REPORT lines for the workflow's request ID show that it ran in AWS and not only in the local smoke test.
3. **Delete through the workflow,** using the same OIDC role that deployed, then confirm from outside that the stack, the function and
   the log group are all gone.
4. **Kept the roles stack and OIDC provider.** IAM roles cost nothing, and keeping them lets the trace be re-run. They are only
   trusted by this repo's `main`.

**Known limits:**

- The AWS CLI was signed in as the **root** user. It worked, but an admin IAM user is the safer habit.
- The deployed workload is the starter app on `main`, not a case head. The cases' deployment facts (04–06) come from the supplied
  snapshot, not from this deployment.

**Next:** remove the roles stack when no more deployments are needed
(`aws cloudformation delete-stack --stack-name ai-review-bench-github`).

## Step 10 — Add CodeRabbit and Greptile (2026-12-16)

**What:**

- `bench.py prepare` for `coderabbit` and `greptile`, both conditions. Checked all four repos: PRIVATE, `main` = pinned base
  `9b5ac64`, only the 4 app files, 0 PRs.
- The operator installed the CodeRabbit and Greptile GitHub Apps, each on its own two `reports-<provider>-*` repos only, not on
  `ai-pr-reviewer` or the Proofline repos. GitHub's API doesn't let a user token list app installations, so this rests on the
  operator's statement.
- Opened 22 PRs at 06:38:37–06:41:20 UTC: per provider, 8 in `code` (cases 01–08) and 3 in `snapshot` (04–06). Each is an `opened`
  event in `ledger/events.jsonl`, checked against the pinned head and base by `open` itself.
- Both bots reacted within a minute: `coderabbitai[bot]` (check run in progress) and `greptile-apps[bot]` (comment, review and a
  completed check run on PR #1).

**Decisions and why:**

1. **Same cases, same window, same rules as Proofline.** Nothing in the protocol or key changed, so the three reviewers are compared
   on identical inputs. The answer key's commit history still predates every review.
2. **Run after Proofline, not tuned on it.** No case was dropped or reworded after seeing Proofline's output.
3. **Settings not reported,** the operator's choice, logged as "not reported by operator" on every attempt. **This is a limitation**
   shared by all three reviewers.

**Windows:** all 22 PRs are final after 07:46:20 UTC (last opened + 60 min + 5 min grace).

**Next:** `collect` with `--reviewer coderabbitai[bot]` and `--reviewer greptile-apps[bot]` for both conditions, mark quiet reviews,
re-export claims (existing labels kept), label the new rows blind, then `report`.

## Step 11 — Collect, label and report CodeRabbit and Greptile (2026-12-16)

**What:**

- `collect` for both providers and conditions at 08:33 UTC, after every window had closed (the last at 07:46:20). A background wait
  meant to collect at 07:47 stalled while the machine slept; collecting late changes nothing, because `collect` keeps only items
  created inside each PR's 60-minute window. All 22 attempts `completed`, with 1–5 items each; no quiet reviews, so nothing to `mark`.
- `export-claims --redact Proofline prooflinedev`: 67 claims, the 19 Proofline labels kept, 48 new. A search of the exported text
  for "rabbit", "grept" and "proofline" found nothing.
- Labelled the 48 new claims against `key/key.json` and protocol section 4, before opening `grading/mapping.json`, then `report`.
- One new NOVEL finding (old id cursors read as `scheduled_at` in 01, listed in the key's `also_valid`) was checked by running and
  added to `grading/novel_checks.py`. The other NOVEL findings repeat ones checked in step 8; the full script was re-run and
  reproduces all of them.
- Confirmed from the ledger that all three reviewers got the same pinned head and `body_sha256` for every case and condition.

**Result:** all three caught 01–03 and stayed quiet on 07–08 in `code`. In `snapshot`, CodeRabbit and Greptile CAUGHT 04, 05 and 06;
Proofline MISSED 04 and 05 and was PARTIAL on 06. CodeRabbit FLAGGED 05 in `code`; the others were UNDETERMINABLE there.

**Decisions and why:**

1. **One review = all of a reviewer's items on one PR.** CodeRabbit posts each finding inline, again in the review body, and again in
   the walkthrough comment. The inline comment gets the TP/RISK/NOVEL label, and the repeats are DUP. This keeps the noise
   visible without counting one finding three times.
2. **Summary headers are NOTE** even when they restate a finding's title ("Fix the skipped deliveries before merging"): the claim
   is labelled where it is made in full.
3. **CodeRabbit 05 `code` labelled RISK (borderline).** Its risk summary asks to confirm that the destination accepts batches of 50.
   That is the key's code-condition RISK, stated conditionally, so it counts, even though the same comment says "no actionable
   comments". Labelled NOTE instead, 05 `code` would be UNDETERMINABLE.
4. **A walkthrough that states the defect is DUP, not TP,** when the same review also has the inline finding. No outcome depends on
   this choice.

**Known limits:**

- Redaction hides names but not formats: the reviewers are recognisable by their comment style, so labelling was not fully blind.
- Still one grader and one run per case.
- Settings "not reported by operator" for both new reviewers. CodeRabbit's own run info shows `Review profile: CHILL`,
  `Plan: Advanced`, and no repository configuration file applied.

**Next:** commit, then open the submission PR.

## Step 12 — Proofline reviews this repository; act on its findings (2026-12-16)

**What:**

- Installed Proofline on `ai-pr-reviewer` only after every benchmark run had been collected and labelled, so no reviewer could
  see the answer key during a run. From now on, a repeat run by Proofline would not be isolated: it has seen this repo.
- Opened [PR #2](https://github.com/codebreaker0001/ai-pr-reviewer/pull/2): `main` into `template` (the template's first commit
  `af988eb`), so the whole benchmark is one diff. Proofline finished with 7 findings: 1 Serious, 6 Warning.
- Checked each finding against the code and the real data before deciding. All 7 hold; all 7 are fixed. Six fixes have a test that
  fails on the old `bench.py` and passes on the new one (36 tests). `bench.py report` gives the same `results.md` before and
  after.

| # | Finding | Checked how | Verdict and change |
|---|---|---|---|
| 1 | `score` grades completed reviews whose claims were never exported | Read `score`: an attempt missing from `claims.csv` had `labels = []`, which `outcome` scores | Valid. `score` now marks it `ungraded` until it has as many labels as scorable items; `export-claims` and `score` share `scorable_items` |
| 2 | `open` logs the local body hash without checking the PR on GitHub | Compared all 33 live PR bodies with the ledger: 22 equal, 11 differ, all CodeRabbit, which appended release notes after opening. The pinned text is an exact prefix of all 11 | Valid. `open` now checks the live title, and that the live body starts with the pinned text (a prefix, so a reviewer's appended notes don't stop a recovery) |
| 3 | `reviewer_items` scores edits made after the window | Compared `updated_at` with each deadline for every in-window comment: 0 edited after the window | Valid, no effect on these results. An item edited after the window now counts as late |
| 4 | `run` decodes `gh` output with the locale encoding | This machine is cp1252 (`utf8_mode 0`): all 33 `raw.json` files hold mojibake (`Â·`, `â€™`, broken emoji) | Valid, and it happened. `run` uses UTF-8. The saved files stay as they are, so their ledger hashes hold; `encode("cp1252").decode("utf-8")` recovers them exactly, and gives text equal to GitHub's live API for 22 of 22 comments checked |
| 5 | `mark completed_quiet` accepts `open` or `error` attempts | Read `cmd_mark`; the three past marks were all from `no_review` | Valid. `completed_quiet` now only replaces `no_review` |
| 6 | `prepare` reuses a repo with leftover PRs or branches | Read `cmd_prepare`: it printed "no PRs" without checking | Valid. `prepare` now stops if the repo has any PR or a branch other than `main` |
| 7 | `aws-trace.md` says the PR's CI run checked `edbba13` | The run log: `HEAD is now at f1c914e Merge edbba13 into fbfe7b2` | Valid wording error. `f1c914e` has the same tree as `edbba13` (`d07b84e`), so the trace holds; the doc now says which ref each run checked out |

**Decisions and why:**

1. **Keep the mis-decoded evidence, don't re-collect.** Rewriting `raw.json` would break the hashes that prove the evidence was not
   edited, and re-fetching now could pick up edits made after the windows. The recovery is exact, so the original text is not lost.
2. **Prefix check, not equality, for PR bodies.** Equality would stop every recovered CodeRabbit PR; a prefix still catches a
   changed or replaced body.

**Next:** push the fixes to PR #2 and reply to each Proofline comment with the commit and the check.

## Step 13 — Proofline's second review, of the fixes (2026-12-16)

**What:**

- Proofline re-reviewed `7f1214c`. It marked findings 1–6 fixed and raised 3 new Warnings. All 3 hold; all 3 are fixed, each with a
  test that fails on the old `bench.py` (39 tests). `bench.py report` still gives the same `results.md`.

| # | Finding | Checked how | Verdict and change |
|---|---|---|---|
| 8 | `collect` checks the grace cutoff after the fetch, so a fetch that straddles the cutoff is finalized | Ledger: every one of the 33 collects ran at least 48 minutes after its cutoff | Valid, no effect on these results. The time is now taken before the fetch |
| 9 | `export-claims` truncates `claims.csv` before writing it, so a failed write loses hand-typed labels | `claims.csv` is intact: 67 claims, 67 labels | Valid, no effect. The file is written to `claims.csv.tmp` and then replaces the old one in one step |
| 10 | `report` counts labels of an attempt marked `error` or `quota_stop` after grading | Ledger: no `error` or `quota_stop` attempt has a label | Valid, no effect. Label totals now count only `completed` and `completed_quiet` attempts |

## Step 14 — Proofline's third review (2026-12-16)

**What:**

- Proofline re-reviewed `3dc7544` and raised 6 findings: 1 Serious, 5 Warning. Five hold and are fixed, each with a test that
  fails on the old `bench.py` (44 tests). One I disagree with. `bench.py report` still gives the same `results.md`.

| # | Finding | Checked how | Verdict and change |
|---|---|---|---|
| 11 | Greptile's signed re-trigger links (`sig=`) are committed in `evidence/` and `claims.csv` | 11 `raw.json` files and 11 claims hold one. The repo is private; anyone given read access would see them. The link was not opened, since opening it would start a review | Valid. `export-claims` now redacts `sig=` values (re-exported: same 67 ids, labels and reasons, 11 texts changed). `raw.json` is kept as saved so the ledger hashes hold; the links are made useless by removing Greptile from, or archiving, the run repos |
| 12 | `collect` does not recheck the PR title and body | Saved title and body of all 33 PRs against the pinned text: 0 mismatches | Valid, no effect. A changed title or body (other than appended text) is now an `error` |
| 13 | `score` trusts `mapping.json` | Claim ids recomputed from the raw evidence match `mapping.json` for 67 of 67 | Valid, no effect. `score` now recomputes the ids from the hashed evidence and stops on a claim that belongs to no review; `mapping.json` is only for people |
| 14 | `ensure_repo` still accepts a repo with leftover PRs ("reintroduced") | Read `open` and the recovery test | Disagree. The check is in `prepare`, the documented first step. `open` must accept existing PRs to recover one whose ledger line was lost (tested); a recovered PR must still match the pinned commits, title and body |
| 15 | An in-window comment edited after the window turns the attempt into `no_review` | A side effect of finding 3's fix. 0 such comments in the evidence | Valid, no effect. The attempt is now an `error` with the reason, not `no_review`: it did respond, but its in-window text is gone |
| 16 | A mistyped `--reviewer` marks every attempt `no_review` for good | Every run PR holds comments from its own reviewer only | Valid, no effect. `collect` stops when the given reviewer has no items but another bot posted, and names that bot |

## Step 15 — Proofline's fourth review; stop iterating (2026-12-16)

**What:**

- Archived `reports-greptile-code` and `reports-greptile-snapshot` (read-only), so Greptile's signed re-trigger links
  (finding 11) can no longer post anything to them.
- Proofline re-reviewed `7524c02` and raised 5 findings. Two reopen earlier findings, and I disagree with both. Three are new.
  They hold, but none affects this run, so they are recorded here as known limits and not fixed. No code changed.

| # | Finding | Checked how | Verdict |
|---|---|---|---|
| 11 | Signed Greptile links are still in `evidence/` ("reintroduced") | — | Disagree. They are kept on purpose, since editing `raw.json` breaks its ledger hash. They are redacted in `claims.csv`, and both Greptile repos are now archived |
| 5 | `mark completed_quiet` accepts `open` or `error` attempts ("reintroduced") | Read `cmd_mark` and `MARK_STATES` | Disagree. The check is on the flagged lines. `mark` cannot set `no_review`, so an `open` or `error` attempt cannot become `no_review` and then `completed_quiet` |
| 17 | An edit to a submitted review after the window is not detected | The REST API gives reviews no edit time. GraphQL `lastEditedAt` for all 23 submitted reviews: none edited | Valid, known limit. Fix: fetch `lastEditedAt` in `fetch_pr` and apply the window check to it |
| 18 | `open` with another `--owner` skips every case, because `attempt_id` has no repo | One owner in this ledger | Valid, known limit. Fix: `open` stops if an attempt was opened in another repo. Anyone reproducing the benchmark should start a fresh ledger |
| 19 | `report` overwrites cells when the ledger holds more than one pin set | One pin set (base `9b5ac64`) in this ledger | Valid, known limit. Fix: report only attempts on the current pins and count the rest |

**Decisions and why:**

1. **Stop the review loop here.** Four rounds turned up 19 findings. The last three hold but describe situations this run never
   hit, and each fix would bring another review round. The results have been the same after every round.
