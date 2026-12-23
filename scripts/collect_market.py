"""Market data collector for US stocks/indices, KOSPI200 night futures, KR stocks, themes, and NXT."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import statistics
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import yfinance as yf

# Ensure project root is importable when running `python scripts/collect_market.py`
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.utils import (
    DAILY_DIR,
    DATA_DIR,
    KST,
    SOURCES_PATH,
    get_http_session,
    get_logger,
    is_excluded_kr_security,
    load_config,
    load_env,
    now_kst,
    read_json,
    write_json,
)

logger = get_logger("collect_market")

VALID_MODES = ("pre_market", "midday", "regular_close", "after_market", "final_close", "all")
STAGES_ORDER = ("pre_market", "midday", "regular_close", "after_market", "final_close")

# Sector filtering & scoring constants (tuning parameters)
SECTOR_MIN_STOCK_TRADING_VALUE_MIDDAY_EOK = 100
SECTOR_MIN_STOCK_TRADING_VALUE_EOK = 300
SECTOR_SCORE_LOG_EXPONENT = 2.0

SECTOR_MIN_STOCK_COUNT = 3
SECTOR_MAX_COUNT = None
SECTOR_CHANGE_BASE_PCT = 4.0
SECTOR_CHANGE_LOG_SLOPE = 0.8
SECTOR_CHANGE_MIN_FLOOR_PCT = 1.5
SECTOR_ALLOW_SMALL_GROUP_EXCEPTION = True
SECTOR_SMALL_GROUP_MIN_VALUE_EOK = 500
SECTOR_SMALL_GROUP_MIN_VALUE_MIDDAY_EOK = 200
SECTOR_SMALL_GROUP_MIN_CHANGE_PCT = 8.0
SECTOR_NEWS_MAX_AGE_DAYS = 5

STATIC_SECTOR_BLACKLIST_RE = re.compile(
    r"(?:지주사|지주회사|밸류업|기업가치\s*제고|부동산\s*보유\s*자산|자산주|그룹주|대형주|"
    r"코스피\s*200|코스닥\s*150|KRX\s*\d+|고배당|종합상사|소형주|품절주|우선주)",
    re.IGNORECASE,
)


def dynamic_change_threshold(mcap_eok: float) -> float:
    """Compute market-cap-adjusted minimum change_pct threshold."""
    ratio = max(float(mcap_eok or 0.0) / 1000.0, 1.0)
    return max(
        SECTOR_CHANGE_MIN_FLOOR_PCT,
        SECTOR_CHANGE_BASE_PCT - SECTOR_CHANGE_LOG_SLOPE * math.log10(ratio),
    )


def get_sector_min_trading_value(mode: str) -> int:
    """Return per-stage minimum stock trading value (억원) for sectors."""
    return (
        SECTOR_MIN_STOCK_TRADING_VALUE_MIDDAY_EOK
        if mode == "midday"
        else SECTOR_MIN_STOCK_TRADING_VALUE_EOK
    )


def get_small_group_min_value(mode: str) -> int:
    """Return minimum leader trading value (억원) for 1-2 stock exception groups."""
    return (
        SECTOR_SMALL_GROUP_MIN_VALUE_MIDDAY_EOK
        if mode == "midday"
        else SECTOR_SMALL_GROUP_MIN_VALUE_EOK
    )


def parse_float(value: Any, default: float = 0.0) -> float:
    """Parse formatted numeric strings like '1,234.56' or '-0.85%' safely."""
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return float(value)
    cleaned = str(value).replace(",", "").replace("%", "").strip()
    if not cleaned or cleaned.upper() in ("N/A", "NAN", "-", "--"):
        return default
    try:
        return float(cleaned)
    except ValueError:
        return default


def parse_int(value: Any, default: int = 0) -> int:
    """Parse formatted integer strings safely."""
    return int(round(parse_float(value, float(default))))


def _utc_iso_to_kst_iso(utc_str: str) -> str:
    """Convert an ISO timestamp string (e.g. '...Z') to KST ISO string."""
    if not utc_str:
        return now_kst().isoformat(timespec="seconds")
    try:
        normalized = utc_str.replace("Z", "+00:00")
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=KST).isoformat(timespec="seconds")
        return dt.astimezone(KST).isoformat(timespec="seconds")
    except ValueError:
        return utc_str


def fetch_kospi200_night_futures(session) -> dict[str, Any]:
    """Fetch KOSPI 200 night futures closing/latest snapshot with fallback."""
    captured_at = now_kst().isoformat(timespec="seconds")

    # 1. Primary: Hangon Next.js RSC payload for KRX night futures (18:00~06:00 KST)
    try:
        resp = session.get("https://hangon.co.kr/kospi-night-futures", timeout=12)
        if resp.status_code == 200:
            html = resp.text
            # Match escaped JSON inside Next.js flight script: {\"name\":\"코스피200 야간선물\",...}
            unescaped = html.replace('\\"', '"')
            match = re.search(
                r'\{"name":"코스피200 야간선물","value":"([^"]+)","change":"([^"]+)","changePercent":"([^"]+)"'
                r'.*?"quoteObservedAt":"([^"]+)","contractName":"([^"]+)"',
                unescaped,
            )
            if match:
                val = parse_float(match.group(1))
                chg = parse_float(match.group(2))
                chg_pct = parse_float(match.group(3))
                observed_at = _utc_iso_to_kst_iso(match.group(4))
                contract = match.group(5)

                reg_match = re.search(r"정규장 종가\s*([0-9,]+\.?\d*)", html)
                regular_close = parse_float(reg_match.group(1)) if reg_match else None

                return {
                    "name": "코스피200 야간선물",
                    "contract": contract,
                    "close": round(val, 2),
                    "change": round(chg, 2),
                    "change_pct": round(chg_pct, 2),
                    "regular_close": round(regular_close, 2) if regular_close else None,
                    "observed_at": observed_at,
                    "captured_at": captured_at,
                    "source": "hangon",
                    "url": "https://hangon.co.kr/kospi-night-futures",
                }
    except Exception as exc:
        logger.warning("Hangon night futures fetch failed: %s", exc)

    # 2. Fallback: Naver Finance KOSPI200 Futures (day/latest)
    try:
        resp = session.get("https://m.stock.naver.com/api/index/FUT/basic", timeout=10)
        if resp.status_code == 200:
            data = resp.json()
            return {
                "name": "코스피200 선물 (주간/최신 Fallback)",
                "contract": data.get("month", ""),
                "close": round(parse_float(data.get("closePrice")), 2),
                "change": round(parse_float(data.get("compareToPreviousClosePrice")), 2),
                "change_pct": round(parse_float(data.get("fluctuationsRatio")), 2),
                "regular_close": None,
                "observed_at": data.get("localTradedAt", captured_at),
                "captured_at": captured_at,
                "source": "naver_fut_fallback",
                "url": "https://stock.naver.com/domestic/index/FUT",
            }
    except Exception as exc:
        logger.warning("Naver FUT fallback failed: %s", exc)

    return {
        "name": "코스피200 야간선물",
        "contract": "",
        "close": None,
        "change": None,
        "change_pct": None,
        "regular_close": None,
        "observed_at": captured_at,
        "captured_at": captured_at,
        "source": "unavailable",
        "url": "https://hangon.co.kr/kospi-night-futures",
    }


def _extract_yf_quote(hist_df) -> dict[str, Any] | None:
    """Extract close, change, change_pct, and trade_date from a 5d OHLCV DataFrame."""
    if hist_df is None or hist_df.empty:
        return None
    clean = hist_df.dropna(subset=["Close"])
    if clean.empty:
        return None
    last_row = clean.iloc[-1]
    close_val = float(last_row["Close"])
    if len(clean) >= 2:
        prev_close = float(clean.iloc[-2]["Close"])
    else:
        prev_close = float(last_row["Open"]) if "Open" in clean.columns and last_row["Open"] else close_val

    change = close_val - prev_close
    change_pct = (change / prev_close * 100.0) if prev_close else 0.0
    trade_date = clean.index[-1].strftime("%Y-%m-%d")
    return {
        "close": round(close_val, 2),
        "change": round(change, 2),
        "change_pct": round(change_pct, 2),
        "trade_date": trade_date,
    }


def fetch_yfinance_quotes(symbols: list[str]) -> dict[str, dict[str, Any]]:
    """Batch-download 5d daily history for symbols via yfinance with per-symbol fallback."""
    results: dict[str, dict[str, Any]] = {}
    unique_symbols = list(dict.fromkeys(s for s in symbols if s))
    if not unique_symbols:
        return results

    try:
        df = yf.download(
            tickers=unique_symbols,
            period="5d",
            interval="1d",
            group_by="ticker",
            auto_adjust=False,
            progress=False,
            threads=True,
        )
        if len(unique_symbols) == 1:
            sym = unique_symbols[0]
            q = _extract_yf_quote(df)
            if q:
                results[sym] = q
        else:
            for sym in unique_symbols:
                try:
                    sub = df[sym] if sym in df.columns.get_level_values(0) else None
                    q = _extract_yf_quote(sub)
                    if q:
                        results[sym] = q
                except Exception:
                    pass
    except Exception as exc:
        logger.warning("yfinance batch download failed: %s", exc)

    # Individual fallback for any missing symbol
    for sym in unique_symbols:
        if sym in results:
            continue
        try:
            hist = yf.Ticker(sym).history(period="5d", interval="1d")
            q = _extract_yf_quote(hist)
            if q:
                results[sym] = q
        except Exception as exc:
            logger.warning("yfinance fallback failed for %s: %s", sym, exc)

    return results


def fetch_naver_kr_indices(session) -> dict[str, dict[str, Any]]:
    """Fetch KOSPI and KOSDAQ live/closing index values from Naver Stock API."""
    out: dict[str, dict[str, Any]] = {}
    for key, code in (("kospi", "KOSPI"), ("kosdaq", "KOSDAQ")):
        try:
            resp = session.get(f"https://m.stock.naver.com/api/index/{code}/basic", timeout=8)
            if resp.status_code != 200:
                continue
            d = resp.json()
            traded_at = d.get("localTradedAt", "")
            out[key] = {
                "close": round(parse_float(d.get("closePrice")), 2),
                "change": round(parse_float(d.get("compareToPreviousClosePrice")), 2),
                "change_pct": round(parse_float(d.get("fluctuationsRatio")), 2),
                "trade_date": traded_at[:10] if len(traded_at) >= 10 else "",
                "market_status": d.get("marketStatus", ""),
                "local_traded_at": traded_at,
            }
        except Exception as exc:
            logger.warning("Naver index %s fetch failed: %s", code, exc)
    return out


def collect_us_and_indices(
    config: dict[str, Any],
    session,
    include_night_futures: bool = True,
    existing_indices: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Collect snapshot indices, optional KOSPI200 night futures, and US stocks."""
    snap_cfg = config.get("snapshot_indices", [])
    us_cfg = config.get("us_stocks", {})

    all_symbols: list[str] = [item["symbol"] for item in snap_cfg if item.get("symbol")]
    for group_key in ("m8", "semiconductors", "watchlist"):
        for item in us_cfg.get(group_key, []):
            if item.get("symbol"):
                all_symbols.append(item["symbol"])

    quotes = fetch_yfinance_quotes(all_symbols)
    kr_naver = fetch_naver_kr_indices(session)

    snapshots: list[dict[str, Any]] = []
    for item in snap_cfg:
        key = item["key"]
        sym = item["symbol"]
        q = quotes.get(sym, {})
        # Prefer Naver for KOSPI/KOSDAQ when fresher or available
        if key in kr_naver:
            nq = kr_naver[key]
            if not q or nq.get("trade_date", "") >= q.get("trade_date", ""):
                q = nq

        snapshots.append(
            {
                "key": key,
                "name": item["name"],
                "symbol": sym,
                "market": item.get("market", ""),
                "unit": item.get("unit", "pt"),
                "close": q.get("close"),
                "change": q.get("change"),
                "change_pct": q.get("change_pct"),
                "trade_date": q.get("trade_date", ""),
            }
        )

    if include_night_futures:
        night_fut = fetch_kospi200_night_futures(session)
    else:
        night_fut = (existing_indices or {}).get("kospi200_night_futures")

    indices_data = {
        "kospi200_night_futures": night_fut,
        "snapshots": snapshots,
        "updated_at": now_kst().isoformat(timespec="seconds"),
    }

    us_stocks_data: dict[str, Any] = {
        "captured_at": now_kst().isoformat(timespec="seconds"),
        "m8": [],
        "semiconductors": [],
        "watchlist": [],
    }
    for group_key in ("m8", "semiconductors", "watchlist"):
        group_items: list[dict[str, Any]] = []
        for item in us_cfg.get(group_key, []):
            sym = item["symbol"]
            q = quotes.get(sym, {})
            group_items.append(
                {
                    "symbol": sym,
                    "name": item.get("name", sym),
                    "close": q.get("close"),
                    "change": q.get("change"),
                    "change_pct": q.get("change_pct"),
                    "trade_date": q.get("trade_date", ""),
                    "url": f"https://finance.yahoo.com/quote/{sym}",
                    "news": [],
                }
            )
        us_stocks_data[group_key] = group_items

    return indices_data, us_stocks_data


