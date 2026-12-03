// YTF front end. All post/reply text is untrusted: it is only ever inserted with textContent.
(function () {
  "use strict";

  const INTENT_LABELS = {
    announce: "Announce", promote: "Promote", persuade: "Persuade", defend: "Defend",
    attack: "Attack", react_to_news: "React to news", signal_alignment: "Signal alignment",
    inform: "Inform", humor: "Humor", rally_supporters: "Rally supporters", deflect: "Deflect",
    other: "Other",
  };

  function el(tag, attrs, ...children) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === "class") n.className = v;
      else if (k === "text") n.textContent = v;
      else n.setAttribute(k, v);
    }
    for (const c of children.flat()) {
      if (c == null) continue;
      n.append(c instanceof Node ? c : document.createTextNode(String(c)));
    }
    return n;
  }

  const safeUrl = (u) => (/^https:\/\//i.test(u || "") ? u : null);
  const fmtNum = (n) => Intl.NumberFormat("en", { notation: "compact" }).format(n || 0);
  const fmtDate = (s) => (s ? new Date(s).toLocaleDateString("en", { month: "short", day: "numeric" }) : "");
  const link = (href, text, cls) =>
    el("a", { href: safeUrl(href), class: cls, target: "_blank", rel: "noopener noreferrer nofollow" }, text);

  function scoreBadge(score) {
    if (score == null) return el("span", { class: "score na", title: "not scored" }, "–");
    const tier = score >= 90 ? "s90" : score >= 80 ? "s80" : score >= 50 ? "s50" : "s0";
    return el("span", { class: `score ${tier}`, title: "YTF score" }, String(score));
  }

  function avatar(a, size) {
    const src = safeUrl(a.profile_image_url);
    if (src) return el("img", { class: "avatar", src, alt: "", width: size, height: size, loading: "lazy" });
    return el("span", { class: "avatar ph", "aria-hidden": "true" }, (a.name || a.username || "?")[0]);
  }

  async function getJSON(path) {
    const r = await fetch(path, { cache: "no-cache" });
    if (!r.ok) throw new Error(`${path}: ${r.status}`);
    return r.json();
  }

  function setMeta(d) {
    const range = `${fmtDate(d.window_start)} – ${fmtDate(d.window_end)}`;
    const g = document.getElementById("gen");
    if (g) g.textContent = `Updated ${new Date(d.generated_at).toLocaleString()}` + (d.demo ? " · DEMO DATA" : "");
    return range;
  }

  // ---------- home ----------
  function renderHome(d) {
    document.getElementById("threshold").textContent = d.threshold;
    document.getElementById("meta").textContent =
      `Last 48 hours (${setMeta(d)}) · ${d.accounts.length} accounts · ${d.leaderboard.length} replies nailed it` +
      (d.demo ? " · showing fictional demo data" : "");

    const list = document.getElementById("accounts");
    const items = d.accounts.map((a) => {
      const li = el("li", { class: "acct", "data-q": `${a.username} ${a.name}`.toLowerCase() },
        el("span", { class: "rank" }, `#${a.rank}`),
        avatar(a, 44),
        el("div", { class: "who" },
          el("a", { class: "name", href: `/account.html?u=${encodeURIComponent(a.username)}` }, a.name),
          el("span", { class: "handle" }, `@${a.username} · ${fmtNum(a.followers)} followers · ${a.tweets_in_window} posts`),
          a.summary ? el("p", { class: "summary" }, a.summary) : null),
        el("div", { class: "stats" },
          a.top_intent ? el("span", { class: "chip" }, INTENT_LABELS[a.top_intent] || a.top_intent) : null,
          el("span", { class: "hits", title: "replies that nailed it" }, `${a.hits} nailed it`),
          a.best_score != null ? scoreBadge(a.best_score) : null));
      return li;
    });
    list.replaceChildren(...items);

    document.getElementById("filter").addEventListener("input", (e) => {
      const q = e.target.value.trim().toLowerCase();
      for (const li of items) li.hidden = q && !li.dataset.q.includes(q);
    });

    const lb = document.getElementById("leaderboard");
    lb.replaceChildren(...d.leaderboard.slice(0, 200).map(hitCard));
  }

  function hitCard(h) {
    return el("li", { class: "hit" },
      el("div", { class: "hit-head" },
        scoreBadge(h.score),
        el("span", null, "@", h.reply_author, " replying to "),
        el("a", { href: `/account.html?u=${encodeURIComponent(h.username)}` }, h.name)),
      el("blockquote", { class: "reply" }, h.reply_text),
      el("p", { class: "reason" }, h.reason),
      el("details", null, el("summary", null, "The original post"),
        el("blockquote", { class: "tweet" }, h.tweet_text),
        el("p", { class: "intent" }, el("strong", null, "Intent: "), h.intent),
        el("p", null, link(h.tweet_url, "Post on X"), " · ", link(h.reply_url, "Reply on X"))));
  }

  function route() {
    const v = (location.hash || "#top").slice(1);
    for (const s of document.querySelectorAll(".view")) s.hidden = s.id !== `view-${v}`;
    for (const a of document.querySelectorAll("nav a[data-view]")) a.classList.toggle("on", a.dataset.view === v);
  }

  // ---------- account ----------
  function renderAccount(d) {
    const a = d.account;
    document.title = `${a.name} (@${a.username}) — YTF`;
    setMeta(d.meta);
    document.getElementById("profile").replaceChildren(
      avatar(a, 72),
      el("div", null,
        el("h1", null, a.name, " ", el("span", { class: "rankbig" }, `#${a.rank}`)),
        el("p", { class: "handle" }, link(`https://x.com/${a.username}`, `@${a.username}`),
          ` · ${fmtNum(a.followers)} followers · ${a.tweets_in_window} posts in the last 48 hours`),
        d.summary ? el("p", { class: "summary" }, d.summary) : null,
        d.status === "pending" ? el("p", { class: "muted" }, "New posts are being analysed. Check back in a few minutes.") : null));

    const threshold = d.meta.threshold;
    document.getElementById("tweets").replaceChildren(...d.tweets.map((t) =>
      el("article", { class: "card" },
        el("div", { class: "card-head" },
          el("span", { class: "chip" }, INTENT_LABELS[t.intent_category] || t.intent_category),
          el("span", { class: "muted" }, `${fmtDate(t.created_at)} · ${fmtNum(t.likes)} likes · ${fmtNum(t.retweets)} reposts`),
          link(t.url, "View on X", "right")),
        el("blockquote", { class: "tweet" }, t.text),
        t.intent ? el("div", { class: "intent-box" },
          el("h3", null, "Why they posted it"),
          el("p", null, t.intent),
          t.why_now ? el("p", null, el("strong", null, "Why now: "), t.why_now) : null,
          el("div", { class: "confidence" },
            el("span", null, `Confidence ${t.confidence}%`),
            el("span", { class: "bar" }, el("span", { style: `width:${Math.max(0, Math.min(100, t.confidence))}%` }))),
          t.news_links.length ? el("ul", { class: "sources" },
            t.news_links.map((n) => el("li", null, link(n.url, n.title)))) : null) : null,
        el("h3", null, `Replies that nailed it (${t.hits.length} of ${t.replies_scored} scored ≥ ${threshold})`),
        t.replies_pending ? el("p", { class: "muted" }, `${t.replies_pending} newer replies are queued for scoring.`) : null,
        t.hits.length
          ? el("ol", { class: "replies" }, t.hits.map((r) =>
              el("li", null, scoreBadge(r.score),
                el("div", null,
                  el("p", { class: "reply-text" }, r.text),
                  el("p", { class: "muted" }, link(`https://x.com/${r.author_username}/status/${r.id}`, `@${r.author_username}`),
                    ` · ${fmtNum(r.likes)} likes · `, r.reason)))))
          : el("p", { class: "muted" }, "No reply reached the bar."),
        t.other_replies.length ? el("details", null,
          el("summary", null, "Other scored replies"),
          el("ol", { class: "replies dim" }, t.other_replies.map((r) =>
            el("li", null, scoreBadge(r.score), el("div", null, el("p", { class: "reply-text" }, r.text),
              el("p", { class: "muted" }, `@${r.author_username} · ${r.reason}`)))))) : null)));
  }

  async function main() {
    try {
      if (document.getElementById("accounts")) {
        window.addEventListener("hashchange", route);
        route();
        renderHome(await getJSON("/data/latest.json"));
      } else {
        const u = new URLSearchParams(location.search).get("u") || "";
        if (!/^[A-Za-z0-9_]{1,15}$/.test(u)) throw new Error("bad account");
        renderAccount(await getJSON(`/data/accounts/${u.toLowerCase()}.json`));
      }
    } catch (e) {
      const target = document.getElementById("meta") || document.getElementById("profile");
      target.replaceChildren(el("p", { class: "meta" }, "Couldn't load the data yet. Check back soon."));
      console.error(e);
    }
  }
  main();
})();
