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
