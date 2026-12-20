#!/bin/bash
# Called by cron on the EC2 instance. Runs the pipeline once and appends the
# output to a dated log file. Exit code is the pipeline's, so failures show
# up in cron's own mail/log too.
set -uo pipefail

cd "$(dirname "$0")/.." || exit 1
mkdir -p logs
log="logs/pipeline-$(date -u +%Y-%m).log"

echo "=== $(date -u +%FT%TZ) run start ===" >> "$log"
docker compose up -d db >> "$log" 2>&1
docker compose run --rm pipeline >> "$log" 2>&1
status=$?
echo "=== $(date -u +%FT%TZ) run end, exit $status ===" >> "$log"

# Keep three months of logs on disk.
find logs -name 'pipeline-*.log' -mtime +90 -delete
exit $status
