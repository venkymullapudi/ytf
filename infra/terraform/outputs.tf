output "site_url" {
  value = "https://${var.domain}"
}

output "name_servers" {
  description = "Only relevant if you registered the domain outside Route 53: point it at these."
  value       = var.create_hosted_zone ? aws_route53_zone.this[0].name_servers : data.aws_route53_zone.this[0].name_servers
}

# Values for GitHub repository variables (Settings > Secrets and variables > Actions > Variables)
output "github_variables" {
  value = {
    AWS_REGION          = var.region
    AWS_DEPLOY_ROLE_ARN = aws_iam_role.github_deploy.arn
    SITE_BUCKET         = aws_s3_bucket.site.id
    CLOUDFRONT_ID       = aws_cloudfront_distribution.site.id
    ECR_REPOSITORY      = aws_ecr_repository.pipeline.repository_url
    ECS_CLUSTER         = aws_ecs_cluster.this.name
    ECS_TASK_FAMILY     = aws_ecs_task_definition.pipeline.family
    ECS_SUBNETS         = join(",", data.aws_subnets.default.ids)
    ECS_SECURITY_GROUP  = aws_security_group.pipeline.id
  }
}

output "secret_names" {
  value = [aws_secretsmanager_secret.x_bearer.name, aws_secretsmanager_secret.anthropic.name]
}
