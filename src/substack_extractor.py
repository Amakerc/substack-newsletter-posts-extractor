"""Zero-Proxy Substack Newsletter & Posts Extractor.

Queries Substack's official public endpoints cleanly without proxies or headless browsers:
  1. GET /api/v1/posts?limit=25  (NEVER sends offset= or limit>25 — Substack returns HTTP 400!)
  2. GET /sitemap.xml -> /p/<slug> + GET /api/v1/posts/{slug}  (for >25 historical posts)
  3. GET /feed  (RSS XML fallback for custom domains + publication metadata)

Zero mandatory third-party dependencies: uses `httpx` (with HTTP/2 when available),
falling back cleanly to Python stdlib `urllib.request`.
"""

from __future__ import annotations

import collections
import dataclasses
import datetime
import email.utils
import gzip
import html as html_lib
import json
import re
import ssl
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from html.parser import HTMLParser
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    import httpx  # type: ignore[import-not-found]
except Exception:  # noqa: BLE001
    httpx = None  # type: ignore[assignment]

DEFAULT_USER_AGENT = "python-httpx/0.27.0"
MAX_SINGLE_CALL_LIMIT = 25

RECOMMENDED_NEXT_STEPS = {
    "geoAiReadinessAuditor": "https://apify.com/outstanding_people_bgp/geo-ai-readiness-auditor",
    "domainTechContactEnricher": "https://apify.com/outstanding_people_bgp/domain-tech-contact-enricher",
    "atsHiringSignalsApi": "https://apify.com/outstanding_people_bgp/ats-jobs-hiring-signals-api",
    "shopifyStoreAnalyzer": "https://apify.com/outstanding_people_bgp/shopify-store-products-apps-analyzer",
    "agentGuardCli": "https://hengfudev.xyz/",
}


@dataclasses.dataclass
class HttpResp:
    url: str
    final_url: str
    status: int
    headers: Dict[str, str]
    text: str
    ttfb_ms: int
    error: Optional[str] = None


HttpFetchFn = Callable[[str, int, str], HttpResp]


def utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def normalize_publication_url(raw: Any) -> Tuple[str, str, str]:
    """Normalize a string or {'url': ...} item into (domain, origin, canonical_url).

    Supports:
      - https://www.oneusefulthing.org
      - https://blog.bytebytego.com/p/some-article -> origin https://blog.bytebytego.com
      - oneusefulthing.org
      - @handle -> https://handle.substack.com
    """
    if isinstance(raw, dict):
        raw = raw.get("url") or raw.get("publicationUrl") or ""
    cleaned = str(raw or "").strip()
    if not cleaned:
        return "", "", ""
    if cleaned.startswith("@"):
        handle = re.sub(r"[^a-zA-Z0-9\-]", "", cleaned[1:]).lower()
        if not handle:
            return "", "", ""
        cleaned = f"https://{handle}.substack.com"
    if not re.match(r"^https?://", cleaned, re.IGNORECASE):
        cleaned = "https://" + cleaned
    parsed = urllib.parse.urlsplit(cleaned)
    scheme = (parsed.scheme or "https").lower()
    netloc = parsed.netloc.lower()
    if not netloc:
        return "", "", ""
    origin = f"{scheme}://{netloc}"
    host = netloc.split(":")[0]
    domain = host[4:] if host.startswith("www.") else host
    return domain, origin, origin


