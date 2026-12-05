# YTF: Why They Tweeted

**YTF** explains the last 48 hours of posts from the 100 most popular, active **individuals** on X, refreshed every 30 minutes. The working assumption: these people rarely post unless it serves them. Each post is tested against that assumption.

1. **Pick the people.** Start from the X accounts listed in **`config/ytf.yaml`**. Look them up on the official X API and keep only real people. Accounts X labels "business" or "government" are dropped outright. Every other account is classified once by the model (person vs. brand, outlet, office account, team, group or aggregator), and the result is cached. Keep those that posted in the last 48 hours, rank them by reach × activity, and keep the top 100. Re-rank every 6 hours.
2. **Collect the posts.** Take every original post from the last 48 hours, and keep pulling new replies on all of them.
3. **Know their last 3 months.** For each person the model keeps a sourced news **dossier** of the last 90 days. STAKES summarises their companies, holdings, campaigns, lawsuits and feuds, and what they stand to gain or lose. A dated TIMELINE lists the events. It is built once, updated daily with only the newest news, and rebuilt every 14 days.
4. **Find the trigger.** The model searches the web for what happened around each post itself.
5. **Read the post against it.** For each post the model gives the **motive** (business, markets & money, political power, image control, self-promotion, personal grievance, ideology, alliance building, distraction, or genuine), the **emotion** (spite, anger, contempt, defiance, vindication, pride, calculated…), **how they benefit**, **why they put it that way**, and **why now**. Each point links to the dossier items and trigger news it rests on, with a confidence level. Only links the research actually found are kept.
6. **Score the replies.** Each reply gets a 0–100 **YTF score** for how precisely it names the real motive, benefit, emotion or background. Replies scoring **80+** are ranked per post and on a site-wide "Nailed it" leaderboard.

```
EventBridge Scheduler (every N min) ──► ECS Fargate task: pipeline ──► X API v2 + Amazon Ergo (Bedrock) + web search API
                                          │       ▲
                                          │       └── state bucket (private: posts, analyses, run lock)
                                          ▼ JSON
                                   results bucket (private)
                                          ▲ reads
 browser ──► Application Load Balancer ──► ECS Fargate service: web server (server/) ──► serves web/ + /data/*.json
```

## The one file to edit: `config/ytf.yaml`

| Section | What |
|---|---|
| `refresh.every_minutes` | how often the pipeline runs on AWS (default 30) |
| `refresh.*` | the 48-hour window, reply re-check gap, re-rank interval, dossier length/update/rebuild |
| `top_n`, `score_threshold` | how many accounts, and the "nailed it" cut-off |
| `limits.*` | cost limits (replies fetched/scored per run, web searches, parallelism) |
| `llm` | the model: Amazon Ergo on Bedrock (`global.amazon.ergo-1.0`) by default, or Claude |
| `search` | the web search API the model researches news with (Brave Search) |
| `accounts` | the X handles to consider, in any groups you like |

After editing: push to `main` (the pipeline image includes the file), and if you changed `refresh.every_minutes`, also run `terraform apply` (it reads the same file to set the AWS schedule). Any single value can still be overridden with an environment variable, e.g. `YTF_TOP_N=10` or `YTF_ACCOUNTS=handle1,handle2`.

### Every run, incrementally
Re-running the full analysis on every refresh would be very expensive. Each run therefore does only what changed:

| Each run | Only when |
|---|---|
| Delete posts older than 48 hours, with their replies and analysis (state + site JSON) | always |
| Fetch new posts (`since_id`) and refresh likes/reposts on tracked posts; drop posts deleted on X | always |
| Fetch new replies (`since_id`: only replies newer than the last one seen) | on every post in the window whose reply count went up since the last check |
| Classify new accounts (individual or not) | once per account, ever (cached) |
| Build / update the person's 3-month dossier | built once, updated every 24 h, rebuilt every 14 days |
| Trigger research + motive analysis | for every post not analysed yet (in batches of 10 per account) |
| Score replies | only replies not scored yet: up to 50 per post per run, most-liked first, with the rest queued for the next run |
| Refresh like counts on ranked (80+) replies; drop deleted ones | always |
| Re-rank the top 100 from the full candidate pool | every 6 hours; accounts that drop out are deleted |

An S3 lock stops overlapping runs: the first run, which analyses everything, can take longer than 30 minutes, and later runs skip until it finishes. Old S3 object versions expire after a day, so deleted data really goes. No history is kept.

| Path | What |
|---|---|
| `config/ytf.yaml` | refresh timings, limits, model, X accounts |
| `pipeline/` | Python pipeline (`python -m ytf.run`), tests |
| `server/` | Web server (FastAPI): serves `web/` and the results from the private bucket, tests |
| `web/` | Front end (vanilla HTML/JS/CSS) that reads `/data/latest.json` and `/data/accounts/<user>.json` |
| `infra/terraform/` | S3 buckets, ECR, ECS (scheduled pipeline + web service), load balancer, optional domain/TLS, Secrets Manager, GitHub OIDC role |
| `.github/workflows/` | CI, deploy-on-push, manual "Run pipeline now" |

## Try it locally (no keys)

```bash
cd pipeline && pip install -r requirements-dev.txt && pytest -q
YTF_OUT_DIR=../web/data python -m ytf.run --demo           # fictional demo data
cd ../server && pip install -r requirements-dev.txt && pytest -q
uvicorn app:app --port 8000                                  # open http://localhost:8000
```

