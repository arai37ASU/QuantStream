terraform {
  required_version = ">= 1.7" # mock providers in `terraform test`

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.80"
    }
  }
}

provider "aws" {
  region = var.region

  default_tags {
    tags = {
      Project   = "quantstream"
      ManagedBy = "terraform"
    }
  }
}
