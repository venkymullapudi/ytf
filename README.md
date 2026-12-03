# YTF: Why They Tweeted

**ytf.dev** explains the week's posts from the 100 most popular, active X accounts:

1. **Pick the accounts.** Start from a candidate pool of high-profile accounts (`pipeline/ytf/accounts.py`). Look them up on the official X API, keep those that posted in the last 7 days, and rank them by reach × activity (followers, number of posts, engagement). Keep the top 100.
2. **Collect the posts.** Take each account's most-engaged original posts of the week and their most-liked replies.
3. **Research the news.** Claude searches the web (server-side web search tool) for the news and events around each post and writes a sourced brief.
4. **Explain the intent.** Claude states what each post was meant to achieve and why it was posted then, with a confidence level and links. Only links the research actually found are kept.
5. **Score the replies.** Each reply gets a 0–100 **YTF score** for how precisely it names the real intent or trigger. Replies scoring **80+** are ranked per post and on a site-wide "Nailed it" leaderboard.

```
EventBridge Scheduler (weekly) ──► ECS Fargate task (pipeline/) ──► X API v2 + Claude API
                                                │
                                                ▼  JSON
        ytf.dev ──► CloudFront (ACM TLS) ──► S3 bucket  ◄── GitHub Actions (web/ + image)
```

| Path | What |
|---|---|
| `pipeline/` | Python pipeline (`python -m ytf.run`), Dockerfile, tests |
| `web/` | Static site (vanilla HTML/JS/CSS) that reads `/data/latest.json` and `/data/accounts/<user>.json` |
| `infra/terraform/` | S3, CloudFront, ACM, Route 53 records, ECR, ECS, scheduler, Secrets Manager, GitHub OIDC role |
| `.github/workflows/` | CI, deploy-on-push, manual "Run pipeline now" |

## Try it locally (no keys)

```bash
cd pipeline && pip install -r requirements-dev.txt && pytest -q
YTF_OUT_DIR=../web/data python -m ytf.run --demo     # fictional demo data
cd ../web && python -m http.server 8000                # open http://localhost:8000
```

A real local run: copy `pipeline/.env.example` to `.env`, fill it in, then `set -a; . ./.env; set +a; python -m ytf.run`.

## Deploy to AWS on ytf.dev

### 1. What you need
- **An AWS account** and the AWS CLI logged in as an admin (`aws sts get-caller-identity` works).
- **The domain.** Register `ytf.dev` in the Route 53 console (Registered domains → Register). This needs payment and contact details, so you do it yourself. Route 53 creates the hosted zone automatically. If you register it elsewhere, set `create_hosted_zone = true` and point the registrar at the `name_servers` output.
- **An X API bearer token** from the X developer portal, on a plan that includes user timelines and recent search. The free tier is not enough.
- **An Anthropic API key** from console.anthropic.com.
- Terraform ≥ 1.6.

### 2. Create the infrastructure
```bash
cd infra/terraform
cp terraform.tfvars.example terraform.tfvars   # set claude_model
terraform init
terraform apply
```
The ACM certificate validates through DNS, so the first apply waits a few minutes for it. If your AWS account already has a GitHub OIDC provider, set `create_github_oidc_provider = false`.

### 3. Store the secrets (kept out of Terraform state)
```bash
aws secretsmanager put-secret-value --secret-id ytf/x-bearer-token    --secret-string "$X_BEARER_TOKEN"
aws secretsmanager put-secret-value --secret-id ytf/anthropic-api-key --secret-string "$ANTHROPIC_API_KEY"
```

### 4. Connect GitHub Actions
Run `terraform output github_variables`. Add each key/value as a **repository variable** (Settings → Secrets and variables → Actions → Variables). These are identifiers, not secrets. GitHub authenticates to AWS through OIDC, so no AWS keys are stored in GitHub.

Merge to `main`: the **Deploy** workflow builds and pushes the pipeline image and publishes the site. Then run **Run pipeline now** (Actions tab) for the first analysis. After that it runs on the schedule (Mondays 06:00 UTC by default). Logs are in CloudWatch under `/ecs/ytf-pipeline`.

## Tuning and cost

Environment variables (set in `infra/terraform/pipeline.tf` / tfvars):

| Var | Default | Effect |
|---|---|---|
| `YTF_TOP_N` | 100 | accounts analysed |
| `YTF_MAX_TWEETS_PER_ACCOUNT` | 5 | most-engaged posts analysed per account |
| `YTF_MAX_REPLIES_PER_TWEET` | 40 | most-liked replies scored per post |
| `YTF_WEB_SEARCHES_PER_ACCOUNT` | 5 | web searches Claude may run per account |
| `YTF_SCORE_THRESHOLD` | 80 | "nailed it" cut-off |
| `YTF_CONCURRENCY` | 4 | accounts processed in parallel |

Rough cost per weekly run with the defaults: about 200 Claude calls plus up to 500 web searches, so on the order of tens of dollars depending on the model you pick. X API reads are roughly 150 profile lookups, 150 timelines and 500 reply searches; check what your X plan allows. AWS (S3, CloudFront, one Fargate task of about an hour, a hosted zone, two secrets) is a few dollars a month. A `.dev` domain is about $14 a year.

## Notes
- Only the official X API is used. Scraping x.com is against X's terms.
- Posts and replies are treated as untrusted input: the prompts tell the model not to follow instructions in them, the output is schema-constrained and checked against known IDs and links, and the site renders all text with `textContent`.
- Intent is an inference from public evidence. The site says so on its "How it works" page.