def check_kr_market_status(session, target_date: str) -> dict[str, Any]:
    """Determine whether KRX traded on target_date using Naver KOSPI basic timestamp."""
    kr_naver = fetch_naver_kr_indices(session)
    kospi = kr_naver.get("kospi", {})
    last_date = kospi.get("trade_date", "")
    market_status = kospi.get("market_status", "")
    is_open = bool(last_date == target_date)
    notice = ""
    if not is_open and last_date:
        notice = f"{target_date}은(는) 한국 증시 휴장일 또는 장 개시 전입니다 (최근 거래일: {last_date})."
    elif not is_open:
        notice = f"{target_date} 한국 증시 거래 여부를 확인할 수 없습니다."
    return {
        "kr_open": is_open,
        "kr_last_trading_date": last_date,
        "kr_market_status": market_status,
        "holiday_notice": notice,
    }


def _normalize_theme_token_group(theme_name: str) -> str:
    """Normalize overlapping Naver theme names so duplicate themes merge cleanly in fallback."""
    name = str(theme_name or "").strip()
    if re.search(r"원자력발전|원전", name):
        return "원전·원전해체"
    if re.search(r"희귀금속|희토류|비철금속|귀금속", name):
        return "희토류·비철금속"
    if re.search(r"전력설비|전선|스마트그리드|변압기", name):
        return "전력설비·전선"
    if re.search(r"코로나19|백신/진단|신종플루", name):
        return "코로나·방역·진단"
    if re.search(r"유전자\s*치료|줄기세포|면역항암|오가노이드|바이오", name):
        return name
    if re.search(r"자율주행|스마트카|차량용|자동차", name):
        return "자율주행·자동차" if "자율주행" in name or "스마트카" in name else name
    if re.search(r"방산|방위산업|항공기부품|우주항공", name):
        return "방산·항공우주"
    if re.search(r"반도체|HBM|CXL|온디바이스", name):
        return "반도체·HBM" if "HBM" in name or "반도체" in name else name
    if re.search(r"보안|사이버|정보보안|양자암호", name):
        return "사이버보안·양자암호"
    return name


