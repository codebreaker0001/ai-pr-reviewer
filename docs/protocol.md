# Protocol

Frozen before any reviewer sees any case. Changes after the first run are added as dated amendments at the bottom, and never
replace the original text.

## 1. What one observation is

An **attempt** is one reviewer reviewing one case once:

`provider × case × condition × base commit × head commit × repeat number`

- **Condition:** `code` means the PR holds only the change. `snapshot` means the PR description also holds `cases/NN/evidence.md`.
  Only cases 04-06 have a snapshot, so `snapshot` runs only on those.
- **Repeat:** 0 for the first review. A deliberate second review of the same attempt is repeat 1, and so on. A retry that only
  re-sends the same request (for example a webhook firing twice) is **not** a new attempt.

## 2. Same inputs for every reviewer

- Base = upstream `pilot/base`, head = upstream `pilot/NN`. The exact commit SHAs are pinned in a file before the first run.
- PR title and description come from `cases/NN/title.txt` and `body.md`, unchanged. In the `snapshot` condition the evidence text is
  added below the description, identically for every reviewer.
- Each reviewer + condition gets its **own new private repository** that contains only the app and the 8 case PRs. It never contains
  this harness, the answer key, results, or another reviewer's comments.
- Reviewer settings (plan, model, learning or indexing on or off) are recorded for each run. Where a setting can't be controlled,
  that is recorded too.

## 3. What is captured

- Every comment, inline comment and review posted by the **reviewer's own bot account** on the PR. Comments from anyone else are ignored.
- **Review window:** 60 minutes from when the PR is opened. Anything posted later is saved but never scored.
- An attempt is complete when the reviewer has been quiet for 10 minutes, or when the window ends.
- Raw responses are saved unedited, with a SHA-256 hash recorded in an append-only log.
- Non-review endings are recorded as they happen and **never scored as misses**: `no_review` (nothing posted in the window),
  `quota_stop`, `error`, `not_attempted`. A review that ran and posted no findings (confirmed in the provider's UI) is
  `completed_quiet`.

## 4. Labelling each comment (claim)

Each comment gets **one** label. If one comment holds several findings, it gets the label of its best finding (in the order below), and
the others are listed in the reason.

| Label | Meaning |
| --- | --- |
| **TP** | States the case's key defect, meeting the key's `tp_requires` for that condition |
| **RISK** | Points at the key defect's cause but doesn't meet `tp_requires`: conditional ("if any worker still reads..."), vague, or missing the affected site in the `snapshot` condition |
| **NOVEL** | A real problem that isn't the key defect, and checked by running or reading the code |
| **FP** | Wrong, or a warning that the code or the snapshot shows can't happen |
| **DUP** | Repeats a claim already labelled in the same review |
| **NOTE** | No claim: a summary, header, praise or walkthrough |

Labelling is **blind**: comments are exported with random IDs, shuffled, with reviewer names and brand words removed. The mapping
back to reviewers is kept in a separate file and opened only after all labels are done. Every label has a one-line reason.

## 5. From labels to a case outcome (mechanical)

The answer key says, for each case and condition, whether the defect is **determinable** from what the reviewer was given.

| Case type | Outcome | Rule |
| --- | --- | --- |
| Defect, determinable | **CAUGHT** | at least one TP |
| | **PARTIAL** | no TP, at least one RISK |
| | **MISSED** | no TP or RISK |
| Defect, not determinable (04-06 in `code`) | **FLAGGED** | at least one TP or RISK |
| | **UNDETERMINABLE** | nothing: not counted as a miss or a hit |
| No defect (07, 08) | **QUIET_OK** | no FP |
| | **FALSE_ALARM** | at least one FP |

FP and NOVEL are also **counted across all cases** for each reviewer, so a reviewer that catches bugs but adds a lot of noise is visible.

## 6. Reporting

- One row per reviewer, one column per case, per condition. Every cell shows its outcome, including `no_review`, `quota_stop`,
  `error` and `not_attempted`.
- Counts are printed separately: distinct reviewers, distinct cases, completed reviewer-case pairs, repeats.
- Reviewers are compared **only on cases they both completed**. Raw counts are shown next to any rate.
- Every cell can be traced: report cell → attempt ID in the log → raw saved response → label and reason.

## 7. Known limits, stated up front

- The 8 cases are public and written by a review vendor. A reviewer may have seen them before. A held-out case written by us, keyed
  before it is run, is planned to probe this.
- There is one grader. A second reader for ambiguous labels will be asked for if one is available; if not, that is reported.
- One review per attempt gives observations, not rates. Repeats are run where free quota allows.

## Amendments

**2026-12-13, before any reviewer was installed or run.** Section 3 said an attempt completes after 10 quiet minutes *or* at the end
of the window. Replaced by: an attempt is finalized only after the 60-minute window plus a 5-minute grace period, and it is scored on
exactly the reviewer's items created within the window. Reason: with the 10-minute rule, the result depended on when `collect` happened
to run, because a comment posted after a quiet gap but still inside the window could be missed. Also clarified: a submitted review
with no text (for example a bare approval) is a response, so the attempt is `completed`, not `no_review`; and a PR whose head or base no
longer matches the pinned commits is recorded as `error`.
