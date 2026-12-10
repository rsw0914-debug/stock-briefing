"""Google Gemini Batch AI summarization and event extraction module."""

from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from google import genai
from google.genai import types

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.utils import get_logger, load_config, load_env

logger = get_logger("summarize_ai")


def get_gemini_client() -> genai.Client | None:
    """Create a Gemini API client if GEMINI_API_KEY is available."""
    load_env()
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        logger.warning("GEMINI_API_KEY is not set; using fallback text summaries.")
        return None
    return genai.Client(api_key=api_key)


def _extract_json_payload(raw_text: str) -> Any:
    """Parse JSON safely even if wrapped in markdown code fences."""
    text = (raw_text or "").strip()
    if not text:
        return None
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"(\{.*\}|\[.*\])", text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(1))
            except json.JSONDecodeError:
                return None
    return None


def call_gemini_json(
    client: genai.Client | None,
    prompt: str,
    config: dict[str, Any] | None = None,
) -> Any:
    """Invoke Gemini with JSON response mode and automatic model fallback."""
    if client is None:
        return None

    cfg = config or load_config()
    ai_cfg = cfg.get("ai", {})
    primary = ai_cfg.get("model", "gemini-3.5-flash")
    fallbacks = ai_cfg.get("fallback_models", ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"])
    model_candidates = list(dict.fromkeys([primary, *fallbacks]))

    for model_name in model_candidates:
        try:
            resp = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.2,
                ),
            )
            parsed = _extract_json_payload(getattr(resp, "text", "") or "")
            if parsed is not None:
                return parsed
            logger.warning("Gemini model %s returned non-JSON output.", model_name)
        except Exception as exc:
            logger.warning("Gemini call failed on %s: %s", model_name, exc)

    return None


SUBSCRIPTION_KINDS = {"youtube", "naver_blog", "telegram"}


def _fallback_summary(item: dict[str, Any]) -> str:
    """Generate a clean extractive fallback when AI summary is unavailable."""
    raw = (item.get("raw_text") or item.get("description") or item.get("title") or "").strip()
    raw = re.sub(r"\s+", " ", raw)
    if not raw:
        return item.get("title", "")
    if len(raw) > 220:
        return raw[:217].rstrip() + "..."
    return raw


def _fallback_source_summaries(item: dict[str, Any]) -> tuple[str, str]:
    """Generate clean overview and detailed Markdown fallbacks for subscription sources."""
    overview = _fallback_summary(item)
    raw = (item.get("raw_text") or item.get("description") or item.get("title") or "").strip()
    raw_clean = re.sub(r"\s+", " ", raw)
    excerpt = (raw_clean[:700].rstrip() + "...") if len(raw_clean) > 700 else raw_clean
    detailed = (
        "### 핵심 주제별 정리\n"
        f"- {overview}\n\n"
        "### 원문 본문 발췌\n"
        f"- {excerpt or item.get('title', '')}"
    )
    return overview, detailed


def _apply_item_fallback(item: dict[str, Any], reason: str) -> None:
    """Populate fallback summary fields according to whether item is news or subscription source."""
    if item.get("kind") in SUBSCRIPTION_KINDS:
        overview, detailed = _fallback_source_summaries(item)
        item["overview_summary"] = overview
        item["detailed_summary"] = detailed
        item["ai_summary"] = overview
    else:
        item["ai_summary"] = _fallback_summary(item)
    item["summary_mode"] = reason


