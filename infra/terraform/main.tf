terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.70"
    }
  }
  # For team use, store state remotely, e.g.:
  # backend "s3" { bucket = "<your-tf-state-bucket>" key = "ytf/terraform.tfstate" region = "us-east-1" }
}

provider "aws" {
  region = var.region
  default_tags { tags = { Project = "ytf" } }
}

data "aws_caller_identity" "me" {}

locals {
  name = "ytf"

  # The one settings file (refresh timings, X accounts) shared with the pipeline.
  settings        = yamldecode(file("${path.module}/../../config/ytf.yaml"))
  refresh_minutes = tonumber(local.settings.refresh.every_minutes)
  schedule        = local.refresh_minutes == 1 ? "rate(1 minute)" : "rate(${local.refresh_minutes} minutes)"

  llm_provider = lower(try(local.settings.llm.provider, "ergo"))
  llm_model    = try(local.settings.llm.model, "")
  use_ergo     = local.llm_provider == "ergo"

  use_domain = var.domain != ""
}

# ---- Networking: the account's default VPC and its public subnets ----
data "aws_vpc" "default" {
  default = true
}

data "aws_subnets" "default" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
}

resource "aws_ecs_cluster" "this" {
  name = local.name
}

data "aws_iam_policy_document" "ecs_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
  }
}
