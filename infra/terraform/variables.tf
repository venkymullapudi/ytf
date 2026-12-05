# Refresh timings, the model and the X accounts are NOT here: they live in config/ytf.yaml.

variable "region" {
  description = "AWS region for everything."
  type        = string
  default     = "us-east-1"
}

variable "domain" {
  description = "Domain for the site, e.g. ytf.dev. Leave empty to use the load balancer's own address over HTTP."
  type        = string
  default     = ""
}

variable "create_hosted_zone" {
  description = "Create the Route 53 hosted zone for `domain`. Leave false if the domain was registered with Route 53 (which creates the zone for you)."
  type        = bool
  default     = false
}

variable "web_tasks" {
  description = "How many web server tasks to run (1 is enough; 2 for no downtime if one fails)."
  type        = number
  default     = 1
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
