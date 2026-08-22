# ── Logging ─────────────────────────────────────────────────────────────────

resource "aws_cloudwatch_log_group" "services" {
  name              = "/ecs/${local.name}/agent-services"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.main.arn
}

resource "aws_cloudwatch_log_group" "n8n" {
  name              = "/ecs/${local.name}/n8n"
  retention_in_days = var.log_retention_days
  kms_key_id        = aws_kms_key.main.arn
}

# ── IAM ─────────────────────────────────────────────────────────────────────

data "aws_iam_policy_document" "ecs_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "execution" {
  name               = "${local.name}-execution"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy_attachment" "execution_managed" {
  role       = aws_iam_role.execution.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

# The execution role pulls secrets at task start; the task role is what the
# running application itself can do. Keeping them separate means a compromise
# of the application does not hand over the ability to read every secret.
data "aws_iam_policy_document" "execution_secrets" {
  statement {
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [aws_secretsmanager_secret.app.arn, aws_secretsmanager_secret.database.arn]
  }
  statement {
    actions   = ["kms:Decrypt"]
    resources = [aws_kms_key.main.arn]
  }
}

resource "aws_iam_role_policy" "execution_secrets" {
  name   = "${local.name}-execution-secrets"
  role   = aws_iam_role.execution.id
  policy = data.aws_iam_policy_document.execution_secrets.json
}

resource "aws_iam_role" "task" {
  name               = "${local.name}-task"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

data "aws_iam_policy_document" "task" {
  statement {
    sid       = "DocumentBucket"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = ["${aws_s3_bucket.documents.arn}/*"]
  }
  statement {
    sid       = "ListDocumentBucket"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.documents.arn]
  }
  statement {
    sid       = "EncryptDocuments"
    actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
    resources = [aws_kms_key.main.arn]
  }
}

resource "aws_iam_role_policy" "task" {
  name   = "${local.name}-task"
  role   = aws_iam_role.task.id
  policy = data.aws_iam_policy_document.task.json
}

# ── Cluster and services ────────────────────────────────────────────────────

resource "aws_ecs_cluster" "main" {
  name = local.name

  setting {
    name  = "containerInsights"
    value = "enabled"
  }
}

resource "aws_ecr_repository" "services" {
  name                 = "${local.name}/agent-services"
  image_tag_mutability = "IMMUTABLE"

  image_scanning_configuration {
    scan_on_push = true
  }

  encryption_configuration {
    encryption_type = "KMS"
    kms_key         = aws_kms_key.main.arn
  }
}

resource "aws_ecs_task_definition" "services" {
  family                   = "${local.name}-agent-services"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = "1024"
  memory                   = "2048"
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "ARM64" # Graviton: cheaper per unit of throughput
  }

  container_definitions = jsonencode([{
    name      = "agent-services"
    image     = "${aws_ecr_repository.services.repository_url}:latest"
    essential = true

    portMappings = [{ containerPort = 8000, protocol = "tcp" }]

    environment = [
      { name = "ENVIRONMENT", value = var.environment },
      { name = "DATA_RESIDENCY_REGION", value = var.region },
      { name = "REDIS_URL", value = "rediss://${aws_elasticache_replication_group.main.primary_endpoint_address}:6379/0" },
      { name = "LLM_MODEL", value = "claude-opus-5" },
      { name = "PII_REDACTION_ENABLED", value = "true" },
    ]

    secrets = [
      { name = "DATABASE_URL", valueFrom = "${aws_secretsmanager_secret.database.arn}:url::" },
      { name = "ANTHROPIC_API_KEY", valueFrom = "${aws_secretsmanager_secret.app.arn}:anthropic_api_key::" },
      { name = "N8N_HMAC_SECRET", valueFrom = "${aws_secretsmanager_secret.app.arn}:hmac_secret::" },
      { name = "CREDENTIAL_ENCRYPTION_KEY", valueFrom = "${aws_secretsmanager_secret.app.arn}:credential_encryption_key::" },
    ]

    healthCheck = {
      command     = ["CMD-SHELL", "curl -fsS http://localhost:8000/healthz || exit 1"]
      interval    = 30
      timeout     = 5
      retries     = 3
      startPeriod = 20
    }

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = aws_cloudwatch_log_group.services.name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "app"
      }
    }
  }])
}

