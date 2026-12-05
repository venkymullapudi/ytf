output "site_url" {
  value = local.use_domain ? "https://${var.domain}" : "http://${aws_lb.web.dns_name}"
}

output "llm" {
  description = "From llm in config/ytf.yaml."
  value       = "${local.llm_provider}: ${local.llm_model}"
}

output "refresh_schedule" {
  description = "From refresh.every_minutes in config/ytf.yaml."
  value       = local.schedule
}

output "name_servers" {
  description = "Only relevant if you registered the domain outside Route 53: point it at these."
  value       = local.use_domain && var.create_hosted_zone ? aws_route53_zone.this[0].name_servers : []
}

# Values for GitHub repository variables (Settings > Secrets and variables > Actions > Variables)
output "github_variables" {
  value = {
    AWS_REGION          = var.region
    AWS_DEPLOY_ROLE_ARN = aws_iam_role.github_deploy.arn
    ECR_PIPELINE        = aws_ecr_repository.pipeline.repository_url
    ECR_WEB             = aws_ecr_repository.web.repository_url
    ECS_CLUSTER         = aws_ecs_cluster.this.name
    ECS_TASK_FAMILY     = aws_ecs_task_definition.pipeline.family
    ECS_WEB_SERVICE     = aws_ecs_service.web.name
    ECS_SUBNETS         = join(",", data.aws_subnets.default.ids)
    ECS_SECURITY_GROUP  = aws_security_group.pipeline.id
  }
}

output "secret_names" {
  description = "Put the secret values in these (see README)."
  value       = [aws_secretsmanager_secret.x_bearer.name, local.model_secret.name]
}
