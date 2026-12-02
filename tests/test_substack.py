"""Unit tests for Apify Actor #5: Substack Newsletter & Posts Extractor (Zero Proxy)."""

from __future__ import annotations

import asyncio
import json
import pathlib
import sys
import unittest
from unittest.mock import patch

ACTOR_ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ACTOR_ROOT) not in sys.path:
    sys.path.insert(0, str(ACTOR_ROOT))

from src import main as actor_main  # noqa: E402
from src.substack_extractor import (  # noqa: E402
    HttpResp,
    analyze_substack_publication,
    compute_publication_kpis,
    extract_sitemap_post_slugs,
    html_to_markdown_and_text,
    normalize_publication_url,
    parse_substack_rss,
)


def _sample_post(
    slug: str,
    title: str,
    *,
    post_date: str = "2026-11-29T16:00:00.000Z",
    audience: str = "everyone",
    wordcount: int = 1200,
    reactions: int = 150,
    comments: int = 24,
    restacks: int = 19,
    prev_slug: str | None = None,
) -> dict:
    return {
        "id": abs(hash(slug)) % 10_000_000,
        "slug": slug,
        "title": title,
        "subtitle": f"Subtitle for {title}",
        "canonical_url": f"https://www.oneusefulthing.org/p/{slug}",
        "post_date": post_date,
        "audience": audience,
        "publication_id": 12345,
        "wordcount": wordcount,
        "reaction_count": reactions,
        "comment_count": comments,
        "restacks": restacks,
        "previous_post_slug": prev_slug,
        "body_html": (
            f"<h2>{title}</h2>"
            "<p>Hello <strong>AI</strong> builders. Read <a href='https://hengfudev.xyz/'>AgentGuard</a>.</p>"
            "<div class='subscription-widget-wrap'><button>Subscribe now</button></div>"
            "<ul><li>Zero proxies</li><li>Pure Python</li></ul>"
            "<pre><code>print('ok')</code></pre>"
        ),
        "publishedBylines": [{"name": "Ethan Mollick", "publicationUsers": [{"publication": {"name": "One Useful Thing"}}]}],
        "postTags": [{"name": "AI"}, {"name": "Research"}],
    }


