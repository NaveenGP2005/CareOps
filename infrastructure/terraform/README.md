# Optional AWS Mumbai (`ap-south-1`) Terraform IaC

> **₹0 Default Invariant:** CareOps runs 100% locally via Docker Compose or `k3s`. This Terraform module is **validated statically only** (`terraform fmt -check` and `terraform validate`). **Never** run `terraform apply` unless you explicitly accept cloud charges.

## Resources Defined
- Isolated VPC, public subnet, Internet Gateway, and route table
- Least-privilege Security Group (SSH/HTTPS restricted to `allowed_admin_cidr`)
- Optional single-node EC2 demo host (`IMDSv2` enforced, encrypted `gp3` root volume)
- Private S3 artifact bucket with public-access block and 14-day lifecycle expiry
- Mandatory **`aws_budgets_budget`** zero-surprise cost alarm (alerts at 80% of monthly cap)

## Static Validation Only
```bash
cd infrastructure/terraform
terraform fmt -check -recursive
terraform init -backend=false
terraform validate
```

## Teardown Procedure (if ever provisioned)
```bash
cd infrastructure/terraform
terraform destroy -auto-approve
```
Empty the S3 artifacts bucket first if objects remain.

