"""Collector for NAVER API HUB news, Google News RSS, YouTube, Naver Blog, and Public Telegram."""

from __future__ import annotations

import argparse
import hashlib
import html
import os
import re
import sys
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote_plus, urlencode, urlparse, urlunparse

import feedparser
from bs4 import BeautifulSoup
from youtube_transcript_api import YouTubeTranscriptApi

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.utils import (
    DATA_DIR,
    KST,
    SOURCES_PATH,
    get_http_session,
    get_logger,
    load_config,
    load_env,
    now_kst,
    read_json,
    write_json,
)

logger = get_logger("collect_news_sources")

SEEN_NEWS_PATH = DATA_DIR / "seen_news.json"

STAGE_BADGE_MAP = {
    "pre_market": "장전",
    "midday": "장중",
    "regular_close": "본장",
    "after_market": "장후 신규",
    "final_close": "장후 신규",
    "all": "당일",
}


def strip_html(raw: str) -> str:
    """Remove HTML tags and unescape HTML entities cleanly."""
    if not raw:
        return ""
    text = re.sub(r"<[^>]+>", " ", str(raw))
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def canonicalize_url(url: str) -> str:
    """Strip common tracking query parameters to normalize URLs for deduplication."""
    if not url:
        return ""
    try:
        parsed = urlparse(url.strip())
        keep_params = [
            (k, v)
            for k, v in parse_qsl(parsed.query, keep_blank_values=False)
            if not k.lower().startswith("utm_") and k.lower() not in ("oc", "fbclid", "gclid", "n_media")
        ]
        cleaned = parsed._replace(query=urlencode(keep_params), fragment="")
        return urlunparse(cleaned)
    except Exception:
        return url.strip()


def make_dedup_key(url: str = "", title: str = "", explicit_id: str = "") -> str:
    """Build a stable deduplication key for news and subscription source items."""
    if explicit_id:
        return explicit_id
    c_url = canonicalize_url(url)
    if c_url:
        return "url:" + hashlib.sha1(c_url.encode("utf-8")).hexdigest()[:20]
    norm_title = re.sub(r"[^0-9a-zA-Z가-힣]", "", title or "").lower()
    return "title:" + hashlib.sha1(norm_title.encode("utf-8")).hexdigest()[:20]


def normalize_title_fingerprint(title: str) -> str:
    """Normalize headline text to catch syndication duplicates across outlets."""
    clean = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", title or "")
    clean = re.sub(r"[^0-9a-zA-Z가-힣]", "", clean).lower()
    return clean[:28]


def parse_pub_datetime(raw_date: str) -> datetime | None:
    """Parse RFC-2822 or ISO-8601 date strings into KST datetime."""
    if not raw_date:
        return None
    s = raw_date.strip()
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return dt.replace(tzinfo=KST)
        return dt.astimezone(KST)
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(s)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=KST)
        return dt.astimezone(KST)
    except Exception:
        return None


def load_seen_news(path: Path | None = None) -> dict[str, Any]:
    """Load seen_news.json safely."""
    target = path or SEEN_NEWS_PATH
    data = read_json(target, default={"updated_at": "", "items": {}})
    if not isinstance(data, dict) or not isinstance(data.get("items"), dict):
        return {"updated_at": "", "items": {}}
    return data


def mark_keys_seen(
    keys: list[str],
    stage: str,
    path: Path | None = None,
    keep_days: int = 45,
) -> None:
    """Record newly collected keys in seen_news.json and prune expired entries."""
    target = path or SEEN_NEWS_PATH
    seen = load_seen_news(target)
    items: dict[str, Any] = seen["items"]
    now_dt = now_kst()
    now_iso = now_dt.isoformat(timespec="seconds")

    for k in keys:
        if k and k not in items:
            items[k] = {"seen_at": now_iso, "stage": stage}

    cutoff_iso = (now_dt - timedelta(days=keep_days)).isoformat(timespec="seconds")
    seen["items"] = {
        k: v
        for k, v in items.items()
        if isinstance(v, dict) and v.get("seen_at", now_iso) >= cutoff_iso
    }
    seen["updated_at"] = now_iso
    write_json(target, seen)