def _summarize_news_chunks(
    client: genai.Client,
    items: list[dict[str, Any]],
    indices: list[int],
    batch_size: int,
    cfg: dict[str, Any],
) -> None:
    """Batch-summarize market/stock news articles into concise 2-4 line ai_summary."""
    for start in range(0, len(indices), batch_size):
        chunk_indices = indices[start : start + batch_size]
        payload_items = []
        for idx in chunk_indices:
            it = items[idx]
            content = (it.get("raw_text") or it.get("description") or "").strip()
            if len(content) > 1800:
                content = content[:1800] + "..."
            payload_items.append(
                {
                    "id": str(idx),
                    "kind": it.get("kind", "news"),
                    "source": it.get("source", ""),
                    "title": it.get("title", ""),
                    "content": content,
                }
            )

        prompt = (
            "너는 주식·거시경제 전문 애널리스트다. 아래 입력 배열의 각 뉴스 기사를 읽고 "
            "투자자 관점에서 핵심 수치·종목·이슈·배경이 드러나도록 2~4문장(약 120~240자)의 간결한 한국어 요약을 작성하라.\n"
            "- '이 기사는 ~에 대해 다룹니다' 같은 불필요한 서두를 금지한다.\n"
            "- 원문에 없는 수치나 사실을 지어내지 말라.\n"
            "- 반드시 아래 JSON 형식으로만 응답하라:\n"
            '{"summaries": [{"id": "인덱스문자열", "summary": "2~4줄 핵심 요약"}]}\n\n'
            f"입력 데이터:\n{json.dumps(payload_items, ensure_ascii=False)}"
        )

        result = call_gemini_json(client, prompt, config=cfg)
        summary_map: dict[str, str] = {}
        if isinstance(result, dict):
            for entry in result.get("summaries", []):
                eid = str(entry.get("id", "")).strip()
                ssum = str(entry.get("summary", "")).strip()
                if eid and ssum:
                    summary_map[eid] = ssum

        for idx in chunk_indices:
            sid = str(idx)
            if sid in summary_map:
                items[idx]["ai_summary"] = summary_map[sid]
                items[idx]["summary_mode"] = "gemini_batch"
            else:
                _apply_item_fallback(items[idx], "fallback_partial")


def _summarize_source_chunks(
    client: genai.Client,
    items: list[dict[str, Any]],
    indices: list[int],
    batch_size: int,
    cfg: dict[str, Any],
) -> None:
    """Batch-summarize subscription sources into 2-stage overview_summary and detailed_summary."""
    source_batch_size = min(batch_size, 4)
    for start in range(0, len(indices), source_batch_size):
        chunk_indices = indices[start : start + source_batch_size]
        payload_items = []
        for idx in chunk_indices:
            it = items[idx]
            content = (it.get("raw_text") or it.get("description") or "").strip()
            if len(content) > 7500:
                content = content[:7500] + "..."
            payload_items.append(
                {
                    "id": str(idx),
                    "kind": it.get("kind", "youtube"),
                    "source": it.get("source", ""),
                    "title": it.get("title", ""),
                    "content": content,
                }
            )

        prompt = (
            "너는 주식·거시경제 전문 시황 애널리스트다. 아래 구독 소스(유튜브·네이버 블로그·텔레그램)의 제목과 원문/자막을 읽고 "
            "목록 카드용 개요(overview_summary)와 상세 보기 모달용 심층 정리(detailed_summary)를 각각 작성하라.\n"
            "- 원문에 없는 수치·종목·사실을 절대 지어내지 말라.\n"
            "- 반드시 아래 JSON 형식으로만 응답하라:\n"
            '{"summaries": [{"id": "인덱스문자열", "overview_summary": "목록용 2~3줄 개요", "detailed_summary": "상세 모달용 구조화 마크다운"}]}\n\n'
            "[작성 지침]\n"
            "1. overview_summary: 세부 수치를 억지로 압축해 넣기보다 '이 영상/글이 전체적으로 어떤 주제와 흐름을 다루는지' 직관적으로 파악되는 2~3문장(약 100~180자).\n"
            "2. detailed_summary: 시황 정리 및 투자 아이디어가 누락되지 않도록 마크다운 소제목(`###`)과 불릿(`-`)을 사용해 아래 항목으로 체계적으로 정리하라(원문에 해당 내용이 전혀 없으면 해당 섹션은 간략히 생략):\n"
            "### 핵심 주제별 정리\n- 다뤄진 주요 시장 흐름과 논점\n"
            "### 언급 종목 · 섹터\n- 언급된 종목명, 업종/섹터, 수급 또는 주가 반응\n"
            "### 주요 근거 · 수치\n- 거시지표, 실적, 금리, 환율, 목표가 등 핵심 숫자\n"
            "### 결론 및 대응 전략\n- 핵심 결론 및 향후 체크포인트\n\n"
            f"입력 데이터:\n{json.dumps(payload_items, ensure_ascii=False)}"
        )

        result = call_gemini_json(client, prompt, config=cfg)
        summary_map: dict[str, tuple[str, str]] = {}
        if isinstance(result, dict):
            for entry in result.get("summaries", []):
                eid = str(entry.get("id", "")).strip()
                if not eid.isdigit():
                    continue
                idx_num = int(eid)
                if not (0 <= idx_num < len(items)):
                    continue
                ov = str(entry.get("overview_summary") or entry.get("summary") or "").strip()
                dt = str(entry.get("detailed_summary") or "").strip()
                if ov or dt:
                    summary_map[eid] = (ov or _fallback_summary(items[idx_num]), dt or ov)

        for idx in chunk_indices:
            sid = str(idx)
            if sid in summary_map:
                ov, dt = summary_map[sid]
                items[idx]["overview_summary"] = ov
                items[idx]["detailed_summary"] = dt
                items[idx]["ai_summary"] = ov
                items[idx]["summary_mode"] = "gemini_batch"
            else:
                _apply_item_fallback(items[idx], "fallback_partial")


