#!/bin/bash
# Weekly database backup to S3. The raw files in S3 can rebuild the tables
# too, but a dump restores in seconds and keeps the exact stored values.
set -euo pipefail

cd "$(dirname "$0")/.."
bucket=$(grep '^S3_BUCKET=' .env | cut -d= -f2)
key="backups/quantstream-$(date -u +%F).dump"

docker compose exec -T db pg_dump -U quantstream -Fc quantstream \
  | aws s3 cp - "s3://${bucket}/${key}"
echo "backup written to s3://${bucket}/${key}"