def fetch_naver_hub_news(
    session,
    query: str,
    display: int = 10,
    sort: str = "date",
) -> list[dict[str, Any]]:
    """Query NAVER API HUB News Search endpoint using NCP API Gateway headers."""
    client_id = os.getenv("NAVER_CLIENT_ID", "").strip()
    client_secret = os.getenv("NAVER_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        logger.warning("NAVER_CLIENT_ID or NAVER_CLIENT_SECRET missing; skipping NAVER API HUB query '%s'.", query)
        return []

    url = "https://naverapihub.apigw.ntruss.com/search/v1/news"
    headers = {
        "X-NCP-APIGW-API-KEY-ID": client_id,
        "X-NCP-APIGW-API-KEY": client_secret,
    }
    params = {"query": query, "display": min(max(display, 1), 100), "sort": sort}

    results: list[dict[str, Any]] = []
    try:
        resp = session.get(url, headers=headers, params=params, timeout=10)
        if resp.status_code != 200:
            logger.warning("NAVER API HUB returned %s for '%s': %s", resp.status_code, query, resp.text[:200])
            return []
        for raw in resp.json().get("items", []):
            title = strip_html(raw.get("title", ""))
            desc = strip_html(raw.get("description", ""))
            link = (raw.get("link") or raw.get("originallink") or "").strip()
            orig = (raw.get("originallink") or "").strip()
            pub_dt = parse_pub_datetime(raw.get("pubDate", ""))
            if not title or not link:
                continue
            source_domain = urlparse(orig or link).netloc.replace("www.", "") or "네이버뉴스"
            results.append(
                {
                    "kind": "news",
                    "channel_type": "naver_news",
                    "source": source_domain,
                    "title": title,
                    "description": desc,
                    "raw_text": f"{title}. {desc}",
                    "url": link,
                    "original_url": orig or link,
                    "published_at": pub_dt.isoformat(timespec="seconds") if pub_dt else "",
                    "_pub_dt": pub_dt,
                }
            )
    except Exception as exc:
        logger.warning("NAVER API HUB request failed for '%s': %s", query, exc)

    return results


def fetch_google_news_rss(
    session,
    query: str,
    lang: str = "ko",
    limit: int = 8,
) -> list[dict[str, Any]]:
    """Fetch news items from Google News RSS search."""
    if lang == "en":
        rss_url = f"https://news.google.com/rss/search?q={quote_plus(query)}&hl=en-US&gl=US&ceid=US:en"
    else:
        rss_url = f"https://news.google.com/rss/search?q={quote_plus(query)}&hl=ko&gl=KR&ceid=KR:ko"

    results: list[dict[str, Any]] = []
    try:
        resp = session.get(rss_url, timeout=10)
        if resp.status_code != 200:
            logger.warning("Google News RSS returned %s for '%s'", resp.status_code, query)
            return []
        feed = feedparser.parse(resp.content)
        for entry in feed.entries[:limit]:
            raw_title = strip_html(getattr(entry, "title", ""))
            link = (getattr(entry, "link", "") or "").strip()
            source_name = ""
            if hasattr(entry, "source") and isinstance(entry.source, dict):
                source_name = entry.source.get("title", "")
            elif hasattr(entry, "source") and getattr(entry.source, "title", ""):
                source_name = entry.source.title
            if not source_name and " - " in raw_title:
                parts = raw_title.rsplit(" - ", 1)
                raw_title, source_name = parts[0].strip(), parts[1].strip()

            desc = strip_html(getattr(entry, "summary", ""))
            pub_dt = parse_pub_datetime(getattr(entry, "published", ""))
            if not raw_title or not link:
                continue
            results.append(
                {
                    "kind": "news",
                    "channel_type": "google_news",
                    "source": source_name or "Google News",
                    "title": raw_title,
                    "description": desc,
                    "raw_text": f"{raw_title}. {desc}",
                    "url": link,
                    "original_url": link,
                    "published_at": pub_dt.isoformat(timespec="seconds") if pub_dt else "",
                    "_pub_dt": pub_dt,
                }
            )
    except Exception as exc:
        logger.warning("Google News RSS fetch failed for '%s': %s", query, exc)

    return results


def resolve_youtube_channel_id(session, entry: dict[str, Any]) -> str:
    """Resolve YouTube channel_id (UC...) from entry config, URL, or @handle."""
    candidates = [
        str(entry.get("channel_id", "")).strip(),
        str(entry.get("url", "")).strip(),
        str(entry.get("channel_url", "")).strip(),
        str(entry.get("handle", "")).strip(),
    ]
    for raw in candidates:
        m_uc = re.search(r"(UC[a-zA-Z0-9_-]{15,})", raw)
        if m_uc:
            return m_uc.group(1)

    target = ""
    for raw in (entry.get("url"), entry.get("channel_url"), entry.get("handle"), entry.get("channel_id")):
        val = str(raw or "").strip()
        if not val:
            continue
        if val.startswith("http://") or val.startswith("https://"):
            target = val
            break
        if val.startswith("@"):
            target = f"https://www.youtube.com/{val}"
            break
        if "/" not in val:
            target = f"https://www.youtube.com/@{val}"
            break

    if not target:
        return ""

    try:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8",
            "Cookie": "CONSENT=YES+cb.20210328-17-p0.en+FX+999",
        }
        resp = session.get(target, headers=headers, timeout=12)
        if resp.status_code == 200:
            patterns = (
                r'<link[^>]+rel="canonical"[^>]+href="https://www\.youtube\.com/channel/(UC[a-zA-Z0-9_-]{15,})"',
                r'<meta[^>]+itemprop="(?:channelId|identifier)"[^>]+content="(UC[a-zA-Z0-9_-]{15,})"',
                r'"externalId"\s*:\s*"(UC[a-zA-Z0-9_-]{15,})"',
                r'"channelId"\s*:\s*"(UC[a-zA-Z0-9_-]{15,})"',
                r'"browseId"\s*:\s*"(UC[a-zA-Z0-9_-]{15,})"',
            )
            for pat in patterns:
                m = re.search(pat, resp.text)
                if m:
                    return m.group(1)
    except Exception as exc:
        logger.warning("Failed to resolve YouTube channel ID for %s: %s", target, exc)

    return ""