resource "aws_ecs_service" "services" {
  name            = "agent-services"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.services.arn
  desired_count   = var.service_desired_count
  launch_type     = "FARGATE"

  network_configuration {
    subnets          = aws_subnet.private[*].id
    security_groups  = [aws_security_group.services.id]
    assign_public_ip = false
  }

  load_balancer {
    target_group_arn = aws_lb_target_group.services.arn
    container_name   = "agent-services"
    container_port   = 8000
  }

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  # Give the container time to come up before the balancer starts counting
  # health check failures against it.
  health_check_grace_period_seconds = 60

  depends_on = [aws_lb_listener.https]
}

# ── Load balancer ───────────────────────────────────────────────────────────

resource "aws_lb" "main" {
  name               = substr("${local.name}-alb", 0, 32)
  load_balancer_type = "application"
  subnets            = aws_subnet.public[*].id
  security_groups    = [aws_security_group.alb.id]

  enable_deletion_protection = var.environment == "production"
  drop_invalid_header_fields = true
  idle_timeout               = 300 # model calls on large tender documents run long
}

resource "aws_lb_target_group" "services" {
  name        = substr("${local.name}-svc", 0, 32)
  port        = 8000
  protocol    = "HTTP"
  vpc_id      = aws_vpc.main.id
  target_type = "ip"

  health_check {
    path                = "/healthz"
    healthy_threshold   = 2
    unhealthy_threshold = 3
    interval            = 30
    timeout             = 5
    matcher             = "200"
  }

  deregistration_delay = 30
}

resource "aws_lb_target_group" "n8n" {
  name        = substr("${local.name}-n8n", 0, 32)
  port        = 5678
  protocol    = "HTTP"
  vpc_id      = aws_vpc.main.id
  target_type = "ip"

  health_check {
    path                = "/healthz"
    healthy_threshold   = 2
    unhealthy_threshold = 3
    interval            = 30
    matcher             = "200"
  }

  stickiness {
    type            = "lb_cookie"
    cookie_duration = 3600
    enabled         = true
  }
}

resource "aws_lb_listener" "http_redirect" {
  load_balancer_arn = aws_lb.main.arn
  port              = 80
  protocol          = "HTTP"

  default_action {
    type = "redirect"
    redirect {
      port        = "443"
      protocol    = "HTTPS"
      status_code = "HTTP_301"
    }
  }
}

resource "aws_lb_listener" "https" {
  load_balancer_arn = aws_lb.main.arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  certificate_arn   = var.certificate_arn

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.services.arn
  }
}

# WhatsApp and other provider callbacks must be reachable from the internet.
# They are the only n8n paths that are.
resource "aws_lb_listener_rule" "n8n_webhooks" {
  listener_arn = aws_lb_listener.https.arn
  priority     = 10

  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.n8n.arn
  }

  condition {
    path_pattern {
      values = ["/webhook/*", "/webhook-test/*"]
    }
  }
}

# The n8n editor holds every client's integration credentials. It is reachable
# from the office and the VPN, and nowhere else.
resource "aws_lb_listener_rule" "n8n_editor" {
  listener_arn = aws_lb_listener.https.arn
  priority     = 20

  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.n8n.arn
  }

  condition {
    path_pattern {
      values = ["/n8n/*", "/rest/*", "/assets/*"]
    }
  }

  condition {
    source_ip {
      values = var.admin_allowed_cidrs
    }
  }
}

# ── Alarms ──────────────────────────────────────────────────────────────────

resource "aws_sns_topic" "alarms" {
  name              = "${local.name}-alarms"
  kms_master_key_id = aws_kms_key.main.id
}

resource "aws_sns_topic_subscription" "alarms_email" {
  topic_arn = aws_sns_topic.alarms.arn
  protocol  = "email"
  endpoint  = var.alarm_email
}

resource "aws_cloudwatch_metric_alarm" "unhealthy_targets" {
  alarm_name          = "${local.name}-unhealthy-targets"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 2
  metric_name         = "UnHealthyHostCount"
  namespace           = "AWS/ApplicationELB"
  period              = 60
  statistic           = "Maximum"
  threshold           = 0
  alarm_description   = "agent-services has an unhealthy task"
  alarm_actions       = [aws_sns_topic.alarms.arn]

  dimensions = {
    TargetGroup  = aws_lb_target_group.services.arn_suffix
    LoadBalancer = aws_lb.main.arn_suffix
  }
}