class TestSubstackExtractor(unittest.TestCase):
    def test_url_normalization(self) -> None:
        self.assertEqual(
            normalize_publication_url({"url": "https://www.oneusefulthing.org/p/some-post"}),
            ("oneusefulthing.org", "https://www.oneusefulthing.org", "https://www.oneusefulthing.org"),
        )
        self.assertEqual(
            normalize_publication_url("blog.bytebytego.com"),
            ("blog.bytebytego.com", "https://blog.bytebytego.com", "https://blog.bytebytego.com"),
        )
        self.assertEqual(
            normalize_publication_url("@lennysnewsletter"),
            ("lennysnewsletter.substack.com", "https://lennysnewsletter.substack.com", "https://lennysnewsletter.substack.com"),
        )
        self.assertEqual(normalize_publication_url(""), ("", "", ""))

    def test_html_to_markdown_and_text_strips_widgets(self) -> None:
        raw = (
            "<h1>Main Title</h1>"
            "<p>First <strong>bold</strong> &amp; <em>italic</em> <a href='https://example.com'>link</a>.</p>"
            "<div class='subscription-widget'><form><input type='email'/><button>Subscribe</button></form></div>"
            "<blockquote><p>Quoted insight</p></blockquote>"
            "<ol><li>Step A</li><li>Step B</li></ol>"
            "<script>alert('xss')</script>"
        )
        md, txt = html_to_markdown_and_text(raw)
        self.assertIn("# Main Title", md)
        self.assertIn("**bold**", md)
        self.assertIn("*italic*", md)
        self.assertIn("[link](https://example.com)", md)
        self.assertIn("> Quoted insight", md)
        self.assertIn("1. Step A", md)
        self.assertIn("2. Step B", md)
        self.assertNotIn("Subscribe", md)
        self.assertNotIn("alert", md)
        self.assertNotIn("Subscribe", txt)
        self.assertIn("First bold & italic link.", txt)

    def test_api_v1_posts_never_sends_offset_and_filters(self) -> None:
        called_urls: list[str] = []
        payload = {
            "posts": [
                _sample_post("ai-agents-1", "AI Agents in Production", post_date="2026-11-29T12:00:00Z", audience="everyone", reactions=300),
                _sample_post("paid-deep-dive", "Paid Deep Dive", post_date="2026-11-22T12:00:00Z", audience="only_paid", reactions=500),
                _sample_post("ai-evals-2", "AI Evals Guide", post_date="2026-11-15T12:00:00Z", audience="everyone", reactions=200),
            ]
        }

        def fake_fetch(url: str, timeout: int, ua: str) -> HttpResp:
            called_urls.append(url)
            self.assertNotIn("offset=", url)
            if url.endswith("/api/v1/posts?limit=25"):
                return HttpResp(url, url, 200, {"content-type": "application/json"}, json.dumps(payload), 42)
            return HttpResp(url, url, 404, {}, "", 20, "HTTP 404")

        summary, posts = analyze_substack_publication(
            {"url": "https://www.oneusefulthing.org"},
            max_posts=10,
            include_body_content=True,
            include_raw_html=False,
            free_posts_only=True,
            keyword_filter="ai",
            fetch_fn=fake_fetch,
            page_delay_secs=0.0,
        )
        self.assertTrue(summary["isSubstack"])
        self.assertEqual(summary["publicationName"], "One Useful Thing")
        self.assertEqual(len(posts), 2)
        self.assertTrue(all(not p["isPaywalled"] for p in posts))
        self.assertIn("## AI Agents in Production", posts[0]["bodyMarkdown"])
        self.assertNotIn("bodyHtml", posts[0])
        self.assertEqual(summary["publicationKpis"]["avgPublishingCadenceDays"], 14.0)

    def test_sitemap_deep_pagination_over_25_posts(self) -> None:
        initial_25 = [
            _sample_post(f"post-{i}", f"Post {i}", post_date=f"2026-11-{max(1, 28 - i):02d}T10:00:00Z")
            for i in range(25)
        ]
        sitemap = (
            "<?xml version='1.0' encoding='UTF-8'?><urlset>"
            "<url><loc>https://www.oneusefulthing.org/p/post-0</loc></url>"
            "<url><loc>https://www.oneusefulthing.org/p/older-post-26</loc></url>"
            "<url><loc>https://www.oneusefulthing.org/p/older-post-27</loc></url>"
            "<url><loc>https://www.oneusefulthing.org/about</loc></url>"
            "</urlset>"
        )
        slugs = extract_sitemap_post_slugs(sitemap)
        self.assertEqual(slugs, ["post-0", "older-post-26", "older-post-27"])

        def fake_fetch(url: str, timeout: int, ua: str) -> HttpResp:
            self.assertNotIn("offset=", url)
            if url.endswith("/api/v1/posts?limit=25"):
                return HttpResp(url, url, 200, {}, json.dumps({"posts": initial_25}), 30)
            if url.endswith("/sitemap.xml"):
                return HttpResp(url, url, 200, {}, sitemap, 25)
            if url.endswith("/api/v1/posts/older-post-26"):
                return HttpResp(url, url, 200, {}, json.dumps(_sample_post("older-post-26", "Older 26")), 20)
            if url.endswith("/api/v1/posts/older-post-27"):
                return HttpResp(url, url, 200, {}, json.dumps(_sample_post("older-post-27", "Older 27")), 20)
            return HttpResp(url, url, 404, {}, "", 10, "HTTP 404")

        summary, posts = analyze_substack_publication(
            "https://www.oneusefulthing.org",
            max_posts=27,
            fetch_fn=fake_fetch,
            page_delay_secs=0.0,
        )
        self.assertTrue(summary["isSubstack"])
        self.assertEqual(len(posts), 27)
        self.assertEqual(posts[-1]["slug"], "older-post-27")
        self.assertEqual(posts[-1]["sourceEndpoint"], "api_v1_post_slug")

    def test_rss_feed_fallback_when_api_fails(self) -> None:
        rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:content="http://purl.org/rss/1.0/modules/content/">
          <channel>
            <title>ByteByteGo Newsletter</title>
            <generator>Substack</generator>
            <item>
              <title>How Kafka Scales</title>
              <description>Deep dive on distributed logs</description>
              <link>https://blog.bytebytego.com/p/how-kafka-scales</link>
              <pubDate>Tue, 01 Dec 2026 15:00:00 GMT</pubDate>
              <dc:creator>Alex Xu</dc:creator>
              <content:encoded><![CDATA[<p>Kafka partitions scale horizontally.</p>]]></content:encoded>
            </item>
          </channel>
        </rss>"""

        def fake_fetch(url: str, timeout: int, ua: str) -> HttpResp:
            if "/api/v1/posts" in url:
                return HttpResp(url, url, 403, {}, "", 20, "HTTP 403")
            if url.endswith("/feed"):
                return HttpResp(url, url, 200, {}, rss_xml, 35)
            return HttpResp(url, url, 404, {}, "", 10)

        summary, posts = analyze_substack_publication("https://blog.bytebytego.com", max_posts=5, fetch_fn=fake_fetch)
        self.assertTrue(summary["isSubstack"])
        self.assertEqual(summary["sourceMode"], "rss_feed")
        self.assertEqual(summary["publicationName"], "ByteByteGo Newsletter")
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0]["slug"], "how-kafka-scales")
        self.assertEqual(posts[0]["authors"], ["Alex Xu"])
        self.assertIn("Kafka partitions scale horizontally.", posts[0]["bodyText"])

        # Non-Substack RSS must be rejected
        non_sub_name, non_sub_posts = parse_substack_rss(
            "<rss><channel><title>WordPress Blog</title><generator>WordPress</generator></channel></rss>",
            publication_domain="example.com",
            publication_url="https://example.com",
        )
        self.assertIsNone(non_sub_name)
        self.assertEqual(non_sub_posts, [])

    def test_non_substack_zero_charge_and_mock_actor_ppe(self) -> None:
        pushed: list[dict] = []
        charged: list[tuple[str, int]] = []

        class _MockLog:
            def info(self, msg: str) -> None:
                pass

            def warning(self, msg: str) -> None:
                pass

        class _MockActor:
            log = _MockLog()

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def get_input(self):
                return {
                    "publicationUrls": [
                        {"url": "https://www.oneusefulthing.org"},
                        {"url": "https://hengfudev.xyz"},
                    ],
                    "maxPostsPerPublication": 2,
                }

            async def push_data(self, data):
                if isinstance(data, list):
                    pushed.extend(data)
                else:
                    pushed.append(data)

            async def charge(self, event_name: str, count: int = 1):
                charged.append((event_name, count))

        def fake_analyze(raw_url, **kwargs):
            url_s = raw_url["url"] if isinstance(raw_url, dict) else str(raw_url)
            if "hengfudev.xyz" in url_s:
                return (
                    {"recordType": "publication_summary", "isSubstack": False, "publicationDomain": "hengfudev.xyz", "error": "Not Substack"},
                    [],
                )
            return (
                {"recordType": "publication_summary", "isSubstack": True, "publicationDomain": "oneusefulthing.org", "publicationName": "One Useful Thing", "sourceMode": "api_v1"},
                [{"recordType": "post", "slug": "p1"}, {"recordType": "post", "slug": "p2"}],
            )

        mock_actor = _MockActor()
        with patch.object(actor_main, "Actor", mock_actor), patch.object(actor_main, "analyze_substack_publication", side_effect=fake_analyze):
            asyncio.run(actor_main._run_actor())

        # Charged ONLY for oneusefulthing.org (1 publication + 2 posts), $0 for hengfudev.xyz!
        self.assertEqual(charged, [("publication-analyzed", 1), ("post-extracted", 2)])
        self.assertEqual(len(pushed), 4)  # 2 summaries + 2 posts

    def test_kpi_aggregation_and_actor_schemas(self) -> None:
        kpis = compute_publication_kpis([
            {"isPaywalled": False, "wordCount": 1000, "reactionsCount": 100, "commentCount": 10, "restacksCount": 5, "postDate": "2026-11-29T00:00:00Z", "authors": ["Alice"], "tags": ["AI"]},
            {"isPaywalled": True, "wordCount": 2000, "reactionsCount": 200, "commentCount": 30, "restacksCount": 15, "postDate": "2026-11-22T00:00:00Z", "authors": ["Alice"], "tags": ["AI", "SaaS"]},
        ])
        self.assertEqual(kpis["freeRatioPct"], 50.0)
        self.assertEqual(kpis["paywalledRatioPct"], 50.0)
        self.assertEqual(kpis["avgWordCount"], 1500.0)
        self.assertEqual(kpis["avgReactionsCount"], 150.0)
        self.assertEqual(kpis["avgCommentCount"], 20.0)
        self.assertEqual(kpis["avgRestacksCount"], 10.0)
        self.assertEqual(kpis["avgPublishingCadenceDays"], 7.0)
        self.assertEqual(kpis["topAuthors"], ["Alice"])

        # Validate all .actor JSON schemas
        actor_json = json.loads((ACTOR_ROOT / ".actor/actor.json").read_text(encoding="utf-8"))
        self.assertEqual(actor_json["actorSpecification"], 1)
        self.assertEqual(actor_json["name"], "substack-newsletter-posts-extractor")
        self.assertLessEqual(len(actor_json["title"]), 63)

        out_json = json.loads((ACTOR_ROOT / ".actor/output_schema.json").read_text(encoding="utf-8"))
        self.assertEqual(out_json["actorOutputSchemaVersion"], 1)
        self.assertNotIn("actorSpecification", out_json)

        ds_json = json.loads((ACTOR_ROOT / ".actor/dataset_schema.json").read_text(encoding="utf-8"))
        overview_fields = ds_json["views"]["overview"]["transformation"]["fields"]
        for col in ("publicationDomain", "title", "postDate", "audience", "wordCount", "reactionsCount", "commentCount", "restacksCount", "url"):
            self.assertIn(col, overview_fields)

        ppe_json = json.loads((ACTOR_ROOT / ".actor/pay_per_event.json").read_text(encoding="utf-8"))
        self.assertEqual(ppe_json["publication-analyzed"]["eventPriceUsd"], 0.015)
        self.assertEqual(ppe_json["post-extracted"]["eventPriceUsd"], 0.003)


if __name__ == "__main__":
    unittest.main()