def _extract_youtube_transcript(video_id: str) -> str:
    """Fetch transcript text preferring Korean manual -> Korean auto -> English -> translated."""
    try:
        ytt = YouTubeTranscriptApi()
        chosen = None
        try:
            tlist = list(ytt.list(video_id))
            priority = [
                (("ko", "ko-kr"), False),
                (("ko", "ko-kr"), True),
                (("en", "en-us", "en-gb"), False),
                (("en", "en-us", "en-gb"), True),
            ]
            for codes, is_gen in priority:
                for tr in tlist:
                    if str(getattr(tr, "language_code", "")).lower() in codes and bool(getattr(tr, "is_generated", False)) == is_gen:
                        chosen = tr
                        break
                if chosen is not None:
                    break
            if chosen is None and tlist:
                for tr in tlist:
                    if getattr(tr, "is_translatable", False):
                        try:
                            chosen = tr.translate("ko")
                            break
                        except Exception:
                            pass
                if chosen is None:
                    chosen = tlist[0]
        except Exception:
            chosen = None

        segments = chosen.fetch() if chosen is not None else ytt.fetch(video_id, languages=["ko", "en"])
        parts = [getattr(seg, "text", "").strip() for seg in segments]
        joined = " ".join(p for p in parts if p)
        return re.sub(r"\s+", " ", joined).strip()
    except Exception as exc:
        first_line = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
        logger.info("YouTube transcript unavailable for %s (using title/desc fallback): %s", video_id, first_line)
        return ""


def fetch_youtube_sources(
    session,
    sources_cfg: dict[str, Any],
    cutoff_dt: datetime,
    target_date: str | None = None,
    seen_dict: dict[str, Any] | None = None,
    max_per_channel: int = 5,
) -> list[dict[str, Any]]:
    """Fetch YouTube videos uploaded strictly on target_date (KST) with transcript extraction."""
    items: list[dict[str, Any]] = []
    seen = seen_dict or {}
    expected_date = target_date or now_kst().strftime("%Y-%m-%d")

    for ch in sources_cfg.get("youtube", []):
        if not ch.get("enabled", True):
            continue
        ch_name = ch.get("name", "YouTube")
        cid = resolve_youtube_channel_id(session, ch)
        if not cid:
            logger.warning("Skipping YouTube channel '%s': no channel_id resolved.", ch_name)
            continue

        rss_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"
        try:
            resp = session.get(rss_url, timeout=10)
            if resp.status_code == 404 and (ch.get("url") or ch.get("channel_url") or ch.get("handle")):
                fallback_entry = {k: v for k, v in ch.items() if k != "channel_id"}
                resolved_cid = resolve_youtube_channel_id(session, fallback_entry)
                if resolved_cid and resolved_cid != cid:
                    logger.info("Re-resolved YouTube channel ID for %s: %s -> %s", ch_name, cid, resolved_cid)
                    cid = resolved_cid
                    resp = session.get(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}", timeout=10)
            if resp.status_code != 200:
                logger.warning("YouTube RSS returned %s for %s", resp.status_code, ch_name)
                continue
            feed = feedparser.parse(resp.content)
            count = 0
            for entry in feed.entries:
                pub_dt = parse_pub_datetime(getattr(entry, "published", ""))
                if not pub_dt:
                    continue
                if pub_dt.astimezone(KST).strftime("%Y-%m-%d") != expected_date:
                    continue
                if pub_dt < cutoff_dt:
                    continue
                vid = getattr(entry, "yt_videoid", "")
                title = strip_html(getattr(entry, "title", ""))
                link = (getattr(entry, "link", "") or f"https://www.youtube.com/watch?v={vid}").strip()
                desc = strip_html(getattr(entry, "summary", "") or getattr(entry, "media_description", ""))
                if not title or not vid:
                    continue

                dedup_id = f"yt:{vid}"
                if dedup_id in seen:
                    continue

                transcript = _extract_youtube_transcript(vid)
                raw_text = transcript if transcript else f"{title}\n{desc}".strip()
                items.append(
                    {
                        "kind": "youtube",
                        "channel_type": "youtube",
                        "source": ch_name,
                        "title": title,
                        "description": desc[:400],
                        "raw_text": raw_text[:12000],
                        "transcript_used": bool(transcript),
                        "url": link,
                        "published_at": pub_dt.astimezone(KST).isoformat(timespec="seconds"),
                        "_pub_dt": pub_dt,
                        "_dedup_id": dedup_id,
                    }
                )
                count += 1
                if count >= max_per_channel:
                    break
        except Exception as exc:
            logger.warning("YouTube RSS collection failed for '%s': %s", ch_name, exc)

    return items


