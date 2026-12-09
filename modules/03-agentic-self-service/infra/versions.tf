terraform {
  required_version = ">= 1.9"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "6.70.0"
    }
    genesyscloud = {
      source  = "mypurecloud/genesyscloud"
      version = "1.87.1"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "2.8.1"
    }
    random = {
      source  = "hashicorp/random"
      version = "3.9.1"
    }
    local = {
      source  = "hashicorp/local"
      version = "2.9.1"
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

# Credentials and region come from GENESYSCLOUD_OAUTHCLIENT_ID,
# GENESYSCLOUD_OAUTHCLIENT_SECRET and GENESYSCLOUD_REGION
# (see scripts/genesys_env.sh in the CareConnect repo).
provider "genesyscloud" {}
