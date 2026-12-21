"""Collector for macro indicators, Big Tech earnings, AI-extracted weekly events, and custom events."""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import yfinance as yf
from bs4 import BeautifulSoup

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.collect_news_sources import fetch_google_news_rss, fetch_naver_hub_news
from scripts.summarize_ai import extract_events_from_articles
from scripts.utils import (
    CUSTOM_EVENTS_PATH,
    DATA_DIR,
    KST,
    get_http_session,
    get_logger,
    load_config,
    load_env,
    now_kst,
    read_json,
    write_json,
)

logger = get_logger("collect_events")

EVENTS_PATH = DATA_DIR / "events.json"

MACRO_TITLE_KO = {
    "Federal Funds Rate": "미국 FOMC 기준금리 결정",
    "FOMC Statement": "미국 FOMC 성명서 발표",
    "FOMC Press Conference": "미국 FOMC 의장 기자회견",
    "FOMC Economic Projections": "미국 FOMC 경제전망(점도표)",
    "FOMC Meeting Minutes": "미국 FOMC 의사록 공개",
    "Core CPI m/m": "미국 근원 소비자물가지수(CPI MoM)",
    "Core CPI y/y": "미국 근원 소비자물가지수(CPI YoY)",
    "CPI m/m": "미국 소비자물가지수(CPI MoM)",
    "CPI y/y": "미국 소비자물가지수(CPI YoY)",
    "Core PPI m/m": "미국 근원 생산자물가지수(PPI MoM)",
    "PPI m/m": "미국 생산자물가지수(PPI MoM)",
    "Core PCE Price Index m/m": "미국 근원 PCE 물가지수(MoM)",
    "Non-Farm Employment Change": "미국 비농업 부문 고용지표",
    "Unemployment Rate": "미국 실업률",
    "Unemployment Claims": "미국 주간 신규 실업수당 청구건수",
    "Core Retail Sales m/m": "미국 근원 소매판매(MoM)",
    "Retail Sales m/m": "미국 소매판매(MoM)",
    "Advance GDP q/q": "미국 GDP 성장률 속보치",
    "Final GDP q/q": "미국 GDP 성장률 확정치",
    "ISM Manufacturing PMI": "미국 ISM 제조업 PMI",
    "ISM Services PMI": "미국 ISM 서비스업 PMI",
}


def _make_event_id(date_str: str, category: str, title: str, origin: str) -> str:
    norm = re.sub(r"[^0-9a-zA-Z가-힣]", "", title).lower()
    digest = hashlib.sha1(f"{date_str}|{category}|{norm}".encode("utf-8")).hexdigest()[:12]
    return f"{origin}-{date_str}-{digest}"


def _event_dedup_key(ev: dict[str, Any]) -> str:
    norm = re.sub(r"[^0-9a-zA-Z가-힣]", "", ev.get("title", "")).lower()
    return f"{ev.get('date', '')}|{ev.get('category', '')}|{norm[:24]}"


def fetch_antwiki_calendar(session) -> list[dict[str, Any]]:
    """Fetch upcoming Korean & global macro/earnings/major events from ant.wiki/calendar."""
    events: list[dict[str, Any]] = []
    macro_kw = ("FOMC", "CPI", "PPI", "PCE", "GDP", "금리", "금통위", "물가", "고용", "실업", "연준", "Fed")
    earn_kw = ("실적", "가이던스", "잠정실적")
    noise_kw = ("상장 예정", "신주 상장", "무상감자", "유상증자", "감자 기준일", "전환청구")

    try:
        resp = session.get("https://www.ant.wiki/calendar", timeout=10)
        if resp.status_code != 200:
            return events
        soup = BeautifulSoup(resp.text, "lxml")
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if not href.startswith("/schedule/event/"):
                continue
            title = str(a.get("aria-label") or "").strip()
            if not title or any(nk in title for nk in noise_kw):
                continue

            parsed = urlparse(href)
            qs = parse_qs(parsed.query)
            date_str = (qs.get("d") or [""])[0].strip()
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_str):
                continue

            parent_txt = re.sub(r"\s+", " ", a.parent.get_text(" ", strip=True)).strip()
            desc = parent_txt.replace(title, "", 1).strip()
            if len(desc) > 160:
                desc = desc[:157].rstrip() + "..."

            if any(kw.lower() in title.lower() for kw in macro_kw):
                cat = "거시지표"
                imp = "high"
            elif any(kw in title for kw in earn_kw):
                cat = "실적발표"
                imp = "high"
            else:
                cat = "주요 이벤트"
                imp = "medium"

            events.append(
                {
                    "id": _make_event_id(date_str, cat, title, "ant"),
                    "date": date_str,
                    "time": "",
                    "title": title,
                    "category": cat,
                    "importance": imp,
                    "description": desc,
                    "url": f"https://www.ant.wiki{href}",
                    "origin": "antwiki",
                }
            )
    except Exception as exc:
        logger.warning("ant.wiki calendar fetch failed: %s", exc)

    return events