def _extract_naver_blog_mobile_body(session, blog_id: str, post_url: str) -> str:
    """Fetch Naver blog post body via m.blog.naver.com."""
    log_no_match = re.search(r"/(\d+)(?:\?|$)", post_url) or re.search(r"logNo=(\d+)", post_url)
    mobile_url = (
        f"https://m.blog.naver.com/{blog_id}/{log_no_match.group(1)}"
        if log_no_match
        else post_url.replace("://blog.naver.com", "://m.blog.naver.com")
    )
    try:
        resp = session.get(mobile_url, timeout=10)
        if resp.status_code != 200:
            return ""
        soup = BeautifulSoup(resp.text, "lxml")
        for selector in (".se-main-container", "#viewTypeSelector", ".post_ct", "#postViewArea"):
            el = soup.select_one(selector)
            if el:
                text = re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()
                if len(text) > 20:
                    return text
    except Exception as exc:
        logger.warning("Naver blog mobile body fetch failed (%s): %s", mobile_url, exc)
    return ""


def fetch_naver_blog_sources(
    session,
    sources_cfg: dict[str, Any],
    cutoff_dt: datetime,
    seen_dict: dict[str, Any] | None = None,
    max_per_blog: int = 3,
) -> list[dict[str, Any]]:
    """Fetch new Naver Blog posts via RSS + mobile body extraction."""
    items: list[dict[str, Any]] = []
    seen = seen_dict or {}
    for blog in sources_cfg.get("naver_blog", []):
        if not blog.get("enabled", True):
            continue
        name = blog.get("name", "네이버 블로그")
        blog_id = str(blog.get("blog_id", "")).strip()
        if not blog_id and blog.get("url"):
            m = re.search(r"blog\.naver\.com/([a-zA-Z0-9_-]+)", blog["url"])
            blog_id = m.group(1) if m else ""
        if not blog_id:
            continue

        rss_url = f"https://rss.blog.naver.com/{blog_id}.xml"
        try:
            resp = session.get(rss_url, timeout=10)
            if resp.status_code != 200:
                logger.warning("Naver Blog RSS returned %s for %s", resp.status_code, blog_id)
                continue
            feed = feedparser.parse(resp.content)
            count = 0
            for entry in feed.entries:
                pub_dt = parse_pub_datetime(getattr(entry, "published", ""))
                if pub_dt and pub_dt < cutoff_dt:
                    continue
                title = strip_html(getattr(entry, "title", ""))
                link = (getattr(entry, "link", "") or "").strip()
                rss_desc = strip_html(getattr(entry, "summary", "") or getattr(entry, "description", ""))
                if not title or not link:
                    continue

                log_m = re.search(r"/(\d+)(?:\?|$)", link)
                dedup_id = f"blog:{blog_id}:{log_m.group(1)}" if log_m else ""
                if dedup_id and dedup_id in seen:
                    continue

                body = _extract_naver_blog_mobile_body(session, blog_id, link)
                raw_text = body if body else f"{title}\n{rss_desc}".strip()

                items.append(
                    {
                        "kind": "naver_blog",
                        "channel_type": "naver_blog",
                        "source": name,
                        "title": title,
                        "description": (body or rss_desc)[:350],
                        "raw_text": raw_text[:12000],
                        "url": link,
                        "published_at": pub_dt.isoformat(timespec="seconds") if pub_dt else "",
                        "_pub_dt": pub_dt,
                        "_dedup_id": dedup_id,
                    }
                )
                count += 1
                if count >= max_per_blog:
                    break
        except Exception as exc:
            logger.warning("Naver blog RSS fetch failed for '%s': %s", blog_id, exc)

    return items


