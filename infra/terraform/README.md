# Infrastructure — AWS af-south-1 (Cape Town)

Deliberately in-region. Client personal information stays in South Africa,
which is the shortest answer to the first question every prospect's accountant
asks, and it keeps the POPIA s72 cross-border transfer question off the table
entirely.

This is a working skeleton, not a turnkey apply. It provisions the topology and
names the decisions; the account-specific values (domains, certificate ARNs,
CIDR allocations) come from `terraform.tfvars`, which is not committed.

## Topology

    Internet
       │
       ▼
    ALB (public subnets, TLS via ACM)
       │
       ├──► ECS Fargate: agent-services   (private subnets)
       └──► ECS Fargate: n8n              (private subnets, IP-allowlisted listener rule)
                 │
                 ├──► RDS Postgres 16     (isolated subnets, encrypted, no public access)
                 ├──► ElastiCache Redis   (isolated subnets, encryption in transit + at rest)
                 └──► Secrets Manager     (API keys, HMAC secret, Fernet key)

    S3 (tender documents, generated bid packs) — SSE-KMS, versioned, public access blocked
    CloudWatch Logs — 90-day retention, KMS encrypted

## Why these choices

**Fargate over EC2.** No hosts to patch. For a business selling compliance
software, "we do not run unpatched servers" is worth more than the small cost
saving of reserved instances.

**RDS over self-hosted Postgres.** Automated backups with point-in-time
recovery. A client's debtors book and statutory calendar are not something to
restore from a cron job and hope.

**n8n behind an allowlisted listener rule, not on the public internet.** The
n8n editor holds every client's integration credentials. It is reachable from
the Technocede office ranges and the VPN, and nowhere else. Webhook paths that
must be public (WhatsApp callbacks) are exposed through a separate rule limited
to `/webhook/*`.

**Secrets in Secrets Manager, injected at task start.** The Fernet key that
protects tenant credentials never appears in a task definition, an environment
file, or this repository. Rotating it is a Secrets Manager operation plus a
re-encryption job, not a redeploy.

**Two availability zones.** af-south-1 has three. Two is the cost-sensible
minimum for RDS Multi-AZ failover; the third adds cost without adding much for
this workload at this scale.

## Files

| File | What it holds |
|---|---|
| `main.tf` | Providers, backend, shared locals and tagging |
| `network.tf` | VPC, three subnet tiers, NAT, security groups |
| `data.tf` | RDS Postgres, ElastiCache Redis, S3, Secrets Manager |
| `compute.tf` | ECS cluster, task definitions, services, ALB |
| `variables.tf` | Inputs, with the ones that must be supplied marked |
| `outputs.tf` | Endpoints and ARNs the deploy pipeline needs |

## First apply

```bash
cd infra/terraform
cp example.tfvars terraform.tfvars   # then fill it in
terraform init
terraform plan -out=tfplan
terraform apply tfplan
```

The state backend is S3 with DynamoDB locking; create that bucket and table
once, by hand, before the first `init` — bootstrapping state storage with the
state you are bootstrapping does not work.

## What is deliberately not here

* CI/CD pipeline definitions — those live with the deployment repo.
* WAF rules. Add them when the first client puts a public form in front of an
  agent; before that they are cost without a threat model.
* Multi-region anything. One region, in South Africa, is the product decision.
