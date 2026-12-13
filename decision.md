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