def fetch_telegram_sources(
    session,
    sources_cfg: dict[str, Any],
    cutoff_dt: datetime,
    seen_dict: dict[str, Any] | None = None,
    max_per_channel: int = 8,
) -> list[dict[str, Any]]:
    """Parse public Telegram channel web preview (https://t.me/s/{channel})."""
    items: list[dict[str, Any]] = []
    seen = seen_dict or {}
    for tg in sources_cfg.get("telegram_public", []):
        if not tg.get("enabled", True):
            continue
        name = tg.get("name", "텔레그램")
        channel = str(tg.get("channel", "")).strip().lstrip("@")
        if not channel and tg.get("url"):
            m = re.search(r"t\.me/(?:s/)?([a-zA-Z0-9_]+)", tg["url"])
            channel = m.group(1) if m else ""
        if not channel:
            continue

        page_url = f"https://t.me/s/{channel}"
        try:
            resp = session.get(page_url, timeout=10)
            if resp.status_code != 200:
                logger.warning("Telegram web preview returned %s for %s", resp.status_code, channel)
                continue
            soup = BeautifulSoup(resp.text, "lxml")
            wraps = soup.select(".tgme_widget_message_wrap")
            collected: list[dict[str, Any]] = []
            for wrap in reversed(wraps):
                msg_el = wrap.select_one(".tgme_widget_message")
                txt_el = wrap.select_one(".tgme_widget_message_text")
                time_el = wrap.select_one("time")
                if not txt_el:
                    continue
                text = re.sub(r"\s+", " ", txt_el.get_text(" ", strip=True)).strip()
                if len(text) < 20:
                    continue

                pub_dt = parse_pub_datetime(time_el.get("datetime", "") if time_el else "")
                if pub_dt and pub_dt < cutoff_dt:
                    continue

                post_id = msg_el.get("data-post", "") if msg_el else ""
                dedup_id = f"tg:{post_id}" if post_id else ""
                if dedup_id and dedup_id in seen:
                    continue
                post_url = f"https://t.me/{post_id}" if post_id else page_url
                title = text[:65].rstrip() + ("..." if len(text) > 65 else "")
                collected.append(
                    {
                        "kind": "telegram",
                        "channel_type": "telegram_public",
                        "source": name,
                        "title": title,
                        "description": text[:350],
                        "raw_text": text[:12000],
                        "url": post_url,
                        "published_at": pub_dt.isoformat(timespec="seconds") if pub_dt else "",
                        "_pub_dt": pub_dt,
                        "_dedup_id": dedup_id,
                    }
                )
                if len(collected) >= max_per_channel:
                    break
            items.extend(collected)
        except Exception as exc:
            logger.warning("Telegram fetch failed for '%s': %s", channel, exc)

    return items


def _build_news_queries(mode: str, daily_data: dict[str, Any] | None) -> tuple[list[str], list[str]]:
    """Build targeted Korean (NAVER HUB / Google KR) and English (Google US) queries by mode."""
    kr_queries: list[str] = []
    en_queries: list[str] = []

    if mode in ("pre_market", "all"):
        kr_queries.extend(["미국 증시 마감 나스닥", "반도체 AI 뉴욕증시", "코스피 장전 개장 전망", "FOMC 금리 환율"])
        en_queries.extend(["US stock market Nasdaq S&P 500 close", "Nvidia semiconductor AI stocks"])
    if mode == "midday":
        kr_queries.extend(["코스피 코스닥 오전장 시황", "장중 특징주 급등 상한가", "국내 증시 외국인 기관 수급"])
        sectors = (daily_data or {}).get("sectors", {}).get("items", [])
        for sec in sectors[:4]:
            sec_name = re.sub(r"\([^)]*\)", "", sec.get("name", "")).strip()
            if sec_name:
                kr_queries.append(f"{sec_name} 관련주 특징주")
        en_queries.extend(["US stock futures Nasdaq premarket"])
    if mode in ("regular_close", "all"):
        kr_queries.extend(["코스피 코스닥 마감 시황", "오늘 특징주 상한가 급등", "국내 증시 외국인 기관 수급"])
        sectors = (daily_data or {}).get("sectors", {}).get("items", [])
        for sec in sectors[:4]:
            sec_name = re.sub(r"\([^)]*\)", "", sec.get("name", "")).strip()
            if sec_name:
                kr_queries.append(f"{sec_name} 관련주 특징주")
    if mode in ("after_market", "final_close"):
        kr_queries.extend(["넥스트레이드 애프터마켓 특징주", "시간외 거래 급등 특징주", "장마감 국내 증시 시황"])
        en_queries.extend(["US stock futures Nasdaq premarket"])

    return list(dict.fromkeys(kr_queries)), list(dict.fromkeys(en_queries))


def infer_stage_for_kst(hhmm: str | None = None) -> str:
    """Map current KST HH:MM to the active briefing bucket stage for news_sync."""
    t = hhmm or now_kst().strftime("%H:%M")
    if t < "11:15":
        return "pre_market"
    if t < "15:55":
        return "midday"
    if t < "18:30":
        return "regular_close"
    if t < "20:30":
        return "after_market"
    return "final_close"


