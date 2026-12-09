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


def _fallback_summary(item: dict[str, Any]) -> str:
    """Generate a clean extractive fallback when AI summary is unavailable."""
    raw = (item.get("raw_text") or item.get("description") or item.get("title") or "").strip()
    raw = re.sub(r"\s+", " ", raw)
    if not raw:
        return item.get("title", "")
    if len(raw) > 220:
        return raw[:217].rstrip() + "..."
    return raw


def summarize_items_batch(
    items: list[dict[str, Any]],
    config: dict[str, Any] | None = None,
    skip_ai: bool = False,
) -> list[dict[str, Any]]:
    """Batch-summarize news articles and subscription source posts that lack ai_summary."""
    if not items:
        return items

    cfg = config or load_config()
    batch_size = max(1, int(cfg.get("ai", {}).get("batch_size", 12)))

    pending_indices = [idx for idx, item in enumerate(items) if not item.get("ai_summary")]
    if not pending_indices:
        return items

    if skip_ai:
        for idx in pending_indices:
            items[idx]["ai_summary"] = _fallback_summary(items[idx])
            items[idx]["summary_mode"] = "fallback_skipped"
        return items

    client = get_gemini_client()
    if client is None:
        for idx in pending_indices:
            items[idx]["ai_summary"] = _fallback_summary(items[idx])
            items[idx]["summary_mode"] = "fallback_no_key"
        return items

    for start in range(0, len(pending_indices), batch_size):
        chunk_indices = pending_indices[start : start + batch_size]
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
            "너는 주식·거시경제 전문 애널리스트다. 아래 입력 배열의 각 뉴스/구독 콘텐츠를 읽고 "
            "투자자 관점에서 핵심 수치·종목·이슈·배경이 드러나도록 2~4문장(약 120~240자)의 간결한 한국어 요약을 작성하라.\n"
            "- '이 기사는/영상은 ~에 대해 다룹니다' 같은 불필요한 서두를 금지한다.\n"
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
                items[idx]["ai_summary"] = _fallback_summary(items[idx])
                items[idx]["summary_mode"] = "fallback_partial"

    logger.info("Batch summarized %d items (batch_size=%d)", len(pending_indices), batch_size)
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
        payload.append(
            {
                "id": str(idx),
                "sector": name,
                "change_pct": sec.get("change_pct"),
                "top_stocks": top_stocks,
                "news_headlines": hints.get(name, [])[:3],
            }
        )

    prompt = (
        "너는 한국 증시 시황 애널리스트다. 아래 당일 강세 섹터/테마 목록과 소속 강세주·뉴스 헤드라인을 참고해 "
        "각 섹터의 당일 상승 배경을 1문장(50자 내외) 한국어로 요약하라.\n"
        "- 뉴스 헤드라인 근거가 명확하면 모멘텀 요인을 짚고, 없으면 강세 주도주 흐름 위주로 간결히 작성하라.\n"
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