def summarize_items_batch(
    items: list[dict[str, Any]],
    config: dict[str, Any] | None = None,
    skip_ai: bool = False,
) -> list[dict[str, Any]]:
    """Batch-summarize news articles and subscription source posts (with 2-stage source summaries)."""
    if not items:
        return items

    cfg = config or load_config()
    batch_size = max(1, int(cfg.get("ai", {}).get("batch_size", 12)))

    news_pending = [
        idx
        for idx, item in enumerate(items)
        if item.get("kind") not in SUBSCRIPTION_KINDS and not item.get("ai_summary")
    ]
    source_pending = [
        idx
        for idx, item in enumerate(items)
        if item.get("kind") in SUBSCRIPTION_KINDS
        and (not item.get("overview_summary") or not item.get("detailed_summary"))
    ]
    total_pending = len(news_pending) + len(source_pending)
    if not total_pending:
        return items

    if skip_ai:
        for idx in news_pending + source_pending:
            _apply_item_fallback(items[idx], "fallback_skipped")
        return items

    client = get_gemini_client()
    if client is None:
        for idx in news_pending + source_pending:
            _apply_item_fallback(items[idx], "fallback_no_key")
        return items

    if news_pending:
        _summarize_news_chunks(client, items, news_pending, batch_size, cfg)
    if source_pending:
        _summarize_source_chunks(client, items, source_pending, batch_size, cfg)

    logger.info(
        "Batch summarized %d news + %d sources",
        len(news_pending),
        len(source_pending),
    )
    return items


