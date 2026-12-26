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

SOURCE_INPUT_MAX_CHARS = 35000
SOURCE_DETAIL_MAX_OUTPUT_TOKENS = 8192
SUBSCRIPTION_KINDS = {"youtube", "naver_blog", "telegram"}


def get_gemini_client() -> genai.Client | None:
    """Create a Gemini API client if GEMINI_API_KEY is available."""
    load_env()
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        logger.warning("GEMINI_API_KEY is not set; using fallback text summaries.")
        return None
    return genai.Client(api_key=api_key)


def _salvage_source_summary_fields(raw_text: str) -> dict[str, str] | None:
    """Recover overview_summary and detailed_summary strings if a long JSON output was truncated or had unescaped breaks."""
    text = (raw_text or "").strip()
    if not text:
        return None

    def _unescape_json_fragment(s: str) -> str:
        return (
            s.replace("\\n", "\n")
            .replace("\\r", "")
            .replace("\\t", "  ")
            .replace('\\"', '"')
            .replace("\\\\", "\\")
            .strip()
        )

    ov = ""
    dt = ""
    m_ov = re.search(r'"overview_summary"\s*:\s*"((?:\\.|[^"\\])*)"', text, re.DOTALL)
    if m_ov:
        ov = _unescape_json_fragment(m_ov.group(1))
    m_dt = re.search(r'"detailed_summary"\s*:\s*"((?:\\.|[^"\\])*)"', text, re.DOTALL)
    if m_dt:
        dt = _unescape_json_fragment(m_dt.group(1))
    else:
        # Handle truncated closing quote near max_output_tokens limit
        m_dt_partial = re.search(r'"detailed_summary"\s*:\s*"(.*)$', text, re.DOTALL)
        if m_dt_partial:
            frag = re.sub(r'"\s*\}\s*```?\s*$', "", m_dt_partial.group(1))
            dt = _unescape_json_fragment(frag)

    if ov or dt:
        return {"overview_summary": ov, "detailed_summary": dt}
    return None


def _extract_json_payload(raw_text: str) -> Any:
    """Parse JSON safely even if wrapped in markdown code fences or containing raw control breaks."""
    text = (raw_text or "").strip()
    if not text:
        return None
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    for candidate in (
        text,
        (re.search(r"(\{.*\}|\[.*\])", text, re.DOTALL).group(1) if re.search(r"(\{.*\}|\[.*\])", text, re.DOTALL) else ""),
    ):
        if not candidate:
            continue
        for strict_flag in (True, False):
            try:
                return json.loads(candidate, strict=strict_flag)
            except json.JSONDecodeError:
                pass
    return _salvage_source_summary_fields(text)


