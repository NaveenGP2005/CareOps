variable "aws_region" {
  description = "AWS region (defaults to Mumbai ap-south-1)."
  type        = string
  default     = "ap-south-1"
}

variable "project_name" {
  description = "Project prefix for tags and resources."
  type        = string
  default     = "careops-demo"
}

variable "vpc_cidr" {
  description = "CIDR block for the isolated demo VPC."
  type        = string
  default     = "10.42.0.0/16"
}

variable "subnet_cidr" {
  description = "CIDR block for the single public demo subnet."
  type        = string
  default     = "10.42.1.0/24"
}

variable "instance_type" {
  description = "EC2 instance type for optional single-node k3s/Docker demo."
  type        = string
  default     = "t3.medium"
}

variable "ami_id" {
  description = "Ubuntu 24.04 LTS AMI ID in ap-south-1 (override before any real plan)."
  type        = string
  default     = "ami-00000000000000000"
}

variable "allowed_admin_cidr" {
  description = "Restricted CIDR allowed to reach demo HTTP/SSH."
  type        = string
  default     = "203.0.113.0/32"
}

variable "monthly_budget_usd" {
  description = "Hard zero-surprise monthly budget alarm threshold (USD)."
  type        = string
  default     = "10"
}

variable "budget_alert_email" {
  description = "Email address receiving AWS Budgets threshold alerts."
  type        = string
  default     = "ops@example.invalid"
}

