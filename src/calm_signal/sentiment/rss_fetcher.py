"""Balanced, XSS-sanitized RSS market, world policy & tech/auto news ingestion."""

from __future__ import annotations

import hashlib
import html
import logging
import re
from datetime import timezone
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlparse

import feedparser
import nh3
import requests

from calm_signal.settings import utc_now_iso

logger = logging.getLogger(__name__)

CLICKBAIT_RE = re.compile(
    r"\b(multibagger|skyrocket|rocket stocks|bumper listing|instant crorepati|guaranteed return|best deals|promo code|save \$\d+)\b",
    flags=re.IGNORECASE,
)


def sanitize_plain_text(raw: str, max_len: int = 280) -> str:
    """Strip all HTML/script tags safely via nh3, decode entities, and collapse whitespace."""
    if not raw:
        return ""
    cleaned = nh3.clean(str(raw), tags=set())
    unescaped = html.unescape(cleaned)
    collapsed = re.sub(r"\s+", " ", unescaped).strip()
    if len(collapsed) > max_len:
        collapsed = collapsed[: max_len - 1].rstrip() + "…"
    return collapsed


def is_valid_https_url(url: str) -> bool:
    """Verify strict HTTPS scheme with valid hostname."""
    try:
        parsed = urlparse(str(url).strip())
        return parsed.scheme == "https" and bool(parsed.netloc)
    except Exception:
        return False


def _compile_keyword_pattern(words: list[str]) -> re.Pattern[str] | None:
    cleaned = [w.strip() for w in words if w.strip()]
    if not cleaned:
        return None
    return re.compile(r"\b(?:" + "|".join(re.escape(w) for w in cleaned) + r")\b", flags=re.IGNORECASE)


def _parse_pub_utc(entry: dict[str, Any]) -> str:
    for key in ("published", "updated"):
        raw = entry.get(key)
        if raw:
            try:
                dt = parsedate_to_datetime(str(raw))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            except Exception:
                pass
    return utc_now_iso()


def _round_robin_pick(buckets: list[list[dict[str, Any]]], cap: int) -> list[dict[str, Any]]:
    """Select up to `cap` items rotating fairly across non-empty feed queues."""
    picked: list[dict[str, Any]] = []
    idx = 0
    while len(picked) < cap:
        added_this_round = False
        for q in buckets:
            if idx < len(q):
                picked.append(q[idx])
                added_this_round = True
                if len(picked) >= cap:
                    break
        if not added_this_round:
            break
        idx += 1
    return picked


