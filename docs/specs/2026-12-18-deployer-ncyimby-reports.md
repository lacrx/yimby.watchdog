---
id: 2026-12-18-deployer-ncyimby-reports
tier: 2
status: accepted
quiet: no
paths:
  - infra/iam.tf
---

# civic-deployer may manage the ncyimby-reports bucket

## Problem

The terraform root for `reports.ncyimby.org` (vault `claude-brain/infra/ncyimby-reports`)
runs as `civic-deployer`, like `urbanist.bot`'s `reports.stoside.org` root. On 2026-12-18
its first apply failed with AccessDenied on `s3:GetAccelerateConfiguration` for bucket
`ncyimby-reports`. The `S3Buckets` statement names only `yimby-watchdog-*`, `stoside-*`
and `lacrx-pages`.

## Change

Add `arn:aws:s3:::ncyimby-reports` and `arn:aws:s3:::ncyimby-reports/*` to `S3Buckets`.
Apply as `lacrx`.

## Invariants

- **S1** The apply SHALL change only `aws_iam_role_policy.watchdog_deployer_permissions`,
  and SHALL add or destroy nothing.
- **S2** WHEN `civic-deployer` reads a configuration of `ncyimby-reports`, AWS SHALL allow it.
- **S3** The `S3Buckets` statement SHALL name no ARN outside `ncyimby-reports` that it did
  not name before. (The separate `web-platform-infrastructure` inline policy, not managed
  here, already grants bucket and object actions on `*`; narrowing it is out of scope.)

## Blast radius

The role gains `s3:*` on one bucket that holds public report pages. Its versioning keeps
an overwritten page for 30 days. A mistake here would show as AccessDenied on the next
reports apply, which is loud.

## Verification

| Invariant | Evidence |
|---|---|
| S1 | `terraform plan`: 0 to add, 1 to change, 0 to destroy, in the PR body |
| S2 | the reports apply completed as `civic-deployer` after this change, in the PR body |
| S3 | the plan diff adds exactly the two `ncyimby-reports` ARNs, in the PR body |

## Rejected

- **An `ncyimby-*` wildcard.** It would reach `ncyimby-frontend` and `ncyimby-media`,
  which this role does not manage.
- **Run the reports root as `lacrx`.** Every other site root runs as the bounded deployer;
  an admin credential for a static site is more reach than it needs.