def refresh_pending_youtube_sources(
    daily_data: dict[str, Any],
    target_date: str,
) -> list[tuple[str, int, dict[str, Any]]]:
    """Recheck same-day YouTube posts that lacked transcripts and prepare upgrades when available."""
    upgrades: list[tuple[str, int, dict[str, Any]]] = []
    sources_map = daily_data.get("sources", {})
    for bucket in ("pre_market", "midday", "regular_close", "after_market_diff", "final_diff"):
        items = sources_map.get(bucket, [])
        if not isinstance(items, list):
            continue
        for idx, item in enumerate(items):
            if item.get("kind") != "youtube" or item.get("transcript_used"):
                continue
            pub_at = str(item.get("published_at", ""))
            if target_date and pub_at and not pub_at.startswith(target_date):
                continue

            vid = ""
            raw_id = str(item.get("id", ""))
            if raw_id.startswith("yt:"):
                vid = raw_id[3:]
            if not vid:
                m_vid = re.search(r"[?&]v=([A-Za-z0-9_-]{6,})", str(item.get("url", "")))
                if m_vid:
                    vid = m_vid.group(1)
            if not vid:
                continue

            transcript = _extract_youtube_transcript(vid)
            if not transcript or len(transcript) < 80:
                continue

            refreshed = dict(item)
            refreshed["transcript_used"] = True
            refreshed["raw_text"] = transcript[:12000]
            refreshed["overview_summary"] = ""
            refreshed["detailed_summary"] = ""
            refreshed["ai_summary"] = ""
            upgrades.append((bucket, idx, refreshed))
            logger.info("YouTube late transcript now available for %s (%s)", vid, bucket)

    return upgrades