def fetch_balanced_news(
    feeds_cfg: dict[str, Any],
    session: requests.Session | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Fetch balanced RSS items across regulatory, India MF, world/India, macro, and tech/auto feeds."""
    sess = session or requests.Session()
    max_total = int(feeds_cfg.get("max_items_total", 22))
    max_per_feed = int(feeds_cfg.get("max_per_feed", 2))
    caps: dict[str, int] = dict(feeds_cfg.get("category_caps", {}))
    default_kws = list(feeds_cfg.get("relevance_keywords", []))
    cat_kw_cfg: dict[str, list[str]] = feeds_cfg.get("category_keywords", {})
    feeds = feeds_cfg.get("feeds", [])

    configured_feed_cats = list(dict.fromkeys(
        str(f.get("category", "indian_business_mf"))
        for f in feeds
        if int(caps.get(str(f.get("category", "indian_business_mf")), 4)) > 0
    ))
    expected_categories = configured_feed_cats or [c for c, cap in caps.items() if int(cap) > 0]

    per_cat_queues: dict[str, list[list[dict[str, Any]]]] = {cat: [] for cat in caps}
    failed_feeds: list[str] = []
    seen_titles: set[str] = set()

    for feed_spec in feeds:
        cat = str(feed_spec.get("category", "indian_business_mf"))
        url = str(feed_spec.get("url", ""))
        feed_id = str(feed_spec.get("id") or url)
        if not is_valid_https_url(url):
            failed_feeds.append(feed_id)
            continue

        try:
            resp = sess.get(
                url,
                timeout=(5, 10),
                headers={
                    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
                    "Accept": "application/rss+xml, application/xml, text/xml, */*",
                },
            )
            resp.raise_for_status()
            parsed = feedparser.parse(resp.content)
        except Exception as exc:
            logger.warning("RSS fetch failed for %s: %s", feed_id, exc)
            failed_feeds.append(feed_id)
            continue

        if not getattr(parsed, "entries", None):
            logger.warning("RSS feed %s returned no entries", feed_id)
            failed_feeds.append(feed_id)
            continue

        kw_list = cat_kw_cfg.get(cat, default_kws)
        kw_re = None if cat == "official_regulatory" else _compile_keyword_pattern(kw_list)
        feed_items: list[dict[str, Any]] = []

        for entry in parsed.entries[:12]:
            if len(feed_items) >= max_per_feed:
                break
            title = sanitize_plain_text(entry.get("title", ""), max_len=140)
            link = str(entry.get("link", "")).strip()
            if not title or not is_valid_https_url(link):
                continue
            if CLICKBAIT_RE.search(title):
                continue
            norm_t = title.lower()
            if norm_t in seen_titles:
                continue

            summary = sanitize_plain_text(entry.get("summary") or entry.get("description") or title, max_len=240)
            if kw_re is not None and not kw_re.search(f"{title} {summary}"):
                continue

            seen_titles.add(norm_t)
            item_id = hashlib.sha256(f"{feed_spec.get('id')}|{link}".encode("utf-8")).hexdigest()[:12]
            feed_items.append({
                "id": f"news_{item_id}",
                "category": cat,
                "source": str(feed_spec.get("name", "RSS")),
                "title": title,
                "summary": summary,
                "url": link,
                "published_utc": _parse_pub_utc(entry),
            })

        if feed_items:
            per_cat_queues.setdefault(cat, []).append(feed_items)

    collected: list[dict[str, Any]] = []
    pre_slice_counts: dict[str, int] = {c: 0 for c in expected_categories}
    for cat, queues in per_cat_queues.items():
        cap = int(caps.get(cat, 4))
        picked = _round_robin_pick(queues, cap)
        collected.extend(picked)
        if picked:
            pre_slice_counts[cat] = pre_slice_counts.get(cat, 0) + len(picked)

    collected.sort(key=lambda x: x["published_utc"], reverse=True)
    if max_total <= 0:
        collected = []
    elif len(collected) > max_total:
        non_empty_cats = [c for c in expected_categories if pre_slice_counts.get(c, 0) > 0]
        if max_total >= len(non_empty_cats) > 0:
            seeded: list[dict[str, Any]] = []
            seeded_ids: set[str] = set()
            for c in non_empty_cats:
                for item in collected:
                    if item["category"] == c and item["id"] not in seeded_ids:
                        seeded.append(item)
                        seeded_ids.add(item["id"])
                        break
            rest = [item for item in collected if item["id"] not in seeded_ids]
            collected = seeded + rest[: max_total - len(seeded)]
            collected.sort(key=lambda x: x["published_utc"], reverse=True)
        else:
            collected = collected[:max_total]

    final_counts = {cat: 0 for cat in caps}
    for item in collected:
        final_counts[item["category"]] = final_counts.get(item["category"], 0) + 1

    categories_missing = [c for c in expected_categories if final_counts.get(c, 0) == 0]
    target_min = min(max_total, sum(int(caps.get(c, 4)) for c in expected_categories)) if max_total > 0 else 0
    failed_set = set(failed_feeds)
    categories_with_failures = {
        str(f.get("category", "indian_business_mf"))
        for f in feeds
        if str(f.get("id") or f.get("url")) in failed_set
    }
    under_cap_after_failure = any(
        pre_slice_counts.get(c, 0) < int(caps.get(c, 4))
        for c in categories_with_failures
        if c in expected_categories
    )

    if not collected or max_total <= 0:
        rss_health_status = "failed"
    elif categories_missing or len(collected) < target_min or under_cap_after_failure:
        rss_health_status = "degraded"
    else:
        rss_health_status = "healthy"

    payload = {
        "schema_version": "1.0",
        "generated_at_utc": utc_now_iso(),
        "category_counts": final_counts,
        "items": collected,
    }
    status = {
        "provider": "rss",
        "status": rss_health_status,
        "feeds_total": len(feeds),
        "feeds_failed": failed_feeds,
        "items_kept": len(collected),
        "categories_expected": expected_categories,
        "categories_missing": categories_missing,
        "category_counts": final_counts,
    }
    return payload, status
