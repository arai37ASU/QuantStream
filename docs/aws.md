# Deploying QuantStream on AWS

> **Status:** these steps have not been run against a real account. The same
> resources are defined in `infra/terraform`, which is tested with a mocked AWS provider.

The goal is the cheapest setup that still looks like a real deployment: one small
EC2 instance runs the same `docker compose` stack as a laptop, cron starts the
pipeline after each trading day, and raw files plus weekly database dumps go to S3.

```
             cron (weekdays 22:30 UTC)
                      |
   +------------------v--------------------+          +----------------------------+
   | EC2 t3.micro, Amazon Linux 2023       |          | S3 bucket                  |
   |                                       |  PutObject |  raw/prices/date=.../*.csv |
   |  pipeline container --> db container  |---------->|  backups/*.dump           |
   |  (Python)               (TimescaleDB) | (IAM role) |  lifecycle: 30 / 60 days  |
   +---------------------------------------+          +----------------------------+
          ^ SSH from your IP only
```

## Why this shape

| Option | Why not (for now) |
| --- | --- |
| Amazon RDS for PostgreSQL | RDS does not offer the TimescaleDB extension, so the hypertables and `time_bucket` queries would not work. |
| Timescale Cloud (managed) | Works, but it's a paid service after the trial. Worth it for a real team, not for a portfolio project. |
| Lambda + EventBridge | Good fit for the scheduled job itself, but the database still needs a host, and pandas plus yfinance push against Lambda's package size limits (it would need a container image). |
| ECS Fargate scheduled task | Same database problem, and more moving parts (cluster, task definition, networking) for one daily job. |

One EC2 instance keeps the database and the job together, and the deployment
matches local development exactly, because both run the same compose file.

## What it costs

Prices are for us-east-1 at the time of writing; check the AWS pricing pages before relying on them.

| Item | Size | Approximate monthly cost |
| --- | --- | --- |
| EC2 t3.micro (2 vCPU, 1 GB) | on 24/7 | about $7.60 on demand |
| EBS gp3 volume | 20 GB | about $1.60 |
| Public IPv4 address | 1 | about $3.60 |
| S3 storage | about 1 MB of raw CSV per run, expired after 30 days, plus small weekly dumps | a few cents |
| S3 PUT requests | about 5 a day, plus 1 backup a week | well under a cent |

**Free tier.** What applies depends on when the AWS account was created:

- **Accounts created before 15 July 2025** have the 12-month free tier: 750 hours a
  month of t2.micro or t3.micro, 30 GB of EBS, 5 GB of S3, and 750 hours of public
  IPv4. This whole setup fits inside it.
- **Accounts created on or after 15 July 2025** use the credit-based Free plan:
  sign-up credits that are spent on any service, for up to six months. At the
  roughly $13 a month above, the credits cover this setup for the whole period.

Either way, set up a budget alert first (step 0) so a mistake can't run up a bill.

## Prerequisites

- An AWS account and the AWS CLI v2 configured (`aws sts get-caller-identity` works).
- The project checked out locally, with the stack working under `docker compose`.

All commands below run on your laptop from the project root unless marked "on the instance".

## Step 0: budget alert

In the console: **Billing and Cost Management -> Budgets -> Create budget -> Use a
template -> Zero spend budget**, with your email. It emails you the moment anything costs money.
A monthly cost budget of $15 works too, if you plan to run past the free tier.

## Using Terraform instead of steps 1 to 4

Terraform creates everything in steps 1 to 4. Create a key pair first
(`ssh-keygen -t ed25519 -f ~/.ssh/quantstream`), then, with Terraform installed:

```bash
cd infra/terraform
cat > terraform.tfvars <<EOF
bucket_name    = "quantstream-raw-$(openssl rand -hex 4)"
ssh_cidr       = "$(curl -s https://checkip.amazonaws.com)/32"
ssh_public_key = "$(cat ~/.ssh/quantstream.pub)"
EOF
terraform init
terraform plan    # shows what would be created; changes nothing
terraform apply   # creates it, and starts costing money
```