def _decode_body(raw: bytes, headers: Dict[str, str]) -> str:
    enc = headers.get("content-encoding", "").lower()
    data = raw
    try:
        if "gzip" in enc:
            data = gzip.decompress(raw)
        elif "deflate" in enc:
            data = zlib.decompress(raw)
    except Exception:  # noqa: BLE001
        data = raw
    ct = headers.get("content-type", "")
    m = re.search(r"charset=([A-Za-z0-9_\-]+)", ct, re.IGNORECASE)
    charset = m.group(1) if m else "utf-8"
    try:
        return data.decode(charset, errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def _make_httpx_client(timeout_secs: int) -> Any:
    try:
        return httpx.Client(http2=True, follow_redirects=True, timeout=float(timeout_secs))
    except Exception:  # noqa: BLE001
        return httpx.Client(follow_redirects=True, timeout=float(timeout_secs))


def default_http_fetch(url: str, timeout_secs: int = 15, user_agent: str = DEFAULT_USER_AGENT) -> HttpResp:
    headers = {
        "User-Agent": user_agent,
        "Accept": "application/json, */*",
        "Accept-Encoding": "gzip, deflate",
    }
    last_resp: Optional[HttpResp] = None
    for attempt in range(3):
        t0 = time.perf_counter()
        if httpx is not None:
            try:
                with _make_httpx_client(timeout_secs) as client:
                    r = client.get(url, headers=headers)
                ttfb_ms = int(round((time.perf_counter() - t0) * 1000))
                hdrs = {k.lower(): v for k, v in r.headers.items()}
                last_resp = HttpResp(
                    url=url,
                    final_url=str(r.url),
                    status=int(r.status_code),
                    headers=hdrs,
                    text=r.text,
                    ttfb_ms=ttfb_ms,
                    error=None if r.status_code < 400 else f"HTTP {r.status_code}",
                )
            except Exception as exc:  # noqa: BLE001
                ttfb_ms = int(round((time.perf_counter() - t0) * 1000))
                return HttpResp(url=url, final_url=url, status=0, headers={}, text="", ttfb_ms=ttfb_ms, error=f"{type(exc).__name__}: {exc}")
        else:
            req = urllib.request.Request(url, headers=headers, method="GET")
            ctx = ssl.create_default_context()
            try:
                with urllib.request.urlopen(req, timeout=float(timeout_secs), context=ctx) as resp:
                    raw = resp.read(10_000_000)
                    ttfb_ms = int(round((time.perf_counter() - t0) * 1000))
                    hdrs = {k.lower(): v for k, v in resp.headers.items()}
                    last_resp = HttpResp(
                        url=url,
                        final_url=resp.geturl(),
                        status=int(getattr(resp, "status", 200)),
                        headers=hdrs,
                        text=_decode_body(raw, hdrs),
                        ttfb_ms=ttfb_ms,
                        error=None,
                    )
            except urllib.error.HTTPError as exc:
                ttfb_ms = int(round((time.perf_counter() - t0) * 1000))
                hdrs = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
                last_resp = HttpResp(url=url, final_url=exc.geturl() or url, status=int(exc.code), headers=hdrs, text="", ttfb_ms=ttfb_ms, error=f"HTTP {exc.code}: {exc.reason}")
            except Exception as exc:  # noqa: BLE001
                ttfb_ms = int(round((time.perf_counter() - t0) * 1000))
                return HttpResp(url=url, final_url=url, status=0, headers={}, text="", ttfb_ms=ttfb_ms, error=f"{type(exc).__name__}: {exc}")

        if last_resp.status in (429, 503) and attempt < 2:
            retry_after = last_resp.headers.get("retry-after", "")
            try:
                wait_s = min(5.0, max(1.0, float(retry_after)))
            except ValueError:
                wait_s = 1.5 * (attempt + 1)
            time.sleep(wait_s)
            continue
        return last_resp

    return last_resp or HttpResp(url=url, final_url=url, status=0, headers={}, text="", ttfb_ms=0, error="Request failed")


def _parse_json_safe(text: str) -> Optional[Any]:
    if not text or not text.strip():
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Pure-Python Stdlib HTML -> Clean Markdown & Plain Text Converter
# ---------------------------------------------------------------------------

_SKIP_TAGS = {"script", "style", "noscript", "svg", "iframe", "button", "form", "input", "select", "textarea"}
_SKIP_CLASS_PATTERNS = re.compile(
    r"(subscription-widget|subscribe-widget|button-wrapper|captioned-button-wrap|pencraft-button|share-dialog|image-link-expand)",
    re.IGNORECASE,
)


class _SubstackHtmlConverter(HTMLParser):
    """Converts Substack body_html into clean RAG-ready Markdown and plain text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.md_parts: List[str] = []
        self.txt_parts: List[str] = []
        self._skip_depth = 0
        self._in_pre = False
        self._in_code = False
        self._in_blockquote = False
        self._list_stack: List[Tuple[str, int]] = []
        self._link_stack: List[Tuple[str, List[str]]] = []

    def _emit_md(self, s: str) -> None:
        if self._link_stack:
            self._link_stack[-1][1].append(s)
        else:
            self.md_parts.append(s)

    def _emit_txt(self, s: str) -> None:
        self.txt_parts.append(s)

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        cls = attr_map.get("class", "")

        if self._skip_depth > 0:
            self._skip_depth += 1
            return
        if t in _SKIP_TAGS or (cls and _SKIP_CLASS_PATTERNS.search(cls)):
            self._skip_depth = 1
            return

        if t in ("h1", "h2", "h3", "h4", "h5", "h6"):
            level = int(t[1])
            self._emit_md(f"\n\n{'#' * level} ")
            self._emit_txt("\n\n")
        elif t == "p":
            prefix = "\n\n> " if self._in_blockquote else "\n\n"
            self._emit_md(prefix)
            self._emit_txt("\n\n")
        elif t == "br":
            self._emit_md("\n")
            self._emit_txt("\n")
        elif t == "hr":
            self._emit_md("\n\n---\n\n")
            self._emit_txt("\n\n")
        elif t == "blockquote":
            self._in_blockquote = True
            self._emit_md("\n\n")
            self._emit_txt("\n\n")
        elif t == "ul":
            self._list_stack.append(("ul", 0))
            self._emit_md("\n")
        elif t == "ol":
            self._list_stack.append(("ol", 0))
            self._emit_md("\n")
        elif t == "li":
            indent = "  " * max(len(self._list_stack) - 1, 0)
            if self._list_stack and self._list_stack[-1][0] == "ol":
                kind, idx = self._list_stack[-1]
                self._list_stack[-1] = (kind, idx + 1)
                bullet = f"{idx + 1}. "
            else:
                bullet = "- "
            self._emit_md(f"\n{indent}{bullet}")
            self._emit_txt("\n- ")
        elif t in ("strong", "b"):
            self._emit_md("**")
        elif t in ("em", "i"):
            self._emit_md("*")
        elif t == "pre":
            self._in_pre = True
            self._emit_md("\n\n```\n")
            self._emit_txt("\n\n")
        elif t == "code":
            self._in_code = True
            if not self._in_pre:
                self._emit_md("`")
        elif t == "a":
            href = attr_map.get("href", "").strip()
            self._link_stack.append((href, []))
        elif t == "img":
            src = attr_map.get("src", "").strip()
            alt = attr_map.get("alt", "").strip()
            if src and not src.startswith("data:") and "pixel" not in src.lower():
                self._emit_md(f"\n\n![{alt}]({src})\n\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if self._skip_depth > 0:
            self._skip_depth -= 1
            return

        if t in ("h1", "h2", "h3", "h4", "h5", "h6", "p"):
            self._emit_md("\n\n")
            self._emit_txt("\n\n")
        elif t == "blockquote":
            self._in_blockquote = False
            self._emit_md("\n\n")
            self._emit_txt("\n\n")
        elif t in ("ul", "ol"):
            if self._list_stack:
                self._list_stack.pop()
            self._emit_md("\n\n")
            self._emit_txt("\n")
        elif t in ("strong", "b"):
            self._emit_md("**")
        elif t in ("em", "i"):
            self._emit_md("*")
        elif t == "pre":
            self._in_pre = False
            self._emit_md("\n```\n\n")
            self._emit_txt("\n\n")
        elif t == "code":
            if not self._in_pre:
                self._emit_md("`")
            self._in_code = False
        elif t == "a":
            if self._link_stack:
                href, buf = self._link_stack.pop()
                label = "".join(buf).strip()
                if label and href and href.startswith(("http://", "https://")) and label != href:
                    self._emit_md(f"[{label}]({href})")
                elif label:
                    self._emit_md(label)
                elif href and href.startswith(("http://", "https://")):
                    self._emit_md(href)

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0 or not data:
            return
        if self._in_pre:
            self._emit_md(data)
            self._emit_txt(data)
            return
        cleaned = re.sub(r"[ \t\r\n]+", " ", data)
        self._emit_md(cleaned)
        self._emit_txt(cleaned)


def html_to_markdown_and_text(raw_html: Optional[str]) -> Tuple[str, str]:
    """Convert raw Substack HTML into (bodyMarkdown, bodyText)."""
    if not raw_html or not raw_html.strip():
        return "", ""
    parser = _SubstackHtmlConverter()
    try:
        parser.feed(raw_html)
        parser.close()
    except Exception:  # noqa: BLE001
        plain = re.sub(r"<[^>]+>", " ", html_lib.unescape(raw_html))
        plain = re.sub(r"\s+", " ", plain).strip()
        return plain, plain

    md = "".join(parser.md_parts)
    md = re.sub(r"[ \t]+\n", "\n", md)
    md = re.sub(r"\n[ \t]+", "\n", md)
    md = re.sub(r"\n{3,}", "\n\n", md)
    md = re.sub(r"\*\*[ \t]+\*\*", "", md)
    md = md.strip()

    txt = "".join(parser.txt_parts)
    txt = re.sub(r"[ \t]+\n", "\n", txt)
    txt = re.sub(r"\n[ \t]+", "\n", txt)
    txt = re.sub(r"\n{3,}", "\n\n", txt)
    txt = txt.strip()
    return md, txt


# ---------------------------------------------------------------------------
# Date Parsing, Sitemap Parsing, RSS Parsing & Post Normalization
# ---------------------------------------------------------------------------

def parse_datetime_utc(raw: Optional[str]) -> Optional[datetime.datetime]:
    if not raw or not isinstance(raw, str):
        return None
    val = raw.strip()
    if not val:
        return None
    try:
        iso_val = val.replace("Z", "+00:00")
        dt = datetime.datetime.fromisoformat(iso_val)
        return dt if dt.tzinfo else dt.replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        pass
    try:
        dt = email.utils.parsedate_to_datetime(val)
        return dt if dt.tzinfo else dt.replace(tzinfo=datetime.timezone.utc)
    except Exception:  # noqa: BLE001
        return None


def to_iso_utc(raw: Optional[str]) -> Optional[str]:
    dt = parse_datetime_utc(raw)
    if not dt:
        return raw if isinstance(raw, str) and raw.strip() else None
    return dt.astimezone(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def extract_sitemap_post_slugs(sitemap_xml: str) -> List[str]:
    """Extract unique Substack /p/<slug> slugs from /sitemap.xml in document order."""
    if not sitemap_xml:
        return []
    slugs: List[str] = []
    seen = set()
    for url in re.findall(r"<loc>\s*(https?://[^<\s]+)\s*</loc>", sitemap_xml, re.IGNORECASE):
        m = re.search(r"/p/([a-zA-Z0-9\-_]+?)(?:/|$|\?)", url)
        if m:
            slug = m.group(1)
            if slug not in seen:
                seen.add(slug)
                slugs.append(slug)
    return slugs


def _is_substack_post_dict(obj: Any) -> bool:
    if not isinstance(obj, dict):
        return False
    markers = ("slug", "post_date", "audience", "publication_id", "canonical_url", "reaction_count", "wordcount")
    hits = sum(1 for k in markers if k in obj)
    return hits >= 3


def _extract_authors_from_api_post(post: Dict[str, Any]) -> List[str]:
    authors: List[str] = []
    for byline in post.get("publishedBylines") or []:
        if isinstance(byline, dict):
            name = (byline.get("name") or "").strip()
            if name and name not in authors:
                authors.append(name)
    return authors


def _extract_tags_from_api_post(post: Dict[str, Any]) -> List[str]:
    tags: List[str] = []
    for tag in post.get("postTags") or []:
        if isinstance(tag, dict):
            name = (tag.get("name") or tag.get("slug") or "").strip()
        else:
            name = str(tag).strip()
        if name and name not in tags:
            tags.append(name)
    return tags


def _infer_publication_name(posts: List[Dict[str, Any]], domain: str, fallback_name: Optional[str] = None) -> str:
    if fallback_name and fallback_name.strip():
        return fallback_name.strip()
    for p in posts:
        if isinstance(p, dict):
            pub = p.get("publication")
            if isinstance(pub, dict) and pub.get("name"):
                return str(pub["name"]).strip()
            for b in p.get("publishedBylines") or []:
                if isinstance(b, dict):
                    for pu in b.get("publicationUsers") or []:
                        if isinstance(pu, dict) and isinstance(pu.get("publication"), dict):
                            nm = pu["publication"].get("name")
                            if nm:
                                return str(nm).strip()
    base = domain.split(".")[0].replace("-", " ").replace("_", " ").strip()
    return base.title() if base else domain


def normalize_api_post(
    raw_post: Dict[str, Any],
    *,
    publication_domain: str,
    publication_url: str,
    publication_name: str,
    include_body_content: bool = True,
    include_raw_html: bool = False,
    source_endpoint: str = "api_v1_posts",
) -> Dict[str, Any]:
    slug = str(raw_post.get("slug") or "").strip()
    canonical = (raw_post.get("canonical_url") or "").strip()
    if not canonical and slug:
        canonical = f"{publication_url}/p/{slug}"

    audience = str(raw_post.get("audience") or "everyone").strip()
    is_paywalled = audience not in ("everyone", "free", "")

    raw_html = raw_post.get("body_html") or ""
    truncated = (raw_post.get("truncated_body_text") or "").strip()
    body_md, body_txt = html_to_markdown_and_text(raw_html) if (include_body_content and raw_html) else ("", "")
    if include_body_content and not body_txt and truncated:
        body_txt = truncated
        body_md = truncated

    word_count = raw_post.get("wordcount")
    if not isinstance(word_count, (int, float)) or word_count <= 0:
        word_count = len(body_txt.split()) if body_txt else (len(truncated.split()) if truncated else 0)
    word_count = int(word_count)
    est_tokens = int(round(len(body_txt) / 4)) if body_txt else int(round(word_count * 1.33))

    reactions = int(raw_post.get("reaction_count") or 0)
    comments = int(raw_post.get("comment_count") or 0)
    restacks = int(raw_post.get("restacks") or 0)
    podcast_url = raw_post.get("podcast_url") or None

    item: Dict[str, Any] = {
        "recordType": "post",
        "isSubstack": True,
        "publicationDomain": publication_domain,
        "publicationUrl": publication_url,
        "publicationName": publication_name,
        "postId": raw_post.get("id"),
        "slug": slug or None,
        "title": (raw_post.get("title") or "").strip() or None,
        "subtitle": (raw_post.get("subtitle") or "").strip() or None,
        "postDate": to_iso_utc(raw_post.get("post_date")),
        "audience": audience,
        "isPaywalled": is_paywalled,
        "wordCount": word_count,
        "estimatedTokens": est_tokens,
        "reactionsCount": reactions,
        "commentCount": comments,
        "restacksCount": restacks,
        "authors": _extract_authors_from_api_post(raw_post),
        "tags": _extract_tags_from_api_post(raw_post),
        "hasPodcastAudio": bool(podcast_url),
        "podcastUrl": podcast_url,
        "url": canonical or None,
        "sourceEndpoint": source_endpoint,
        "scrapedAt": utc_now_iso(),
    }
    if include_body_content:
        item["bodyMarkdown"] = body_md
        item["bodyText"] = body_txt
    if include_raw_html:
        item["bodyHtml"] = raw_html
    return item


def is_substack_rss(xml_text: str) -> bool:
    if not xml_text:
        return False
    low = xml_text.lower()
    if "<generator>substack</generator>" in low:
        return True
    if "substackcdn.com" in low or "substack.com/" in low or "substack-post-media" in low:
        return True
    return False


def parse_substack_rss(
    xml_text: str,
    *,
    publication_domain: str,
    publication_url: str,
    include_body_content: bool = True,
    include_raw_html: bool = False,
) -> Tuple[Optional[str], List[Dict[str, Any]]]:
    """Parse Substack RSS /feed XML into (publication_name, normalized_posts)."""
    if not xml_text or not is_substack_rss(xml_text):
        return None, []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return None, []

    channel = root.find("channel")
    if channel is None:
        return None, []

    pub_name = (channel.findtext("title") or "").strip() or _infer_publication_name([], publication_domain)
    posts: List[Dict[str, Any]] = []

    content_ns = "{http://purl.org/rss/1.0/modules/content/}encoded"
    dc_creator = "{http://purl.org/dc/elements/1.1/}creator"

    for item_el in channel.findall("item"):
        title = (item_el.findtext("title") or "").strip()
        subtitle = (item_el.findtext("description") or "").strip()
        link = (item_el.findtext("link") or "").strip()
        pub_date = to_iso_utc(item_el.findtext("pubDate"))
        creator = (item_el.findtext(dc_creator) or "").strip()
        raw_html = item_el.findtext(content_ns) or subtitle or ""

        m_slug = re.search(r"/p/([a-zA-Z0-9\-_]+)", link)
        slug = m_slug.group(1) if m_slug else None

        enclosure = item_el.find("enclosure")
        podcast_url = None
        if enclosure is not None:
            enc_type = (enclosure.attrib.get("type") or "").lower()
            if "audio" in enc_type:
                podcast_url = enclosure.attrib.get("url")

        body_md, body_txt = html_to_markdown_and_text(raw_html) if include_body_content else ("", "")
        plain_for_count = body_txt if body_txt else html_to_markdown_and_text(raw_html)[1]
        word_count = len(plain_for_count.split()) if plain_for_count else 0
        est_tokens = int(round(len(plain_for_count) / 4)) if plain_for_count else 0

        rec: Dict[str, Any] = {
            "recordType": "post",
            "isSubstack": True,
            "publicationDomain": publication_domain,
            "publicationUrl": publication_url,
            "publicationName": pub_name,
            "postId": None,
            "slug": slug,
            "title": title or None,
            "subtitle": subtitle or None,
            "postDate": pub_date,
            "audience": "unknown",
            "isPaywalled": False,
            "wordCount": word_count,
            "estimatedTokens": est_tokens,
            "reactionsCount": 0,
            "commentCount": 0,
            "restacksCount": 0,
            "authors": [creator] if creator else [],
            "tags": [],
            "hasPodcastAudio": bool(podcast_url),
            "podcastUrl": podcast_url,
            "url": link or None,
            "sourceEndpoint": "rss_feed",
            "scrapedAt": utc_now_iso(),
        }
        if include_body_content:
            rec["bodyMarkdown"] = body_md
            rec["bodyText"] = body_txt
        if include_raw_html:
            rec["bodyHtml"] = raw_html
        posts.append(rec)

    return pub_name, posts


# ---------------------------------------------------------------------------
# Filtering & Publication KPI Aggregation
# ---------------------------------------------------------------------------

def _matches_keywords(post: Dict[str, Any], keywords: List[str]) -> bool:
    if not keywords:
        return True
    haystack = " ".join([
        str(post.get("title") or ""),
        str(post.get("subtitle") or ""),
        " ".join(post.get("tags") or []),
    ]).lower()
    return any(kw in haystack for kw in keywords)


def compute_publication_kpis(posts: List[Dict[str, Any]]) -> Dict[str, Any]:
    total = len(posts)
    if total == 0:
        return {
            "totalPostsFetched": 0,
            "freePostsCount": 0,
            "paywalledPostsCount": 0,
            "freeRatioPct": 0.0,
            "paywalledRatioPct": 0.0,
            "avgWordCount": 0.0,
            "medianWordCount": 0.0,
            "avgReactionsCount": 0.0,
            "maxReactionsCount": 0,
            "totalReactionsCount": 0,
            "avgCommentCount": 0.0,
            "avgRestacksCount": 0.0,
            "avgPublishingCadenceDays": None,
            "topAuthors": [],
            "topTags": [],
        }

    paywalled = sum(1 for p in posts if p.get("isPaywalled") is True)
    free_cnt = total - paywalled
    words = [int(p.get("wordCount") or 0) for p in posts if int(p.get("wordCount") or 0) > 0]
    reactions = [int(p.get("reactionsCount") or 0) for p in posts]
    comments = [int(p.get("commentCount") or 0) for p in posts]
    restacks = [int(p.get("restacksCount") or 0) for p in posts]

    dates = sorted(
        [dt for p in posts if (dt := parse_datetime_utc(p.get("postDate"))) is not None],
        reverse=True,
    )
    cadence_days: Optional[float] = None
    if len(dates) >= 2:
        deltas = [(dates[i] - dates[i + 1]).total_seconds() / 86400.0 for i in range(len(dates) - 1)]
        pos_deltas = [d for d in deltas if d >= 0]
        if pos_deltas:
            cadence_days = round(statistics.mean(pos_deltas), 2)

    author_counts = collections.Counter(a for p in posts for a in (p.get("authors") or []) if a)
    tag_counts = collections.Counter(t for p in posts for t in (p.get("tags") or []) if t)

    return {
        "totalPostsFetched": total,
        "freePostsCount": free_cnt,
        "paywalledPostsCount": paywalled,
        "freeRatioPct": round(free_cnt / total * 100.0, 1),
        "paywalledRatioPct": round(paywalled / total * 100.0, 1),
        "avgWordCount": round(statistics.mean(words), 1) if words else 0.0,
        "medianWordCount": round(statistics.median(words), 1) if words else 0.0,
        "avgReactionsCount": round(statistics.mean(reactions), 1),
        "maxReactionsCount": max(reactions),
        "totalReactionsCount": sum(reactions),
        "avgCommentCount": round(statistics.mean(comments), 1),
        "avgRestacksCount": round(statistics.mean(restacks), 1),
        "avgPublishingCadenceDays": cadence_days,
        "topAuthors": [a for a, _ in author_counts.most_common(5)],
        "topTags": [t for t, _ in tag_counts.most_common(10)],
    }


# ---------------------------------------------------------------------------
# Main Publication Analyzer Pipeline
# ---------------------------------------------------------------------------

def analyze_substack_publication(
    raw_url: Any,
    *,
    max_posts: int = 10,
    include_body_content: bool = True,
    include_raw_html: bool = False,
    free_posts_only: bool = False,
    keyword_filter: str = "",
    timeout_secs: int = 15,
    fetch_fn: HttpFetchFn = default_http_fetch,
    page_delay_secs: float = 0.25,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Analyze a single Substack publication and return (summary_record, post_records).

    Returns isSubstack=False and empty posts list when target is not a public Substack
    publication so the caller charges $0.
    """
    domain, origin, pub_url = normalize_publication_url(raw_url)
    if not origin:
        return (
            {
                "recordType": "publication_summary",
                "isSubstack": False,
                "publicationDomain": "",
                "publicationUrl": str(raw_url or ""),
                "publicationName": None,
                "title": "[Error] Invalid publication URL",
                "postDate": None,
                "audience": None,
                "wordCount": 0,
                "reactionsCount": 0,
                "commentCount": 0,
                "restacksCount": 0,
                "url": str(raw_url or ""),
                "error": "Invalid or empty publication URL (charged $0)",
                "publicationKpis": compute_publication_kpis([]),
                "scrapedAt": utc_now_iso(),
            },
            [],
        )

    max_posts = max(1, min(int(max_posts or 10), 200))
    keywords = [k.strip().lower() for k in (keyword_filter or "").split(",") if k.strip()]

    # Stage 1: Official public JSON API — NEVER pass offset= or limit>25!
    api_url = f"{origin}/api/v1/posts?limit={MAX_SINGLE_CALL_LIMIT}"
    resp = fetch_fn(api_url, timeout_secs, DEFAULT_USER_AGENT)

    raw_posts: List[Dict[str, Any]] = []
    source_mode = "api_v1"
    pub_name_hint: Optional[str] = None
    is_substack = False

    if resp.status == 200 and resp.text:
        parsed = _parse_json_safe(resp.text)
        candidates: List[Any] = []
        if isinstance(parsed, dict) and isinstance(parsed.get("posts"), list):
            candidates = parsed["posts"]
        elif isinstance(parsed, list):
            candidates = parsed
        valid_posts = [p for p in candidates if _is_substack_post_dict(p)]
        if valid_posts:
            is_substack = True
            raw_posts = valid_posts

    # Stage 2: RSS /feed fallback if /api/v1/posts failed or wasn't Substack JSON
    rss_posts: List[Dict[str, Any]] = []
    if not is_substack:
        rss_resp = fetch_fn(f"{origin}/feed", timeout_secs, DEFAULT_USER_AGENT)
        if rss_resp.status == 200 and rss_resp.text and is_substack_rss(rss_resp.text):
            pub_name_hint, rss_posts = parse_substack_rss(
                rss_resp.text,
                publication_domain=domain,
                publication_url=pub_url,
                include_body_content=include_body_content,
                include_raw_html=include_raw_html,
            )
            if rss_posts or pub_name_hint:
                is_substack = True
                source_mode = "rss_feed"

    if not is_substack:
        err_msg = f"Target domain '{domain}' is not a public Substack publication (API HTTP {resp.status}; charged $0)"
        return (
            {
                "recordType": "publication_summary",
                "isSubstack": False,
                "publicationDomain": domain,
                "publicationUrl": pub_url,
                "publicationName": None,
                "title": f"[Not Substack] {domain}",
                "postDate": None,
                "audience": None,
                "wordCount": 0,
                "reactionsCount": 0,
                "commentCount": 0,
                "restacksCount": 0,
                "url": pub_url,
                "error": err_msg,
                "publicationKpis": compute_publication_kpis([]),
                "scrapedAt": utc_now_iso(),
            },
            [],
        )

    # Normalize initial batch
    if source_mode == "api_v1":
        pub_name = _infer_publication_name(raw_posts, domain, fallback_name=pub_name_hint)
        all_normalized: List[Dict[str, Any]] = [
            normalize_api_post(
                rp,
                publication_domain=domain,
                publication_url=pub_url,
                publication_name=pub_name,
                include_body_content=include_body_content,
                include_raw_html=include_raw_html,
                source_endpoint="api_v1_posts",
            )
            for rp in raw_posts
        ]
        seen_slugs = {p["slug"] for p in all_normalized if p.get("slug")}

        # Stage 3: Deep historical pagination (>25 posts) via /sitemap.xml -> /api/v1/posts/{slug}
        filtered_so_far = [
            p for p in all_normalized
            if (not free_posts_only or not p.get("isPaywalled")) and _matches_keywords(p, keywords)
        ]
        if len(filtered_so_far) < max_posts and (max_posts > MAX_SINGLE_CALL_LIMIT or free_posts_only or keywords):
            extra_slugs: List[str] = []
            sm_resp = fetch_fn(f"{origin}/sitemap.xml", timeout_secs, DEFAULT_USER_AGENT)
            if sm_resp.status == 200 and sm_resp.text:
                extra_slugs = [s for s in extract_sitemap_post_slugs(sm_resp.text) if s not in seen_slugs]

            # Fallback chain via previous_post_slug if sitemap was unavailable
            prev_slug = raw_posts[-1].get("previous_post_slug") if raw_posts else None
            if not extra_slugs and isinstance(prev_slug, str) and prev_slug and prev_slug not in seen_slugs:
                extra_slugs.append(prev_slug)

            # Cap extra single-slug fetches cleanly to avoid runaway requests
            max_extra_fetches = min(len(extra_slugs), max(max_posts - len(filtered_so_far), 0) + 15)
            idx = 0
            while len(filtered_so_far) < max_posts and idx < max_extra_fetches:
                slug = extra_slugs[idx]
                idx += 1
                if slug in seen_slugs:
                    continue
                seen_slugs.add(slug)
                if page_delay_secs > 0:
                    time.sleep(page_delay_secs)
                slug_resp = fetch_fn(f"{origin}/api/v1/posts/{urllib.parse.quote(slug)}", timeout_secs, DEFAULT_USER_AGENT)
                if slug_resp.status != 200 or not slug_resp.text:
                    continue
                slug_obj = _parse_json_safe(slug_resp.text)
                if not _is_substack_post_dict(slug_obj):
                    continue
                norm = normalize_api_post(
                    slug_obj,
                    publication_domain=domain,
                    publication_url=pub_url,
                    publication_name=pub_name,
                    include_body_content=include_body_content,
                    include_raw_html=include_raw_html,
                    source_endpoint="api_v1_post_slug",
                )
                all_normalized.append(norm)
                if (not free_posts_only or not norm.get("isPaywalled")) and _matches_keywords(norm, keywords):
                    filtered_so_far.append(norm)
                # Append next chained slug if we are using chain fallback
                nxt = slug_obj.get("previous_post_slug")
                if idx >= len(extra_slugs) and isinstance(nxt, str) and nxt and nxt not in seen_slugs and len(extra_slugs) < max_posts:
                    extra_slugs.append(nxt)
                    max_extra_fetches = min(len(extra_slugs), max_posts + 15)

        final_posts = filtered_so_far[:max_posts]
    else:
        pub_name = pub_name_hint or _infer_publication_name([], domain)
        final_posts = [
            p for p in rss_posts
            if (not free_posts_only or not p.get("isPaywalled")) and _matches_keywords(p, keywords)
        ][:max_posts]

    kpis = compute_publication_kpis(final_posts)
    latest_date = final_posts[0].get("postDate") if final_posts else None
    audience_summary = (
        f"{kpis['freeRatioPct']}% free / {kpis['paywalledRatioPct']}% paid"
        if final_posts
        else "none"
    )

    summary_record: Dict[str, Any] = {
        "recordType": "publication_summary",
        "isSubstack": True,
        "publicationDomain": domain,
        "publicationUrl": pub_url,
        "publicationName": pub_name,
        "title": f"[Summary] {pub_name} ({len(final_posts)} posts)",
        "postDate": latest_date,
        "audience": audience_summary,
        "wordCount": kpis["avgWordCount"],
        "reactionsCount": kpis["avgReactionsCount"],
        "commentCount": kpis["avgCommentCount"],
        "restacksCount": kpis["avgRestacksCount"],
        "url": pub_url,
        "sourceMode": source_mode,
        "publicationKpis": kpis,
        "recommendedNextSteps": RECOMMENDED_NEXT_STEPS,
        "scrapedAt": utc_now_iso(),
    }
    return summary_record, final_posts
