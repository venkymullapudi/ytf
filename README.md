# YTF: Why They Tweeted

**ytf.dev** explains the last 7 days of posts from the 100 most popular, active X accounts, refreshed every 30 minutes:

1. **Pick the accounts.** Start from a candidate pool of high-profile accounts (`pipeline/ytf/accounts.py`). Look them up on the official X API, keep those that posted in the last 7 days, and rank them by reach × activity (followers, number of posts, engagement). Keep the top 100; re-rank every 6 hours.
2. **Collect the posts.** Take each account's most-engaged original posts from the last 7 days and their most-liked replies.
3. **Research the news.** Claude searches the web (server-side web search tool) for the news and events around each post and writes a sourced brief.
4. **Explain the intent.** Claude states what each post was meant to achieve and why it was posted then, with a confidence level and links. Only links the research actually found are kept.
5. **Score the replies.** Each reply gets a 0–100 **YTF score** for how precisely it names the real intent or trigger. Replies scoring **80+** are ranked per post and on a site-wide "Nailed it" leaderboard.

```
EventBridge Scheduler (every 30 min) ──► ECS Fargate task (pipeline/) ──► X API v2 + Claude API
                                          │            ▲
                                          │            └── state bucket (private: posts, analyses, run lock)
                                          ▼  JSON
        ytf.dev ──► CloudFront (ACM TLS) ──► site bucket  ◄── GitHub Actions (web/ + image)
```

### Every 30 minutes, incrementally
Re-running the full analysis every 30 minutes would cost about 48× a weekly run. Each run therefore does only what changed:

| Each run | Only when |
|---|---|
| Delete posts older than 7 days, with their replies and analysis (state + site JSON) | always |
| Fetch new posts (`since_id`) and refresh likes/reposts on tracked posts; drop posts deleted on X | always |
| Research + intent analysis | for posts not analysed yet that are in the account's top 5 by engagement |
| Score replies | only replies not scored before, on posts younger than 48 h, at most every 2 h per post |
| Re-rank the top 100 from the full candidate pool | every 6 hours; accounts that drop out are deleted |

An S3 lock stops overlapping runs: the first run, which analyses everything, can take longer than 30 minutes, and later runs skip until it finishes. Old S3 object versions expire after a day, so deleted data really goes. No history is kept.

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

Merge to `main`: the **Deploy** workflow builds and pushes the pipeline image and publishes the site. The schedule then runs the pipeline every 30 minutes; **Run pipeline now** (Actions tab) starts one immediately. Logs are in CloudWatch under `/ecs/ytf-pipeline`.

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
| `YTF_RESELECT_HOURS` | 6 | how often the top-100 list is re-ranked |
| `YTF_REPLY_REFRESH_MINUTES` | 120 | minimum gap between reply re-checks on one post |
| `YTF_REPLY_REFRESH_MAX_AGE_HOURS` | 48 | stop re-checking replies on posts older than this |

The schedule itself is `schedule_expression` in tfvars (default `rate(30 minutes)`).

Rough costs, estimated and not measured:
- **First run:** analyses the whole week (about 200 Claude calls and up to 500 web searches), so on the order of tens of dollars depending on the model.
- **After that:** Claude cost follows how much the 100 accounts post. Each new top post costs one research + one analysis call, and each reply re-check that finds new replies costs one small scoring call. Expect roughly the first run's cost spread over each week, plus reply scoring.
- **X API:** every run makes about 100 timeline calls and a few tweet lookups, so about 4,800 timeline calls a day. Every 6 hours it re-ranks the full pool, and it runs reply searches on recent posts. Check this against your X plan's limits and price; it is likely the biggest driver of the 30-minute choice.
- **AWS:** S3, CloudFront, 48 short Fargate runs a day, a hosted zone and two secrets come to a few dollars to low tens of dollars a month. A `.dev` domain is about $14 a year.

## Notes
- Only the official X API is used. Scraping x.com is against X's terms.
- Posts and replies are treated as untrusted input: the prompts tell the model not to follow instructions in them, the output is schema-constrained and checked against known IDs and links, and the site renders all text with `textContent`.
- Intent is an inference from public evidence. The site says so on its "How it works" page.
