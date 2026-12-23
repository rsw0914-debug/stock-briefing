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
from scripts.collect_market import (
    SECTOR_MIN_STOCK_TRADING_VALUE_EOK,
    SECTOR_MIN_STOCK_TRADING_VALUE_MIDDAY_EOK,
    SECTOR_NEWS_MAX_AGE_DAYS,
    VALID_MODES,
    build_fallback_sector_groups,
    collect_market,
    default_daily_skeleton,
    finalize_clustered_sectors,
    get_sector_min_trading_value,
    rebuild_data_index,
)
from scripts.collect_news_sources import (
    canonicalize_url,
    collect_candidate_tier1_news,
    collect_news_and_sources,
    hydrate_sector_related_news,
    make_dedup_key,
    mark_keys_seen,
    refresh_pending_youtube_sources,
)
from scripts.summarize_ai import (
    cluster_bottom_up_sectors,
    curate_key_news,
    summarize_items_batch,
    summarize_sectors_batch,
)
from scripts.utils import (
    DATA_DIR,
    get_http_session,
    get_logger,
    load_config,
    load_env,
    now_kst,
    read_json,
    write_json,
)

logger = get_logger("run_pipeline")

PIPELINE_MODES = (*VALID_MODES, "news_sync", "auto")

SESSION_ALIASES = {
    "premarket": "pre_market",
    "regular": "regular_close",
    "after": "after_market",
    "closing": "final_close",
    "final": "final_close",
}


def resolve_session_alias(name: str | None) -> str:
    """Normalize external trigger session aliases (e.g. premarket/regular/after/closing) to pipeline modes."""
    cleaned = (name or "").strip().lower()
    if not cleaned:
        return "auto"
    return SESSION_ALIASES.get(cleaned, cleaned)


def infer_mode_for_kst(hhmm: str | None = None) -> str:
    """Resolve current KST HH:MM to scheduled briefing mode (08:23/11:22/15:57/18:57/20:57)."""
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

ALL_NEWS_BUCKETS = ("final_diff", "after_market_diff", "regular_close", "midday", "pre_market")

BUCKET_FOR_MODE = {
    "pre_market": "pre_market",
    "midday": "midday",
    "regular_close": "regular_close",
    "after_market": "after_market_diff",
    "final_close": "final_diff",
    "all": "regular_close",
}


def _flatten_daily_news(daily: dict[str, Any]) -> list[dict[str, Any]]:
    """Collect all news items across all stage buckets of a day."""
    news_map = daily.get("news", {})
    if not isinstance(news_map, dict):
        return []
    combined: list[dict[str, Any]] = []
    for bucket in ALL_NEWS_BUCKETS:
        items = news_map.get(bucket, [])
        if isinstance(items, list):
            combined.extend(it for it in items if isinstance(it, dict))
    return combined


def _ensure_all_buckets(daily: dict[str, Any]) -> None:
    """Ensure news, sources, stages, and key_news containers exist safely on daily JSON."""
    daily.setdefault("stages", {})
    for st in ("pre_market", "midday", "regular_close", "after_market", "final_close"):
        daily["stages"].setdefault(st, {"completed": False, "updated_at": None})
    daily.setdefault("key_news", [])
    daily.setdefault("news", {})
    daily.setdefault("sources", {})
    for b in ("pre_market", "midday", "regular_close", "after_market_diff", "final_diff"):
        daily["news"].setdefault(b, [])
        daily["sources"].setdefault(b, [])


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


def _seed_test_dir(target_data_dir: Path, date_str: str) -> None:
    """Seed an isolated test/dry-run output directory from docs/data without mutating docs/data."""
    target_data_dir.mkdir(parents=True, exist_ok=True)
    for fname in ("seen_news.json", "events.json"):
        dst = target_data_dir / fname
        src = DATA_DIR / fname
        if not dst.exists() and src.exists():
            data = read_json(src)
            if data is not None:
                write_json(dst, data)
    src_daily = DATA_DIR / "daily" / f"{date_str}.json"
    dst_daily = target_data_dir / "daily" / f"{date_str}.json"
    if not dst_daily.exists() and src_daily.exists():
        data = read_json(src_daily)
        if data is not None:
            write_json(dst_daily, data)