def fetch_macro_calendar(session) -> list[dict[str, Any]]:
    """Fetch weekly USD macro events from ForexFactory public calendar JSON (fail-fast on 429)."""
    events: list[dict[str, Any]] = []
    try:
        resp = session.get("https://nfs.faireconomy.media/ff_calendar_thisweek.json", timeout=6)
        if resp.status_code != 200:
            logger.info("ForexFactory calendar returned status %s (skipping gracefully)", resp.status_code)
            return events

        seen_group: set[str] = set()
        for raw in resp.json():
            country = str(raw.get("country", "")).upper()
            impact = str(raw.get("impact", "")).capitalize()
            if country != "USD" or impact not in ("High", "Medium"):
                continue

            raw_title = str(raw.get("title", "")).strip()
            raw_date = str(raw.get("date", "")).strip()
            if not raw_title or not raw_date:
                continue

            try:
                dt = datetime.fromisoformat(raw_date).astimezone(KST)
            except ValueError:
                continue

            date_str = dt.strftime("%Y-%m-%d")
            time_str = dt.strftime("%H:%M KST")

            # Collapse duplicate CPI MoM / YoY or FOMC sub-releases at same timestamp if already translated cleanly
            ko_title = MACRO_TITLE_KO.get(raw_title, f"미국 {raw_title}")
            forecast = str(raw.get("forecast", "")).strip()
            previous = str(raw.get("previous", "")).strip()
            extras = [f"발표시각: {time_str}"]
            if forecast:
                extras.append(f"예상: {forecast}")
            if previous:
                extras.append(f"이전: {previous}")

            group_key = f"{date_str}|{ko_title}"
            if group_key in seen_group:
                continue
            seen_group.add(group_key)

            events.append(
                {
                    "id": _make_event_id(date_str, "거시지표", ko_title, "macro"),
                    "date": date_str,
                    "time": time_str,
                    "title": ko_title,
                    "category": "거시지표",
                    "importance": "high" if impact == "High" else "medium",
                    "description": " · ".join(extras),
                    "url": "https://www.forexfactory.com/calendar",
                    "origin": "forexfactory",
                }
            )
    except Exception as exc:
        logger.warning("Macro calendar fetch failed: %s", exc)

    return events


def fetch_us_earnings_calendar(config: dict[str, Any]) -> list[dict[str, Any]]:
    """Fetch upcoming US Big Tech / Semiconductor earnings dates via yfinance."""
    us_cfg = config.get("us_stocks", {})
    tickers: list[dict[str, str]] = []
    for grp in ("m8", "semiconductors", "watchlist"):
        tickers.extend(us_cfg.get(grp, []))

    events: list[dict[str, Any]] = []
    today_str = now_kst().strftime("%Y-%m-%d")
    seen_sym: set[str] = set()

    for item in tickers:
        sym = str(item.get("symbol", "")).strip()
        name = str(item.get("name", sym)).strip()
        if not sym or sym in seen_sym:
            continue
        seen_sym.add(sym)
        try:
            cal = yf.Ticker(sym).calendar
            if not isinstance(cal, dict):
                continue
            edates = cal.get("Earnings Date") or []
            if not isinstance(edates, list):
                edates = [edates]
            if not edates:
                continue
            first_dt = edates[0]
            date_str = first_dt.strftime("%Y-%m-%d") if hasattr(first_dt, "strftime") else str(first_dt)[:10]
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_str) or date_str < today_str:
                continue

            eps_avg = cal.get("Earnings Average")
            rev_avg = cal.get("Revenue Average")
            desc_parts = [f"티커: {sym}"]
            if eps_avg is not None:
                desc_parts.append(f"EPS 컨센서스: ${eps_avg:.2f}")
            if rev_avg:
                desc_parts.append(f"매출 컨센서스: ${rev_avg / 1e9:.2f}B")

            title = f"{name}({sym}) 실적발표"
            events.append(
                {
                    "id": _make_event_id(date_str, "실적발표", title, "earnings"),
                    "date": date_str,
                    "time": "미국 현지 기준",
                    "title": title,
                    "category": "실적발표",
                    "importance": "high",
                    "description": " · ".join(desc_parts),
                    "url": f"https://finance.yahoo.com/quote/{sym}",
                    "origin": "yfinance_earnings",
                }
            )
        except Exception as exc:
            logger.debug("yfinance calendar skipped for %s: %s", sym, exc)

    return events