def summarize_sectors_batch(
    sectors: list[dict[str, Any]],
    sector_news_hints: dict[str, list[str]] | None = None,
    config: dict[str, Any] | None = None,
    skip_ai: bool = False,
) -> list[dict[str, Any]]:
    """Generate a 1-line AI rally background summary per strong sector in a single batch call."""
    if not sectors:
        return sectors

    pending = [sec for sec in sectors if not sec.get("ai_summary")]
    if not pending:
        return sectors

    def _sector_fallback(sec: dict[str, Any]) -> str:
        top_stocks = [
            f"{s['name']}({s['change_pct']:+.1f}%)"
            for s in sec.get("stocks", [])[:3]
            if s.get("name")
        ]
        if top_stocks:
            return f"주요 상승 종목: {', '.join(top_stocks)} 중심 섹터 강세"
        return f"당일 테마 평균 {sec.get('change_pct', 0):+.2f}% 상승"

    if skip_ai:
        for sec in pending:
            sec["ai_summary"] = _sector_fallback(sec)
        return sectors

    client = get_gemini_client()
    if client is None:
        for sec in pending:
            sec["ai_summary"] = _sector_fallback(sec)
        return sectors

    cfg = config or load_config()
    hints = sector_news_hints or {}
    payload = []
    for idx, sec in enumerate(pending):
        name = sec.get("name", "")
        top_stocks = [
            f"{s['name']}({s['change_pct']:+.2f}%, {s.get('trading_value_eok', 0)}억)"
            for s in sec.get("stocks", [])[:5]
        ]
        related_titles = [
            n.get("title", "").strip()
            for n in sec.get("related_news", [])
            if n.get("title")
        ]
        combined_headlines = list(dict.fromkeys([*related_titles, *hints.get(name, [])]))[:5]
        payload.append(
            {
                "id": str(idx),
                "sector": name,
                "change_pct": sec.get("change_pct"),
                "top_stocks": top_stocks,
                "news_headlines": combined_headlines,
            }
        )

    prompt = (
        "너는 한국 증시 시황 애널리스트다. 아래 당일 강세 섹터/테마 목록과 소속 강세주·근거 뉴스 헤드라인을 참고해 "
        "각 섹터의 당일 상승 배경과 핵심 재료를 1문장(50~65자 내외) 한국어로 요약하라.\n"
        "- news_headlines에 실제 뉴스 재료(수주·실적·정책·신제품·테마 모멘텀 등)가 드러나면 이를 우선 반영하고, 없으면 주도주 흐름 위주로 간결히 작성하라.\n"
        "- 없는 사실을 추측·과장하지 말라.\n"
        '- 반드시 JSON 형식 {"summaries": [{"id": "0", "summary": "1줄 요약"}]} 으로 응답하라.\n\n'
        f"입력:\n{json.dumps(payload, ensure_ascii=False)}"
    )

    result = call_gemini_json(client, prompt, config=cfg)
    summary_map: dict[str, str] = {}
    if isinstance(result, dict):
        for entry in result.get("summaries", []):
            eid = str(entry.get("id", "")).strip()
            ssum = str(entry.get("summary", "")).strip()
            if eid and ssum:
                summary_map[eid] = ssum

    for idx, sec in enumerate(pending):
        sec["ai_summary"] = summary_map.get(str(idx)) or _sector_fallback(sec)

    logger.info("Batch summarized %d sectors", len(pending))
    return sectors


def extract_events_from_articles(
    articles: list[dict[str, Any]],
    target_date: str,
    config: dict[str, Any] | None = None,
    skip_ai: bool = False,
) -> list[dict[str, Any]]:
    """Extract upcoming 2-week structured market events from weekly schedule news articles."""
    if not articles or skip_ai:
        return []

    client = get_gemini_client()
    if client is None:
        return []

    cfg = config or load_config()
    try:
        base_dt = datetime.strptime(target_date, "%Y-%m-%d")
    except ValueError:
        return []
    min_date = (base_dt - timedelta(days=1)).strftime("%Y-%m-%d")
    max_date = (base_dt + timedelta(days=15)).strftime("%Y-%m-%d")

    trimmed = []
    for art in articles[:12]:
        trimmed.append(
            {
                "title": art.get("title", ""),
                "published_at": art.get("published_at", ""),
                "url": art.get("url", ""),
                "snippet": (art.get("description") or art.get("raw_text") or "")[:900],
            }
        )

    prompt = (
        f"오늘 날짜(KST)는 {target_date}이다. 아래 주간 증시 일정 기사들을 분석해 "
        f"{target_date} ~ {max_date} (향후 약 2주) 내 예정된 주요 일정을 JSON으로 추출하라.\n"
        "카테고리는 반드시 다음 3가지 중 하나로 분류한다:\n"
        "1) '거시지표': FOMC, 금통위, CPI, PPI, 고용지표, GDP, 수출입 등\n"
        "2) '실적발표': 한·미 빅테크 및 주요 기업 실적·가이던스 발표\n"
        "3) '주요 이벤트': 다음 3대 기준에 해당하는 핵심 비정형 이벤트만 선별\n"
        "   - 글로벌 산업 행사 (CES, GTC, MWC, Computex, WWDC, SEMICON 등)\n"
        "   - 지정학·통상 (정상회담, 관세 발효·협상, 수출 규제, G7/G20 등)\n"
        "   - 핵심 인물 이벤트 (빅테크 CEO 방한·기조연설·의회 증언, 연준 의장 연설 등)\n\n"
        "규칙:\n"
        "- 기사에 구체적 날짜(월/일 또는 요일)가 확인되는 항목만 추출하고, 불확실한 날짜는 추측하지 말라.\n"
        "- 중복 일정은 1건으로 합쳐라.\n"
        '- JSON 출력 형식: {"events": [{"date": "YYYY-MM-DD", "title": "일정 제목", '
        '"category": "거시지표|실적발표|주요 이벤트", "importance": "high|medium", '
        '"description": "핵심 내용 1줄", "source_url": "기사 URL"}]}\n\n'
        f"기사 목록:\n{json.dumps(trimmed, ensure_ascii=False)}"
    )

    result = call_gemini_json(client, prompt, config=cfg)
    if not isinstance(result, dict):
        return []

    valid_categories = {"거시지표", "실적발표", "주요 이벤트"}
    extracted: list[dict[str, Any]] = []
    for ev in result.get("events", []):
        ev_date = str(ev.get("date", "")).strip()
        title = str(ev.get("title", "")).strip()
        cat = str(ev.get("category", "")).strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", ev_date):
            continue
        if not (min_date <= ev_date <= max_date) or not title:
            continue
        if cat not in valid_categories:
            cat = "주요 이벤트"
        imp = str(ev.get("importance", "medium")).lower()
        if imp not in ("high", "medium", "low"):
            imp = "medium"

        extracted.append(
            {
                "date": ev_date,
                "title": title,
                "category": cat,
                "importance": imp,
                "description": str(ev.get("description", "")).strip(),
                "url": str(ev.get("source_url", "")).strip(),
                "origin": "ai_news_extract",
            }
        )

    logger.info("AI extracted %d upcoming events from %d schedule articles", len(extracted), len(trimmed))
    return extracted


