variable "aws_region" {
  description = "AWS region for all resources"
  type        = string
  default     = "us-west-2"
}

variable "project" {
  description = "Project tag for all resources"
  type        = string
  default     = "civic-watchdog"
}

variable "bucket_name" {
  description = "S3 bucket for pipeline data"
  type        = string
  default     = "yimby-watchdog-data"
}

variable "ssm_prefix" {
  description = "SSM Parameter Store prefix for jurisdiction config"
  type        = string
  default     = "/civic-monitor/"
}