Continue from step 5, using `~/.ssh/quantstream` as the key instead of
`~/.ssh/quantstream.pem`. `terraform destroy` replaces the teardown section, but
empty the bucket first, because Terraform won't delete one that still has files in it.

State is kept in a local file, which is fine for one person. A team would keep it
in S3 with locking, so two people can't apply at the same time.

## Step 1: S3 bucket for raw files and backups

Bucket names are global, so add something unique.

```bash
export AWS_REGION=us-east-1
export BUCKET=quantstream-raw-$(openssl rand -hex 4)
echo "$BUCKET"   # write this down

aws s3api create-bucket --bucket "$BUCKET"
aws s3api put-public-access-block --bucket "$BUCKET" \
  --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-lifecycle-configuration --bucket "$BUCKET" \
  --lifecycle-configuration file://deploy/s3-lifecycle.json
```

The lifecycle rule deletes raw files after 30 days. That is safe here because each
run downloads the full history, so any single recent file is enough to replay
everything. Backups are kept for 60 days.

## Step 2: IAM role for the instance

The instance gets temporary credentials from this role. No access keys are stored
on the machine. The role can only write objects under `raw/` and `backups/` in this
one bucket: it can't read, list or delete anything.

```bash
sed "s/BUCKET_NAME/$BUCKET/g" deploy/iam-policy.json > /tmp/quantstream-policy.json

aws iam create-role --role-name quantstream-ec2 \
  --assume-role-policy-document file://deploy/ec2-trust-policy.json
aws iam put-role-policy --role-name quantstream-ec2 --policy-name quantstream-s3-write \
  --policy-document file:///tmp/quantstream-policy.json
aws iam create-instance-profile --instance-profile-name quantstream-ec2
aws iam add-role-to-instance-profile --instance-profile-name quantstream-ec2 \
  --role-name quantstream-ec2
```

## Step 3: key pair and security group

The security group allows SSH from your current IP address and nothing else. The
database port is not opened: only containers on the instance talk to Postgres.

```bash
aws ec2 create-key-pair --key-name quantstream --query KeyMaterial --output text \
  > ~/.ssh/quantstream.pem
chmod 400 ~/.ssh/quantstream.pem

export SG=$(aws ec2 create-security-group --group-name quantstream-ssh \
  --description "SSH from my IP only" --query GroupId --output text)
aws ec2 authorize-security-group-ingress --group-id "$SG" --protocol tcp --port 22 \
  --cidr "$(curl -s https://checkip.amazonaws.com)/32"
```

## Step 4: launch the instance

`resolve:ssm:` looks up the latest Amazon Linux 2023 image, so there is no AMI ID
to copy by hand. `HttpTokens=required` turns on IMDSv2, which protects the
instance credentials from request-forgery attacks.

```bash
export INSTANCE_ID=$(aws ec2 run-instances \
  --image-id resolve:ssm:/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64 \
  --instance-type t3.micro \
  --key-name quantstream \
  --security-group-ids "$SG" \
  --iam-instance-profile Name=quantstream-ec2 \
  --user-data file://deploy/ec2-user-data.sh \
  --block-device-mappings '[{"DeviceName":"/dev/xvda","Ebs":{"VolumeSize":20,"VolumeType":"gp3"}}]' \
  --metadata-options HttpTokens=required \
  --tag-specifications 'ResourceType=instance,Tags=[{Key=Name,Value=quantstream}]' \
  --query 'Instances[0].InstanceId' --output text)

aws ec2 wait instance-status-ok --instance-ids "$INSTANCE_ID"
export IP=$(aws ec2 describe-instances --instance-ids "$INSTANCE_ID" \
  --query 'Reservations[0].Instances[0].PublicIpAddress' --output text)
echo "$IP"
```

`deploy/ec2-user-data.sh` runs on first boot. It installs Docker, the Compose
plugin and cron, and adds 1 GB of swap, because the instance has only 1 GB of RAM.

## Step 5: copy the code

If the repository is on GitHub, `git clone` it on the instance. Otherwise, copy it:

```bash
rsync -av --exclude .venv --exclude .git --exclude data --exclude logs --exclude .env \
  -e "ssh -i ~/.ssh/quantstream.pem" ./ ec2-user@"$IP":~/quantstream/
```

