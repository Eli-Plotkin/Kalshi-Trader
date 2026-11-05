# AWS setup: accounts, S3 buckets, IAM keys and an EC2 server

A step-by-step walkthrough for the AWS route (S3 + EC2). It covers *what accounts exist and who owns them*, then
the exact resources to create. After this, continue with [deployment.md](deployment.md) section 6 onward
(secrets, first dry run, going live).

Nothing here is automated: these are your accounts, your billing and your keys. Never paste an access key, a Kalshi
private key or `.env` contents into a chat, a ticket or a commit.

## 1. Who needs which account

| Account | What it is for | Required? | Who should own it |
|---|---|---|---|
| **Kalshi** | The trading account. You create an **API key** (a key id plus a private `.pem` file) in the Kalshi account settings. | Yes | The person whose money is traded, in an eligible location who has completed Kalshi's own verification ([deployment.md section 2](deployment.md#2-compliance)) |
| **AWS** | S3 buckets (the ledger snapshots and the pause channel) and one EC2 server (the bot and the replicator). | Yes | Whoever operates the bot |
| **Frontend host** | Where the dashboard runs. Options in [frontend-deployment.md](frontend-deployment.md): a second small server or container host, Streamlit Community Cloud, or the same EC2 server over an SSH tunnel. | Yes, but it can be the EC2 server | Whoever operates the bot |
| **Alerts** | ntfy.sh (a topic name, no account) and/or Healthchecks.io (free account) as a dead-man's switch. | Strongly recommended | Whoever operates the bot |
| **GitHub** | The server clones the repo. It is public, so no account or token is needed on the server. | No | n/a |

The Kalshi account, the AWS account and the server should all belong to the same person. If your brother runs this
on his own Kalshi account, he should create his own AWS account and server and run the steps below himself. Do not
share an API key or a root login, and do not operate someone else's trading account.

## 2. AWS account hygiene (10 minutes, do this first)

1. Create the account. Turn on **MFA for the root user**, then stop using root.
2. Create an **admin IAM user** (or use IAM Identity Center) with MFA for your day-to-day console work.
3. **Billing alert**: Billing, Budgets, create a monthly cost budget (for example $30) with an email alert. The expected
   bill is far below that; the alert exists to catch mistakes.
4. Pick **one region** and use it for everything (for example `us-east-1`). Note it; it goes in `REPLICATION_REGION`.

## 3. S3: two private buckets

Create two buckets in your region. Bucket names are global, so add a random suffix:

| Bucket | Example name | Holds |
|---|---|---|
| Data | `kalshi-bot-data-7f3a91` | `kalshi-bot/latest.json`, `kalshi-bot/snapshots/*` |
| Control | `kalshi-bot-control-7f3a91` | `kalshi-bot/control/pause.json`, `kalshi-bot/control/ack.json` |

For each bucket (console: S3, Create bucket):

* **Block all public access**: leave all four boxes ticked (the default).
* **Default encryption**: SSE-S3 (the default).
* **Versioning** (data bucket, optional but recommended): on. A snapshot that is overwritten or deleted by mistake can
  then be recovered. Add a lifecycle rule that expires *noncurrent* versions after 7 days so it stays cheap.
* Leave object ownership at "bucket owner enforced" (ACLs disabled, the default).

CLI equivalent, if you prefer it (region `us-east-1` shown; for any other region add
`--create-bucket-configuration LocationConstraint=<region>`):

```bash
for b in kalshi-bot-data-7f3a91 kalshi-bot-control-7f3a91; do
  aws s3api create-bucket --bucket "$b" --region us-east-1
  aws s3api put-public-access-block --bucket "$b" \
    --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
done
```

## 4. IAM: two users, two policies

Create two IAM users with **programmatic access only** (no console password): `kalshi-backend` and `kalshi-frontend`.
Replace `DATA-BUCKET` and `CONTROL-BUCKET` with your names. The prefix `kalshi-bot/` is the default in `.env`.

### Why `s3:ListBucket` is in both policies