resource "aws_cloudwatch_metric_alarm" "db_storage" {
  alarm_name          = "${local.name}-db-free-storage"
  comparison_operator = "LessThanThreshold"
  evaluation_periods  = 1
  metric_name         = "FreeStorageSpace"
  namespace           = "AWS/RDS"
  period              = 300
  statistic           = "Average"
  threshold           = 5368709120 # 5 GiB
  alarm_description   = "Postgres is running out of storage"
  alarm_actions       = [aws_sns_topic.alarms.arn]

  dimensions = {
    DBInstanceIdentifier = aws_db_instance.main.id
  }
}

# ── n8n ─────────────────────────────────────────────────────────────────────
# The orchestration layer. Runs one task only: n8n's scheduler is not
# cluster-aware, so a second task would fire every scheduled workflow twice.
# Availability comes from ECS replacing a failed task, not from running two.

resource "aws_ecs_task_definition" "n8n" {
  family                   = "${local.name}-n8n"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = "1024"
  memory                   = "2048"
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task.arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "ARM64"
  }

  container_definitions = jsonencode([{
    name      = "n8n"
    image     = "n8nio/n8n:latest"
    essential = true

    portMappings = [{ containerPort = 5678, protocol = "tcp" }]

    environment = [
      { name = "DB_TYPE", value = "postgresdb" },
      { name = "DB_POSTGRESDB_HOST", value = aws_db_instance.main.address },
      { name = "DB_POSTGRESDB_PORT", value = tostring(aws_db_instance.main.port) },
      { name = "DB_POSTGRESDB_DATABASE", value = aws_db_instance.main.db_name },
      { name = "DB_POSTGRESDB_USER", value = aws_db_instance.main.username },
      { name = "DB_POSTGRESDB_SCHEMA", value = "n8n" },
      { name = "GENERIC_TIMEZONE", value = "Africa/Johannesburg" },
      { name = "TZ", value = "Africa/Johannesburg" },
      { name = "N8N_PROTOCOL", value = "https" },
      { name = "N8N_PATH", value = "/n8n/" },
      # The Code nodes sign requests with HMAC and need Node's crypto module.
      { name = "NODE_FUNCTION_ALLOW_BUILTIN", value = "crypto" },
      { name = "TECHNOCEDE_API_BASE", value = "http://${aws_lb.main.dns_name}" },
      { name = "EXECUTIONS_DATA_PRUNE", value = "true" },
      # Execution data contains customer messages and invoice detail. Pruned on
      # a POPIA-defensible schedule rather than kept forever by default.
      { name = "EXECUTIONS_DATA_MAX_AGE", value = "336" }, # hours = 14 days
    ]

    secrets = [
      { name = "DB_POSTGRESDB_PASSWORD", valueFrom = "${aws_secretsmanager_secret.database.arn}:password::" },
      { name = "N8N_ENCRYPTION_KEY", valueFrom = "${aws_secretsmanager_secret.app.arn}:n8n_encryption_key::" },
      { name = "TECHNOCEDE_HMAC_SECRET", valueFrom = "${aws_secretsmanager_secret.app.arn}:hmac_secret::" },
      { name = "WHATSAPP_ACCESS_TOKEN", valueFrom = "${aws_secretsmanager_secret.app.arn}:whatsapp_access_token::" },
      { name = "WHATSAPP_APP_SECRET", valueFrom = "${aws_secretsmanager_secret.app.arn}:whatsapp_app_secret::" },
    ]

    logConfiguration = {
      logDriver = "awslogs"
      options = {
        "awslogs-group"         = aws_cloudwatch_log_group.n8n.name
        "awslogs-region"        = var.region
        "awslogs-stream-prefix" = "n8n"
      }
    }
  }])
}

resource "aws_ecs_service" "n8n" {
  name            = "n8n"
  cluster         = aws_ecs_cluster.main.id
  task_definition = aws_ecs_task_definition.n8n.arn
  desired_count   = 1
  launch_type     = "FARGATE"

  # Stop the old task before starting the new one. Two n8n schedulers running
  # concurrently, even for a few seconds, double-fire scheduled workflows —
  # which for the collections agent means messaging a customer twice.
  deployment_minimum_healthy_percent = 0
  deployment_maximum_percent         = 100

  network_configuration {
    subnets          = aws_subnet.private[*].id
    security_groups  = [aws_security_group.services.id]
    assign_public_ip = false
  }

  load_balancer {
    target_group_arn = aws_lb_target_group.n8n.arn
    container_name   = "n8n"
    container_port   = 5678
  }

  health_check_grace_period_seconds = 120

  depends_on = [aws_lb_listener.https]
}
