data "aws_iam_policy_document" "lambda_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "lambda_execution" {
  name                 = "${var.project}-lambda"
  assume_role_policy   = data.aws_iam_policy_document.lambda_assume.json
  permissions_boundary = aws_iam_policy.workload_boundary.arn
}

data "aws_iam_policy_document" "lambda_permissions" {
  # S3 access — watchdog bucket only
  statement {
    actions = [
      "s3:GetObject",
      "s3:PutObject",
      "s3:ListBucket",
      "s3:DeleteObject",
    ]
    resources = [
      aws_s3_bucket.watchdog_data.arn,
      "${aws_s3_bucket.watchdog_data.arn}/*",
    ]
  }

  # SSM Parameter Store — read jurisdiction config
  statement {
    actions   = ["ssm:GetParametersByPath"]
    resources = ["arn:aws:ssm:${data.aws_region.current.name}:${data.aws_caller_identity.current.account_id}:parameter${var.ssm_prefix}*"]
  }

  # CloudWatch Logs
  statement {
    actions = [
      "logs:CreateLogGroup",
      "logs:CreateLogStream",
      "logs:PutLogEvents",
    ]
    resources = ["arn:aws:logs:${data.aws_region.current.name}:${data.aws_caller_identity.current.account_id}:*"]
  }

  # Lambda self-invoke (fan-out pattern)
  statement {
    actions   = ["lambda:InvokeFunction"]
    resources = [aws_lambda_function.watchdog_pipeline.arn]
  }

}

resource "aws_iam_role_policy" "lambda_permissions" {
  name   = "${var.project}-lambda-permissions"
  role   = aws_iam_role.lambda_execution.id
  policy = data.aws_iam_policy_document.lambda_permissions.json
}


# ── Deployer role (human/CI — build, push, terraform apply) ───────────

# Only lacrx may assume it. GitHub OIDC trust was removed on 2026-11-28: its
# subject patterns (repo:lacrx*/...) matched any GitHub account whose name
# starts with lacrx, and no workflow had used it since 2026-10-29.
data "aws_iam_policy_document" "deployer_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "AWS"
      identifiers = ["arn:aws:iam::${data.aws_caller_identity.current.account_id}:user/lacrx"]
    }
  }
}

locals {
  account = data.aws_caller_identity.current.account_id
  # Roles the deployer may create and manage. Every one must carry the boundary.
  workload_roles = [
    "arn:aws:iam::${local.account}:role/civic-*",
    "arn:aws:iam::${local.account}:role/yimby-watchdog-*",
    "arn:aws:iam::${local.account}:role/stoside-*",
    "arn:aws:iam::${local.account}:role/newsletter-*",
  ]
  boundary_name = "civic-workload-boundary"
  boundary_arn  = "arn:aws:iam::${local.account}:policy/${local.boundary_name}"
}

# ── Permissions boundary for every role the deployer makes ─────────────
#
# A boundary caps what a role can do, whatever policies are attached to it.
# The deployer can only create or change a role that carries this boundary,
# so attaching AdministratorAccess to a new civic-* role buys nothing.
# It covers what the Lambda and scheduler roles actually use, and no IAM.
data "aws_iam_policy_document" "workload_boundary" {
  statement {
    sid = "WorkloadServices"
    actions = [
      "s3:GetObject",
      "s3:PutObject",
      "s3:DeleteObject",
      "s3:ListBucket",
      "logs:CreateLogGroup",
      "logs:CreateLogStream",
      "logs:PutLogEvents",
      "ssm:GetParameter",
      "ssm:GetParameters",
      "ssm:GetParametersByPath",
      "lambda:InvokeFunction",
      "dynamodb:GetItem",
      "dynamodb:PutItem",
      "dynamodb:UpdateItem",
      "dynamodb:DeleteItem",
      "dynamodb:Query",
      "ses:SendEmail",
      "ses:SendRawEmail",
      "kms:Decrypt",
    ]
    resources = ["*"]
  }
}

resource "aws_iam_policy" "workload_boundary" {
  name        = local.boundary_name
  description = "Ceiling for roles civic-deployer creates. Contains no IAM or STS."
  policy      = data.aws_iam_policy_document.workload_boundary.json
}

resource "aws_iam_role" "watchdog_deployer" {
  name                 = "civic-deployer"
  description          = "Unified deploy role for civic monitoring projects"
  assume_role_policy   = data.aws_iam_policy_document.deployer_assume.json
  max_session_duration = 3600
}