When a key does not exist, S3 answers **404 only if the caller may list the bucket**; otherwise it answers **403
AccessDenied**. The code treats 404 as "that object does not exist yet" (normal: for example `ack.json` before the first
pause) and any other error as a failure. So both users need `s3:ListBucket`. Grant it on the whole bucket with **no
prefix condition**: a prefix condition does not apply to the existence check of a plain `GetObject`. The buckets are
dedicated to this bot, so listing them reveals nothing but our own key names.

### `kalshi-backend` (the bot and the replicator)

Read, write and delete in both buckets (the replicator prunes old snapshots; `resume` deletes the pause files):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {"Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject", "s3:AbortMultipartUpload"],
     "Resource": ["arn:aws:s3:::DATA-BUCKET/kalshi-bot/*",
                  "arn:aws:s3:::CONTROL-BUCKET/kalshi-bot/*"]},
    {"Effect": "Allow", "Action": ["s3:ListBucket"],
     "Resource": ["arn:aws:s3:::DATA-BUCKET", "arn:aws:s3:::CONTROL-BUCKET"]}
  ]
}
```

### `kalshi-frontend` (the dashboard)

Read-only on the data bucket. On the control bucket it can only *request* a pause (`PutObject` on `pause.json`) and read the
state. It can never write a snapshot and can never resume trading:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {"Effect": "Allow", "Action": ["s3:GetObject"],
     "Resource": ["arn:aws:s3:::DATA-BUCKET/kalshi-bot/latest.json",
                  "arn:aws:s3:::DATA-BUCKET/kalshi-bot/snapshots/*"]},
    {"Effect": "Allow", "Action": ["s3:GetObject"],
     "Resource": ["arn:aws:s3:::CONTROL-BUCKET/kalshi-bot/control/pause.json",
                  "arn:aws:s3:::CONTROL-BUCKET/kalshi-bot/control/ack.json"]},
    {"Effect": "Allow", "Action": ["s3:PutObject"],
     "Resource": ["arn:aws:s3:::CONTROL-BUCKET/kalshi-bot/control/pause.json"]},
    {"Effect": "Allow", "Action": ["s3:ListBucket"],
     "Resource": ["arn:aws:s3:::DATA-BUCKET", "arn:aws:s3:::CONTROL-BUCKET"]}
  ]
}
```

Create one access key per user. Store them in a password manager; AWS shows the secret once. They end up in two
places only: the server's `.env` (backend key) and the frontend host's secrets (frontend key).

**Verify the scoping once** (this is how you find a typo before it matters). With the frontend key configured in
`aws configure --profile kalshi-frontend`:

```bash
aws s3 cp s3://DATA-BUCKET/kalshi-bot/latest.json - --profile kalshi-frontend            # allowed once the bot has published
echo x | aws s3 cp - s3://DATA-BUCKET/kalshi-bot/snapshots/test --profile kalshi-frontend # must FAIL (AccessDenied)
aws s3api get-object --bucket CONTROL-BUCKET --key kalshi-bot/control/ack.json /dev/null --profile kalshi-frontend
                                                                                           # must say NoSuchKey (404), NOT AccessDenied
```

The third command is the `ListBucket` check: `NoSuchKey` is correct, `AccessDenied` means the policy is missing
`s3:ListBucket`.

## 5. EC2: the backend server

| Setting | Value | Why |
|---|---|---|
| AMI | **Ubuntu Server 24.04 LTS**, **64-bit x86** | `deploy/bootstrap-vps.sh` targets Ubuntu. x86 matches the architecture CI builds and tests; ARM (Graviton) probably works but nothing here has built it |
| Type | **t3.small** (2 GB RAM) | The containers are capped at 1 GB (bot) and 512 MB (replicator); a 1 GB `t3.micro` leaves no headroom |
| Storage | 20 GB gp3 | The OS, Docker images and the ledger (a few MB) |
| Key pair | Create one and keep the `.pem` safe | SSH login |
| Security group | **Inbound: SSH (22) from your IP only. Nothing else.** Outbound: all | The backend publishes no ports. The bot only makes outbound calls (Kalshi, S3, alerts) |
| Public IP | The default public IPv4 is fine | Nothing connects in to the bot; an Elastic IP is only for a stable SSH address |
| Termination protection | On | An accidental terminate would lose the Kalshi key on the box and the local ledger (the ledger is also in S3) |
| IAM instance role | None | The backend uses the `kalshi-backend` access key from `.env` (compose requires it) |

