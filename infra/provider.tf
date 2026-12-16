terraform {
  required_version = "= 1.13.11"
  required_providers {
    aws = {
      source  = "registry.opentofu.org/hashicorp/aws"
      version = "= 5.100.0"
    }
  }
}

variable "run_id" {
  type = string
  validation {
    condition     = can(regex("^[a-f0-9]{16}$", var.run_id))
    error_message = "Expected a 16-character lowercase hexadecimal run ID."
  }
}

locals {
  name = "arg${var.run_id}"
}

provider "aws" {
  region                      = "us-east-1"
  access_key                  = "test"
  secret_key                  = "test"
  skip_credentials_validation = true
  skip_metadata_api_check     = true
  skip_requesting_account_id  = true
  s3_use_path_style           = true
  max_retries                 = 0
  endpoints {
    ec2            = "http://127.0.0.1:4566"
    iam            = "http://127.0.0.1:4566"
    sts            = "http://127.0.0.1:4566"
    secretsmanager = "http://127.0.0.1:4566"
    kinesis        = "http://127.0.0.1:4566"
    sfn            = "http://127.0.0.1:4566"
    logs           = "http://127.0.0.1:4566"
    route53        = "http://127.0.0.1:4566"
    dynamodb       = "http://127.0.0.1:4566"
    s3             = "http://127.0.0.1:4566"
  }
}
