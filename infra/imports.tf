# Live resources made before this root tracked them. Importing them lets
# `terraform apply` adopt them instead of failing on a duplicate name, or
# leaving civic-deploy unmanaged. Each import is a no-op once in state.
import {
  to = aws_iam_role_policy.watchdog_deployer_permissions
  id = "civic-deployer:civic-deploy"
}
