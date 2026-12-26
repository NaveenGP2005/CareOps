output "vpc_id" {
  description = "VPC identifier."
  value       = aws_vpc.careops.id
}

output "demo_node_public_ip" {
  description = "Public IP of optional single-node CareOps demo EC2 host."
  value       = aws_instance.careops_node.public_ip
}

output "artifacts_bucket" {
  description = "Private S3 bucket for expired inspection artifacts."
  value       = aws_s3_bucket.artifacts.bucket
}

output "budget_name" {
  description = "Zero-surprise AWS Budgets cost alarm name."
  value       = aws_budgets_budget.zero_surprise.name
}