# Matches the live civic-deploy policy as of 2026-11-28, which had drifted
# from this file (lacrx-pages, the older name prefixes, DynamoDB, SES and
# SecretsManager were live but missing here). The IAM statements are new.
data "aws_iam_policy_document" "deployer_permissions" {
  # S3 — data buckets (both projects)
  statement {
    sid     = "S3Buckets"
    actions = ["s3:*"]
    resources = [
      "arn:aws:s3:::yimby-watchdog-*",
      "arn:aws:s3:::yimby-watchdog-*/*",
      "arn:aws:s3:::stoside-*",
      "arn:aws:s3:::stoside-*/*",
      "arn:aws:s3:::lacrx-pages",
      "arn:aws:s3:::lacrx-pages/*",
    ]
  }

  # ECR — push and manage images
  statement {
    sid     = "ECR"
    actions = ["ecr:*"]
    resources = [
      "arn:aws:ecr:us-west-2:${local.account}:repository/yimby-watchdog*",
      "arn:aws:ecr:us-west-2:${local.account}:repository/civic-watchdog*",
    ]
  }

  statement {
    sid       = "ECRAuth"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }

  # Lambda — deploy and manage (both regions)
  statement {
    sid     = "LambdaWest"
    actions = ["lambda:*"]
    resources = [
      "arn:aws:lambda:us-west-2:${local.account}:function:yimby-watchdog-*",
      "arn:aws:lambda:us-west-2:${local.account}:function:civic-watchdog-*",
    ]
  }

  statement {
    sid     = "LambdaEast"
    actions = ["lambda:*"]
    resources = [
      "arn:aws:lambda:us-east-1:${local.account}:function:stoside-data-*",
      "arn:aws:lambda:us-east-1:${local.account}:function:civic-data-*",
      "arn:aws:lambda:us-east-1:${local.account}:function:newsletter-*",
      "arn:aws:lambda:us-east-1:${local.account}:layer:stoside-data-*",
      "arn:aws:lambda:us-east-1:${local.account}:layer:stoside-data-*:*",
      "arn:aws:lambda:us-east-1:${local.account}:layer:civic-data-*",
      "arn:aws:lambda:us-east-1:${local.account}:layer:civic-data-*:*",
    ]
  }

  # IAM, read: free on the workload roles.
  statement {
    sid = "IAMRead"
    actions = [
      "iam:GetRole",
      "iam:GetRolePolicy",
      "iam:ListRolePolicies",
      "iam:ListAttachedRolePolicies",
      "iam:ListInstanceProfilesForRole",
      "iam:ListRoleTags",
    ]
    resources = local.workload_roles
  }

  # IAM, write: only on a role that carries the boundary. CreateRole fails
  # unless the request sets it, and the rest fail on a role without it.
  statement {
    sid = "IAMWriteBounded"
    actions = [
      "iam:CreateRole",
      "iam:DeleteRole",
      "iam:PutRolePolicy",
      "iam:DeleteRolePolicy",
      "iam:AttachRolePolicy",
      "iam:DetachRolePolicy",
      "iam:UpdateAssumeRolePolicy",
      "iam:PutRolePermissionsBoundary",
    ]
    resources = local.workload_roles
    condition {
      test     = "StringEquals"
      variable = "iam:PermissionsBoundary"
      values   = [local.boundary_arn]
    }
  }

  # TagRole has no boundary condition key. Tags grant nothing here.
  statement {
    sid       = "IAMTag"
    actions   = ["iam:TagRole", "iam:UntagRole"]
    resources = local.workload_roles
  }

  # PassRole has no boundary key either, so it is held to the two services
  # that run these roles. A passed role is still capped by its boundary.
  statement {
    sid       = "IAMPass"
    actions   = ["iam:PassRole"]
    resources = local.workload_roles
    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["lambda.amazonaws.com", "scheduler.amazonaws.com"]
    }
  }

  # The deployer cannot loosen itself or the ceiling. civic-deployer matches
  # role/civic-*, so without this it could rewrite its own policy.
  statement {
    sid    = "ProtectDeployerAndBoundary"
    effect = "Deny"
    actions = [
      "iam:CreatePolicyVersion",
      "iam:DeletePolicy",
      "iam:DeletePolicyVersion",
      "iam:SetDefaultPolicyVersion",
      "iam:PutRolePolicy",
      "iam:DeleteRolePolicy",
      "iam:AttachRolePolicy",
      "iam:DetachRolePolicy",
      "iam:UpdateAssumeRolePolicy",
      "iam:PutRolePermissionsBoundary",
      "iam:DeleteRolePermissionsBoundary",
      "iam:DeleteRole",
      "iam:UpdateRole",
    ]
    resources = [
      "arn:aws:iam::${local.account}:role/civic-deployer",
      local.boundary_arn,
    ]
  }

  # SSM — jurisdiction config
  statement {
    sid = "WatchdogSSM"
    actions = [
      "ssm:PutParameter",
      "ssm:GetParametersByPath",
    ]
    resources = [
      "arn:aws:ssm:${data.aws_region.current.name}:*:parameter${var.ssm_prefix}*",
    ]
  }

  # EventBridge Scheduler
  statement {
    sid     = "Scheduler"
    actions = ["scheduler:*"]
    resources = [
      "arn:aws:scheduler:us-west-2:${local.account}:schedule/default/yimby-watchdog-*",
      "arn:aws:scheduler:us-west-2:${local.account}:schedule/default/civic-watchdog-*",
    ]
  }

  # CloudWatch Logs
  statement {
    sid     = "Logs"
    actions = ["logs:*"]
    resources = [
      "arn:aws:logs:us-west-2:${local.account}:log-group:/aws/lambda/yimby-watchdog-*",
      "arn:aws:logs:us-west-2:${local.account}:log-group:/aws/lambda/civic-watchdog-*",
      "arn:aws:logs:us-east-1:${local.account}:log-group:/aws/lambda/stoside-data-*",
      "arn:aws:logs:us-east-1:${local.account}:log-group:/aws/lambda/civic-data-*",
      "arn:aws:logs:us-east-1:${local.account}:log-group:/aws/lambda/newsletter-*",
    ]
  }

  # API Gateway (us-east-1)
  statement {
    sid = "APIGateway"
    actions = [
      "apigateway:GET",
      "apigateway:POST",
      "apigateway:PUT",
      "apigateway:PATCH",
      "apigateway:DELETE",
    ]
    resources = [
      "arn:aws:apigateway:us-east-1::/apis",
      "arn:aws:apigateway:us-east-1::/apis/*",
    ]
  }

  # CloudFront
  statement {
    sid = "CloudFront"
    actions = [
      "cloudfront:GetDistribution",
      "cloudfront:GetDistributionConfig",
      "cloudfront:UpdateDistribution",
      "cloudfront:ListDistributions",
      "cloudfront:GetOriginAccessControl",
      "cloudfront:CreateOriginAccessControl",
      "cloudfront:UpdateOriginAccessControl",
      "cloudfront:DeleteOriginAccessControl",
      "cloudfront:ListOriginAccessControls",
      "cloudfront:CreateInvalidation",
      "cloudfront:TagResource",
      "cloudfront:UntagResource",
      "cloudfront:ListTagsForResource",
      # urbanist.bot's reports site sets its CSP through a response headers policy.
      # AWS takes no resource ARN for Create, so the statement stays on "*".
      "cloudfront:CreateResponseHeadersPolicy",
      "cloudfront:GetResponseHeadersPolicy",
      "cloudfront:UpdateResponseHeadersPolicy",
      "cloudfront:DeleteResponseHeadersPolicy",
    ]
    resources = ["*"]
  }

  # Terraform state
  statement {
    sid     = "TerraformState"
    actions = ["s3:*"]
    resources = [
      "arn:aws:s3:::stoside-terraform-state",
      "arn:aws:s3:::stoside-terraform-state/*",
    ]
  }

  statement {
    sid     = "DynamoDB"
    actions = ["dynamodb:*"]
    resources = [
      "arn:aws:dynamodb:us-east-1:${local.account}:table/terraform-*",
      "arn:aws:dynamodb:us-east-1:${local.account}:table/newsletter-*",
      "arn:aws:dynamodb:us-east-1:${local.account}:table/newsletter-*/index/*",
    ]
  }

  statement {
    sid = "SES"
    actions = [
      "ses:VerifyDomainIdentity",
      "ses:VerifyDomainDkim",
      "ses:GetIdentityVerificationAttributes",
      "ses:GetIdentityDkimAttributes",
      "ses:DeleteIdentity",
      "ses:SendEmail",
      "ses:SendRawEmail",
      "ses:PutAccountDetails",
      "ses:GetAccount",
    ]
    resources = ["*"]
  }

  statement {
    sid = "SecretsManager"
    actions = [
      "secretsmanager:GetSecretValue",
      "secretsmanager:PutSecretValue",
      "secretsmanager:DescribeSecret",
      "secretsmanager:CreateSecret",
    ]
    resources = ["arn:aws:secretsmanager:us-west-2:${local.account}:secret:personal/*"]
  }
}

resource "aws_iam_role_policy" "watchdog_deployer_permissions" {
  name   = "civic-deploy"
  role   = aws_iam_role.watchdog_deployer.id
  policy = data.aws_iam_policy_document.deployer_permissions.json
}
