# Copy to terraform.tfvars and fill in. terraform.tfvars is gitignored.

environment = "staging"

# ACM certificate for the public load balancer. Must be issued in af-south-1 —
# a certificate in another region cannot be attached to this ALB.
certificate_arn = "arn:aws:acm:af-south-1:000000000000:certificate/REPLACE-ME"

# Ranges allowed to reach the n8n editor, which holds every client's
# integration credentials. Office egress and the VPN only — never 0.0.0.0/0.
admin_allowed_cidrs = [
  "203.0.113.0/24", # Technocede office
  "198.51.100.7/32" # VPN egress
]

alarm_email = "ops@technocede.example"

# Cost-tuned defaults for the first cohort; raise as clients are added.
db_instance_class     = "db.t4g.medium"
redis_node_type       = "cache.t4g.micro"
service_desired_count = 2
