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

# CloudFront certificates must live in us-east-1.
provider "aws" {
  alias  = "use1"
  region = "us-east-1"
  default_tags { tags = { Project = "ytf" } }
}

data "aws_caller_identity" "me" {}

locals {
  name    = "ytf"
  aliases = [var.domain, "www.${var.domain}"]
}
