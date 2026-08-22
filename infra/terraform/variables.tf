variable "project" {
  description = "Name prefix applied to every resource."
  type        = string
  default     = "technocede"
}

variable "environment" {
  description = "staging or production."
  type        = string

  validation {
    condition     = contains(["staging", "production"], var.environment)
    error_message = "environment must be staging or production."
  }
}

variable "region" {
  description = "Deliberately fixed. Client personal information stays in South Africa."
  type        = string
  default     = "af-south-1"

  validation {
    condition     = var.region == "af-south-1"
    error_message = "Data residency is a product commitment. Changing the region is a business decision, not a config change."
  }
}

variable "vpc_cidr" {
  type    = string
  default = "10.40.0.0/16"
}

variable "availability_zones" {
  type    = list(string)
  default = ["af-south-1a", "af-south-1b"]
}

variable "db_instance_class" {
  description = "db.t4g.medium comfortably carries the first cohort of clients."
  type        = string
  default     = "db.t4g.medium"
}

variable "db_allocated_storage_gb" {
  type    = number
  default = 50
}

variable "db_backup_retention_days" {
  description = "A client's debtors book and statutory history are not reconstructable."
  type        = number
  default     = 30
}

variable "redis_node_type" {
  type    = string
  default = "cache.t4g.micro"
}

variable "service_desired_count" {
  type    = number
  default = 2
}

variable "certificate_arn" {
  description = "ACM certificate for the public ALB. Must be issued in af-south-1."
  type        = string
}

variable "admin_allowed_cidrs" {
  description = "Ranges permitted to reach the n8n editor. Office and VPN only."
  type        = list(string)
}

variable "log_retention_days" {
  type    = number
  default = 90
}

variable "alarm_email" {
  description = "Where operational alarms go."
  type        = string
}