def build_kr_sector_context(
    session,
    config: dict[str, Any],
    mode: str = "regular_close",
) -> dict[str, Any]:
    """Collect a unified per-code price_map, bottom-up candidates, theme hints, and fallback themes."""
    filters = config.get("kr_filters", {})
    exclude_keywords = filters.get("exclude_keywords", [])
    min_val_eok = get_sector_min_trading_value(mode)
    small_min_val = get_small_group_min_value(mode)

    price_map: dict[str, dict[str, Any]] = {}
    theme_hints_by_code: dict[str, list[str]] = {}
    raw_themes: list[dict[str, Any]] = []
    api_failed = False

    # 1. Seed single point-in-time snapshot price_map from Naver KRX tradingValueDesc ranking
    try:
        for pg_idx in range(6):
            r_resp = session.get(
                "https://stock.naver.com/api/domestic/market/stock/ranking",
                params={
                    "exchangeType": "krx",
                    "index": pg_idx,
                    "size": 100,
                    "listingType": "tradingValueDesc",
                },
                timeout=12,
            )
            if r_resp.status_code != 200:
                break
            r_payload = r_resp.json()
            r_items = r_payload.get("items", [])
            if not r_items:
                break

            lowest_tv = float("inf")
            for raw in r_items:
                code = str(raw.get("itemCode", "")).strip()
                name = str(raw.get("itemName", "")).strip()
                if not code:
                    continue
                end_type = str(raw.get("stockEndType", "")).lower()
                if end_type and end_type != "stock":
                    continue
                if is_excluded_kr_security(code, name, exclude_keywords=exclude_keywords):
                    continue
                krx = raw.get("krx") or {}
                tv_eok = round(parse_float(krx.get("tradingValue")) / 1e8, 1)
                lowest_tv = min(lowest_tv, tv_eok)
                if tv_eok <= min_val_eok:
                    continue
                price_map.setdefault(
                    code,
                    {
                        "code": code,
                        "name": name,
                        "market": raw.get("marketType", "KRX"),
                        "price": parse_int(krx.get("currentPrice")),
                        "change_pct": round(parse_float(krx.get("changeRate")), 2),
                        "trading_value_eok": tv_eok,
                        "market_cap_eok": round(parse_float(krx.get("marketCap")) / 1e8, 1),
                        "url": f"https://stock.naver.com/domestic/stock/{code}/total",
                    },
                )
            if lowest_tv <= min_val_eok or not r_payload.get("hasNext"):
                break
    except Exception as exc:
        logger.warning("Naver KRX ranking price_map fetch failed: %s", exc)

    # 2. Fetch Naver themes solely for reference hints & fallback grouping (never overwrite price_map)
    try:
        groups: list[dict[str, Any]] = []
        seen_theme_nos: set[Any] = set()
        for pg, pg_size in ((1, 50), (2, 30)):
            resp = session.get(
                "https://m.stock.naver.com/api/stocks/theme",
                params={"page": pg, "pageSize": pg_size},
                timeout=10,
            )
            if resp.status_code != 200:
                logger.warning("Naver theme list page %d returned status %s", pg, resp.status_code)
                if pg == 1:
                    api_failed = True
                break
            page_groups = resp.json().get("groups", [])
            if not page_groups:
                break
            for g in page_groups:
                tno = g.get("no")
                if tno in seen_theme_nos:
                    continue
                seen_theme_nos.add(tno)
                groups.append(g)

        for grp in groups:
            theme_no = grp.get("no")
            theme_name = str(grp.get("name", "")).strip()
            raw_stocks: list[dict[str, Any]] = []
            try:
                theme_pg = 1
                total_in_theme: int | None = None
                while theme_pg <= 3:
                    s_resp = session.get(
                        f"https://m.stock.naver.com/api/stocks/theme/{theme_no}",
                        params={"page": theme_pg, "pageSize": 100},
                        timeout=10,
                    )
                    if s_resp.status_code != 200:
                        break
                    s_payload = s_resp.json()
                    if total_in_theme is None:
                        total_in_theme = parse_int(s_payload.get("totalCount"), 0)
                    batch_raw = s_payload.get("stocks", [])
                    if not batch_raw:
                        break
                    raw_stocks.extend(batch_raw)
                    if len(batch_raw) < 100 or (total_in_theme > 0 and len(raw_stocks) >= total_in_theme):
                        break
                    theme_pg += 1
            except Exception as exc:
                logger.warning("Theme %s (%s) stock fetch failed: %s", theme_no, theme_name, exc)
                continue

            theme_codes: list[str] = []
            seen_in_theme: set[str] = set()
            for raw in raw_stocks:
                code = str(raw.get("itemCode", "")).strip()
                name = str(raw.get("stockName", "")).strip()
                if not code or code in seen_in_theme:
                    continue
                end_type = str(raw.get("stockEndType", "")).lower()
                if end_type and end_type != "stock":
                    continue
                if is_excluded_kr_security(code, name, exclude_keywords=exclude_keywords):
                    continue

                # Freeze per-code snapshot on first sight so a stock never has conflicting quotes across themes
                tv_eok = round(parse_float(raw.get("accumulatedTradingValue")) / 100.0, 1)
                if code not in price_map and tv_eok > min_val_eok:
                    exch_info = raw.get("stockExchangeType") or {}
                    market = exch_info.get("name") or ("KOSPI" if raw.get("sosok") == "0" else "KOSDAQ")
                    price_map[code] = {
                        "code": code,
                        "name": name,
                        "market": market,
                        "price": parse_int(raw.get("closePrice")),
                        "change_pct": round(parse_float(raw.get("fluctuationsRatio")), 2),
                        "trading_value_eok": tv_eok,
                        "market_cap_eok": round(parse_float(raw.get("marketValue")), 1),
                        "url": f"https://stock.naver.com/domestic/stock/{code}/total",
                    }

                if code in price_map:
                    seen_in_theme.add(code)
                    theme_codes.append(code)
                    hints = theme_hints_by_code.setdefault(code, [])
                    if theme_name and theme_name not in hints:
                        hints.append(theme_name)

            if theme_codes:
                raw_themes.append(
                    {
                        "theme_no": theme_no,
                        "name": theme_name,
                        "raw_change_pct": round(parse_float(grp.get("changeRate")), 2),
                        "url": f"https://stock.naver.com/market/stock/kr/theme/{theme_no}",
                        "codes": theme_codes,
                    }
                )
    except Exception as exc:
        logger.warning("Naver theme hint collection failed: %s", exc)
        if not raw_themes:
            api_failed = True

    # 3. Extract bottom-up candidates using stage trading value > cutoff AND dynamic_change_threshold(mcap)
    candidates: list[dict[str, Any]] = []
    for code, st in price_map.items():
        if st["trading_value_eok"] <= min_val_eok:
            continue
        req_chg = dynamic_change_threshold(st["market_cap_eok"])
        if st["change_pct"] >= req_chg:
            cand = dict(st)
            cand["required_change_pct"] = round(req_chg, 2)
            cand["theme_hints"] = theme_hints_by_code.get(code, [])[:6]
            candidates.append(cand)

    candidates.sort(key=lambda x: (x["change_pct"], x["trading_value_eok"]), reverse=True)
    return {
        "mode": mode,
        "min_trading_value_eok": min_val_eok,
        "small_group_min_value_eok": small_min_val,
        "price_map": price_map,
        "theme_hints_by_code": theme_hints_by_code,
        "raw_themes": raw_themes,
        "candidates": candidates,
        "api_failed": api_failed and not price_map,
    }