A security group is a second firewall in front of the `ufw` rules that `bootstrap-vps.sh` sets up; keep both. Prefer SSH
from a fixed address; if your home IP changes, update the rule (or use SSM Session Manager and close port 22 completely).

Then follow [deployment.md](deployment.md) section 4 onward: SSH in, `git clone`, `sudo bash deploy/bootstrap-vps.sh`, copy
the Kalshi key to `/opt/kalshi/secrets/` (use `scp`; never put it in git), fill in `.env`, and run in **dry** mode first. In `.env`:

```ini
REPLICATION_BUCKET=DATA-BUCKET
REPLICATION_REGION=us-east-1          # your bucket's region; leave REPLICATION_ENDPOINT empty for AWS
REPLICATION_ACCESS_KEY_ID=...         # the kalshi-backend key
REPLICATION_SECRET_ACCESS_KEY=...
CONTROL_BUCKET=CONTROL-BUCKET
CONTROL_REGION=us-east-1
CONTROL_ACCESS_KEY_ID=...             # the same kalshi-backend key
CONTROL_SECRET_ACCESS_KEY=...
```

## 6. The dashboard host

Pick one (details in [frontend-deployment.md](frontend-deployment.md)):

* **Same EC2 server, loopback only**: `docker compose --profile local-dashboard up -d`, reached through an SSH tunnel.
  Zero extra accounts, but the dashboard goes down with the server, which is exactly when you want to see it.
* **A separate host** (recommended): build `Dockerfile.frontend` or use Streamlit Community Cloud, with the
  `kalshi-frontend` key, `DASHBOARD_PASSWORD`, and the two bucket names. It has no Kalshi credentials.

## 7. Alerts

* **ntfy.sh**: pick a long random topic name, install the ntfy phone app, subscribe to the topic, and set `ALERT_NTFY_URL=https://ntfy.sh/<topic>`.
  Anyone who knows the topic name can read the alerts, so make it unguessable.
* **Healthchecks.io**: create a free check with a 1 hour period, set `HEALTHCHECK_URL` to its ping URL. You get an email when
  the bot stops pinging.

## 8. Rough AWS costs

List prices change, so check the AWS pricing pages and the cost calculator before you commit.

| Item | Rough monthly cost |
|---|---|
| EC2 `t3.small`, on demand | about $15 |
| Public IPv4 address | about $3.65 (AWS charges hourly for public IPv4) |
| EBS 20 GB gp3 | about $1.60 |
| S3 requests (manifest write every 10 s is ~260k PUTs) | about $1.3 |
| S3 storage and the frontend's reads | pennies |

That is about $20 a month. A smaller always-on instance or a non-AWS VPS (about $5) is cheaper; the setup above is the AWS-native
path and keeps everything under one bill. S3 egress (about $0.09/GB) is not a concern, because the dashboard downloads a snapshot
only when the data changed.

## 9. Order of operations

1. Kalshi: create the API key; keep the `.pem` offline (not in the repo).
2. AWS: account hygiene, then the two buckets, then the two IAM users and the scoping check.
3. EC2: launch, SSH in, bootstrap, clone, add the key and `.env`.
4. `docker compose up -d --build` in **dry** mode. Confirm the dashboard goes green (data age under about 60 s).
5. Run the checks in [deployment.md](deployment.md) sections 7 to 9: preflight, a pause round trip, a **restore drill**, an alert test.
6. Only then consider [going live](deployment.md#8-going-live). The account holder must be in an eligible location and
   verified with Kalshi first.
