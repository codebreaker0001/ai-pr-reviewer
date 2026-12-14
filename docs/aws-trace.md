# AWS trace: one commit from PR to a verified invocation

This file follows one commit through every step the challenge asks for. The commit that adds this file is the one traced: it is
opened as a PR, checked by CI, fast-forwarded onto `main` (same SHA), deployed by the **AWS sample deployment** workflow, and verified
by invoking the deployed Lambda. The evidence for each step is filled in below after it happens.

| Step | Evidence |
|---|---|
| Pull request | _pending_ |
| CI on the PR | _pending_ |
| Same commit on `main` | _pending_ |
| Deploy workflow run | _pending_ |
| Verified invocation (AWS request ID) | _pending_ |
| Stack deleted | _pending_ |

**Where facts come from:** everything in this file was observed from the live GitHub and AWS deployment. The worker inventories in
cases 04-06 are a supplied snapshot from the report service simulator, not observations from this deployment.
