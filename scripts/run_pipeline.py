"""Integrated pipeline runner for pre_market, regular_close, after_market, and final_close."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.collect_events import collect_and_merge_events
from scripts.collect_market import VALID_MODES, collect_market, rebuild_data_index
from scripts.collect_news_sources import collect_news_and_sources, mark_keys_seen
from scripts.summarize_ai import summarize_items_batch, summarize_sectors_batch
from scripts.utils import (
    DAILY_DIR,
    DATA_DIR,
    get_logger,
    load_config,
    load_env,
    now_kst,
    write_json,
)

logger = get_logger("run_pipeline")

BUCKET_FOR_MODE = {
    "pre_market": "pre_market",
    "regular_close": "regular_close",
    "after_market": "after_market_diff",
    "final_close": "final_diff",
    "all": "regular_close",
}


def _strip_heavy_fields(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop raw full-transcript/body text after summarization to keep daily JSON lean."""
    cleaned: list[dict[str, Any]] = []
    for it in items:
        copy_item = {k: v for k, v in it.items() if k != "raw_text"}
        cleaned.append(copy_item)
    return cleaned


def _append_unique_by_id(existing: list[dict[str, Any]], additions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Append items into bucket list without duplicating IDs."""
    seen_ids = {item.get("id") for item in existing if item.get("id")}
    merged = list(existing)
    for item in additions:
        iid = item.get("id")
        if iid and iid in seen_ids:
            continue
        if iid:
            seen_ids.add(iid)
        merged.append(item)
    return merged


def run_pipeline(
    mode: str = "all",
    target_date: str | None = None,
    skip_ai: bool = False,
    force_kr: bool = False,
) -> dict[str, Any]:
    """Execute market collection, diff news/sources, batch AI summarization, and event sync."""
    if mode not in VALID_MODES:
        raise ValueError(f"Invalid mode '{mode}'. Must be one of {VALID_MODES}.")

    load_env()
    config = load_config()
    date_str = target_date or now_kst().strftime("%Y-%m-%d")
    daily_path = DAILY_DIR / f"{date_str}.json"

    logger.info("=== Starting pipeline: mode=%s, date=%s, skip_ai=%s ===", mode, date_str, skip_ai)

    # 1. Market data collection (updates prices, indices, sectors, KR pools, NXT)
    daily = collect_market(mode=mode, target_date=date_str, force_kr=force_kr)

    # 2. News & Subscription Sources Diff collection + Stock news linking
    diff = collect_news_and_sources(mode=mode, daily_data=daily)
    new_news = diff.get("news", [])
    new_sources = diff.get("sources", [])
    sector_hints = diff.get("sector_news_hints", {})
    seen_keys = diff.get("seen_keys", [])

    # 3. Batch AI Summarization
    # Note: In final_close (20:05), existing 16:05 + 19:30 news/sources/sectors already have summaries,
    # so only newly discovered final_diff items (and any unsummarized sectors) trigger Gemini.
    if new_news or new_sources:
        combined_pending = new_news + new_sources
        summarize_items_batch(combined_pending, config=config, skip_ai=skip_ai)
        new_news = _strip_heavy_fields(combined_pending[: len(new_news)])
        new_sources = _strip_heavy_fields(combined_pending[len(new_news) :])
    else:
        logger.info("No new news/source items for mode=%s; skipping item AI calls.", mode)

    if mode in ("regular_close", "final_close", "all") and daily.get("sectors", {}).get("items"):
        daily["sectors"]["items"] = summarize_sectors_batch(
            daily["sectors"]["items"],
            sector_news_hints=sector_hints,
            config=config,
            skip_ai=skip_ai,
        )

    # 4. Merge into daily JSON buckets (preserving earlier stage buckets)
    bucket = BUCKET_FOR_MODE[mode]
    daily.setdefault("news", {})
    daily.setdefault("sources", {})
    for b in ("pre_market", "regular_close", "after_market_diff", "final_diff"):
        daily["news"].setdefault(b, [])
        daily["sources"].setdefault(b, [])

    daily["news"][bucket] = _append_unique_by_id(daily["news"][bucket], new_news)
    daily["sources"][bucket] = _append_unique_by_id(daily["sources"][bucket], new_sources)
    daily["updated_at"] = now_kst().isoformat(timespec="seconds")

    write_json(daily_path, daily)
    rebuild_data_index(DAILY_DIR, DATA_DIR / "index.json", config=config)

    if seen_keys:
        mark_keys_seen(seen_keys, stage=mode)

    # 5. Events collection & permanent merge (pre_market, final_close, all)
    if mode in ("pre_market", "final_close", "all"):
        collect_and_merge_events(target_date=date_str, skip_ai=skip_ai)

    logger.info(
        "=== Finished pipeline: mode=%s | added_news=%d | added_sources=%d ===",
        mode,
        len(new_news),
        len(new_sources),
    )
    return daily


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the stock-briefing daily update pipeline.")
    parser.add_argument(
        "--mode",
        choices=VALID_MODES,
        default="all",
        help="Execution stage mode (default: all)",
    )
    parser.add_argument(
        "--date",
        default=None,
        help="Target KST date YYYY-MM-DD (default: today KST)",
    )
    parser.add_argument(
        "--skip-ai",
        action="store_true",
        help="Skip Gemini API calls and use extractive fallbacks",
    )
    parser.add_argument(
        "--force-kr",
        action="store_true",
        help="Force KR market collection even if market status indicates closed/holiday",
    )
    args = parser.parse_args()
    run_pipeline(
        mode=args.mode,
        target_date=args.date,
        skip_ai=args.skip_ai,
        force_kr=args.force_kr,
    )


if __name__ == "__main__":
    main()