def _normalize_session_label(item: dict[str, Any]) -> str:
    """Normalize news session badge into one of 장전/장중/본장/장후."""
    stage = str(item.get("stage") or "").strip()
    badge = str(item.get("stage_badge") or "").strip()
    if stage == "pre_market" or "장전" in badge:
        return "장전"
    if stage == "midday" or "장중" in badge:
        return "장중"
    if stage in ("after_market", "final_close") or "장후" in badge or "마감" in badge:
        return "장후"
    return "본장"


def _fallback_key_news(candidates: list[dict[str, Any]], max_items: int = 5) -> list[dict[str, Any]]:
    """Deterministic fallback selecting distinct top articles when AI curation is skipped or fails."""
    picks: list[dict[str, Any]] = []
    seen_fp: set[str] = set()
    for art in candidates:
        title = str(art.get("title") or "").strip()
        if not title:
            continue
        fp = re.sub(r"[^0-9a-zA-Z가-힣]", "", title).lower()[:24]
        if fp and fp in seen_fp:
            continue
        if fp:
            seen_fp.add(fp)
        picks.append(
            {
                "headline": title,
                "summary": str(art.get("ai_summary") or art.get("description") or title).strip(),
                "impact_tag": "시장주요",
                "source_title": title,
                "url": str(art.get("url") or "").strip(),
                "press": str(art.get("source") or "").strip(),
                "published_at": str(art.get("published_at") or "").strip(),
                "session": _normalize_session_label(art),
            }
        )
        if len(picks) >= max_items:
            break
    return picks


