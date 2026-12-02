"""Apify Actor #5 entrypoint: Substack Newsletter & Posts Extractor (Zero Proxy).

Honest Pay-Per-Event (PPE) billing:
  - `publication-analyzed` ($0.015): charged ONLY for verified Substack publications (isSubstack=True)
  - `post-extracted` ($0.003): charged ONLY for extracted Substack posts
  - Non-Substack or unreachable URLs emit a diagnostic item with isSubstack=False and charge $0.
"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any, Dict, List

try:
    from apify import Actor  # type: ignore[import-not-found]
except Exception:  # noqa: BLE001
    Actor = None  # type: ignore[assignment]

from .substack_extractor import analyze_substack_publication

DEFAULT_DEMO_URLS = [
    {"url": "https://www.oneusefulthing.org"},
    {"url": "https://blog.bytebytego.com"},
]


async def _safe_charge(event_name: str, count: int = 1) -> None:
    if Actor is None or count <= 0:
        return
    charge_fn = getattr(Actor, "charge", None)
    if charge_fn is None:
        return
    try:
        await charge_fn(event_name=event_name, count=count)
    except Exception as exc:  # noqa: BLE001
        log = getattr(Actor, "log", None)
        if log is not None:
            log.warning(f"Actor.charge({event_name}, count={count}) skipped: {exc}")


async def _run_actor() -> None:
    assert Actor is not None
    async with Actor:
        actor_input: Dict[str, Any] = await Actor.get_input() or {}
        pub_urls: List[Any] = actor_input.get("publicationUrls") or DEFAULT_DEMO_URLS
        max_posts = int(actor_input.get("maxPostsPerPublication", 10))
        include_body = bool(actor_input.get("includeBodyContent", True))
        include_raw_html = bool(actor_input.get("includeRawHtml", False))
        free_only = bool(actor_input.get("freePostsOnly", False))
        keyword_filter = str(actor_input.get("keywordFilter") or "")
        max_concurrency = max(1, min(int(actor_input.get("maxConcurrency", 3)), 10))
        timeout_secs = max(5, min(int(actor_input.get("timeoutSecs", 15)), 45))

        Actor.log.info(
            f"Starting Substack Newsletter & Posts Extractor for {len(pub_urls)} URL(s) "
            f"(maxPosts={max_posts}, includeBody={include_body}, freeOnly={free_only}, concurrency={max_concurrency})"
        )

        sem = asyncio.Semaphore(max_concurrency)

        async def _process_one(raw_url: Any) -> None:
            async with sem:
                summary, posts = await asyncio.to_thread(
                    analyze_substack_publication,
                    raw_url,
                    max_posts=max_posts,
                    include_body_content=include_body,
                    include_raw_html=include_raw_html,
                    free_posts_only=free_only,
                    keyword_filter=keyword_filter,
                    timeout_secs=timeout_secs,
                )

                await Actor.push_data(summary)
                if summary.get("isSubstack") is True:
                    await _safe_charge("publication-analyzed", 1)
                    if posts:
                        await Actor.push_data(posts)
                        await _safe_charge("post-extracted", len(posts))
                    Actor.log.info(
                        f"[OK] {summary.get('publicationDomain')} ({summary.get('publicationName')}): "
                        f"{len(posts)} posts extracted (mode={summary.get('sourceMode')})"
                    )
                else:
                    Actor.log.info(
                        f"[SKIP $0] {summary.get('publicationDomain')}: {summary.get('error')}"
                    )

        await asyncio.gather(*(_process_one(u) for u in pub_urls))
        Actor.log.info("Substack Newsletter & Posts Extractor run completed.")


def _run_cli(args: List[str]) -> None:
    targets = args if args else [u["url"] for u in DEFAULT_DEMO_URLS]
    max_posts = 5
    if "--max-posts" in targets:
        idx = targets.index("--max-posts")
        max_posts = int(targets[idx + 1])
        targets = targets[:idx] + targets[idx + 2:]

    for url in targets:
        summary, posts = analyze_substack_publication(
            url,
            max_posts=max_posts,
            include_body_content=True,
            include_raw_html=False,
        )
        print(json.dumps({"summary": summary, "postsReturned": len(posts), "samplePostTitle": posts[0]["title"] if posts else None}, ensure_ascii=False, indent=2))


async def main() -> None:
    if Actor is not None and not (len(sys.argv) > 1):
        await _run_actor()
    else:
        _run_cli(sys.argv[1:])
