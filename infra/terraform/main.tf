# The same setup as docs/aws.md, as code: an S3 bucket, an upload-only IAM role,
# and one EC2 instance that only accepts SSH from a single address.
# Policies and the boot script are read from deploy/, so the manual steps and
# Terraform can't drift apart.

locals {
  deploy_dir      = "${path.module}/../../deploy"
  lifecycle_rules = jsondecode(file("${local.deploy_dir}/s3-lifecycle.json")).Rules
}

# --- Storage ---

resource "aws_s3_bucket" "raw" {
  bucket = var.bucket_name
}

resource "aws_s3_bucket_public_access_block" "raw" {
  bucket                  = aws_s3_bucket.raw.id
  block_public_acls       = true
  ignore_public_acls      = true
  block_public_policy     = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_lifecycle_configuration" "raw" {
  bucket = aws_s3_bucket.raw.id

  dynamic "rule" {
    for_each = local.lifecycle_rules
    content {
      id     = rule.value.ID
      status = rule.value.Status
      filter {
        prefix = rule.value.Filter.Prefix
      }
      expiration {
        days = rule.value.Expiration.Days
      }
    }
  }
}

# --- Permissions ---

resource "aws_iam_role" "ec2" {
  name               = "quantstream-ec2"
  assume_role_policy = file("${local.deploy_dir}/ec2-trust-policy.json")
}

resource "aws_iam_role_policy" "s3_write" {
  name   = "quantstream-s3-write"
  role   = aws_iam_role.ec2.name
  policy = replace(file("${local.deploy_dir}/iam-policy.json"), "BUCKET_NAME", aws_s3_bucket.raw.bucket)
}

resource "aws_iam_instance_profile" "ec2" {
  name = "quantstream-ec2"
  role = aws_iam_role.ec2.name
}

# --- Network ---

resource "aws_security_group" "ssh" {
  name        = "quantstream-ssh"
  description = "SSH from my IP only"
}

resource "aws_vpc_security_group_ingress_rule" "ssh" {
  security_group_id = aws_security_group.ssh.id
  cidr_ipv4         = var.ssh_cidr
  ip_protocol       = "tcp"
  from_port         = 22
  to_port           = 22
}

# Terraform removes AWS's default allow-all outbound rule, so it is declared here.
# The instance needs it for packages, Docker images, Yahoo Finance and S3.
resource "aws_vpc_security_group_egress_rule" "all" {
  security_group_id = aws_security_group.ssh.id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "-1"
}

# --- Compute ---

data "aws_ssm_parameter" "al2023" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}

resource "aws_key_pair" "ssh" {
  key_name   = "quantstream"
  public_key = var.ssh_public_key
}

resource "aws_instance" "pipeline" {
  ami                    = data.aws_ssm_parameter.al2023.value
  instance_type          = var.instance_type
  key_name               = aws_key_pair.ssh.key_name
  vpc_security_group_ids = [aws_security_group.ssh.id]
  iam_instance_profile   = aws_iam_instance_profile.ec2.name
  user_data              = file("${local.deploy_dir}/ec2-user-data.sh")

  metadata_options {
    http_tokens = "required" # IMDSv2 only
  }

  root_block_device {
    volume_type = "gp3"
    volume_size = 20
  }

  tags = {
    Name = "quantstream"
  }

  lifecycle {
    # The database lives on this disk. Without this, every new Amazon Linux
    # release would make the next apply replace the instance and lose it.
    ignore_changes = [ami]
  }
}