def _collect_daily_existing_keys(daily: dict[str, Any]) -> set[str]:
    """Collect existing item IDs and canonical URLs stored in daily JSON to enforce strict incremental diffing."""
    keys: set[str] = set()
    for section in ("news", "sources"):
        bucket_map = daily.get(section, {})
        if not isinstance(bucket_map, dict):
            continue
        for items in bucket_map.values():
            if not isinstance(items, list):
                continue
            for it in items:
                if not isinstance(it, dict):
                    continue
                if it.get("id"):
                    keys.add(str(it["id"]))
                url_val = str(it.get("url") or "").strip()
                if url_val:
                    keys.add(canonicalize_url(url_val))
                    keys.add(make_dedup_key(url=url_val, title=str(it.get("title") or "")))
    return keys


def _run_news_sync(
    date_str: str,
    config: dict[str, Any],
    daily_path: Path,
    seen_path: Path,
    target_daily_dir: Path,
    target_data_dir: Path,
    skip_ai: bool,
) -> dict[str, Any]:
    """Lightweight incremental update for news & subscription sources (no market data or stage overwrite)."""
    daily = read_json(daily_path) or default_daily_skeleton(date_str)
    existing_keys = _collect_daily_existing_keys(daily)

    diff = collect_news_and_sources(
        mode="news_sync",
        daily_data=daily,
        seen_path=seen_path,
        target_date=date_str,
        extra_seen_keys=existing_keys,
    )
    new_news = diff.get("news", [])
    new_sources = diff.get("sources", [])
    seen_keys = diff.get("seen_keys", [])
    effective_stage = diff.get("effective_stage", "regular_close")

    upgrades = refresh_pending_youtube_sources(daily, target_date=date_str)

    if not new_news and not new_sources and not upgrades:
        logger.info("=== Finished news_sync (no-op): 0 new items, 0 transcript upgrades; no files modified. ===")
        return daily

    upgrade_items = [u[2] for u in upgrades]
    combined = new_news + new_sources + upgrade_items
    summarize_items_batch(combined, config=config, skip_ai=skip_ai)
    cleaned = _strip_heavy_fields(combined)

    n_cnt = len(new_news)
    s_cnt = len(new_sources)
    clean_news = cleaned[:n_cnt]
    clean_sources = cleaned[n_cnt : n_cnt + s_cnt]
    clean_upgrades = cleaned[n_cnt + s_cnt :]

    _ensure_all_buckets(daily)

    bucket = BUCKET_FOR_MODE.get(effective_stage, "regular_close")
    if clean_news:
        daily["news"][bucket] = _append_unique_by_id(daily["news"][bucket], clean_news)
    if clean_sources:
        daily["sources"][bucket] = _append_unique_by_id(daily["sources"][bucket], clean_sources)

    for (u_bucket, u_idx, _), clean_up in zip(upgrades, clean_upgrades):
        if 0 <= u_idx < len(daily["sources"].get(u_bucket, [])):
            daily["sources"][u_bucket][u_idx] = clean_up

    if clean_news or not daily.get("key_news"):
        all_day_news = _flatten_daily_news(daily)
        if all_day_news:
            daily["key_news"] = curate_key_news(
                all_day_news,
                sectors=daily.get("sectors", {}).get("items", []),
                config=config,
                skip_ai=skip_ai,
            )

    ts = now_kst().isoformat(timespec="seconds")
    daily["news_synced_at"] = ts
    daily["updated_at"] = ts

    write_json(daily_path, daily)
    rebuild_data_index(target_daily_dir, target_data_dir / "index.json", config=config)
    if seen_keys:
        mark_keys_seen(seen_keys, stage="news_sync", path=seen_path)

    logger.info(
        "=== Finished news_sync: bucket=%s | added_news=%d | added_sources=%d | transcript_upgrades=%d ===",
        bucket,
        len(clean_news),
        len(clean_sources),
        len(clean_upgrades),
    )
    return daily


