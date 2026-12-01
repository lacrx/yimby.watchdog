---
id: 2026-12-01-narrow-deployer-after-split-mode
tier: 2
status: accepted
quiet: yes
paths:
  - infra/iam.tf
---

# civic-deployer loses the grants that only served the split mode

## Problem

#24 removed the split mode and destroyed its Lambda, ECR repo and roles on 2026-12-01.
`civic-deployer` still holds grants that only served them:

- `ECR` (`ecr:*` on `repository/yimby-watchdog*` and `civic-watchdog*`) and `ECRAuth`.
  `describe-repositories` in us-west-2 and us-east-1 returns no repositories.
- `LambdaWest` (`lambda:*` on us-west-2 `yimby-watchdog-*` and `civic-watchdog-*`).
  `list-functions` in us-west-2 returns nothing.
- `Scheduler` (`scheduler:*` on the watchdog schedule names). `list-schedules` returns
  nothing in either region, and no Terraform root under `~/repos` declares a schedule.
- `Logs` on the us-west-2 `/aws/lambda/yimby-watchdog-*` and `civic-watchdog-*` groups.
- `role/yimby-watchdog-*` in `workload_roles`. `list-roles` shows no role by that prefix.
- `scheduler.amazonaws.com` as a PassRole target.

The only other user of this role is `stoside.data`, whose two roots declare API Gateway,
CloudFront, DynamoDB, IAM, Lambda (us-east-1), S3 and SES. They use no ECR, no Scheduler
and nothing in us-west-2 Lambda.

## Change

Delete the `ECR`, `ECRAuth`, `LambdaWest` and `Scheduler` statements, the two us-west-2
log group patterns, `role/yimby-watchdog-*`, and `scheduler.amazonaws.com` from `IAMPass`.
Apply as `lacrx`.

## Invariants

- **S1** The apply SHALL change only `aws_iam_role_policy.watchdog_deployer_permissions`,
  and SHALL add or destroy nothing.
- **S2** WHEN `civic-deployer` calls `ecr:DescribeRepositories`, `scheduler:ListSchedules` or
  `lambda:GetFunction` on a us-west-2 `civic-watchdog-*` name, AWS SHALL deny it.
- **S3** WHILE the role keeps its other statements, `stoside.data` SHALL still plan clean as
  `civic-deployer`, and the nightly S3 sync and `personal/*` secret reads SHALL still work.
- **S4** `iam:PassRole` of a `civic-*` role to `scheduler.amazonaws.com` SHALL be denied, and
  to `lambda.amazonaws.com` SHALL be allowed.

## Blast radius

If a removed grant was in use, a `stoside.data` apply or a deploy would fail with
AccessDenied, which is loud. The nightly pipeline's S3 sync uses `S3Buckets`, which this
leaves alone; a break there would show in `data/pipeline-cron.log` as a failed sync phase.

## Rejected

- **Leave the grants.** Nothing uses them, and an unused `ecr:*` and `lambda:*` is reach for
  whoever holds the role, for no purpose.
- **Narrow `LambdaEast`, `Logs` and the rest too.** They serve `stoside.data`, which is live.
  That would be a separate audit against its own deploys.

## Verification

| Invariant | How |
|---|---|
| S1 | `terraform plan`: `0 to add, 1 to change, 0 to destroy`, and the change is the policy |
| S2 | the three calls as `civic-deployer` after the apply, each AccessDenied |
| S3 | `terraform plan` in `stoside.data/infra` and `infra/newsletter` as `civic`: no AccessDenied; `aws s3 ls` of the bucket and `get-secret-value` on a `personal/*` name as `civic` |
| S4 | `simulate-principal-policy` for PassRole to each service |
