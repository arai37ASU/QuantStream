# Runs against a mocked AWS provider: no account, no credentials, no cost.
# These check the decisions that would hurt if someone changed them by accident.

mock_provider "aws" {}

variables {
  bucket_name    = "quantstream-test"
  ssh_cidr       = "203.0.113.7/32"
  ssh_public_key = "ssh-ed25519 AAAATEST test"
}

run "role_can_only_write_to_two_prefixes" {
  command = plan

  assert {
    condition     = length(jsondecode(aws_iam_role_policy.s3_write.policy).Statement) == 1
    error_message = "The role should have exactly one statement."
  }

  assert {
    condition     = jsondecode(aws_iam_role_policy.s3_write.policy).Statement[0].Action == "s3:PutObject"
    error_message = "The role should only be able to upload."
  }

  assert {
    condition = toset(jsondecode(aws_iam_role_policy.s3_write.policy).Statement[0].Resource) == toset([
      "arn:aws:s3:::quantstream-test/raw/*",
      "arn:aws:s3:::quantstream-test/backups/*",
    ])
    error_message = "The role should only reach raw/ and backups/ in this bucket."
  }
}

run "bucket_is_private_and_expires_old_files" {
  command = plan

  assert {
    condition = alltrue([
      aws_s3_bucket_public_access_block.raw.block_public_acls,
      aws_s3_bucket_public_access_block.raw.ignore_public_acls,
      aws_s3_bucket_public_access_block.raw.block_public_policy,
      aws_s3_bucket_public_access_block.raw.restrict_public_buckets,
    ])
    error_message = "All four public access blocks should be on."
  }

  assert {
    condition = {
      for r in aws_s3_bucket_lifecycle_configuration.raw.rule : r.filter[0].prefix => r.expiration[0].days
    } == { "raw/" = 30, "backups/" = 60 }
    error_message = "Raw files should expire after 30 days and backups after 60."
  }
}

run "server_is_small_and_locked_down" {
  command = plan

  assert {
    condition     = aws_instance.pipeline.instance_type == "t3.micro"
    error_message = "The default instance type should stay t3.micro to control cost."
  }

  assert {
    condition     = aws_instance.pipeline.metadata_options[0].http_tokens == "required"
    error_message = "IMDSv2 should be required."
  }

  assert {
    condition = (
      aws_vpc_security_group_ingress_rule.ssh.from_port == 22 &&
      aws_vpc_security_group_ingress_rule.ssh.to_port == 22 &&
      aws_vpc_security_group_ingress_rule.ssh.cidr_ipv4 == "203.0.113.7/32"
    )
    error_message = "Only SSH from the given address should be allowed in."
  }
}

run "ssh_open_to_the_internet_is_rejected" {
  command = plan

  variables {
    ssh_cidr = "0.0.0.0/0"
  }

  expect_failures = [var.ssh_cidr]
}
