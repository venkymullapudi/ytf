# Scheduled Fargate task that runs the analysis pipeline and writes JSON to the results bucket.
# How often it runs comes from refresh.every_minutes in config/ytf.yaml.

resource "aws_ecr_repository" "pipeline" {
  name                 = "${local.name}-pipeline"
  image_tag_mutability = "MUTABLE"
  image_scanning_configuration { scan_on_push = true }
}

resource "aws_ecr_lifecycle_policy" "pipeline" {
  repository = aws_ecr_repository.pipeline.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1, description = "keep last 10 images",
      selection    = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = 10 },
      action       = { type = "expire" }
    }]
  })
}

# Private bucket for the pipeline's memory between runs (and its run lock). Not served by CloudFront.
resource "aws_s3_bucket" "state" {
  bucket = "${local.name}-state-${data.aws_caller_identity.me.account_id}"
}

resource "aws_s3_bucket_public_access_block" "state" {
  bucket                  = aws_s3_bucket.state.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    apply_server_side_encryption_by_default { sse_algorithm = "AES256" }
  }
}

# Secret values are set out of band (see README), never in Terraform state.
resource "aws_secretsmanager_secret" "x_bearer" {
  name = "${local.name}/x-bearer-token"
}

# Ergo: key for the web search API the model researches with. Claude: the Anthropic API key.
resource "aws_secretsmanager_secret" "search" {
  count = local.use_ergo ? 1 : 0
  name  = "${local.name}/search-api-key"
}

resource "aws_secretsmanager_secret" "anthropic" {
  count = local.use_ergo ? 0 : 1
  name  = "${local.name}/anthropic-api-key"
}

locals {
  model_secret = local.use_ergo ? {
    env = "SEARCH_API_KEY", arn = aws_secretsmanager_secret.search[0].arn, name = aws_secretsmanager_secret.search[0].name
    } : {
    env = "ANTHROPIC_API_KEY", arn = aws_secretsmanager_secret.anthropic[0].arn, name = aws_secretsmanager_secret.anthropic[0].name
  }
}

resource "aws_cloudwatch_log_group" "pipeline" {
  name              = "/ecs/${local.name}-pipeline"
  retention_in_days = 30
}

# ---- IAM: execution role (pull image, read secrets, write logs) ----
resource "aws_iam_role" "exec" {
  name               = "${local.name}-task-exec"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy_attachment" "exec" {
  role       = aws_iam_role.exec.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

resource "aws_iam_role_policy" "exec_secrets" {
  role = aws_iam_role.exec.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow", Action = ["secretsmanager:GetSecretValue"],
      Resource = [aws_secretsmanager_secret.x_bearer.arn, local.model_secret.arn]
    }]
  })
}

# ---- IAM: task role (what the pipeline code itself may do) ----
resource "aws_iam_role" "task" {
  name               = "${local.name}-task"
  assume_role_policy = data.aws_iam_policy_document.ecs_assume.json
}

resource "aws_iam_role_policy" "task" {
  role = aws_iam_role.task.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["s3:PutObject", "s3:DeleteObject"], Resource = "${aws_s3_bucket.results.arn}/data/*" },
      {
        Effect    = "Allow", Action = ["s3:ListBucket"], Resource = aws_s3_bucket.results.arn,
        Condition = { StringLike = { "s3:prefix" = ["data/*"] } }
      },
      { Effect = "Allow", Action = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"], Resource = "${aws_s3_bucket.state.arn}/*" },
      { Effect = "Allow", Action = ["s3:ListBucket"], Resource = aws_s3_bucket.state.arn },
    ]
  })
}

resource "aws_ecs_task_definition" "pipeline" {
  family                   = "${local.name}-pipeline"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 1024
  memory                   = 2048
  execution_role_arn       = aws_iam_role.exec.arn
  task_role_arn            = aws_iam_role.task.arn
  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }
  container_definitions = jsonencode([{
    name      = "pipeline"
    image     = "${aws_ecr_repository.pipeline.repository_url}:latest"
    essential = true
    # Timings, limits, model and accounts come from config/ytf.yaml inside the image.
    environment = [
      { name = "YTF_S3_BUCKET", value = aws_s3_bucket.results.id },
      { name = "YTF_STATE_BUCKET", value = aws_s3_bucket.state.id },
    ]
    secrets = [
      { name = "X_BEARER_TOKEN", valueFrom = aws_secretsmanager_secret.x_bearer.arn },
      { name = local.model_secret.env, valueFrom = local.model_secret.arn },
    ]
    logConfiguration = {
      logDriver = "awslogs"
      options = {
        awslogs-group         = aws_cloudwatch_log_group.pipeline.name
        awslogs-region        = var.region
        awslogs-stream-prefix = "pipeline"
      }
    }
  }])
}

# ---- Networking: outbound only ----
resource "aws_security_group" "pipeline" {
  name        = "${local.name}-pipeline"
  description = "YTF pipeline: outbound HTTPS only"
  vpc_id      = data.aws_vpc.default.id
  egress {
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

# ---- Schedule ----
data "aws_iam_policy_document" "scheduler_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "scheduler" {
  name               = "${local.name}-scheduler"
  assume_role_policy = data.aws_iam_policy_document.scheduler_assume.json
}

resource "aws_iam_role_policy" "scheduler" {
  role = aws_iam_role.scheduler.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["ecs:RunTask"], Resource = "${aws_ecs_task_definition.pipeline.arn_without_revision}:*" },
      { Effect = "Allow", Action = ["iam:PassRole"], Resource = [aws_iam_role.exec.arn, aws_iam_role.task.arn] },
    ]
  })
}

resource "aws_scheduler_schedule" "pipeline" {
  name                         = "${local.name}-pipeline"
  schedule_expression          = local.schedule
  schedule_expression_timezone = "UTC"
  flexible_time_window { mode = "OFF" }
  target {
    arn      = aws_ecs_cluster.this.arn
    role_arn = aws_iam_role.scheduler.arn
    ecs_parameters {
      task_definition_arn = aws_ecs_task_definition.pipeline.arn_without_revision
      launch_type         = "FARGATE"
      network_configuration {
        subnets          = data.aws_subnets.default.ids
        security_groups  = [aws_security_group.pipeline.id]
        assign_public_ip = true
      }
    }
    retry_policy { maximum_retry_attempts = 0 } # the next scheduled run is soon
  }
}

# Amazon Ergo on Bedrock: allow calling the model through its cross-Region inference profile
# (global.* or us.*), which routes to the foundation model in several Regions.
resource "aws_iam_role_policy" "task_bedrock" {
  count = local.use_ergo ? 1 : 0
  role  = aws_iam_role.task.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow",
      Action = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
      Resource = [
        "arn:aws:bedrock:*:${data.aws_caller_identity.me.account_id}:inference-profile/${local.llm_model}",
        "arn:aws:bedrock:*::foundation-model/amazon.ergo-*",
        "arn:aws:bedrock:::foundation-model/amazon.ergo-*",
      ]
    }]
  })
}
