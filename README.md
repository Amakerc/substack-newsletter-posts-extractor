# Substack Newsletter & Posts Extractor — Full Text & Metrics

**Extract Substack newsletter posts, clean RAG-ready Markdown & plain text, engagement metrics (reactions, comments, restacks, word count), paywall flags, and publication cadence KPIs — zero proxies, zero headless browsers, zero broken `offset=` HTTP 400 errors.**

Built for **AI/RAG knowledge-base builders, newsletter analysts, content marketers, VCs/researchers, Clay/n8n/Make pipelines, and AI agents via Apify MCP (`mcp.apify.com`)**.

---

## Why Legacy Substack Scrapers Break in 2026 (And How This Actor Fixes It)

Substack recently locked down legacy pagination parameters: requests to `/api/v1/archive?offset=...` or `/api/v1/posts?limit=50` now return **`HTTP 400 Bad Request`**, breaking older Substack scrapers across Apify Store.

This Actor solves it cleanly with a **3-tier zero-proxy HTTP pipeline**:

| Feature | Legacy Browser / `offset=` Scrapers | This Zero-Proxy Extractor (`$0.015/pub` + `$0.003/post`) |
| :--- | :---: | :---: |
| **2026 Substack API Compatibility** | Often fails with `HTTP 400` on `offset=` / `limit>25` | ✅ Uses `GET /api/v1/posts?limit=25` (never sends `offset=`) |
| **Deep Archive (>25 Posts)** | Breaks on offset pagination or needs browser scroll | ✅ Automatic `/sitemap.xml` (`/p/<slug>`) + `/api/v1/posts/{slug}` |
| **Custom Domain Resilience** | Breaks if API endpoint is restricted | ✅ Automatic RSS `/feed` XML fallback |
| **LLM / RAG-Ready Body Output** | Raw noisy HTML with subscribe buttons | ✅ Clean `bodyMarkdown`, `bodyText` & `estimatedTokens` |
| **Engagement & Cadence KPIs** | Raw post list only | ✅ Pre-computed reactions, comments, restacks, free/paid ratio & publishing cadence days |
| **Honest Non-Substack Protection** | Charges for errors / non-Substack URLs | ✅ Returns `isSubstack: false` and charges **$0.00** |

---

## Transparent Pay-Per-Event (PPE) Pricing

Zero residential proxy costs, zero browser memory overhead, and **honest billing** — non-Substack or unreachable URLs are **never charged**.

| Event (`event_name`) | Price (USD) | When Charged |
| :--- | :---: | :--- |
| `apify-actor-start` | **`$0.0001`** | Once per Actor run startup |
| `publication-analyzed` | **`$0.015`** | Per verified Substack publication analyzed (includes engagement & cadence KPIs) |
| `post-extracted` | **`$0.003`** | Per normalized Substack post extracted (`$3.00` per 1,000 posts — ~40% cheaper than legacy scrapers) |

> **Cost Example:** Extracting **10 Substack newsletters × 25 latest posts each** (250 full-text RAG Markdown articles + 10 publication KPI summaries) costs only **$0.90 total** and completes in ~4–6 seconds!

---

## Input Example

```json
{
  "publicationUrls": [
    { "url": "https://www.oneusefulthing.org" },
    { "url": "https://blog.bytebytego.com" }
  ],
  "maxPostsPerPublication": 10,
  "includeBodyContent": true,
  "includeRawHtml": false,
  "freePostsOnly": false,
  "keywordFilter": "",
  "maxConcurrency": 3,
  "timeoutSecs": 15
}
```

> Both Apify Request List objects (`{"url": "https://..."}`) and plain URL strings (`"https://..."` or `"@handle"`) are accepted seamlessly.

---

## Output Examples (Dataset JSON)

### 1. Publication Intelligence Summary (`recordType: "publication_summary"`)

