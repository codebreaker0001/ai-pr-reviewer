# AWS trace: one commit from PR to a verified invocation

This file follows one commit through every step the challenge asks for. The commit that adds this file is the one traced: it is
opened as a PR, checked by CI, fast-forwarded onto `main` (same SHA), deployed by the **AWS sample deployment** workflow, and verified
by invoking the deployed Lambda. The evidence for each step is filled in below after it happens.

| Step | Evidence |
|---|---|
| Pull request | [PR #1](https://github.com/codebreaker0001/ai-pr-reviewer/pull/1), head `edbba1374f5c23792f9c19ee26c94715343ddedb` |
| CI on the PR | [run 49343715404](https://github.com/codebreaker0001/ai-pr-reviewer/actions/runs/49343715404): event `pull_request`, head `edbba13`, success. Like every `pull_request` run it checked out GitHub's merge ref, here `f1c914e` (`edbba13` merged into `main` at `fbfe7b2`); that merge has the same tree as `edbba13` (`d07b84e`), because the PR was a fast-forward |
| Same commit on `main` | `main` fast-forwarded to `edbba13` (PR merged 2026-12-14T17:08:21Z, merge commit = PR head); [push CI 49343816468](https://github.com/codebreaker0001/ai-pr-reviewer/actions/runs/49343816468) success, checking out `edbba13` itself |
| Deploy workflow run | [run 49343866171](https://github.com/codebreaker0001/ai-pr-reviewer/actions/runs/49343866171): `workflow_dispatch` on `main`, SHA `edbba13`; package + smoke, OIDC role, CloudFormation stack `ai-review-bench` in us-east-1 (CREATE_COMPLETE 17:08:47Z). Log: `evidence/aws/deploy-run-49343866171.log` |
| Verified invocation (AWS request ID) | Workflow `verify`: request `b7bd7e36-ccd4-46c4-b335-23651ce7d13b` returned commit `edbba13`, 1 delivered / 0 pending. CloudWatch START/END/REPORT lines for that ID (32.24 ms, 128 MB): `evidence/aws/cloudwatch-b7bd7e36.txt`. Second, independent invoke from the operator's machine: request `cd0b9d82-ba3f-45f3-b4ed-46179061477b`, same result: `evidence/aws/local-verify.json` |
| Stack deleted | [run 49344219473](https://github.com/codebreaker0001/ai-pr-reviewer/actions/runs/49344219473) `delete` success; afterwards `describe-stacks` says the stack does not exist, `get-function` gives ResourceNotFoundException, and no `/aws/lambda/ai-review-bench` log group remains |

**Where facts come from:** everything in this file was observed from the live GitHub and AWS deployment. The worker inventories in
cases 04-06 are a supplied snapshot from the report service simulator, not observations from this deployment.

**Response from the deployed Lambda (workflow verify step):**

```json
{
  "commit": "edbba1374f5c23792f9c19ee26c94715343ddedb",
  "request_id": "b7bd7e36-ccd4-46c4-b335-23651ce7d13b",
  "report": "Weekly orders",
  "delivered_this_run": 1,
  "receipt_at": 101,
  "summary": {"delivered": 1, "pending": 0}
}
```

The local smoke check returns the same body with request ID `local-smoke`; only the AWS request IDs above come from AWS.