def curate_key_news(
    all_news: list[dict[str, Any]],
    sectors: list[dict[str, Any]] | None = None,
    config: dict[str, Any] | None = None,
    skip_ai: bool = False,
    max_items: int = 5,
) -> list[dict[str, Any]]:
    """Deduplicate overlapping reports and select up to 5 highest-impact day issues in 1 Gemini call."""
    if not all_news:
        return []

    sorted_news = sorted(
        all_news,
        key=lambda x: str(x.get("published_at") or ""),
        reverse=True,
    )
    candidates: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for art in sorted_news:
        url = str(art.get("url") or "").strip()
        title = str(art.get("title") or "").strip()
        if not title:
            continue
        if url and url in seen_urls:
            continue
        if url:
            seen_urls.add(url)
        candidates.append(art)
        if len(candidates) >= 45:
            break

    if not candidates:
        return []
    if skip_ai:
        return _fallback_key_news(candidates, max_items=max_items)

    client = get_gemini_client()
    if client is None:
        return _fallback_key_news(candidates, max_items=max_items)

    cfg = config or load_config()
    candidates_payload = [
        {
            "id": str(idx),
            "session": _normalize_session_label(art),
            "press": str(art.get("source") or "").strip(),
            "published_at": str(art.get("published_at") or "").strip(),
            "title": str(art.get("title") or "").strip(),
            "summary": str(art.get("ai_summary") or art.get("description") or "")[:240],
        }
        for idx, art in enumerate(candidates)
    ]
    sector_ctx = [
        {
            "name": sec.get("name", ""),
            "change_pct": sec.get("change_pct"),
            "ai_summary": sec.get("ai_summary", ""),
        }
        for sec in (sectors or [])[:6]
    ]

    prompt = (
        "너는 한국·미국 증시 수석 에디터다. 아래 당일 시장·종목 뉴스 목록(장전/장중/본장/장후 포함)과 강세 섹터 참고 정보를 읽고, "
        "같은 이슈를 다룬 중복 보도를 하나로 통합한 뒤 당일 지수·강세 섹터·거시경제에 가장 파급력이 큰 핵심 이슈 최대 5건만 선정하라.\n"
        "- 동일 사건·지표·종목 급등에 대한 여러 언론사의 기사는 대표 기사 1건(rep_id)으로 묶고, 서로 다른 독립 이슈로 최대 5건을 구성하라.\n"
        "- 원문에 없는 수치나 사실을 지어내지 말라.\n"
        "- 반드시 아래 JSON 형식으로만 응답하라:\n"
        '{"key_news": [{"rep_id": "대표기사id문자열", "headline": "핵심 이슈 제목(38자 내외)", '
        '"summary": "시장·섹터·지수 영향 중심 2~3문장(110~190자) 핵심 정리", '
        '"impact_tag": "거시경제|반도체|강세섹터|미국증시|수급|정책|특징주|원자재"}]}\n\n'
        f"강세 섹터 참고:\n{json.dumps(sector_ctx, ensure_ascii=False)}\n\n"
        f"당일 뉴스 목록:\n{json.dumps(candidates_payload, ensure_ascii=False)}"
    )

    result = call_gemini_json(client, prompt, config=cfg)
    if not isinstance(result, dict):
        return _fallback_key_news(candidates, max_items=max_items)

    curated: list[dict[str, Any]] = []
    used_rep_ids: set[int] = set()
    used_urls: set[str] = set()
    for entry in result.get("key_news", []):
        rep_str = str(entry.get("rep_id", "")).strip()
        if not rep_str.isdigit():
            continue
        rep_idx = int(rep_str)
        if not (0 <= rep_idx < len(candidates)) or rep_idx in used_rep_ids:
            continue

        rep_art = candidates[rep_idx]
        rep_url = str(rep_art.get("url") or "").strip()
        if rep_url and rep_url in used_urls:
            continue

        used_rep_ids.add(rep_idx)
        if rep_url:
            used_urls.add(rep_url)

        headline = str(entry.get("headline") or "").strip() or str(rep_art.get("title") or "").strip()
        summary = str(entry.get("summary") or "").strip() or str(
            rep_art.get("ai_summary") or rep_art.get("description") or ""
        ).strip()
        impact_tag = str(entry.get("impact_tag") or "시장주요").strip()[:12]

        curated.append(
            {
                "headline": headline,
                "summary": summary,
                "impact_tag": impact_tag or "시장주요",
                "source_title": str(rep_art.get("title") or "").strip(),
                "url": rep_url,
                "press": str(rep_art.get("source") or "").strip(),
                "published_at": str(rep_art.get("published_at") or "").strip(),
                "session": _normalize_session_label(rep_art),
            }
        )
        if len(curated) >= max_items:
            break

    if not curated:
        return _fallback_key_news(candidates, max_items=max_items)

    logger.info("AI curated %d top key_news from %d day articles", len(curated), len(candidates))
    return curated