```json
{
  "recordType": "publication_summary",
  "isSubstack": true,
  "publicationDomain": "oneusefulthing.org",
  "publicationUrl": "https://www.oneusefulthing.org",
  "publicationName": "One Useful Thing",
  "title": "[Summary] One Useful Thing (10 posts)",
  "postDate": "2026-11-29T16:00:00Z",
  "audience": "100.0% free / 0.0% paid",
  "wordCount": 2940.5,
  "reactionsCount": 685.2,
  "commentCount": 94.6,
  "restacksCount": 112.4,
  "url": "https://www.oneusefulthing.org",
  "sourceMode": "api_v1",
  "publicationKpis": {
    "totalPostsFetched": 10,
    "freePostsCount": 10,
    "paywalledPostsCount": 0,
    "freeRatioPct": 100.0,
    "paywalledRatioPct": 0.0,
    "avgWordCount": 2940.5,
    "medianWordCount": 2810.0,
    "avgReactionsCount": 685.2,
    "maxReactionsCount": 1240,
    "totalReactionsCount": 6852,
    "avgCommentCount": 94.6,
    "avgRestacksCount": 112.4,
    "avgPublishingCadenceDays": 9.4,
    "topAuthors": ["Ethan Mollick"],
    "topTags": ["AI", "Work"]
  }
}
```

### 2. Normalized Substack Post (`recordType: "post"`)

```json
{
  "recordType": "post",
  "isSubstack": true,
  "publicationDomain": "oneusefulthing.org",
  "publicationUrl": "https://www.oneusefulthing.org",
  "publicationName": "One Useful Thing",
  "postId": 182940211,
  "slug": "the-organizational-ai-gap",
  "title": "The Organizational AI Gap",
  "subtitle": "Why individual productivity gains haven't yet transformed enterprises",
  "postDate": "2026-11-29T16:00:00Z",
  "audience": "everyone",
  "isPaywalled": false,
  "wordCount": 3359,
  "estimatedTokens": 4480,
  "reactionsCount": 784,
  "commentCount": 120,
  "restacksCount": 142,
  "authors": ["Ethan Mollick"],
  "tags": ["AI", "Organizations"],
  "hasPodcastAudio": false,
  "url": "https://www.oneusefulthing.org/p/the-organizational-ai-gap",
  "bodyMarkdown": "## Introduction\n\n...",
  "bodyText": "Introduction ..."
}
```

---

## Use with AI Agents via Apify MCP (`mcp.apify.com`)

Give Claude, Cursor, or any MCP-compatible AI agent live Substack research & RAG ingestion powers:

```json
{
  "mcpServers": {
    "apify-substack-extractor": {
      "url": "https://mcp.apify.com?actors=outstanding_people_bgp/substack-newsletter-posts-extractor",
      "headers": {
        "Authorization": "Bearer YOUR_APIFY_TOKEN"
      }
    }
  }
}
```

---

## Complete 5-Actor Zero-Proxy Intelligence Suite & Support

- **GEO & AI Search Readiness Auditor (Actor #1)**: [GEO & AI Search Readiness Auditor](https://apify.com/outstanding_people_bgp/geo-ai-readiness-auditor) — 6-dimension 0–100 ChatGPT/Claude/Perplexity visibility audit (`robots.txt`, `/llms.txt`, JSON-LD).
- **Tech Stack, Emails & Contacts Enricher (Actor #2)**: [Website Tech Stack, Emails & Contacts Enricher](https://apify.com/outstanding_people_bgp/domain-tech-contact-enricher) — 113+ tech stacks, public business emails, Cloudflare DoH MX/DMARC/TXT SaaS & TLS expiry.
- **ATS Jobs & Hiring Signals API (Actor #3)**: [ATS Jobs & Hiring Signals API](https://apify.com/outstanding_people_bgp/ats-jobs-hiring-signals-api) — Official JSON API extractor across Greenhouse, Lever, Ashby, SmartRecruiters & Workable.
- **Shopify Store Products, Pricing & Apps Analyzer (Actor #4)**: [Shopify Store Products, Pricing & Apps Analyzer](https://apify.com/outstanding_people_bgp/shopify-store-products-apps-analyzer) — Zero-proxy Shopify `/products.json` catalog, pricing/discount KPIs & 69+ installed apps.
- **Local MCP & AI Repo Security CLI**: [AgentGuard CLI (hengfudev.xyz)](https://hengfudev.xyz/)
- **Support & Custom Integrations**: [support@hengfudev.xyz](mailto:support@hengfudev.xyz)
