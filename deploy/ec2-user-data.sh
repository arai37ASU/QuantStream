#!/bin/bash
# EC2 user data for Amazon Linux 2023. Runs once, as root, on first boot.
# Installs Docker, the Compose plugin and cron, and adds swap so Postgres and
# pandas fit on a 1 GB instance.
set -euo pipefail

dnf install -y docker git cronie
systemctl enable --now docker crond
usermod -aG docker ec2-user

# Amazon Linux doesn't package the Compose v2 plugin; install it from Docker's releases.
mkdir -p /usr/local/lib/docker/cli-plugins
curl -fsSL "https://github.com/docker/compose/releases/latest/download/docker-compose-linux-$(uname -m)" \
  -o /usr/local/lib/docker/cli-plugins/docker-compose
chmod +x /usr/local/lib/docker/cli-plugins/docker-compose

# 1 GB of swap: a t3.micro has 1 GB of RAM, and the image build plus a pandas
# run next to Postgres can briefly need more.
if [ ! -f /swapfile ]; then
  dd if=/dev/zero of=/swapfile bs=1M count=1024
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  echo "/swapfile swap swap defaults 0 0" >> /etc/fstab
fi
