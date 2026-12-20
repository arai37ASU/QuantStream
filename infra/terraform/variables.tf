variable "region" {
  type    = string
  default = "us-east-1"
}

variable "bucket_name" {
  type        = string
  description = "Bucket for raw files and backups. Bucket names are global, so add something unique."
}

variable "ssh_cidr" {
  type        = string
  description = "The address allowed to SSH in, for example 203.0.113.7/32."

  validation {
    condition     = can(cidrhost(var.ssh_cidr, 0)) && endswith(var.ssh_cidr, "/32")
    error_message = "ssh_cidr must be a single IPv4 address ending in /32."
  }
}

variable "ssh_public_key" {
  type        = string
  description = "Public half of the SSH key. The private key never goes into Terraform or its state."
}

variable "instance_type" {
  type    = string
  default = "t3.micro"
}
