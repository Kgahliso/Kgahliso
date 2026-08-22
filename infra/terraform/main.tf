terraform {
  required_version = ">= 1.6"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.60"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }

  # Create the bucket and lock table by hand before the first init.
  backend "s3" {
    bucket         = "technocede-terraform-state"
    key            = "agent-platform/terraform.tfstate"
    region         = "af-south-1"
    dynamodb_table = "technocede-terraform-locks"
    encrypt        = true
  }
}

provider "aws" {
  region = var.region

  default_tags {
    tags = local.tags
  }
}

locals {
  name = "${var.project}-${var.environment}"

  tags = {
    Project     = var.project
    Environment = var.environment
    ManagedBy   = "terraform"
    # Tagged so a data-residency question can be answered from the console
    # rather than from memory.
    DataClass      = "client-personal-information"
    DataResidency  = "za"
    ComplianceNote = "POPIA — processed on behalf of client responsible parties"
  }
}

data "aws_caller_identity" "current" {}

resource "aws_kms_key" "main" {
  description             = "${local.name} — encryption for RDS, S3, logs and secrets"
  enable_key_rotation     = true
  deletion_window_in_days = 30
}

resource "aws_kms_alias" "main" {
  name          = "alias/${local.name}"
  target_key_id = aws_kms_key.main.key_id
}