A real local run: copy `pipeline/.env.example` to `.env`, fill in the keys (AWS credentials for Bedrock come from your normal AWS CLI login), then `set -a; . ./.env; set +a; YTF_OUT_DIR=../web/data python -m ytf.run`. The web server shows whatever is in `web/data/` when no bucket is set.

## Deploy to AWS

### 1. What you need
- **An AWS account** and the AWS CLI logged in as an admin (`aws sts get-caller-identity` works).
- **An X API bearer token** from the X developer portal, on a plan that includes user timelines and recent search. The free tier is not enough.
- **Amazon Ergo access in Bedrock.** Ergo is called through the `global.amazon.ergo-1.0` inference profile (or `us.amazon.ergo-1.0` to stay in US Regions; set it in `llm.model`). If your account needs model access enabled, turn on Amazon Ergo in the Bedrock console (Model access). No API key: the pipeline's AWS role is allowed to call it.
- **A Brave Search API key** (https://brave.com/search/api/). Ergo has no built-in web search, so the pipeline gives it a `web_search` tool backed by this API.
- (Only if you switch `llm.provider` to `claude`: an Anthropic API key instead of the search key.)
- Terraform ≥ 1.6.
- **A domain (optional).** Without one, the site is served over plain HTTP on the load balancer's address, which is fine for private use. To use one (e.g. `ytf.dev`), register it in Route 53 and set `domain` in `terraform.tfvars`: you get HTTPS with an ACM certificate.

### 2. Create the infrastructure
```bash
cd infra/terraform
cp terraform.tfvars.example terraform.tfvars   # optional: region, domain
terraform init
terraform apply
```
If your AWS account already has a GitHub OIDC provider, set `create_github_oidc_provider = false`.

### 3. Store the secrets (kept out of Terraform state)
```bash
aws secretsmanager put-secret-value --secret-id ytf/x-bearer-token    --secret-string "$X_BEARER_TOKEN"
aws secretsmanager put-secret-value --secret-id ytf/search-api-key    --secret-string "$SEARCH_API_KEY"
# with llm.provider: claude, instead: --secret-id ytf/anthropic-api-key --secret-string "$ANTHROPIC_API_KEY"
```

### 4. Connect GitHub Actions
Run `terraform output github_variables`. Add each key/value as a **repository variable** (Settings → Secrets and variables → Actions → Variables). These are identifiers, not secrets. GitHub authenticates to AWS through OIDC, so no AWS keys are stored in GitHub.

Merge to `main`: the **Deploy** workflow builds and pushes both images (pipeline and web server) and rolls the web service. The web service shows "Couldn't load the data yet" until the first pipeline run finishes. The schedule runs the pipeline every `refresh.every_minutes`; **Run pipeline now** (Actions tab) starts one immediately. `terraform output site_url` prints the address. Logs are in CloudWatch under `/ecs/ytf-pipeline` and `/ecs/ytf-web`.

## Tuning and cost

All settings are in `config/ytf.yaml` (see above). To cut cost, lower `top_n`, raise `refresh.every_minutes` or `refresh.reply_check_minutes`, or lower `limits.max_replies_scored_per_run`.

Limits to know:
- If a post gets more than 500 new replies between two runs, only the newest 500 are pulled; the ones in between are skipped.
- On a very busy post, replies can arrive faster than 50 per run are scored. The backlog is worked through most-liked first, and the site shows how many are still queued.

Rough costs, estimated and not measured:
- **Ergo, dossiers:** the first run builds 100 dossiers with up to 10 web searches each. After that, about 100 daily updates (3 searches each) plus about 7 rebuilds a day. This is a fixed daily cost no matter how much people post.
- **Ergo, posts:** one research call and one analysis call per batch of up to 10 new posts per account, plus one small scoring call per post per run while it has unscored replies. With every post and every reply in scope, reply scoring is the main cost. It scales with how many replies the 100 accounts attract, up to 50 per post per run. Lower `limits.max_replies_scored_per_run`, or raise `refresh.reply_check_minutes`, to cut it. Ergo on Bedrock is priced at $1 per million input tokens and $3 per million output tokens, well below most frontier models, so this is much cheaper than with Claude.
- **Web search:** every search the model makes is one Brave Search API query (up to about 100 × 10 for the first dossiers, then roughly 100 × 3 a day plus the post research). Check Brave's current plan prices.
- **X API:** every run makes about 100 timeline calls, a few batched lookups, and one or more reply searches for each post whose reply count rose. That can be hundreds of searches per run for busy accounts. Check this against your X plan's limits and price; it is likely the biggest cost.
- **AWS:** the always-on web server (one small Fargate task, about $9 a month) and its load balancer (about $16–20 a month) are the fixed part. Add 48 short pipeline runs a day, S3, logs and two secrets: roughly $30–40 a month in total. A domain adds about $14 a year plus $0.50 a month for the hosted zone.

## Notes
- Only the official X API is used. Scraping x.com is against X's terms.
- Posts and replies are treated as untrusted input: the prompts tell the model not to follow instructions in them, the output is schema-constrained and checked against known IDs and links, and the site renders all text with `textContent`.
- Intent is an inference from public evidence. The site says so on its "How it works" page.