def _filter_and_dedup_items(
    raw_items: list[dict[str, Any]],
    seen_dict: dict[str, Any],
    cutoff_dt: datetime,
    stage: str,
    max_items: int,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Filter out old/seen/duplicate items and assign stage badges."""
    badge = STAGE_BADGE_MAP.get(stage, "당일")
    kept: list[dict[str, Any]] = []
    new_keys: list[str] = []
    seen_title_fp: set[str] = set()
    seen_batch_keys: set[str] = set()

    # Sort newest first when timestamp available
    sorted_items = sorted(
        raw_items,
        key=lambda x: x.get("_pub_dt").timestamp() if x.get("_pub_dt") else 0.0,
        reverse=True,
    )

    for raw in sorted_items:
        pub_dt = raw.get("_pub_dt")
        if pub_dt and pub_dt < cutoff_dt:
            continue

        url_val = raw.get("url", "")
        canon = canonicalize_url(url_val)
        dedup_key = make_dedup_key(
            url=url_val,
            title=raw.get("title", ""),
            explicit_id=raw.get("_dedup_id", ""),
        )
        if dedup_key in seen_dict or dedup_key in seen_batch_keys or (canon and canon in seen_dict):
            continue

        fp = normalize_title_fingerprint(raw.get("title", ""))
        if raw.get("kind") == "news" and fp and fp in seen_title_fp:
            continue

        seen_batch_keys.add(dedup_key)
        if fp:
            seen_title_fp.add(fp)

        cleaned = {k: v for k, v in raw.items() if not k.startswith("_")}
        cleaned["id"] = dedup_key
        cleaned["stage"] = stage
        cleaned["stage_badge"] = badge
        cleaned["ai_summary"] = ""
        kept.append(cleaned)
        new_keys.append(dedup_key)

        if len(kept) >= max_items:
            break

    return kept, new_keys


BOILERPLATE_NEWS_RE = re.compile(
    r"^\[(?:표|코스피|코스닥|장중시황|오전시황|오후시황|마감시황|시황)\]|"
    r"(?:코스피\s*\d[\d,.]*\s*마감|코스닥\s*\d[\d,.]*\s*마감|외국인\s*순매수\s*상위)",
    re.IGNORECASE,
)


def fetch_sector_related_news(
    session,
    sectors: list[dict[str, Any]],
    max_per_sector: int = 3,
) -> dict[str, list[str]]:
    """Fetch 2-3 catalyst news articles per strong sector using NAVER API HUB (sim + date)."""
    sector_hints: dict[str, list[str]] = {}
    if not sectors:
        return sector_hints

    now_dt = now_kst()
    max_age_cutoff = now_dt - timedelta(days=14)

    for sec in sectors:
        sname = str(sec.get("name", "")).strip()
        if not sname:
            continue
        if sec.get("related_news") and len(sec["related_news"]) >= 2:
            sector_hints[sname] = [n.get("title", "") for n in sec["related_news"][:3] if n.get("title")]
            continue

        clean_sname = re.sub(r"\([^)]*\)", "", sname).strip()
        # Pick top 2 rising constituent stocks inside the sector
        sorted_stocks = sorted(
            sec.get("stocks", []),
            key=lambda x: float(x.get("change_pct") or 0.0),
            reverse=True,
        )
        top_names = [s.get("name", "").strip() for s in sorted_stocks[:2] if s.get("name")]

        queries: list[tuple[str, str]] = []
        if clean_sname and top_names:
            queries.append((f"{clean_sname} {top_names[0]}", "sim"))
        if len(top_names) >= 2:
            queries.append((f"{top_names[0]} {top_names[1]} 특징주", "date"))
        elif top_names:
            queries.append((f"{top_names[0]} 급등 이유", "date"))
        if clean_sname:
            queries.append((f"{clean_sname} 관련주 테마", "date"))

        candidates: list[dict[str, Any]] = []
        for q, sort_mode in queries:
            candidates.extend(fetch_naver_hub_news(session, q, display=6, sort=sort_mode))

        seen_fp: set[str] = set()
        seen_urls: set[str] = set()
        scored: list[tuple[float, dict[str, Any]]] = []

        for art in candidates:
            title = art.get("title", "").strip()
            url = art.get("url", "").strip()
            c_url = canonicalize_url(url)
            fp = normalize_title_fingerprint(title)
            if not title or not url or c_url in seen_urls or (fp and fp in seen_fp):
                continue
            pub_dt = art.get("_pub_dt")
            if pub_dt and pub_dt < max_age_cutoff:
                continue

            seen_urls.add(c_url)
            if fp:
                seen_fp.add(fp)

            score = 0.0
            full_txt = f"{title} {art.get('description', '')}"
            if clean_sname and clean_sname in title:
                score += 4.0
            elif clean_sname and clean_sname in full_txt:
                score += 2.0
            for idx_s, tname in enumerate(top_names):
                if tname in title:
                    score += 4.0 - idx_s
                elif tname in full_txt:
                    score += 1.5
            if any(k in title for k in ("강세", "급등", "상승", "수혜", "특징주", "인수", "수주", "계약", "출시", "개화")):
                score += 1.5
            if BOILERPLATE_NEWS_RE.search(title):
                score -= 5.0
            if pub_dt:
                days_old = max(0.0, (now_dt - pub_dt).total_seconds() / 86400.0)
                score -= min(days_old * 0.25, 2.5)

            scored.append((score, art))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        picked: list[dict[str, Any]] = []
        for score, art in scored:
            if score < -1.0 and picked:
                continue
            picked.append(
                {
                    "title": art["title"],
                    "url": art["url"],
                    "published_at": art.get("published_at", ""),
                    "source": art.get("source", ""),
                }
            )
            if len(picked) >= max_per_sector:
                break

        sec["related_news"] = picked
        sector_hints[sname] = [p["title"] for p in picked]

    return sector_hints


def match_stock_news(
    session,
    daily_data: dict[str, Any],
    collected_news: list[dict[str, Any]],
    mode: str,
) -> dict[str, list[str]]:
    """Attach relevant 1-line news links to KR featured stocks and fetch sector related_news."""
    all_news_pool = list(collected_news)

    # 1. Sector catalyst news (2-3 articles per sector saved as related_news)
    sectors = daily_data.get("sectors", {}).get("items", [])
    sector_hints = fetch_sector_related_news(session, sectors, max_per_sector=3)

    # 2. Match KR featured stocks (strong_pool, top_value_pool, nxt_after_market)
    kr_stocks = daily_data.get("kr_stocks", {})
    target_lists: list[list[dict[str, Any]]] = []
    if mode in ("midday", "regular_close", "after_market", "final_close", "all"):
        target_lists.extend([kr_stocks.get("strong_pool", [])[:25], kr_stocks.get("top_value_pool", [])[:25]])
    if mode in ("after_market", "final_close", "all"):
        target_lists.append(kr_stocks.get("nxt_after_market", [])[:20])

    # Build quick query cache for stocks without a match in collected_news
    queried_cache: dict[str, tuple[str, str]] = {}
    for stk_list in target_lists:
        for stk in stk_list:
            if stk.get("news_headline") and stk.get("news_url"):
                continue
            name = stk.get("name", "")
            if not name:
                continue
            # First check collected_news
            matched_art = next(
                (a for a in all_news_pool if name in a.get("title", "") or name in a.get("description", "")),
                None,
            )
            if not matched_art:
                if name not in queried_cache:
                    hits = fetch_naver_hub_news(session, f'"{name}" 특징주', display=3)
                    hits = [h for h in hits if name in h["title"] or name in h["description"]]
                    if not hits:
                        hits = fetch_naver_hub_news(session, f'"{name}" 주가', display=3)
                        hits = [h for h in hits if name in h["title"] or name in h["description"]]
                    if hits:
                        queried_cache[name] = (hits[0]["title"], hits[0]["url"])
                    else:
                        queried_cache[name] = ("", "")
                hl, url = queried_cache[name]
                if hl and url:
                    stk["news_headline"] = hl
                    stk["news_url"] = url
            else:
                stk["news_headline"] = matched_art["title"]
                stk["news_url"] = matched_art["url"]

    # 3. Match US stocks (m8, semiconductors, watchlist) on pre_market / all or if empty
    us_stocks = daily_data.get("us_stocks", {})
    if mode in ("pre_market", "all"):
        for grp in ("m8", "semiconductors", "watchlist"):
            for stk in us_stocks.get(grp, []):
                if stk.get("news"):
                    continue
                sym = stk.get("symbol", "")
                kname = stk.get("name", "")
                clean_kname = kname.replace(" A", "").strip()
                hits = fetch_naver_hub_news(session, f"{clean_kname} 주가", display=6)
                hits = [
                    h for h in hits
                    if clean_kname in h["title"] or sym.upper() in h["title"].upper()
                ]
                if not hits:
                    hits = fetch_google_news_rss(session, f"{sym} stock", lang="en", limit=3)
                stk["news"] = [
                    {
                        "title": h["title"],
                        "url": h["url"],
                        "source": h["source"],
                    }
                    for h in hits[:2]
                ]

    return sector_hints


def collect_news_and_sources(
    mode: str = "all",
    daily_data: dict[str, Any] | None = None,
    seen_path: Path | None = None,
    sources_path: Path | None = None,
    target_date: str | None = None,
    extra_seen_keys: set[str] | None = None,
) -> dict[str, Any]:
    """Collect Diff-filtered news and subscription sources for the specified pipeline mode."""
    load_env()
    session = get_http_session()
    sources_cfg = read_json(sources_path or SOURCES_PATH, default={}) or {}
    seen_data = load_seen_news(seen_path)
    seen_dict: dict[str, Any] = dict(seen_data.get("items", {}))
    for k in extra_seen_keys or ():
        if k:
            seen_dict.setdefault(k, True)

    now_dt = now_kst()
    date_str = target_date or (daily_data or {}).get("date") or now_dt.strftime("%Y-%m-%d")
    effective_stage = infer_stage_for_kst(now_dt.strftime("%H:%M")) if mode == "news_sync" else mode

    if effective_stage in ("after_market", "final_close"):
        news_cutoff = now_dt - timedelta(hours=12)
        src_cutoff = now_dt - timedelta(hours=24)
    else:
        news_cutoff = now_dt - timedelta(hours=26)
        src_cutoff = now_dt - timedelta(hours=48)

    kr_queries, en_queries = _build_news_queries(effective_stage, daily_data)

    raw_news: list[dict[str, Any]] = []
    for q in kr_queries:
        raw_news.extend(fetch_naver_hub_news(session, q, display=8))
    for q in kr_queries[:3]:
        raw_news.extend(fetch_google_news_rss(session, q, lang="ko", limit=5))
    for q in en_queries:
        raw_news.extend(fetch_google_news_rss(session, q, lang="en", limit=5))

    max_news = 12 if effective_stage in ("after_market", "final_close") else 22
    filtered_news, news_keys = _filter_and_dedup_items(
        raw_news, seen_dict=seen_dict, cutoff_dt=news_cutoff, stage=effective_stage, max_items=max_news
    )

    raw_sources: list[dict[str, Any]] = []
    raw_sources.extend(
        fetch_youtube_sources(
            session,
            sources_cfg,
            cutoff_dt=src_cutoff,
            target_date=date_str,
            seen_dict=seen_dict,
        )
    )
    raw_sources.extend(fetch_naver_blog_sources(session, sources_cfg, cutoff_dt=src_cutoff, seen_dict=seen_dict))
    raw_sources.extend(fetch_telegram_sources(session, sources_cfg, cutoff_dt=src_cutoff, seen_dict=seen_dict))

    filtered_sources, src_keys = _filter_and_dedup_items(
        raw_sources, seen_dict=seen_dict, cutoff_dt=src_cutoff, stage=effective_stage, max_items=20
    )

    sector_hints: dict[str, list[str]] = {}
    if daily_data is not None and mode != "news_sync":
        sector_hints = match_stock_news(session, daily_data, filtered_news, mode=mode)

    logger.info(
        "Collected Diff items (mode=%s, stage=%s): news=%d, sources=%d",
        mode,
        effective_stage,
        len(filtered_news),
        len(filtered_sources),
    )
    return {
        "effective_stage": effective_stage,
        "news": filtered_news,
        "sources": filtered_sources,
        "sector_news_hints": sector_hints,
        "seen_keys": news_keys + src_keys,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Test news and subscription source collector.")
    parser.add_argument("--mode", default="all", choices=("pre_market", "regular_close", "after_market", "final_close", "all"))
    parser.add_argument("--commit-seen", action="store_true", help="Persist collected keys to seen_news.json")
    args = parser.parse_args()

    res = collect_news_and_sources(mode=args.mode)
    if args.commit_seen and res["seen_keys"]:
        mark_keys_seen(res["seen_keys"], stage=args.mode)
    print(f"News: {len(res['news'])}, Sources: {len(res['sources'])}")
    for item in res["news"][:5]:
        print(f"  [NEWS][{item['stage_badge']}] {item['title']} ({item['source']})")
    for item in res["sources"][:5]:
        print(f"  [{item['kind'].upper()}][{item['stage_badge']}] {item['title']} ({item['source']})")


if __name__ == "__main__":
    main()