## Step 6: configure and run once (on the instance)

```bash
ssh -i ~/.ssh/quantstream.pem ec2-user@"$IP"
```

```bash
cd ~/quantstream
cat > .env <<EOF
POSTGRES_PASSWORD=$(openssl rand -hex 16)
S3_BUCKET=<your bucket name>
TICKERS=AAPL,MSFT,NVDA,JPM,SPY
START_DATE=2018-01-01
EOF
chmod 600 .env

docker compose build
./deploy/run-pipeline.sh && tail -n 20 logs/pipeline-*.log
docker compose run --rm pipeline pytest -q
```

`POSTGRES_PASSWORD` only takes effect the first time the database volume is
created. To change it later, use `ALTER USER` in psql, or remove the volume and
reload.

Check that the raw files reached S3 (from your laptop, since the instance role can't list):

```bash
aws s3 ls "s3://$BUCKET/raw/prices/" --recursive
```

## Step 7: schedule it (on the instance)

```bash
crontab deploy/crontab
crontab -l
```

The pipeline runs at 22:30 UTC on weekdays, after the New York close in both winter
and summer time. A database dump goes to S3 every Sunday. Logs go to `logs/`, one
file per month, and are deleted after 90 days.

## Operating it

- **Did today's run work?** `tail logs/pipeline-$(date -u +%Y-%m).log` on the
  instance. Every run ends with `run end, exit 0` or a non-zero exit, and failed
  tickers are named in the `run finished` line.
- **Is the data fresh?** Query 7 in `sql/example_queries.sql` shows the last trade
  date per ticker.
- **Restore a backup.** A TimescaleDB dump can't go through a plain `pg_restore`:
  the extension's catalog has to be put in restore mode first, and the target
  should run the same TimescaleDB version. Into the local compose database, from
  your laptop (the instance role can't read from the bucket, by design):

  ```bash
  aws s3 cp "s3://$BUCKET/backups/<file>.dump" backup.dump
  docker compose exec -T db psql -U quantstream -c "CREATE DATABASE restored"
  docker compose exec -T db psql -U quantstream -d restored \
    -c "CREATE EXTENSION timescaledb" -c "SELECT timescaledb_pre_restore()"
  docker compose exec -T db pg_restore -U quantstream -d restored --no-owner < backup.dump
  docker compose exec -T db psql -U quantstream -d restored -c "SELECT timescaledb_post_restore()"
  ```

  This procedure was tested locally: all rows and both hypertables came back. Ignore the
  `circular foreign-key constraints` warning that `pg_dump` prints; it comes from
  TimescaleDB's internal catalog tables.
- **Deploy a code change:** rsync (or `git pull`), then `docker compose build`.
  The next cron run picks it up.

## Saving more

- **Stop the instance between runs.** An EventBridge Scheduler rule can start the
  instance at 22:20 UTC on weekdays, and the run script can shut it down when it
  finishes. Compute then costs about an hour a day instead of 24. The EBS volume and
  the public IPv4 address while running still cost money. This is the next step if
  the free tier runs out.
- **Graviton.** A t4g.micro (ARM) is a little cheaper than a t3.micro. The Python
  and TimescaleDB images are multi-architecture, so this only means changing
  `x86_64` to `arm64` in the AMI parameter and the instance type.

## Tearing it down

```bash
aws ec2 terminate-instances --instance-ids "$INSTANCE_ID"
aws ec2 wait instance-terminated --instance-ids "$INSTANCE_ID"
aws ec2 delete-security-group --group-id "$SG"
aws ec2 delete-key-pair --key-name quantstream && rm ~/.ssh/quantstream.pem
aws iam remove-role-from-instance-profile --instance-profile-name quantstream-ec2 --role-name quantstream-ec2
aws iam delete-instance-profile --instance-profile-name quantstream-ec2
aws iam delete-role-policy --role-name quantstream-ec2 --policy-name quantstream-s3-write
aws iam delete-role --role-name quantstream-ec2
aws s3 rb "s3://$BUCKET" --force   # deletes every object in the bucket too
```

Terminating the instance also deletes its EBS volume (the default for the root volume).