def run_pipeline(
    mode: str = "all",
    target_date: str | None = None,
    skip_ai: bool = False,
    force_kr: bool = False,
    dry_run: bool = False,
    output_dir: Path | None = None,
) -> dict[str, Any]:
    """Execute market collection, diff news/sources, batch AI summarization, and event sync."""
    mode = resolve_session_alias(mode)
    if mode not in PIPELINE_MODES:
        raise ValueError(f"Invalid mode '{mode}'. Must be one of {PIPELINE_MODES}.")
    if mode == "auto":
        mode = infer_mode_for_kst()
        print(f"[PIPELINE] Auto-resolved KST mode -> {mode}")

    load_env()
    config = load_config()
    date_str = target_date or now_kst().strftime("%Y-%m-%d")

    target_data_dir = output_dir or ((PROJECT_ROOT / "tmp" / "dry_run") if dry_run else DATA_DIR)
    is_isolated = target_data_dir.resolve() != DATA_DIR.resolve()
    if is_isolated:
        _seed_test_dir(target_data_dir, date_str)
        logger.info("Isolated output active (%s); production docs/data/ will NOT be modified.", target_data_dir)

    target_daily_dir = target_data_dir / "daily"
    daily_path = target_daily_dir / f"{date_str}.json"
    seen_path = target_data_dir / "seen_news.json"
    events_path = target_data_dir / "events.json"

    logger.info(
        "=== Starting pipeline: mode=%s, date=%s, skip_ai=%s, dry_run=%s ===",
        mode,
        date_str,
        skip_ai,
        dry_run,
    )

    if mode == "news_sync":
        return _run_news_sync(
            date_str=date_str,
            config=config,
            daily_path=daily_path,
            seen_path=seen_path,
            target_daily_dir=target_daily_dir,
            target_data_dir=target_data_dir,
            skip_ai=skip_ai,
        )

    # 1. Market data collection (updates prices, indices, KR pools, NXT, and single price_map context)
    daily = collect_market(mode=mode, target_date=date_str, force_kr=force_kr, data_dir=target_data_dir)
    sector_ctx = daily.pop("_sector_context", None)
    daily["_defer_sector_news"] = bool(sector_ctx)

    # 2. News & Subscription Sources Diff collection + Stock news linking
    diff = collect_news_and_sources(mode=mode, daily_data=daily, seen_path=seen_path, target_date=date_str)
    daily.pop("_defer_sector_news", None)
    new_news = diff.get("news", [])
    new_sources = diff.get("sources", [])
    sector_hints = diff.get("sector_news_hints", {})
    seen_keys = diff.get("seen_keys", [])

    # 2B. Bottom-up KR Sector Issue Clustering (Tier-1 news + price_map + LLM / rule fallback + Python safety net)
    if (
        mode in ("midday", "regular_close", "after_market", "final_close", "all")
        and daily.get("market_status", {}).get("kr_open")
        and sector_ctx
    ):
        session = get_http_session()
        news_bundle = collect_candidate_tier1_news(
            session,
            candidates=sector_ctx.get("candidates", []),
            target_date=date_str,
            max_age_days=SECTOR_NEWS_MAX_AGE_DAYS,
            daily_dir=target_daily_dir,
            extra_news=[*_flatten_daily_news(daily), *new_news],
        )
        llm_groups = cluster_bottom_up_sectors(
            candidates=sector_ctx.get("candidates", []),
            tier1_news_pool=news_bundle.get("tier1_news_pool", []),
            config=config,
            skip_ai=skip_ai,
        )
        if llm_groups:
            proposed = llm_groups
            clustering_mode = "llm_bottom_up"
        else:
            proposed = build_fallback_sector_groups(
                candidates=sector_ctx.get("candidates", []),
                raw_themes=sector_ctx.get("raw_themes", []),
                tier1_by_code=news_bundle.get("tier1_by_code", {}),
                mode=mode,
            )
            clustering_mode = "rule_fallback"

        sectors_payload = finalize_clustered_sectors(
            proposed,
            price_map=sector_ctx.get("price_map", {}),
            mode=mode,
            tier1_news_pool=news_bundle.get("tier1_news_pool", []),
        )
        sectors_payload["captured_stage"] = mode
        sectors_payload["clustering_mode"] = clustering_mode

        if sectors_payload["items"] or not sector_ctx.get("api_failed"):
            sector_hints = hydrate_sector_related_news(
                session,
                sectors_payload["items"],
                news_bundle=news_bundle,
                max_per_sector=3,
                max_age_days=SECTOR_NEWS_MAX_AGE_DAYS,
            )
            daily["sectors"] = sectors_payload

    # 3. Batch AI Summarization
    if new_news or new_sources:
        combined_pending = new_news + new_sources
        summarize_items_batch(combined_pending, config=config, skip_ai=skip_ai)
        new_news = _strip_heavy_fields(combined_pending[: len(new_news)])
        new_sources = _strip_heavy_fields(combined_pending[len(new_news) :])
    else:
        logger.info("No new news/source items for mode=%s; skipping item AI calls.", mode)

    if mode in ("midday", "regular_close", "after_market", "final_close", "all") and daily.get("sectors", {}).get("items"):
        daily["sectors"]["items"] = summarize_sectors_batch(
            daily["sectors"]["items"],
            sector_news_hints=sector_hints,
            config=config,
            skip_ai=skip_ai,
        )

    # 4. Merge into daily JSON buckets (preserving earlier stage buckets)
    _ensure_all_buckets(daily)
    bucket = BUCKET_FOR_MODE[mode]
    daily["news"][bucket] = _append_unique_by_id(daily["news"][bucket], new_news)
    daily["sources"][bucket] = _append_unique_by_id(daily["sources"][bucket], new_sources)

    all_day_news = _flatten_daily_news(daily)
    if all_day_news:
        daily["key_news"] = curate_key_news(
            all_day_news,
            sectors=daily.get("sectors", {}).get("items", []),
            config=config,
            skip_ai=skip_ai,
        )

    daily["updated_at"] = now_kst().isoformat(timespec="seconds")

    write_json(daily_path, daily)
    rebuild_data_index(target_daily_dir, target_data_dir / "index.json", config=config)

    if seen_keys:
        mark_keys_seen(seen_keys, stage=mode, path=seen_path)

    # 5. Events collection & permanent merge (pre_market, final_close, all)
    if mode in ("pre_market", "final_close", "all"):
        collect_and_merge_events(target_date=date_str, skip_ai=skip_ai, events_path=events_path)

    sector_min_eok = daily.get("sectors", {}).get("min_trading_value_eok")
    if sector_min_eok is None and mode in ("midday", "regular_close", "after_market", "final_close", "all"):
        sector_min_eok = get_sector_min_trading_value(mode)

    logger.info(
        "=== Finished pipeline: mode=%s | added_news=%d | added_sources=%d | sectors=%d (min>%s억) ===",
        mode,
        len(new_news),
        len(new_sources),
        len(daily.get("sectors", {}).get("items", [])),
        sector_min_eok if sector_min_eok is not None else "-",
    )
    return daily


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the stock-briefing daily update pipeline.")
    parser.add_argument(
        "--mode",
        type=resolve_session_alias,
        choices=PIPELINE_MODES,
        default="auto",
        help="Execution stage mode or session alias (default: auto)",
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
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Write test outputs to tmp/dry_run instead of modifying docs/data/",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="Custom output data directory instead of docs/data/",
    )
    args = parser.parse_args()
    out_dir = Path(args.output_dir).resolve() if args.output_dir else None
    run_pipeline(
        mode=args.mode,
        target_date=args.date,
        skip_ai=args.skip_ai,
        force_kr=args.force_kr,
        dry_run=args.dry_run,
        output_dir=out_dir,
    )


if __name__ == "__main__":
    main()