def call_gemini_json(
    client: genai.Client | None,
    prompt: str,
    config: dict[str, Any] | None = None,
    max_output_tokens: int | None = None,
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
        token_budgets = [max_output_tokens, 4096] if (max_output_tokens and max_output_tokens > 4096) else [max_output_tokens]
        for tok in token_budgets:
            try:
                gen_kwargs: dict[str, Any] = {
                    "response_mime_type": "application/json",
                    "temperature": 0.2,
                }
                if tok:
                    gen_kwargs["max_output_tokens"] = int(tok)
                resp = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(**gen_kwargs),
                )
                parsed = _extract_json_payload(getattr(resp, "text", "") or "")
                if parsed is not None:
                    return parsed
                logger.warning("Gemini model %s returned non-JSON output.", model_name)
                break
            except Exception as exc:
                msg = str(exc)
                if tok and tok > 4096 and ("max_output_tokens" in msg or "INVALID_ARGUMENT" in msg or "400" in msg):
                    logger.info("Retrying %s with max_output_tokens=4096 after error: %s", model_name, msg[:120])
                    continue
                logger.warning("Gemini call failed on %s: %s", model_name, exc)
                break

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
    """Summarize each subscription source individually with high input/output budget for deep notes."""
    del batch_size  # Individual 1-call-per-source prevents output truncation across multiple sources
    for idx in indices:
        it = items[idx]
        content = (it.get("raw_text") or it.get("description") or "").strip()
        if len(content) > SOURCE_INPUT_MAX_CHARS:
            content = content[:SOURCE_INPUT_MAX_CHARS] + "..."

        payload_item = {
            "kind": it.get("kind", "youtube"),
            "source": it.get("source", ""),
            "title": it.get("title", ""),
            "transcript_unavailable": bool(it.get("transcript_unavailable", False)),
            "content": content,
        }

        prompt = (
            "너는 기관급 주식·거시경제 리서치 노트 작성자다. 아래 구독 소스 1건(유튜브·네이버 블로그·텔레그램)의 제목과 전체 원문/자막을 읽고, "
            "목록 카드용 짧은 개요(overview_summary)와 상세 모달용 심층 시황 노트(detailed_summary)를 JSON으로 작성하라.\n"
            "- 원문에 없는 수치·종목·사실을 절대 지어내지 말라.\n"
            '- 반드시 JSON 객체 1개 형식으로만 응답하라: {"overview_summary": "...", "detailed_summary": "..."}\n'
            "- JSON 문자열 안의 줄바꿈은 반드시 \\n 이스케이프로 표기해 JSON 파싱이 깨지지 않게 하라.\n\n"
            "[1] overview_summary 작성 규칙:\n"
            "- 목록 카드에 보여줄 간결한 2~3문장(100~180자)으로, 이 글/영상이 전체적으로 어떤 핵심 주제와 시장 흐름을 다루는지 직관적으로 요약하라.\n\n"
            "[2] detailed_summary 작성 규칙 (압축 요약 금지 — 원문의 핵심 논리와 데이터를 빠짐없이 복원하는 상세 시황 노트):\n"
            "- 아래 4개 소제목 중 원문에 실제 내용이 있는 항목만 순서대로 포함하라(해당 내용이 전혀 없는 소제목과 '언급 없음' 문구는 생성하지 말 것):\n"
            "### 1. 시장·거시 흐름\n"
            "(지수, 수급, 환율·금리, 미국장·외신 이슈 등 구체적 수치 유지)\n"
            "### 2. 언급 섹터·종목 및 상세 근거\n"
            "(원문에 나온 섹터·종목명, 상승/하락/주의 이유, 실적·가격·밸류에이션 수치를 종목·주제별 불릿(`- `)과 하위 불릿(`  - `)으로 누락 없이 정리)\n"
            "### 3. 주요 일정·체크포인트·리스크\n"
            "(언급된 날짜, 이벤트, 하방 변수)\n"
            "### 4. 작성자/채널 핵심 뷰 및 대응 전략\n"
            "(결론, 비중·매매 관점)\n"
            "- 필수 제약:\n"
            "  1) 원문에 나온 종목명, 구체적 수치(%, 금액, 날짜, 배수), 인과관계를 생략하거나 '등 여러 종목', '다양한 요인'처럼 뭉뚱그리지 말라.\n"
            "  2) 원문이 긴 시황 영상·글일수록 항목당 불릿(`- `)과 하위 불릿(`  - `)을 충분히 늘려 세부 논리까지 충실히 복원하라(임의로 3~5줄로 줄이지 말 것).\n"
            "  3) 미사여구·서론 없이 정보 밀도가 높은 간결한 개조식 문장(`- ...`)으로 작성하고, 핵심 종목명·수치는 `**굵게**` 강조할 수 있다.\n\n"
            f"입력 데이터:\n{json.dumps(payload_item, ensure_ascii=False)}"
        )

        result = call_gemini_json(
            client,
            prompt,
            config=cfg,
            max_output_tokens=SOURCE_DETAIL_MAX_OUTPUT_TOKENS,
        )

        ov = ""
        dt = ""
        if isinstance(result, dict):
            target = result
            if isinstance(result.get("summaries"), list) and result["summaries"]:
                first = result["summaries"][0]
                if isinstance(first, dict):
                    target = first
            ov = str(target.get("overview_summary") or target.get("summary") or "").strip()
            dt = str(target.get("detailed_summary") or "").strip()

        if ov or dt:
            ov_final = ov or _fallback_summary(it)
            dt_final = dt or ov_final
            items[idx]["overview_summary"] = ov_final
            items[idx]["detailed_summary"] = dt_final
            items[idx]["ai_summary"] = ov_final
            items[idx]["summary_mode"] = "gemini_single_deep"
        else:
            _apply_item_fallback(it, "fallback_partial")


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


