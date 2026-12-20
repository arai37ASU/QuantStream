output "bucket" {
  value = aws_s3_bucket.raw.bucket
}

output "public_ip" {
  value = aws_instance.pipeline.public_ip
}

output "ssh_command" {
  value = "ssh ec2-user@${aws_instance.pipeline.public_ip}"
}