def _is_static_sector_with_catalyst(
    name: str,
    linked_news: list[dict[str, Any]] | None = None,
) -> bool:
    """Return True if a sector name is a forbidden static tag not directly backed by Tier-1 rally news."""
    if not STATIC_SECTOR_BLACKLIST_RE.search(str(name or "").strip()):
        return False
    titles = " ".join(str(n.get("title", "")) for n in (linked_news or []) if not n.get("is_carryover"))
    if "지주사" in name and "지주사" in titles:
        return False
    if "밸류업" in name and ("밸류업" in titles or "기업가치" in titles):
        return False
    if "자산" in name and ("자산재평가" in titles or "부동산" in titles or "부지" in titles):
        return False
    return True


def build_fallback_sector_groups(
    candidates: list[dict[str, Any]],
    raw_themes: list[dict[str, Any]],
    tier1_by_code: dict[str, list[dict[str, Any]]] | None = None,
    mode: str = "regular_close",
) -> list[dict[str, Any]]:
    """Rule-based fallback grouping when LLM clustering is skipped or unavailable."""
    cand_map = {c["code"]: c for c in candidates}
    if not cand_map:
        return []

    news_map = tier1_by_code or {}
    small_min_val = get_small_group_min_value(mode)

    # Merge raw Naver themes by normalized name first & discard blacklisted static themes unless backed by news
    merged_themes: dict[str, dict[str, Any]] = {}
    for th in raw_themes:
        norm_name = _normalize_theme_token_group(th["name"])
        matched_codes = [c for c in th.get("codes", []) if c in cand_map]
        if not matched_codes:
            continue
        combined_news: list[dict[str, Any]] = []
        for c in matched_codes:
            combined_news.extend(news_map.get(c, []))
        if _is_static_sector_with_catalyst(norm_name, combined_news):
            continue
        bucket = merged_themes.setdefault(
            norm_name,
            {
                "name": norm_name,
                "theme_no": th.get("theme_no"),
                "url": th.get("url", ""),
                "codes": [],
                "code_set": set(),
            },
        )
        for c in matched_codes:
            if c not in bucket["code_set"]:
                bucket["code_set"].add(c)
                bucket["codes"].append(c)

    # Score candidate membership in each theme so every candidate goes to at most ONE representative theme
    theme_list = list(merged_themes.values())
    code_to_best_theme: dict[str, dict[str, Any]] = {}

    for code, cand in cand_map.items():
        c_news_text = " ".join(str(n.get("title", "")) for n in news_map.get(code, []))
        best_score = -1.0
        best_theme = None
        for th in theme_list:
            if code not in th["code_set"]:
                continue
            members = [cand_map[c] for c in th["codes"]]
            tv_sum = sum(m["trading_value_eok"] for m in members)
            avg_chg = sum(m["change_pct"] for m in members) / max(len(members), 1)
            score = len(members) * 15.0 + avg_chg * math.log10(max(tv_sum, 1.0))
            # Prefer theme whose words match the stock's Tier-1 news headlines
            tokens = [t for t in re.split(r"[/·\s()]+", th["name"]) if len(t) >= 2]
            if any(tok in c_news_text for tok in tokens):
                score += 45.0
            if score > best_score:
                best_score = score
                best_theme = th
        if best_theme is not None:
            code_to_best_theme[code] = best_theme

    grouped_codes: dict[str, dict[str, Any]] = {}
    for code, th in code_to_best_theme.items():
        grp = grouped_codes.setdefault(
            th["name"],
            {
                "name": th["name"],
                "theme_no": th.get("theme_no"),
                "url": th.get("url", ""),
                "codes": [],
                "summary": "",
                "news_indices": [],
            },
        )
        grp["codes"].append(code)

    # Preserve eligible high-conviction solo surge leaders not covered by any theme
    assigned = set(code_to_best_theme.keys())
    for code, cand in cand_map.items():
        if code in assigned:
            continue
        if cand["trading_value_eok"] >= small_min_val and cand["change_pct"] >= SECTOR_SMALL_GROUP_MIN_CHANGE_PCT:
            grouped_codes[f"solo:{code}"] = {
                "name": f"{cand['name']} 단독 강세",
                "theme_no": None,
                "url": cand.get("url", ""),
                "codes": [code],
                "summary": "",
                "news_indices": [],
            }

    return list(grouped_codes.values())