def cluster_bottom_up_sectors(
    candidates: list[dict[str, Any]],
    tier1_news_pool: list[dict[str, Any]],
    config: dict[str, Any] | None = None,
    skip_ai: bool = False,
) -> list[dict[str, Any]] | None:
    """Cluster bottom-up candidate stocks into co-rising issue sectors using Gemini JSON output."""
    if skip_ai or not candidates:
        return None

    client = get_gemini_client()
    if client is None:
        return None

    cfg = config or load_config()
    cand_payload = [
        {
            "code": c["code"],
            "name": c["name"],
            "chg": c.get("change_pct"),
            "tv_eok": c.get("trading_value_eok"),
            "mcap_eok": c.get("market_cap_eok"),
            "hints": (c.get("theme_hints") or [])[:5],
        }
        for c in candidates
    ]
    news_payload = [
        {
            "idx": a["idx"],
            "title": a["title"],
            "codes": (a.get("matched_codes") or [])[:4],
        }
        for a in tier1_news_pool[:80]
        if "idx" in a
    ]

    prompt = (
        "너는 한국 증시 시황·수급 애널리스트다. 아래 당일 강세 후보 종목 리스트와 1순위 뉴스(직전 거래일 15:30 이후~현재)를 바탕으로, "
        "실제 당일 동반 상승 이슈·재료 기준으로 종목들을 바텀업 그룹핑하라.\n"
        "[필수 제약]\n"
        "1. 중복 배정 절대 금지: 1개 종목코드(code)는 오늘 가장 주된 상승 이슈 1개 섹터에만 배정하라.\n"
        "2. 동일 재료·수급 테마는 반드시 1개로 통합하라 (예: 원자력발전+원전해체 → '원전·원전해체', 희귀금속+비철금속 → '희토류·핵심광물').\n"
        "3. '지주사', '밸류업', '부동산 보유 자산주', '그룹주', '대형주', '종합상사' 같은 정적 태그는 1순위 뉴스에 당일 직접 상승 원인으로 명시되지 않은 한 절대 생성하지 말라.\n"
        "4. 등락률 +8% 이상 & 거래대금 500억 이상(장중 200억) 대장주나 상한가·신규상장·실적/수주 급등주는 절대 누락하지 말라. 동반 종목과 묶이거나, 개별 호재라면 1순위 뉴스 실제 원인 기준 단독 1종목 섹터(예: '시멘트·개별실적', '신규상장·바이오/솔루션')로 포함하라.\n"
        "5. 기존 Naver hints는 참고만 하고, 반드시 tier1_news의 실제 상승 원인을 최우선 근거로 분류하라.\n"
        "6. 없는 수치·사실을 지어내지 말고, 너는 수치 계산 없이 섹터명·요약·종목코드·사용 뉴스 인덱스만 JSON으로 반환하라.\n"
        '- 반드시 JSON 형식 {"sectors": [{"name": "이슈/섹터명", "summary": "오늘 상승 배경 1문장 한국어 요약(45~65자)", "codes": ["000000"], "news_indices": [0, 3]}]} 로만 응답하라.\n\n'
        f"후보 종목:\n{json.dumps(cand_payload, ensure_ascii=False)}\n\n"
        f"1순위 뉴스:\n{json.dumps(news_payload, ensure_ascii=False)}"
    )

    result = call_gemini_json(client, prompt, config=cfg)
    if not isinstance(result, dict):
        return None
    raw_sectors = result.get("sectors")
    if not isinstance(raw_sectors, list) or not raw_sectors:
        return None

    parsed: list[dict[str, Any]] = []
    for entry in raw_sectors:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        codes = [str(c).strip() for c in (entry.get("codes") or []) if str(c).strip()]
        if not name or not codes:
            continue
        raw_indices = entry.get("news_indices") or []
        news_indices: list[int] = []
        for x in raw_indices:
            if isinstance(x, int):
                news_indices.append(x)
            elif isinstance(x, str) and x.strip().isdigit():
                news_indices.append(int(x.strip()))
        parsed.append(
            {
                "name": name,
                "summary": str(entry.get("summary") or "").strip(),
                "codes": codes,
                "news_indices": news_indices,
            }
        )

    return parsed or None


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
