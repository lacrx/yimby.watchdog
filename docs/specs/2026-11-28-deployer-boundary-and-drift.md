---
id: 2026-11-28-deployer-boundary-and-drift
tier: 2
status: accepted
quiet: yes
paths:
  - infra/iam.tf
  - infra/imports.tf
  - infra/eventbridge.tf
  - infra/main.tf
  - infra/variables.tf
---

# civic-deployer cannot make itself an admin, and this root matches what is live

## Problem

There were three faults.

1. **The deployer could make itself an account admin.** It could create any `civic-*` role and
   attach any managed policy, including `AdministratorAccess`. It could then pass that role to
   a service. `civic-deployer` itself matches `civic-*`, so it could also rewrite its own policy.
2. **The trust policy let strangers in.** It trusted GitHub OIDC for `repo:lacrx*/...` patterns.
   Any GitHub account whose name starts with `lacrx` matched. None of the named repos exist now,
   and the last GitHub use was on 2026-10-29.
3. **This root no longer matched AWS.** The state tracked the role but not its `civic-deploy`
   policy, the Lambda, ECR or the two workload roles. The live policy had statements this file
   lacked. An apply would have dropped DynamoDB, SES and SecretsManager. It would also have
   failed on names that already exist.

## Change

- **A permissions boundary, `civic-workload-boundary`.** It holds S3 object access, logs, SSM
  reads, Lambda invoke, DynamoDB items, SES sends and KMS decrypt. It holds no IAM or STS.
- **The deployer's IAM writes need that boundary.** `iam:PermissionsBoundary` must equal it for
  CreateRole and the role policy actions. A role made without it is refused. A role made with
  it stays capped, whatever is attached.
- **PassRole is held to Lambda and the scheduler.** It has no boundary condition key.
- **An explicit Deny protects the deployer and the boundary.** The deployer cannot change its
  own policies, trust or boundary, or edit the boundary policy.
- **The GitHub OIDC trust is gone.** Only `lacrx` may assume the role. It was removed live
  first, with `update-assume-role-policy`.
- **Live resources are imported** through `imports.tf`. The schedules sit behind
  `enable_schedules`, false by default, because none exist live.
- **The provider runs as `lacrx`.** The deployer is now denied changing its own policy, so it
  cannot apply this root.

`stoside.data` owns `civic-data-lambda` and `newsletter-lambda`. They get the boundary in
their own change. Until then the deployer can read them but cannot change their policies.

## Invariants

- **S1** WHEN `civic-deployer` creates a role without the boundary, AWS SHALL refuse it.
- **S2** A role the deployer creates SHALL keep the boundary. Removing it SHALL be refused.
- **S3** The deployer SHALL NOT change its own policies, trust or boundary, or the boundary
  policy.
- **S4** The deployer SHALL NOT pass a workload role to EC2.
- **S5** Only `user/lacrx` SHALL be able to assume `civic-deployer`.
- **S6** The apply SHALL destroy nothing, and the deploy paths SHALL keep working.

## Blast radius

A failed apply here leaves the live policy as it was, because the edits are in place. A wrong
boundary would block a Lambda's runtime calls. Both bounded roles were checked against what
each one's own policy grants.

`civic-data-lambda` and `newsletter-lambda` cannot be changed by the deployer until
`stoside.data` lands. A `stoside.data` apply would fail on them in that window.

## Rejected

- **Tag-based ABAC instead of a boundary.** `TagRole` has no boundary key, so a tag is easy to
  forge.
- **Dropping IAM from the deployer.** The `stoside.data` and newsletter roots make roles with it.
- **Moving state to S3 now.** The TODO in `main.tf` waits on another account.

## Verification

Run live on 2026-11-28 as `civic-deployer`, after the apply.

| Invariant | How |
|---|---|
| S1 | `create-role` without `--permissions-boundary`: AccessDenied |
| S2 | `create-role` with the boundary worked; `delete-role-permissions-boundary`: AccessDenied |
| S3 | `put-role-policy` and `attach-role-policy` on itself, and `create-policy-version` on the boundary: AccessDenied |
| S4 | `simulate-principal-policy` for PassRole to EC2: implicitDeny; to Lambda: allowed |
| S5 | the trust policy holds one statement, for `user/lacrx` |
| S6 | `7 imported, 2 added, 7 changed, 0 destroyed`; ECR auth, Lambda read and `personal/pii` still work as the deployer |

The test role was deleted by the deployer afterwards, which also tests DeleteRole.
