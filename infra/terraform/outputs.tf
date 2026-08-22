output "alb_dns_name" {
  description = "Point the client-facing DNS record here."
  value       = aws_lb.main.dns_name
}

output "ecr_repository_url" {
  description = "Push the agent-services image here."
  value       = aws_ecr_repository.services.repository_url
}

output "database_endpoint" {
  description = "Postgres endpoint. Credentials live in Secrets Manager, not here."
  value       = aws_db_instance.main.endpoint
}

output "database_secret_arn" {
  value = aws_secretsmanager_secret.database.arn
}

output "app_secret_arn" {
  description = "Populate this with anthropic_api_key, hmac_secret and credential_encryption_key before the first deploy."
  value       = aws_secretsmanager_secret.app.arn
}

output "documents_bucket" {
  value = aws_s3_bucket.documents.id
}

output "kms_key_arn" {
  value = aws_kms_key.main.arn
}

output "data_residency" {
  description = "Stated explicitly so it appears in every plan output."
  value       = "All client data is stored and processed in ${var.region} (Cape Town, South Africa)."
}