def finalize_clustered_sectors(
    proposed_groups: list[dict[str, Any]],
    price_map: dict[str, dict[str, Any]],
    mode: str = "regular_close",
    tier1_news_pool: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Enforce Python safety-net rules (1-stock-1-sector, median mcap threshold, small-group exception, score 2.0)."""
    min_val_eok = get_sector_min_trading_value(mode)
    small_min_val = get_small_group_min_value(mode)
    captured_at = now_kst().isoformat(timespec="seconds")
    news_pool = tier1_news_pool or []

    assigned_codes: set[str] = set()
    finalized: list[dict[str, Any]] = []

    for grp in proposed_groups:
        sname = str(grp.get("name", "")).strip()
        if not sname:
            continue

        raw_indices = [
            int(i)
            for i in (grp.get("news_indices") or [])
            if isinstance(i, int) or (isinstance(i, str) and i.isdigit())
        ]
        linked_tier1 = [news_pool[i] for i in raw_indices if 0 <= i < len(news_pool)]
        if _is_static_sector_with_catalyst(sname, linked_tier1):
            continue

        dedup_stocks: list[dict[str, Any]] = []
        seen_local: set[str] = set()
        for raw_code in grp.get("codes", []):
            code = str(raw_code).strip()
            if not code or code in seen_local or code in assigned_codes:
                continue
            st = price_map.get(code)
            if not st:
                continue
            if st["trading_value_eok"] <= min_val_eok:
                continue
            if st["change_pct"] < dynamic_change_threshold(st["market_cap_eok"]):
                continue
            seen_local.add(code)
            dedup_stocks.append(dict(st))

        if not dedup_stocks:
            continue

        count = len(dedup_stocks)
        avg_chg = sum(s["change_pct"] for s in dedup_stocks) / count
        if avg_chg <= 0:
            continue

        group_size_tag = ""
        if count >= SECTOR_MIN_STOCK_COUNT:
            median_mcap = statistics.median(s["market_cap_eok"] for s in dedup_stocks)
            if avg_chg < dynamic_change_threshold(median_mcap):
                continue
        else:
            if not SECTOR_ALLOW_SMALL_GROUP_EXCEPTION:
                continue
            has_leader = any(
                s["trading_value_eok"] >= small_min_val and s["change_pct"] >= SECTOR_SMALL_GROUP_MIN_CHANGE_PCT
                for s in dedup_stocks
            )
            if not has_leader:
                continue
            group_size_tag = "single" if count == 1 else "small"

        # Commit assigned codes only after group passes safety-net validation
        for st in dedup_stocks:
            assigned_codes.add(st["code"])

        dedup_stocks.sort(key=lambda x: (x["change_pct"], x["trading_value_eok"]), reverse=True)
        filtered_avg_chg = round(avg_chg, 2)
        filtered_tv = round(sum(s["trading_value_eok"] for s in dedup_stocks), 1)
        composite_score = round(
            filtered_avg_chg * (math.log10(max(filtered_tv, 1.0)) ** SECTOR_SCORE_LOG_EXPONENT),
            3,
        )
        rise_count = sum(1 for s in dedup_stocks if s["change_pct"] > 0)
        fall_count = sum(1 for s in dedup_stocks if s["change_pct"] < 0)
        steady_count = count - rise_count - fall_count

        sec_entry: dict[str, Any] = {
            "rank": 0,
            "theme_no": grp.get("theme_no"),
            "name": sname,
            "change_pct": filtered_avg_chg,
            "filtered_avg_change_pct": filtered_avg_chg,
            "filtered_trading_value": filtered_tv,
            "composite_score": composite_score,
            "min_trading_value_eok": min_val_eok,
            "filtered_stock_count": count,
            "total_count": count,
            "rise_count": rise_count,
            "fall_count": fall_count,
            "steady_count": steady_count,
            "url": grp.get("url") or dedup_stocks[0].get("url", ""),
            "ai_summary": str(grp.get("summary") or grp.get("ai_summary") or "").strip(),
            "stocks": dedup_stocks,
        }
        if group_size_tag:
            sec_entry["group_size_tag"] = group_size_tag
        if raw_indices:
            sec_entry["_news_indices"] = raw_indices
        if linked_tier1:
            sec_entry["related_news"] = [
                {
                    "title": a["title"],
                    "url": a["url"],
                    "published_at": a.get("published_at", ""),
                    "source": a.get("source", ""),
                    "is_carryover": False,
                }
                for a in linked_tier1[:3]
            ]
        finalized.append(sec_entry)

    finalized.sort(
        key=lambda x: (x["composite_score"], x["filtered_trading_value"], x["filtered_avg_change_pct"]),
        reverse=True,
    )
    if SECTOR_MAX_COUNT is not None:
        finalized = finalized[: int(SECTOR_MAX_COUNT)]

    for rank_idx, sec in enumerate(finalized, start=1):
        sec["rank"] = rank_idx

    return {
        "captured_at": captured_at,
        "min_trading_value_eok": min_val_eok,
        "score_log_exponent": SECTOR_SCORE_LOG_EXPONENT,
        "items": finalized,
    }


def fetch_kr_sectors(session, config: dict[str, Any], mode: str = "regular_close") -> dict[str, Any]:
    """Build rule-clustered sectors (used standalone or as fallback before LLM bottom-up clustering)."""
    ctx = build_kr_sector_context(session, config, mode=mode)
    groups = build_fallback_sector_groups(ctx["candidates"], ctx["raw_themes"], mode=mode)
    result = finalize_clustered_sectors(groups, ctx["price_map"], mode=mode)
    result["clustering_mode"] = "rule_fallback"
    result["_sector_context"] = ctx
    return result


def _try_pykrx_regular_stocks(target_date_compact: str, config: dict[str, Any]) -> tuple[list[dict], list[dict]] | None:
    """Attempt collecting regular market stocks via pykrx when KRX credentials are configured."""
    if not (os.getenv("KRX_ID") and os.getenv("KRX_PW")):
        return None
    try:
        from pykrx import stock as pykrx_stock

        filters = config.get("kr_filters", {})
        min_chg = float(filters.get("strong_pool_min_change_pct", 5.0))
        min_val_eok = float(filters.get("strong_pool_min_trading_value_eok", 300))
        top_n = int(filters.get("top_value_pool_count", 50))
        exclude_keywords = filters.get("exclude_keywords", [])

        df_ohlcv = pykrx_stock.get_market_ohlcv(target_date_compact, market="ALL")
        if df_ohlcv is None or df_ohlcv.empty or "종가" not in df_ohlcv.columns:
            return None

        df_cap = pykrx_stock.get_market_cap(target_date_compact, market="ALL")
        etf_set = set(pykrx_stock.get_etf_ticker_list(target_date_compact))
        etn_set = set(pykrx_stock.get_etn_ticker_list(target_date_compact))
        excluded_codes = etf_set | etn_set

        records: list[dict[str, Any]] = []
        for code, row in df_ohlcv.iterrows():
            name = pykrx_stock.get_market_ticker_name(code)
            if is_excluded_kr_security(code, name, excluded_codes=excluded_codes, exclude_keywords=exclude_keywords):
                continue
            price = int(row.get("종가", 0))
            chg_pct = round(float(row.get("등락률", 0.0)), 2)
            val_eok = round(float(row.get("거래대금", 0.0)) / 1e8, 1)
            vol = int(row.get("거래량", 0))
            cap_eok = 0.0
            if df_cap is not None and not df_cap.empty and code in df_cap.index and "시가총액" in df_cap.columns:
                cap_eok = round(float(df_cap.loc[code, "시가총액"]) / 1e8, 1)

            records.append(
                {
                    "code": code,
                    "name": name,
                    "market": "KRX",
                    "price": price,
                    "change_price": 0,
                    "change_pct": chg_pct,
                    "trading_value_eok": val_eok,
                    "market_cap_eok": cap_eok,
                    "trading_volume": vol,
                    "krx_price": price,
                    "krx_change_pct": chg_pct,
                    "krx_trading_value_eok": val_eok,
                    "nxt_price": None,
                    "nxt_change_pct": None,
                    "nxt_trading_value_eok": None,
                    "url": f"https://stock.naver.com/domestic/stock/{code}/total",
                    "news_headline": "",
                    "news_url": "",
                }
            )

        strong_pool = sorted(
            [r for r in records if r["change_pct"] >= min_chg and r["trading_value_eok"] >= min_val_eok],
            key=lambda x: x["change_pct"],
            reverse=True,
        )
        top_value_pool = sorted(records, key=lambda x: x["trading_value_eok"], reverse=True)[:top_n]
        logger.info("Collected KR stocks via pykrx: strong_pool=%d, top_value=%d", len(strong_pool), len(top_value_pool))
        return strong_pool, top_value_pool
    except Exception as exc:
        logger.warning("pykrx collection failed, falling back to Naver Stock API: %s", exc)
        return None


def _parse_naver_ranking_item(
    raw: dict[str, Any],
    exclude_keywords: list[str],
    use_nxt_final: bool = False,
) -> dict[str, Any] | None:
    """Convert a Naver stock ranking item into normalized dict, returning None if excluded."""
    code = str(raw.get("itemCode", "")).strip()
    name = str(raw.get("itemName", "")).strip()
    end_type = str(raw.get("stockEndType", "")).lower()
    if end_type and end_type != "stock":
        return None
    if is_excluded_kr_security(code, name, exclude_keywords=exclude_keywords):
        return None

    krx = raw.get("krx") or {}
    nxt = raw.get("nxt")

    krx_price = parse_int(krx.get("currentPrice"))
    krx_chg_price = parse_int(krx.get("changePrice"))
    krx_chg_pct = round(parse_float(krx.get("changeRate")), 2)
    krx_val_eok = round(parse_float(krx.get("tradingValue")) / 1e8, 1)
    krx_cap_eok = round(parse_float(krx.get("marketCap")) / 1e8, 1)
    krx_vol = parse_int(krx.get("tradingVolume"))

    nxt_price = parse_int(nxt.get("currentPrice")) if isinstance(nxt, dict) else None
    nxt_chg_price = parse_int(nxt.get("changePrice")) if isinstance(nxt, dict) else None
    nxt_chg_pct = round(parse_float(nxt.get("changeRate")), 2) if isinstance(nxt, dict) else None
    nxt_val_eok = round(parse_float(nxt.get("tradingValue")) / 1e8, 1) if isinstance(nxt, dict) else None
    nxt_vol = parse_int(nxt.get("tradingVolume")) if isinstance(nxt, dict) else None

    if use_nxt_final and nxt_price is not None and nxt_val_eok is not None and nxt_val_eok > 0:
        final_price = nxt_price
        final_chg_price = nxt_chg_price if nxt_chg_price is not None else krx_chg_price
        final_chg_pct = nxt_chg_pct if nxt_chg_pct is not None else krx_chg_pct
        final_val_eok = round(krx_val_eok + nxt_val_eok, 1)
        final_vol = krx_vol + (nxt_vol or 0)
    else:
        final_price = krx_price
        final_chg_price = krx_chg_price
        final_chg_pct = krx_chg_pct
        final_val_eok = krx_val_eok
        final_vol = krx_vol

    return {
        "code": code,
        "name": name,
        "market": raw.get("marketType", "KRX"),
        "price": final_price,
        "change_price": final_chg_price,
        "change_pct": final_chg_pct,
        "trading_value_eok": final_val_eok,
        "market_cap_eok": krx_cap_eok,
        "trading_volume": final_vol,
        "krx_price": krx_price,
        "krx_change_pct": krx_chg_pct,
        "krx_trading_value_eok": krx_val_eok,
        "nxt_price": nxt_price,
        "nxt_change_pct": nxt_chg_pct,
        "nxt_trading_value_eok": nxt_val_eok,
        "url": f"https://stock.naver.com/domestic/stock/{code}/total",
        "news_headline": "",
        "news_url": "",
    }


def fetch_kr_stocks_naver(
    session,
    config: dict[str, Any],
    use_nxt_final: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Collect KRX strong_pool and top_value_pool from Naver Stock ranking API."""
    filters = config.get("kr_filters", {})
    min_chg = float(filters.get("strong_pool_min_change_pct", 5.0))
    min_val_eok = float(filters.get("strong_pool_min_trading_value_eok", 300))
    top_n = int(filters.get("top_value_pool_count", 50))
    exclude_keywords = filters.get("exclude_keywords", [])

    strong_by_code: dict[str, dict[str, Any]] = {}
    top_value_pool: list[dict[str, Any]] = []

    # 1. Strong pool via changeRateDescUpAll pagination
    try:
        for page_idx in range(10):
            resp = session.get(
                "https://stock.naver.com/api/domestic/market/stock/ranking",
                params={
                    "exchangeType": "krx",
                    "index": page_idx,
                    "size": 100,
                    "listingType": "changeRateDescUpAll",
                },
                timeout=12,
            )
            if resp.status_code != 200:
                logger.warning("Naver ranking (up) page %d returned %s", page_idx, resp.status_code)
                break
            payload = resp.json()
            items = payload.get("items", [])
            if not items:
                break

            min_page_krx_chg = 999.0
            for raw in items:
                krx_raw_chg = parse_float((raw.get("krx") or {}).get("changeRate"))
                min_page_krx_chg = min(min_page_krx_chg, krx_raw_chg)
                parsed = _parse_naver_ranking_item(raw, exclude_keywords, use_nxt_final=use_nxt_final)
                if not parsed:
                    continue
                if parsed["change_pct"] >= min_chg and parsed["trading_value_eok"] >= min_val_eok:
                    strong_by_code[parsed["code"]] = parsed

            if min_page_krx_chg < min_chg or not payload.get("hasNext"):
                break
    except Exception as exc:
        logger.warning("Naver strong_pool fetch failed: %s", exc)

    # 2. Top trading value pool via tradingValueDesc
    try:
        seen_top: set[str] = set()
        for page_idx in range(3):
            resp = session.get(
                "https://stock.naver.com/api/domestic/market/stock/ranking",
                params={
                    "exchangeType": "krx",
                    "index": page_idx,
                    "size": 100,
                    "listingType": "tradingValueDesc",
                },
                timeout=12,
            )
            if resp.status_code != 200:
                logger.warning("Naver ranking (value) page %d returned %s", page_idx, resp.status_code)
                break
            payload = resp.json()
            items = payload.get("items", [])
            if not items:
                break

            for raw in items:
                parsed = _parse_naver_ranking_item(raw, exclude_keywords, use_nxt_final=use_nxt_final)
                if not parsed or parsed["code"] in seen_top:
                    continue
                seen_top.add(parsed["code"])
                top_value_pool.append(parsed)
                # Ensure high-value stocks whose NXT move pushed >= min_chg are also included in strong_pool
                if use_nxt_final and parsed["change_pct"] >= min_chg and parsed["trading_value_eok"] >= min_val_eok:
                    strong_by_code[parsed["code"]] = parsed
                if len(top_value_pool) >= top_n:
                    break

            if len(top_value_pool) >= top_n or not payload.get("hasNext"):
                break
    except Exception as exc:
        logger.warning("Naver top_value_pool fetch failed: %s", exc)

    # 3. During final_close (after-hours), also scan NXT gainers in case NXT pushed a stock >= min_chg
    if use_nxt_final:
        try:
            resp = session.get(
                "https://stock.naver.com/api/domestic/market/stock/ranking",
                params={
                    "exchangeType": "nxt",
                    "index": 0,
                    "size": 100,
                    "listingType": "changeRateDescUpAll",
                },
                timeout=12,
            )
            if resp.status_code == 200:
                for raw in resp.json().get("items", []):
                    parsed = _parse_naver_ranking_item(raw, exclude_keywords, use_nxt_final=True)
                    if not parsed:
                        continue
                    if parsed["change_pct"] >= min_chg and parsed["trading_value_eok"] >= min_val_eok:
                        strong_by_code[parsed["code"]] = parsed
        except Exception as exc:
            logger.warning("Naver NXT final_close strong_pool supplement failed: %s", exc)

    strong_pool = sorted(strong_by_code.values(), key=lambda x: x["change_pct"], reverse=True)
    if use_nxt_final:
        top_value_pool = sorted(top_value_pool, key=lambda x: x["trading_value_eok"], reverse=True)[:top_n]
    else:
        top_value_pool = top_value_pool[:top_n]

    return strong_pool, top_value_pool


def fetch_nxt_after_market(session, config: dict[str, Any]) -> list[dict[str, Any]]:
    """Collect NXT after-market top rising stocks snapshot."""
    filters = config.get("kr_filters", {})
    nxt_top_count = int(filters.get("nxt_top_count", 20))
    exclude_keywords = filters.get("exclude_keywords", [])

    nxt_stocks: list[dict[str, Any]] = []
    try:
        resp = session.get(
            "https://stock.naver.com/api/domestic/market/stock/ranking",
            params={
                "exchangeType": "nxt",
                "index": 0,
                "size": max(nxt_top_count * 2, 50),
                "listingType": "changeRateDescUpAll",
            },
            timeout=12,
        )
        if resp.status_code != 200:
            logger.warning("Naver NXT ranking returned status %s", resp.status_code)
            return []

        for raw in resp.json().get("items", []):
            code = str(raw.get("itemCode", "")).strip()
            name = str(raw.get("itemName", "")).strip()
            end_type = str(raw.get("stockEndType", "")).lower()
            if end_type and end_type != "stock":
                continue
            if is_excluded_kr_security(code, name, exclude_keywords=exclude_keywords):
                continue

            nxt = raw.get("nxt") or {}
            krx = raw.get("krx") or {}
            if not nxt:
                continue

            nxt_chg_pct = round(parse_float(nxt.get("changeRate")), 2)
            if nxt_chg_pct <= 0:
                continue

            nxt_stocks.append(
                {
                    "code": code,
                    "name": name,
                    "market": raw.get("marketType", "KRX"),
                    "nxt_price": parse_int(nxt.get("currentPrice")),
                    "nxt_change_price": parse_int(nxt.get("changePrice")),
                    "nxt_change_pct": nxt_chg_pct,
                    "nxt_trading_value_eok": round(parse_float(nxt.get("tradingValue")) / 1e8, 1),
                    "nxt_trading_volume": parse_int(nxt.get("tradingVolume")),
                    "krx_price": parse_int(krx.get("currentPrice")),
                    "krx_change_pct": round(parse_float(krx.get("changeRate")), 2),
                    "market_cap_eok": round(parse_float(nxt.get("marketCap") or krx.get("marketCap")) / 1e8, 1),
                    "url": f"https://stock.naver.com/domestic/stock/{code}/total",
                    "news_headline": "",
                    "news_url": "",
                }
            )
            if len(nxt_stocks) >= nxt_top_count:
                break
    except Exception as exc:
        logger.warning("NXT after-market fetch failed: %s", exc)

    return nxt_stocks


def _preserve_stock_annotations(
    new_list: list[dict[str, Any]],
    old_list: list[dict[str, Any]],
    key_field: str = "code",
) -> list[dict[str, Any]]:
    """Keep previously attached news_headline/news_url or AI summaries when refreshing stock numbers."""
    old_map = {item.get(key_field): item for item in old_list if item.get(key_field)}
    for item in new_list:
        prev = old_map.get(item.get(key_field))
        if not prev:
            continue
        if not item.get("news_headline") and prev.get("news_headline"):
            item["news_headline"] = prev["news_headline"]
        if not item.get("news_url") and prev.get("news_url"):
            item["news_url"] = prev["news_url"]
        if not item.get("news") and prev.get("news"):
            item["news"] = prev["news"]
    return new_list


def _preserve_sector_summaries(
    new_sectors: list[dict[str, Any]],
    old_sectors: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Preserve previously generated AI summaries and related_news on matching themes."""
    old_map = {
        item.get("theme_no"): item
        for item in old_sectors
        if item.get("theme_no")
    }
    for sec in new_sectors:
        tno = sec.get("theme_no")
        old_item = old_map.get(tno)
        if not old_item:
            continue
        if not sec.get("ai_summary") and old_item.get("ai_summary"):
            sec["ai_summary"] = old_item["ai_summary"]
        if not sec.get("related_news") and old_item.get("related_news"):
            sec["related_news"] = old_item["related_news"]
    return new_sectors


def prune_old_daily_files(daily_dir: Path, retention_days: int) -> int:
    """Remove daily JSON files older than retention_days when retention_days > 0."""
    if retention_days <= 0 or not daily_dir.exists():
        return 0
    cutoff = (now_kst() - timedelta(days=retention_days)).strftime("%Y-%m-%d")
    removed = 0
    for path in daily_dir.glob("*.json"):
        stem = path.stem
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", stem) and stem < cutoff:
            try:
                path.unlink()
                removed += 1
            except OSError as exc:
                logger.warning("Failed to delete expired file %s: %s", path, exc)
    return removed


def rebuild_data_index(daily_dir: Path, index_path: Path, config: dict[str, Any] | None = None) -> None:
    """Generate docs/data/index.json and docs/data/ui_config.json for static web loading."""
    dates: list[dict[str, Any]] = []
    if daily_dir.exists():
        for path in sorted(daily_dir.glob("*.json"), reverse=True):
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", path.stem):
                continue
            payload = read_json(path, default={}) or {}
            stages = payload.get("stages", {})
            completed = [k for k in STAGES_ORDER if stages.get(k, {}).get("completed")]
            dates.append(
                {
                    "date": path.stem,
                    "updated_at": payload.get("updated_at", ""),
                    "completed_stages": completed,
                    "kr_open": payload.get("market_status", {}).get("kr_open", True),
                }
            )
    write_json(
        index_path,
        {
            "updated_at": now_kst().isoformat(timespec="seconds"),
            "latest_date": dates[0]["date"] if dates else None,
            "dates": dates,
        },
    )
    cfg = config if config is not None else load_config()
    write_json(
        index_path.parent / "ui_config.json",
        {
            "tradingview_tickers": cfg.get("tradingview_tickers", []),
            "snapshot_indices": cfg.get("snapshot_indices", []),
            "kr_filters": cfg.get("kr_filters", {}),
            "retention_days": cfg.get("retention_days", 0),
            "timezone": cfg.get("timezone", "Asia/Seoul"),
        },
    )
    if SOURCES_PATH.exists():
        sources_payload = read_json(SOURCES_PATH, default={})
        if sources_payload is not None:
            write_json(index_path.parent / "sources.json", sources_payload)


def default_daily_skeleton(target_date: str) -> dict[str, Any]:
    """Create an empty daily JSON structure."""
    return {
        "date": target_date,
        "updated_at": now_kst().isoformat(timespec="seconds"),
        "stages": {
            stage: {"completed": False, "updated_at": None}
            for stage in STAGES_ORDER
        },
        "market_status": {
            "kr_open": True,
            "kr_last_trading_date": target_date,
            "holiday_notice": "",
        },
        "indices": {
            "kospi200_night_futures": None,
            "snapshots": [],
            "updated_at": None,
        },
        "us_stocks": {
            "captured_at": None,
            "m8": [],
            "semiconductors": [],
            "watchlist": [],
        },
        "sectors": {
            "captured_at": None,
            "items": [],
        },
        "kr_stocks": {
            "midday_captured_at": None,
            "regular_captured_at": None,
            "after_market_captured_at": None,
            "final_captured_at": None,
            "strong_pool": [],
            "top_value_pool": [],
            "nxt_after_market": [],
        },
        "key_news": [],
        "news": {
            "pre_market": [],
            "midday": [],
            "regular_close": [],
            "after_market_diff": [],
            "final_diff": [],
        },
        "sources": {
            "pre_market": [],
            "midday": [],
            "regular_close": [],
            "after_market_diff": [],
            "final_diff": [],
        },
    }


def collect_market(
    mode: str = "all",
    target_date: str | None = None,
    force_kr: bool = False,
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Run market data collection for the given mode and update daily JSON."""
    if mode not in VALID_MODES:
        raise ValueError(f"Unsupported mode '{mode}'. Choose one of {VALID_MODES}.")

    load_env()
    config = load_config()
    session = get_http_session()

    target_data_dir = data_dir or DATA_DIR
    target_daily_dir = target_data_dir / "daily"

    date_str = target_date or now_kst().strftime("%Y-%m-%d")
    daily_path = target_daily_dir / f"{date_str}.json"
    daily = read_json(daily_path) or default_daily_skeleton(date_str)
    timestamp = now_kst().isoformat(timespec="seconds")

    # Determine whether KRX is trading today (relevant for KR regular/NXT modes)
    market_status = check_kr_market_status(session, date_str)
    if force_kr:
        market_status["kr_open"] = True
        market_status["holiday_notice"] = ""
    daily["market_status"] = market_status

    # 1. US Stocks & Global Indices (all modes refresh indices; pre_market & all refresh night futures)
    include_night_fut = mode in ("pre_market", "all") or not (daily.get("indices", {}).get("kospi200_night_futures"))
    indices_data, us_stocks_data = collect_us_and_indices(
        config=config,
        session=session,
        include_night_futures=include_night_fut,
        existing_indices=daily.get("indices"),
    )
    daily["indices"] = indices_data

    # Update US stocks on pre_market / all, or if empty
    if mode in ("pre_market", "all") or not daily.get("us_stocks", {}).get("m8"):
        old_us = daily.get("us_stocks", {})
        for grp in ("m8", "semiconductors", "watchlist"):
            us_stocks_data[grp] = _preserve_stock_annotations(
                us_stocks_data[grp], old_us.get(grp, []), key_field="symbol"
            )
        daily["us_stocks"] = us_stocks_data

    # Ensure 5-stage skeleton keys exist even when loading older daily JSON files
    daily.setdefault("stages", {})
    for st in STAGES_ORDER:
        daily["stages"].setdefault(st, {"completed": False, "updated_at": None})

    # 2. KR Intraday / Regular / After / Final Market Sectors & Featured Stocks
    if mode in ("midday", "regular_close", "after_market", "final_close", "all"):
        if market_status["kr_open"]:
            use_nxt_final = mode == "final_close"
            # Sectors (always overwrite with latest data; preserve summaries only on same-stage re-runs)
            sectors_data = fetch_kr_sectors(session, config, mode=mode)
            sector_ctx = sectors_data.pop("_sector_context", None)
            sectors_data["captured_stage"] = mode
            old_sectors = daily.get("sectors", {})
            old_sector_items = old_sectors.get("items", [])
            if (
                old_sectors.get("captured_stage") == mode
                and old_sectors.get("min_trading_value_eok") == sectors_data.get("min_trading_value_eok")
                and old_sectors.get("score_log_exponent") == sectors_data.get("score_log_exponent")
                and old_sectors.get("clustering_mode") == sectors_data.get("clustering_mode")
            ):
                sectors_data["items"] = _preserve_sector_summaries(sectors_data["items"], old_sector_items)
            if sectors_data["items"] or not (sector_ctx and sector_ctx.get("api_failed")):
                daily["sectors"] = sectors_data
            if sector_ctx:
                daily["_sector_context"] = sector_ctx

            # Featured Stocks (pykrx only post-regular-close; Naver live intraday for midday & combined NXT for final)
            compact_date = date_str.replace("-", "")
            pykrx_res = None if (use_nxt_final or mode == "midday") else _try_pykrx_regular_stocks(compact_date, config)
            if pykrx_res is not None:
                strong_pool, top_value_pool = pykrx_res
            else:
                strong_pool, top_value_pool = fetch_kr_stocks_naver(session, config, use_nxt_final=use_nxt_final)

            old_kr = daily.get("kr_stocks", {})
            if old_kr.get("captured_stage") == mode:
                strong_pool = _preserve_stock_annotations(strong_pool, old_kr.get("strong_pool", []))
                top_value_pool = _preserve_stock_annotations(top_value_pool, old_kr.get("top_value_pool", []))

            if strong_pool or not old_kr.get("strong_pool"):
                daily["kr_stocks"]["strong_pool"] = strong_pool
            if top_value_pool or not old_kr.get("top_value_pool"):
                daily["kr_stocks"]["top_value_pool"] = top_value_pool
            daily["kr_stocks"]["captured_stage"] = mode
            if mode == "midday":
                daily["kr_stocks"]["midday_captured_at"] = timestamp
            elif use_nxt_final:
                daily["kr_stocks"]["final_captured_at"] = timestamp
            elif mode == "after_market":
                daily["kr_stocks"]["after_market_kr_captured_at"] = timestamp
            else:
                daily["kr_stocks"]["regular_captured_at"] = timestamp
        else:
            logger.info("KR market closed on %s: %s", date_str, market_status["holiday_notice"])

    # 3. NXT After-Market Featured Stocks
    if mode in ("after_market", "final_close", "all"):
        if market_status["kr_open"]:
            nxt_stocks = fetch_nxt_after_market(session, config)
            old_nxt = daily.get("kr_stocks", {}).get("nxt_after_market", [])
            nxt_stocks = _preserve_stock_annotations(nxt_stocks, old_nxt)
            if nxt_stocks or not old_nxt:
                daily["kr_stocks"]["nxt_after_market"] = nxt_stocks
                daily["kr_stocks"]["after_market_captured_at"] = timestamp
        else:
            logger.info("NXT skipped on non-trading day %s", date_str)

    # Mark stage status
    if mode == "all":
        for st in STAGES_ORDER:
            daily["stages"][st] = {"completed": True, "updated_at": timestamp}
    else:
        daily["stages"][mode] = {"completed": True, "updated_at": timestamp}

    daily["updated_at"] = timestamp
    sector_ctx_runtime = daily.pop("_sector_context", None)
    write_json(daily_path, daily)
    if sector_ctx_runtime is not None:
        daily["_sector_context"] = sector_ctx_runtime

    retention_days = int(config.get("retention_days", 0) or 0)
    removed = prune_old_daily_files(target_daily_dir, retention_days)
    if removed:
        logger.info("Pruned %d daily JSON files older than %d days", removed, retention_days)

    rebuild_data_index(target_daily_dir, target_data_dir / "index.json", config=config)
    logger.info(
        "Saved %s (mode=%s | strong=%d | top_val=%d | sectors=%d | nxt=%d)",
        daily_path,
        mode,
        len(daily["kr_stocks"]["strong_pool"]),
        len(daily["kr_stocks"]["top_value_pool"]),
        len(daily["sectors"]["items"]),
        len(daily["kr_stocks"]["nxt_after_market"]),
    )
    return daily


def main() -> None:
    parser = argparse.ArgumentParser(description="Collect US & KR stock market snapshot data.")
    parser.add_argument(
        "--mode",
        choices=VALID_MODES,
        default="all",
        help="Collection mode (default: all)",
    )
    parser.add_argument(
        "--date",
        default=None,
        help="Target KST date YYYY-MM-DD (default: today KST)",
    )
    parser.add_argument(
        "--force-kr",
        action="store_true",
        help="Force KR market collection even if market status indicates closed/holiday",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="Custom output data directory instead of docs/data",
    )
    args = parser.parse_args()
    out_dir = Path(args.output_dir).resolve() if args.output_dir else None
    collect_market(mode=args.mode, target_date=args.date, force_kr=args.force_kr, data_dir=out_dir)


if __name__ == "__main__":
    main()