def fetch_ai_weekly_events(
    session,
    target_date: str,
    config: dict[str, Any],
    skip_ai: bool = False,
) -> list[dict[str, Any]]:
    """Fetch weekly market schedule articles and extract upcoming 2-week events via Gemini."""
    if skip_ai:
        return []

    articles: list[dict[str, Any]] = []
    for q in ("이번주 증시 일정", "다음주 증시 일정", "이번주 주요 경제 일정 FOMC", "글로벌 증시 주요 이벤트"):
        articles.extend(fetch_naver_hub_news(session, q, display=4))
    articles.extend(fetch_google_news_rss(session, "이번주 증시 주요 일정", lang="ko", limit=4))

    # Deduplicate articles by URL
    unique_articles: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for art in articles:
        u = art.get("url", "")
        if u and u not in seen_urls:
            seen_urls.add(u)
            unique_articles.append(art)

    extracted = extract_events_from_articles(unique_articles, target_date=target_date, config=config, skip_ai=skip_ai)
    for ev in extracted:
        ev["id"] = _make_event_id(ev["date"], ev["category"], ev["title"], "ai")
    return extracted


def load_custom_events(path: Path | None = None) -> list[dict[str, Any]]:
    """Load manually managed events from custom_events.json."""
    data = read_json(path or CUSTOM_EVENTS_PATH, default={"events": []})
    raw_list = data.get("events", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
    out: list[dict[str, Any]] = []
    for idx, ev in enumerate(raw_list):
        if not isinstance(ev, dict):
            continue
        ev_date = str(ev.get("date", "")).strip()
        title = str(ev.get("title", "")).strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", ev_date) or not title:
            continue
        out.append(
            {
                "id": str(ev.get("id") or f"custom-{ev_date}-{idx}"),
                "date": ev_date,
                "time": str(ev.get("time", "")).strip(),
                "title": title,
                "category": "수동 일정",
                "importance": str(ev.get("importance", "medium")).lower(),
                "description": str(ev.get("description", "")).strip(),
                "url": str(ev.get("url", "")).strip(),
                "origin": "custom",
            }
        )
    return out


def collect_and_merge_events(
    target_date: str | None = None,
    skip_ai: bool = False,
    events_path: Path | None = None,
) -> dict[str, Any]:
    """Collect all event categories and merge permanently into docs/data/events.json."""
    load_env()
    config = load_config()
    session = get_http_session()
    date_str = target_date or now_kst().strftime("%Y-%m-%d")
    out_path = events_path or EVENTS_PATH

    existing_doc = read_json(out_path, default={"updated_at": "", "events": []}) or {"events": []}
    existing_auto = [
        ev for ev in existing_doc.get("events", [])
        if isinstance(ev, dict) and ev.get("origin") != "custom"
    ]

    macro_events = fetch_macro_calendar(session)
    ant_events = fetch_antwiki_calendar(session)
    earnings_events = fetch_us_earnings_calendar(config)
    ai_events = fetch_ai_weekly_events(session, target_date=date_str, config=config, skip_ai=skip_ai)
    custom_events = load_custom_events()

    merged_map: dict[str, dict[str, Any]] = {}
    # Load historical auto events first, then overwrite/update with fresh auto events, then custom events
    for ev in existing_auto + ant_events + macro_events + earnings_events + ai_events:
        key = _event_dedup_key(ev)
        merged_map[key] = ev

    final_events = list(merged_map.values()) + custom_events
    final_events.sort(key=lambda x: (x.get("date", ""), x.get("category", ""), x.get("title", "")))

    payload = {
        "updated_at": now_kst().isoformat(timespec="seconds"),
        "count": len(final_events),
        "events": final_events,
    }
    write_json(out_path, payload)
    try:
        logged_path = out_path.relative_to(PROJECT_ROOT)
    except ValueError:
        logged_path = out_path
    logger.info(
        "Saved %s (total=%d | ant=%d | macro=%d | earnings=%d | ai=%d | custom=%d)",
        logged_path,
        len(final_events),
        len(ant_events),
        len(macro_events),
        len(earnings_events),
        len(ai_events),
        len(custom_events),
    )
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Collect and merge market calendar events.")
    parser.add_argument("--date", default=None, help="Target date YYYY-MM-DD (default: today KST)")
    parser.add_argument("--skip-ai", action="store_true", help="Skip Gemini weekly news event extraction")
    args = parser.parse_args()
    collect_and_merge_events(target_date=args.date, skip_ai=args.skip_ai)


if __name__ == "__main__":
    main()
