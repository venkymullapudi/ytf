# YTF: Why They Tweeted

**ytf.dev** explains the last 48 hours of posts from the 100 most popular, active **individuals** on X, refreshed every 30 minutes. The working assumption: these people rarely post unless it serves them. Each post is tested against that assumption.

1. **Pick the people.** Start from a candidate pool of high-profile individuals (`pipeline/ytf/accounts.py`). Look them up on the official X API and keep only real people. Accounts X labels "business" or "government" are dropped outright. Every other account is classified once by Claude (person vs. brand, outlet, office account, team, group or aggregator), and the result is cached. Keep those that posted in the last 48 hours, rank them by reach × activity, and keep the top 100. Re-rank every 6 hours.
2. **Collect the posts.** Take every original post from the last 48 hours, and keep pulling new replies on all of them.
3. **Know their last 3 months.** For each person Claude keeps a sourced news **dossier** of the last 90 days. STAKES summarises their companies, holdings, campaigns, lawsuits and feuds, and what they stand to gain or lose. A dated TIMELINE lists the events. It is built once, updated daily with only the newest news, and rebuilt every 14 days.
4. **Find the trigger.** Claude searches the web for what happened around each post itself.
5. **Read the post against it.** For each post Claude gives the **motive** (business, markets & money, political power, image control, self-promotion, personal grievance, ideology, alliance building, distraction, or genuine), the **emotion** (spite, anger, contempt, defiance, vindication, pride, calculated…), **how they benefit**, **why they put it that way**, and **why now**. Each point links to the dossier items and trigger news it rests on, with a confidence level. Only links the research actually found are kept.
6. **Score the replies.** Each reply gets a 0–100 **YTF score** for how precisely it names the real motive, benefit, emotion or background. Replies scoring **80+** are ranked per post and on a site-wide "Nailed it" leaderboard.

```
EventBridge Scheduler (every 30 min) ──► ECS Fargate task (pipeline/) ──► X API v2 + Claude API
                                          │            ▲
                                          │            └── state bucket (private: posts, analyses, run lock)
                                          ▼  JSON
        ytf.dev ──► CloudFront (ACM TLS) ──► site bucket  ◄── GitHub Actions (web/ + image)
```

### Every 30 minutes, incrementally
Re-running the full analysis every 30 minutes would be very expensive. Each run therefore does only what changed:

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
| `YTF_TOP_N` | 100 | accounts tracked |
| `YTF_WINDOW_HOURS` | 48 | posts older than this are deleted |
| `YTF_MAX_TWEETS_PER_ACCOUNT` | 0 | 0 = every post in the window; set e.g. 10 to cap cost for prolific posters |
| `YTF_MAX_REPLIES_FETCH_PER_CHECK` | 500 | new replies pulled per post per run (newest first) |
| `YTF_MAX_REPLIES_SCORED_PER_RUN` | 50 | new replies scored per post per run; the rest wait for the next run |
| `YTF_MAX_REPLIES_KEPT_PER_TWEET` | 1000 | stored replies per post (scored and most-liked kept first) |
| `YTF_REPLY_REFRESH_MINUTES` | 30 | minimum gap between reply checks on one post |
| `YTF_WEB_SEARCHES_PER_ACCOUNT` | 5 | web searches per trigger-research call |
| `YTF_DOSSIER_DAYS` | 90 | how far back the dossier goes |
| `YTF_DOSSIER_UPDATE_HOURS` | 24 | add the newest news this often |
| `YTF_DOSSIER_REBUILD_DAYS` | 14 | rebuild from scratch this often |
| `YTF_DOSSIER_SEARCHES` | 10 | web searches for a full build (a daily update uses a third) |
| `YTF_SCORE_THRESHOLD` | 80 | "nailed it" cut-off |
| `YTF_CONCURRENCY` | 4 | accounts processed in parallel |
| `YTF_RESELECT_HOURS` | 6 | how often the top-100 list is re-ranked |

The schedule itself is `schedule_expression` in tfvars (default `rate(30 minutes)`).

Limits to know:
- If a post gets more than 500 new replies between two runs, only the newest 500 are pulled; the ones in between are skipped.
- On a very busy post, replies can arrive faster than 50 per run are scored. The backlog is worked through most-liked first, and the site shows how many are still queued.

Rough costs, estimated and not measured:
- **Claude, dossiers:** the first run builds 100 dossiers with up to 10 web searches each. After that, about 100 daily updates (3 searches each) plus about 7 rebuilds a day. This is a fixed daily cost no matter how much people post.
- **Claude, posts:** one research call and one analysis call per batch of up to 10 new posts per account, plus one small scoring call per post per run while it has unscored replies. With every post and every reply in scope, reply scoring is the main cost. It scales with how many replies the 100 accounts attract, up to 50 per post per run. Lower `YTF_MAX_REPLIES_SCORED_PER_RUN`, or raise `YTF_REPLY_REFRESH_MINUTES`, to cut it.
- **X API:** every run makes about 100 timeline calls, a few batched lookups, and one or more reply searches for each post whose reply count rose. That can be hundreds of searches per run for busy accounts. Check this against your X plan's limits and price; it is likely the biggest cost.
- **AWS:** S3, CloudFront, 48 short Fargate runs a day, a hosted zone and two secrets come to a few dollars to low tens of dollars a month. A `.dev` domain is about $14 a year.

## Notes
- Only the official X API is used. Scraping x.com is against X's terms.
- Posts and replies are treated as untrusted input: the prompts tell the model not to follow instructions in them, the output is schema-constrained and checked against known IDs and links, and the site renders all text with `textContent`.
- Intent is an inference from public evidence. The site says so on its "How it works" page.
