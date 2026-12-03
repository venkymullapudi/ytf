variable "region" {
  description = "AWS region for the bucket, ECS task and secrets."
  type        = string
  default     = "us-east-1"
}

variable "domain" {
  description = "Apex domain served by CloudFront."
  type        = string
  default     = "ytf.dev"
}

variable "create_hosted_zone" {
  description = "Create the Route 53 hosted zone. Leave false if the domain was registered with Route 53 Domains (which creates the zone for you)."
  type        = bool
  default     = false
}

variable "claude_model" {
  description = "Claude model id the pipeline calls (set in terraform.tfvars)."
  type        = string
}

variable "schedule_expression" {
  description = "EventBridge Scheduler expression for the pipeline run. Runs are incremental, and an overlapping run exits at once."
  type        = string
  default     = "rate(30 minutes)"
}

variable "top_n" {
  description = "How many accounts to analyse."
  type        = number
  default     = 100
}

variable "score_threshold" {
  description = "Minimum YTF score for a reply to count as hitting the nail on the head."
  type        = number
  default     = 80
}

variable "github_repo" {
  description = "owner/name of the GitHub repo allowed to deploy via OIDC."
  type        = string
  default     = "venkymullapudi/ytf"
}

variable "create_github_oidc_provider" {
  description = "Create the GitHub Actions OIDC provider (only one can exist per AWS account)."
  type        = bool
  default     = true
}
