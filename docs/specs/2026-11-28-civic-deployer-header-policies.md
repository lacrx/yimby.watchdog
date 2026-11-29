---
id: 2026-11-28-civic-deployer-header-policies
tier: 2
status: accepted
quiet: yes
paths:
  - infra/iam.tf
---

# civic-deployer can manage CloudFront response headers policies

## Problem

urbanist.bot is putting its reports site on `reports.stoside.org`. Its terraform makes an
`aws_cloudfront_response_headers_policy` that carries a CSP. The CSP stops any script from
running on a report page. `civic-deployer` had no response headers policy actions, so that
apply stopped with 7 of 12 resources made.

## Change

The `CloudFront` statement gains four actions:

- `cloudfront:CreateResponseHeadersPolicy`
- `cloudfront:GetResponseHeadersPolicy`
- `cloudfront:UpdateResponseHeadersPolicy`
- `cloudfront:DeleteResponseHeadersPolicy`

The statement stays on `Resource "*"`. AWS takes no resource ARN for the create action. The
role can already change any distribution, so a headers policy adds little reach.

The live `civic-deploy` inline policy was changed on 2026-11-28 with
`aws iam put-role-policy`, as `lacrx`. The policy from before the change is saved in
`~/router-backups/aws/civic-deploy.2026-11-28.pre-headers.json` on workhorse. A comparison
of the before and after documents showed the four added actions and nothing else.

## Invariants

- **S1** `civic-deployer` SHALL be able to create, read, update and delete a response
  headers policy.
- **S2** The change SHALL NOT remove or narrow any other action in `civic-deploy`.

## Known drift, not fixed here

Fixed the same day by `2026-11-28-deployer-boundary-and-drift.md`. The text below is the
record of what it found.

`terraform.tfstate` tracks `aws_iam_role.watchdog_deployer` but not
`aws_iam_role_policy.watchdog_deployer_permissions`. The live policy also has `DynamoDB`,
`SES` and `SecretsManager` statements that `iam.tf` lacks. A `terraform apply` in this
repo would drop those three statements. Do not apply here until `iam.tf` is brought in
line with the live policy and the policy is imported.

The `IAM` statement also lets the role make any `civic-*` role and attach any managed policy.
It can then pass that role on, which is a path to account admin. It needs a permissions boundary, in its
own change.

## Blast radius

Only `civic-deployer` gains access. GitHub Actions on three repos can assume that role. The
worst new act is changing the headers on a distribution. The role could already change the
distribution itself, so the reach barely grows.

## Rejected

- **A console-only change with no record in this repo.** The next reader of `iam.tf` would
  not know the live policy has these actions.
- **Applying this repo's terraform.** It would drop the three live statements described above.

## Verification

| Invariant | How |
|---|---|
| S1 | `aws --profile civic cloudfront get-response-headers-policy` on an existing policy returned its name after the change |
| S2 | A comparison of the live policy before and after: one statement changed, four actions added, none removed |
