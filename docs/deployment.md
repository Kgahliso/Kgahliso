# Deployment — AWS af-south-1

## Before the first apply

Create the Terraform state backend by hand. Bootstrapping state storage with the
state you are bootstrapping does not work.

```bash
aws s3api create-bucket --bucket technocede-terraform-state \
  --region af-south-1 --create-bucket-configuration LocationConstraint=af-south-1
aws s3api put-bucket-versioning --bucket technocede-terraform-state \
  --versioning-configuration Status=Enabled
aws dynamodb create-table --table-name technocede-terraform-locks \
  --attribute-definitions AttributeName=LockID,AttributeType=S \
  --key-schema AttributeName=LockID,KeyType=HASH \
  --billing-mode PAY_PER_REQUEST --region af-south-1
```

Request an ACM certificate **in af-south-1** — a certificate in another region
cannot be attached to this load balancer.

## Apply

```bash
cd infra/terraform
cp example.tfvars terraform.tfvars    # fill in certificate_arn, admin_allowed_cidrs, alarm_email
terraform init
terraform plan -out=tfplan
terraform apply tfplan
```

## Populate the application secret

Terraform creates `technocede-<env>/app` empty on purpose — secrets do not
belong in state.

```bash
python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# and, separately:
openssl rand -hex 32   # the HMAC secret

aws secretsmanager put-secret-value \
  --region af-south-1 \
  --secret-id technocede-production/app \
  --secret-string '{
    "anthropic_api_key": "sk-ant-...",
    "hmac_secret": "<openssl output>",
    "credential_encryption_key": "<Fernet key>",
    "n8n_encryption_key": "<openssl rand -hex 32>",
    "whatsapp_access_token": "...",
    "whatsapp_app_secret": "..."
  }'
```

**The Fernet key is the one you cannot lose.** Every tenant's stored integration
credentials are encrypted with it. Losing it means every client reconnects every
integration by hand. Record where it is escrowed before going live.

## Build and push

```bash
ECR=$(terraform output -raw ecr_repository_url)
aws ecr get-login-password --region af-south-1 | docker login --username AWS --password-stdin "$ECR"

# The task definition specifies ARM64 (Graviton).
docker buildx build --platform linux/arm64 \
  -t "$ECR:$(git rev-parse --short HEAD)" services/agent-services --push
```

The ECR repository is `IMMUTABLE`, so a tag cannot be overwritten. Deploy by
updating the task definition to the new tag, never by re-pushing `latest`.

## Database schema

The schema is currently created from the SQLAlchemy models. **Alembic migrations
are on the roadmap and should land before the second client** — `create_all`
does not alter an existing table, so the first schema change against live client
data has nowhere to go.

```bash
aws ecs run-task --cluster technocede-production \
  --task-definition technocede-production-agent-services \
  --launch-type FARGATE --network-configuration "..." \
  --overrides '{"containerOverrides":[{"name":"agent-services",
    "command":["python","-c","from app.db import Base, engine; import app.models; Base.metadata.create_all(engine)"]}]}'
```

n8n creates its own tables in the `n8n` schema on first start.

## Provision the first tenant

Every `/v1` call is signed. `scripts/call_api.py` handles it:

```bash
python3 scripts/call_api.py POST /v1/tenants --data '{
  "slug": "mahlangu-civils",
  "name": "Mahlangu Civils (Pty) Ltd",
  "registration_number": "2019/123456/07",
  "vat_number": "4123456789",
  "bbbee_level": 1,
  "cidb_grading": "6CE",
  "financial_year_end_month": 2
}'

python3 scripts/call_api.py POST /v1/tenants/me/subscriptions \
  --tenant mahlangu-civils \
  --data '{"agent": "compliance", "plan": "growth", "status": "active",
           "monthly_price_cents": 275000}'
```

## Import the workflows

Reach the n8n editor from an allowlisted range at
`https://<alb>/n8n/`. Import each file in `n8n/workflows/`, set the environment
variables from `docs/integrations.md`, connect the client's credentials, then
activate.

Activate one workflow at a time and watch the first execution. The compliance
agent is the safest first activation — it only messages the owner.

## Verify

```bash
curl -fsS https://<alb>/healthz    # region and environment
curl -fsS https://<alb>/readyz     # database reachable
```

Then check that the prompt cache is working, because this is the thing that
silently costs money:

```sql
SELECT agent,
       count(*)                                    AS calls,
       sum(cached_tokens)                          AS cached,
       sum(input_tokens)                           AS uncached,
       round(100.0 * sum(cached_tokens) /
             nullif(sum(cached_tokens + input_tokens), 0), 1) AS cache_pct
FROM audit_events
WHERE llm_model IS NOT NULL
  AND created_at > now() - interval '1 day'
GROUP BY agent;
```

A `cache_pct` near zero on an agent with steady traffic means the prefix is
drifting. Find what is being interpolated into a system block.

## Operations

**Alarms** go to `alarm_email` via SNS: unhealthy targets, and RDS free storage.
Add alarms for model error rate and p99 latency once there is a baseline to set
them against — arbitrary thresholds just teach people to ignore the emails.

**Logs** are in CloudWatch under `/ecs/technocede-<env>/`, KMS-encrypted, 90-day
retention.

**n8n execution data** is pruned after 14 days (`EXECUTIONS_DATA_MAX_AGE`)
because it contains customer messages and invoice detail.

**Rollback** is a task definition revision change. ECS deployment circuit
breaker rolls back a failed deploy automatically.

**Backups**: RDS automated backups, 30 days in production, with point-in-time
recovery. Restore has not been rehearsed. Do that before the first client, not
after the first incident.

## Cost

Rough monthly order of magnitude for a production environment in af-south-1,
before model usage. These are estimates for planning, not quotes — check current
af-south-1 pricing, which runs higher than us-east-1:

| Item | Notes |
|---|---|
| ECS Fargate | 2 × agent-services + 1 × n8n, ARM64, ~1 vCPU / 2 GB each |
| RDS db.t4g.medium Multi-AZ | The largest single line |
| ElastiCache t4g.micro | Small |
| ALB | Plus LCU charges |
| NAT gateways × 2 | Frequently the surprise; one per AZ for resilience |
| S3, CloudWatch, Secrets Manager | Minor |

Model usage is per-tenant and tracked in `audit_events` — see
`sales/pricing.md` for the unit economics and the method for recomputing them.
