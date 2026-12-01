---
id: 2026-12-01-remove-split-mode
tier: 2
status: accepted
quiet: yes
paths:
  - infra/lambda.tf
  - infra/eventbridge.tf
  - infra/ecr.tf
  - infra/iam.tf
  - infra/imports.tf
  - infra/outputs.tf
  - infra/variables.tf
  - Dockerfile.lambda
---

# Remove the split-mode pipeline: Lambda, ECR, its roles and the S3 marker scripts

## Problem

The split mode was built in July and never ran. Lambda scrapes, writes an S3 marker,
`extract-watch` polls for it, and `extract-local` extracts.

- `civic-watchdog-pipeline` had 0 invocations from 2026-09-02 to 2026-12-01 (CloudWatch
  `Invocations`, daily sum). It has no log group, so it has never run.
- `civic-watchdog-lambda` and `civic-watchdog-eventbridge` have an empty `RoleLastUsed`
  since they were created on 2026-07-15.
- `scheduler list-schedules` and `events list-rules` return nothing in us-west-2.
- The `extract-watch` cron line has been commented out since 2026-11-07, and
  `data/extract-watch.log` has been empty since 2026-07-02.
- `extract-local` was reachable only through `civic-pipeline sync-and-extract`. No cron
  line uses that mode, and `data/pipeline-cron.log` has no run of it.

The live pipeline is `civic-pipeline local`, run from cron. It does not touch any of this.
The dead path still cost upkeep: the 2026-11-28 boundary change had to import and bound
two roles that nothing uses.

## Change

- Delete `extract-watch`, `extract-local`, `lambda_handler.py`, `deploy-lambda` and
  `Dockerfile.lambda`, and the `sync-and-extract` mode of `civic-pipeline`.
- Delete `infra/lambda.tf`, `infra/eventbridge.tf` and `infra/ecr.tf`, along with the
  Lambda role and policy in `iam.tf`, their imports, outputs and variables.
- Drop `local_only` from `agencies.yaml`. Only `lambda_handler.py` read it.
- Apply the root as `lacrx`. This destroys the 7 resources above and nothing else.

The S3 bucket, the deployer role, its policy and the workload boundary stay. The
deployer's `ECR` and `LambdaWest` statements stay too. They match name patterns, not
these resources, and narrowing them is a separate change to the deployer.

## Invariants

- **S1** The apply SHALL destroy exactly the 7 split-mode resources, and SHALL add or
  change nothing.
- **S2** WHEN the nightly `civic-pipeline local` cron runs after the merge, it SHALL finish
  with `Pipeline complete.`
- **S3** No tracked file SHALL reference `lambda_handler`, `extract-watch`, `extract-local`,
  `deploy-lambda`, `sync-and-extract` or `pending-extraction`, apart from this spec.
- **S4** The repository checks (unit tests, `compileall`, `scripts/fixtures.py check`)
  SHALL pass.

## Blast radius

Losing the Lambda loses nothing that runs. The ECR images can be rebuilt from git history.
If a destroy went wrong and hit the bucket, raw and structured data would go with it. The
plan shows the bucket untouched, and its versioning stays on.

A broken `civic-pipeline` would show as a missing `Pipeline complete.` in the 1 AM log and
as a doctor alert. The edit there removes one `case` branch only.

## Rejected

- **Keep the code, delete only `extract-watch`.** The rest stays dead weight, and every IAM
  change has to work around it.
- **`terraform state rm` instead of destroy.** That leaves an unused Lambda, roles and an
  image repo in the account with nothing managing them.
- **Keep `extract-local` as a manual extraction entry point.** It syncs from S3 first, which
  only makes sense in split mode. `transforms/extract_structured.py --queue hot` does the
  local job.

## Verification

| Invariant | How |
|---|---|
| S1 | `terraform plan` on a copy of state: `0 to add, 0 to change, 7 to destroy`; then the apply output |
| S2 | `data/pipeline-cron.log` after the next 1 AM run |
| S3 | `git grep -n -E 'lambda_handler\|extract-watch\|extract-local\|deploy-lambda\|sync-and-extract\|pending-extraction' -- ':!docs/specs'` returns nothing |
| S4 | `python3 -m unittest discover -s tests`, `python3 -m compileall -q .`, `python3 scripts/fixtures.py check` |
