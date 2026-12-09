"""Shared utilities for the stock-briefing data pipeline."""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "docs" / "data"
DAILY_DIR = DATA_DIR / "daily"
CONFIG_PATH = PROJECT_ROOT / "config.json"
SOURCES_PATH = PROJECT_ROOT / "sources.json"
CUSTOM_EVENTS_PATH = PROJECT_ROOT / "custom_events.json"

KST = ZoneInfo("Asia/Seoul")

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
}

ETF_BRAND_PREFIXES = (
    "KODEX ",
    "TIGER ",
    "RISE ",
    "KBSTAR ",
    "ACE ",
    "SOL ",
    "HANARO ",
    "KOSEF ",
    "ARIRANG ",
    "PLUS ",
    "TIMEFOLIO ",
    "WON ",
    "KIWOOM ",
    "KOACT ",
    "1Q ",
    "BNK ",
    "FOCUS ",
    "TREX ",
    "KINDEX ",
    "SMART ",
    "UNICORN ",
    "MASTER ",
    "HERO ",
    "VITA ",
    "HK ",
    "WOORI ",
    "DAISHIN ",
    "TRUSTON ",
    "MIGHTY ",
    "KTOP ",
)

SPAC_PATTERN = re.compile(r"(스팩|\bSPAC\b)", re.IGNORECASE)


def get_logger(name: str) -> logging.Logger:
    """Return a consistently formatted logger."""
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        formatter = logging.Formatter(
            "[%(asctime)s] [%(levelname)s] %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    return logger


def load_env() -> None:
    """Load environment variables from .env (and API_note.env fallback without overwriting)."""
    env_file = PROJECT_ROOT / ".env"
    alt_env_file = PROJECT_ROOT / "API_note.env"
    if env_file.exists():
        load_dotenv(env_file, override=False)
    if alt_env_file.exists():
        load_dotenv(alt_env_file, override=False)


def now_kst() -> datetime:
    """Return current datetime in Asia/Seoul timezone."""
    return datetime.now(KST)


def get_http_session(retries: int = 2, backoff_factor: float = 0.3) -> requests.Session:
    """Create a requests Session configured with bounded retry logic and browser-like headers."""
    session = requests.Session()
    session.headers.update(DEFAULT_HEADERS)
    retry = Retry(
        total=retries,
        connect=retries,
        read=retries,
        status_forcelist=(500, 502, 503, 504),
        allowed_methods=("GET", "HEAD", "POST"),
        backoff_factor=backoff_factor,
        respect_retry_after_header=False,
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


def read_json(path: Path, default: Any = None) -> Any:
    """Read JSON file safely, returning default if missing or invalid."""
    if not path.exists():
        return default
    try:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return default


def write_json(path: Path, data: Any) -> None:
    """Write JSON atomically with UTF-8 encoding."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    tmp_path.replace(path)


def load_config(path: Path | None = None) -> dict[str, Any]:
    """Load config.json."""
    target = path or CONFIG_PATH
    data = read_json(target, default={})
    if not isinstance(data, dict):
        return {}
    return data


def is_excluded_kr_security(
    code: str,
    name: str,
    excluded_codes: set[str] | None = None,
    exclude_keywords: list[str] | None = None,
) -> bool:
    """Return True if a Korean stock is an ETF, ETN, SPAC, or matches exclusion keywords."""
    if excluded_codes and code in excluded_codes:
        return True
    upper_name = (name or "").strip().upper()
    if not upper_name:
        return True
    if SPAC_PATTERN.search(upper_name):
        return True
    if "ETN" in upper_name or "ETF" in upper_name:
        return True
    for prefix in ETF_BRAND_PREFIXES:
        if upper_name.startswith(prefix):
            return True
    for kw in exclude_keywords or []:
        kw_upper = kw.strip().upper()
        if kw_upper and kw_upper in upper_name:
            return True
    return False
