# Live resources made before this root tracked them. Importing them lets
# `terraform apply` adopt them instead of failing on a duplicate name, or
# leaving civic-deploy unmanaged. Each import is a no-op once in state.
import {
  to = aws_iam_role_policy.watchdog_deployer_permissions
  id = "civic-deployer:civic-deploy"
}

import {
  to = aws_iam_role.lambda_execution
  id = "civic-watchdog-lambda"
}

import {
  to = aws_iam_role_policy.lambda_permissions
  id = "civic-watchdog-lambda:civic-watchdog-lambda-permissions"
}

import {
  to = aws_iam_role.eventbridge_invoke
  id = "civic-watchdog-eventbridge"
}

import {
  to = aws_iam_role_policy.eventbridge_invoke_lambda
  id = "civic-watchdog-eventbridge:civic-watchdog-eventbridge-invoke"
}

import {
  to = aws_ecr_repository.watchdog
  id = "civic-watchdog"
}

import {
  to = aws_lambda_function.watchdog_pipeline
  id = "civic-watchdog-pipeline"
}
