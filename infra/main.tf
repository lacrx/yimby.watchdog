terraform {
  required_version = ">= 1.5"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }

  # TODO: migrate to S3 backend when YIMBY org account is ready
  # backend "s3" {
  #   bucket = "stoside-terraform-state"
  #   key    = "watchdog/terraform.tfstate"
  #   region = "us-east-1"
  # }
}

# Run as lacrx, not as civic-deployer. This root owns civic-deployer's own
# policy and the boundary on it, and the deployer is denied changing both.
provider "aws" {
  region  = var.aws_region
  profile = "default"

  default_tags {
    tags = {
      Project   = var.project
      ManagedBy = "terraform"
    }
  }
}

data "aws_caller_identity" "current" {}
data "aws_region" "current" {}
