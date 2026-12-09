terraform {
  required_version = ">= 1.9"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "6.70.0"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "2.8.1"
    }
  }

  # State is local (terraform.tfstate in this folder). Keep this folder until
  # you've run `terraform destroy`.
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      "project"                = "careconnect"
      "careconnect:module"     = local.module
      "careconnect:deployment" = var.deployment_name
    }
  }
}

# Module 07 never calls Genesys Cloud: it works on module 06's transcript
# events in AWS, so there's no genesyscloud provider here.
