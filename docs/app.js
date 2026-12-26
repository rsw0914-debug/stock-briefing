/* ==========================================================================
   Stock Briefing & Trading Journal — Static Frontend Application
   ========================================================================== */

(function () {
  "use strict";

  const THEME_KEY = "stock_briefing_theme";
  const JOURNAL_KEY = "stock_briefing_journal_v1";
  const SYNC_CFG_KEY = "stock_briefing_sync_cfg_v1";
  const GIST_FILENAME = "stock-briefing-journal.json";
  const GITHUB_OWNER = "rsw0914-debug";
  const GITHUB_REPO = "stock-briefing";
  const GITHUB_BRANCH = "main";
  const JOURNAL_REPO_PATH = "docs/data/journal.json";

  function getGitHubApiOrigin() {
    try {
      const host = window.location.hostname;
      if ((host === "127.0.0.1" || host === "localhost") && new URLSearchParams(window.location.search).get("mock_gh") === "1") {
        return `${window.location.origin}/__mock_gh__`;
      }
    } catch (e) {}
    return "https://api.github.com";
  }

  const STAGE_RULES = {
    pre_market: { label: "장전 브리핑(08:23)", short: "장전", cutoff: "08:15", sched: "08:23" },
    midday: { label: "장중 브리핑(11:22)", short: "장중", cutoff: "11:15", sched: "11:22" },
    regular_close: { label: "본장 브리핑(16:00)", short: "본장", cutoff: "15:55", sched: "16:00" },
    after_market: { label: "장후 브리핑(18:57)", short: "장후", cutoff: "18:30", sched: "18:57" },
    final_close: { label: "장 마감 브리핑(20:57)", short: "마감", cutoff: "20:30", sched: "20:57" },
  };

  const INDEX_GROUPS = [
    {
      id: "us",
      label: "미국 (지수 · 선물)",
      gridClass: "snap-grid-us",
      items: [
        { key: "nasdaq_futures", name: "나스닥100 선물", cnbc: "@ND.1", kind: "us_fut", decimals: 2 },
        { key: "sp500_futures", name: "S&P500 선물", cnbc: "@SP.1", kind: "us_fut", decimals: 2 },
        { key: "nasdaq", name: "나스닥 종합", cnbc: ".IXIC", kind: "us_cash", decimals: 2 },
        { key: "sp500", name: "S&P 500", cnbc: ".SPX", kind: "us_cash", decimals: 2 },
        { key: "dow", name: "다우존스", cnbc: ".DJI", kind: "us_cash", decimals: 2 },
        { key: "sox", name: "필라델피아 반도체", cnbc: ".SOX", kind: "us_cash", decimals: 2 },
      ],
    },
    {
      id: "kr",
      label: "국내",
      gridClass: "snap-grid-kr",
      items: [
        { key: "kospi", name: "코스피", cnbc: ".KS11", kind: "kr_cash", decimals: 2 },
        { key: "kosdaq", name: "코스닥", cnbc: ".KQ11", kind: "kr_cash", decimals: 2 },
        { key: "night_futures", name: "코스피200 야간선물", cnbc: null, kind: "night_fut", decimals: 2 },
      ],
    },
    {
      id: "global",
      label: "그 외 (환율 · 원자재)",
      gridClass: "snap-grid-global",
      items: [
        { key: "usdkrw", name: "원/달러 환율", cnbc: "KRW=", kind: "global_fut", decimals: 2 },
        { key: "dxy", name: "달러인덱스", cnbc: ".DXY", kind: "global_fut", decimals: 2 },
        { key: "wti", name: "WTI 원유", cnbc: "@CL.1", kind: "global_fut", decimals: 2 },
        { key: "gold", name: "국제 금", cnbc: "@GC.1", kind: "global_fut", decimals: 2 },
      ],
    },
  ];

  const CNBC_QUOTE_URL =
    "https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol" +
    "?symbols=.IXIC|.SPX|.DJI|.SOX|.KS11|.KQ11|KRW=|.DXY|@ND.1|@SP.1|@CL.1|@GC.1" +
    "&requestMethod=itv&noform=1&partnerId=2&fund=1&exthrs=1&output=json";

  const DEFAULT_UI_CONFIG = {
    tradingview_tickers: [
      { proName: "CAPITALCOM:US100", title: "나스닥100 선물", group: "us" },
      { proName: "CAPITALCOM:US500", title: "S&P500 선물", group: "us" },
      { proName: "FOREXCOM:NSXUSD", title: "나스닥100", group: "us" },
      { proName: "FOREXCOM:SPXUSD", title: "S&P 500", group: "us" },
      { proName: "FOREXCOM:DJI", title: "다우존스", group: "us" },
      { proName: "INDEX:KSIC", title: "코스피", group: "kr_global" },
      { proName: "FX_IDC:USDKRW", title: "원/달러 환율", group: "kr_global" },
      { proName: "TVC:USOIL", title: "WTI 원유", group: "kr_global" },
    ],
    kr_filters: {
      strong_default_min_change_pct: 10,
      strong_default_min_trading_value_eok: 1000,
      top_value_default_count: 20,
    },
  };

  const state = {
    uiConfig: DEFAULT_UI_CONFIG,
    indexData: { latest_date: null, dates: [] },
    dailyData: null,
    eventsData: { events: [] },
    sourcesData: { youtube: [], naver_blog: [], telegram_public: [] },
    sourcesDraft: null,
    renderedSourceMap: {},
    currentDate: "",
    realtimeExpanded: false,
    lastTvTheme: "",
    liveQuotes: {},
    liveQuoteStatus: "idle",
    livePollTimer: null,

    // Tab 1 controls
    usGroup: "all",
    sectorRankBy: "composite",
    sectorSort: "change_pct",
    minChg: 10,
    minVal: 1000,
    topN: 20,

    // Tab 2 controls
    mobileNewsView: "both",
    newsStageFilter: "all",
    newsQuery: "",
    newsFeedExpanded: false,
    sourceKindFilter: "all",

    // Tab 3 controls
    calSubtab: "calendar",
    calView: "month",
    calCursorDate: "",
    selectedCalDate: "",
    activeCategories: new Set(["거시지표", "실적발표", "주요 이벤트", "수동 일정"]),
    journalSearch: "",
    journalMoodFilter: "all",

    // Journal storage & sync
    journalStore: { version: 1, updated_at: "", privacy_lock: false, entries: {}, deleted: {}, deletedIds: {} },
    journalSyncState: "local",
    journalSyncDetail: "",
    patValid: false,
    journalCommitChain: Promise.resolve(),
    syncCfg: { pat: "", gistId: "", lastSyncAt: "", verifiedPat: "" },
    saveTimer: null,
    repoPushTimer: null,
    gistPushTimer: null,
  };

  function $(id) {
    return document.getElementById(id);
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeUrl(url) {
    const s = String(url ?? "").trim();
    if (/^https?:\/\//i.test(s)) return s;
    return "";
  }

  function todayKstStr() {
    try {
      return new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Seoul" }).format(new Date());
    } catch (e) {
      return new Date().toISOString().slice(0, 10);
    }
  }

  function nowKstHHMM() {
    try {
      return new Intl.DateTimeFormat("en-GB", {
        timeZone: "Asia/Seoul",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      }).format(new Date());
    } catch (e) {
      return "23:59";
    }
  }

  function extractHHMM(isoStr) {
    const m = String(isoStr ?? "").match(/T(\d{2}:\d{2})/);
    return m ? m[1] : "";
  }

  function formatNumber(val, decimals = 0) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "-";
    return Number(val).toLocaleString("ko-KR", {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
    });
  }

  function formatSigned(val, decimals = 2, suffix = "") {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "-";
    const num = Number(val);
    const sign = num > 0 ? "+" : "";
    return `${sign}${num.toLocaleString("ko-KR", {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
    })}${suffix}`;
  }

  function trendClass(val) {
    const n = Number(val);
    if (!Number.isFinite(n) || n === 0) return "flat";
    return n > 0 ? "up" : "down";
  }

  function formatEok(val) {
    const n = Number(val);
    if (!Number.isFinite(n)) return "-";
    if (n >= 10000) {
      const jo = Math.floor(n / 10000);
      const rem = Math.round(n % 10000);
      return rem > 0 ? `${jo}조 ${formatNumber(rem)}억` : `${jo}조`;
    }
    return `${formatNumber(Math.round(n))}억`;
  }

  function formatIsoTime(isoStr) {
    if (!isoStr) return "";
    const m = String(isoStr).match(/^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})/);
    if (m) return `${m[1]} ${m[2]}`;
    return String(isoStr).slice(0, 16);
  }

  function formatShortNewsTime(isoStr) {
    if (!isoStr) return "";
    const s = String(isoStr).trim();
    const m = s.match(/^\d{4}-(\d{2}-\d{2})[T ](\d{2}:\d{2})/);
    if (m) return `${m[1]} ${m[2]}`;
    const dOnly = s.match(/^\d{4}-(\d{2}-\d{2})/);
    return dOnly ? dOnly[1] : s.slice(0, 11);
  }

  function getMarketOpenByKind(daily) {
    const todayKst = todayKstStr();
    const isLiveView =
      state.currentDate === todayKst ||
      (Boolean(state.indexData.latest_date) && state.currentDate === state.indexData.latest_date);

    if (!isLiveView) {
      return { isLiveView: false, kr_cash: false, us_fut: false, us_cash: false, global_fut: false, night_fut: false };
    }

    try {
      const kstParts = new Intl.DateTimeFormat("en-US", {
        timeZone: "Asia/Seoul",
        weekday: "short",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      }).formatToParts(new Date());
      const kMap = Object.fromEntries(kstParts.map((p) => [p.type, p.value]));
      const kWk = kMap.weekday || "Mon";
      const kHHMM = `${kMap.hour === "24" ? "00" : kMap.hour || "09"}:${kMap.minute || "00"}`;

      const nyParts = new Intl.DateTimeFormat("en-US", {
        timeZone: "America/New_York",
        weekday: "short",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      }).formatToParts(new Date());
      const nMap = Object.fromEntries(nyParts.map((p) => [p.type, p.value]));
      const nWk = nMap.weekday || "Mon";
      const nHHMM = `${nMap.hour === "24" ? "00" : nMap.hour || "09"}:${nMap.minute || "00"}`;

      const krHolidayClosed = daily && daily.date === todayKst && daily.market_status && daily.market_status.kr_open === false;
      const kr_cash =
        !krHolidayClosed &&
        ["Mon", "Tue", "Wed", "Thu", "Fri"].includes(kWk) &&
        kHHMM >= "09:00" &&
        kHHMM <= "15:30";

      const global_fut =
        (kWk === "Mon" && kHHMM >= "08:00") ||
        ["Tue", "Wed", "Thu", "Fri"].includes(kWk) ||
        (kWk === "Sat" && kHHMM < "07:00");

      const us_cash =
        ["Mon", "Tue", "Wed", "Thu", "Fri"].includes(nWk) &&
        nHHMM >= "09:30" &&
        nHHMM <= "16:00";

      return { isLiveView: true, kr_cash, us_fut: global_fut, us_cash, global_fut, night_fut: false };
    } catch (e) {
      return { isLiveView: true, kr_cash: false, us_fut: false, us_cash: false, global_fut: false, night_fut: false };
    }
  }

  function parseNumericQuote(val) {
    if (val === null || val === undefined) return null;
    const raw = String(val).trim();
    if (/^unch(?:anged)?$/i.test(raw)) return 0;
    const cleaned = raw.replace(/[,%+\s]/g, "");
    if (!cleaned || cleaned === "-") return null;
    const num = Number(cleaned);
    return Number.isFinite(num) ? num : null;
  }

  async function fetchLiveQuotes() {
    const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    const timer = controller ? setTimeout(() => controller.abort(), 6500) : null;
    try {
      const res = await fetch(CNBC_QUOTE_URL, {
        cache: "no-store",
        signal: controller ? controller.signal : undefined,
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const json = await res.json();
      const list = (((json || {}).FormattedQuoteResult || {}).FormattedQuote || []);
      const parsedMap = {};
      let validCount = 0;
      for (const q of list) {
        const sym = q && q.symbol;
        const last = parseNumericQuote(q && q.last);
        if (!sym || last === null || String(q.code) === "1") continue;
        parsedMap[sym] = {
          close: last,
          change: parseNumericQuote(q.change),
          change_pct: parseNumericQuote(q.change_pct),
          last_timedate: q.last_timedate || "",
        };
        validCount += 1;
      }
      if (validCount === 0) throw new Error("Empty quote response");
      state.liveQuotes = parsedMap;
      state.liveQuoteStatus = "ok";
    } catch (e) {
      state.liveQuoteStatus = "error";
    } finally {
      if (timer) clearTimeout(timer);
      renderMarketBar();
    }
  }

  function ensureLiveQuotePolling() {
    if (state.livePollTimer) {
      clearInterval(state.livePollTimer);
      state.livePollTimer = null;
    }
    const openMap = getMarketOpenByKind(state.dailyData);
    if (!openMap.isLiveView) return;
    fetchLiveQuotes();
    state.livePollTimer = setInterval(() => {
      if (document.visibilityState === "hidden") return;
      const curOpen = getMarketOpenByKind(state.dailyData);
      if (curOpen.kr_cash || curOpen.us_fut || curOpen.us_cash || curOpen.global_fut) {
        fetchLiveQuotes();
      }
    }, 45000);
  }

  function categoryCssKey(cat) {
    if (cat === "거시지표") return "macro";
    if (cat === "실적발표") return "earnings";
    if (cat === "주요 이벤트") return "event";
    return "custom";
  }

  async function fetchJsonSafe(url) {
    try {
      const res = await fetch(url, { cache: "no-store" });
      if (!res.ok) return null;
      return await res.json();
    } catch (e) {
      return null;
    }
  }

  // ---------- Theme & TradingView ----------
  function getCurrentTheme() {
    return document.documentElement.getAttribute("data-theme") === "light" ? "light" : "dark";
  }

  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    try {
      localStorage.setItem(THEME_KEY, theme);
    } catch (e) {}
    const sun = $("theme-icon-sun");
    const moon = $("theme-icon-moon");
    if (sun && moon) {
      sun.classList.toggle("hidden", theme !== "dark");
      moon.classList.toggle("hidden", theme === "dark");
    }
    if (state.realtimeExpanded) {
      renderTradingViewTicker(true);
    }
  }

  function buildTradingViewRow(label, symbols, trackWidth, theme) {
    const shell = document.createElement("div");
    shell.className = "tv-row-shell";

    const tag = document.createElement("span");
    tag.className = "tv-row-tag";
    tag.textContent = label;
    shell.appendChild(tag);

    const prevBtn = document.createElement("button");
    prevBtn.type = "button";
    prevBtn.className = "tv-arrow-btn";
    prevBtn.setAttribute("aria-label", `${label} 왼쪽 스크롤`);
    prevBtn.innerHTML = "&lsaquo;";
    shell.appendChild(prevBtn);

    const viewport = document.createElement("div");
    viewport.className = "tv-scroll-viewport";

    const payload = {
      symbols: symbols.map((s) => ({ proName: s.proName, title: s.title })),
      showSymbolLogo: false,
      isTransparent: true,
      colorTheme: theme,
      width: "100%",
      height: 72,
      locale: "kr",
    };

    const iframe = document.createElement("iframe");
    iframe.className = "tv-iframe";
    iframe.title = `실시간 ${label} 시세`;
    iframe.scrolling = "no";
    iframe.loading = "eager";
    iframe.style.width = `${trackWidth}px`;
    iframe.style.height = "72px";
    iframe.src = `https://www.tradingview-widget.com/embed-widget/tickers/?locale=kr#${encodeURIComponent(
      JSON.stringify(payload)
    )}`;

    viewport.appendChild(iframe);
    shell.appendChild(viewport);

    const nextBtn = document.createElement("button");
    nextBtn.type = "button";
    nextBtn.className = "tv-arrow-btn";
    nextBtn.setAttribute("aria-label", `${label} 오른쪽 스크롤`);
    nextBtn.innerHTML = "&rsaquo;";
    shell.appendChild(nextBtn);

    const syncArrowVisibility = () => {
      const canScroll = viewport.scrollWidth > viewport.clientWidth + 4;
      prevBtn.classList.toggle("is-edge-hidden", !canScroll);
      nextBtn.classList.toggle("is-edge-hidden", !canScroll);
    };
    requestAnimationFrame(syncArrowVisibility);
    if (typeof ResizeObserver !== "undefined") {
      new ResizeObserver(syncArrowVisibility).observe(viewport);
    }

    prevBtn.addEventListener("click", () => {
      viewport.scrollBy({ left: -240, behavior: "smooth" });
    });
    nextBtn.addEventListener("click", () => {
      viewport.scrollBy({ left: 240, behavior: "smooth" });
    });

    viewport.addEventListener(
      "wheel",
      (e) => {
        if (viewport.scrollWidth > viewport.clientWidth && Math.abs(e.deltaY) > Math.abs(e.deltaX)) {
          e.preventDefault();
          viewport.scrollLeft += e.deltaY;
        }
      },
      { passive: false }
    );

    let dragActive = false;
    let startX = 0;
    let startLeft = 0;
    viewport.addEventListener("pointerdown", (e) => {
      dragActive = true;
      startX = e.clientX;
      startLeft = viewport.scrollLeft;
    });
    viewport.addEventListener("pointermove", (e) => {
      if (!dragActive) return;
      viewport.scrollLeft = startLeft - (e.clientX - startX);
    });
    const endDrag = () => {
      dragActive = false;
    };
    viewport.addEventListener("pointerup", endDrag);
    viewport.addEventListener("pointercancel", endDrag);
    viewport.addEventListener("pointerleave", endDrag);

    return shell;
  }

  function renderTradingViewTicker(force = false) {
    const container = $("tv-ticker-container");
    if (!container || !state.realtimeExpanded) return;

    const theme = getCurrentTheme();
    if (!force && state.lastTvTheme === theme && container.childElementCount > 0) return;
    state.lastTvTheme = theme;

    container.innerHTML = "";
    const tickers = state.uiConfig.tradingview_tickers || DEFAULT_UI_CONFIG.tradingview_tickers;
    const usTickers = tickers.filter((t) => t.group === "us");
    const krGlobalTickers = tickers.filter((t) => t.group === "kr_global");

    const calcWidth = (arr) => Math.max(720, arr.length * 176);

    if (usTickers.length && krGlobalTickers.length) {
      container.appendChild(buildTradingViewRow("미국·선물", usTickers, calcWidth(usTickers), theme));
      container.appendChild(buildTradingViewRow("국내·환율·유가", krGlobalTickers, calcWidth(krGlobalTickers), theme));
    } else {
      const half = Math.ceil(tickers.length / 2);
      const row1 = tickers.slice(0, half);
      const row2 = tickers.slice(half);
      if (row1.length) container.appendChild(buildTradingViewRow("주요 지수 1", row1, calcWidth(row1), theme));
      if (row2.length) container.appendChild(buildTradingViewRow("주요 지수 2", row2, calcWidth(row2), theme));
    }
  }

  // ---------- Initialization & Data Loading ----------
  async function init() {
    loadLocalJournalAndSyncCfg();
    bindEvents();
    applyTheme(getCurrentTheme());

    const [uiCfg, idxData, evData, srcData, repoJournal] = await Promise.all([
      fetchJsonSafe("./data/ui_config.json"),
      fetchJsonSafe("./data/index.json"),
      fetchJsonSafe("./data/events.json"),
      fetchJsonSafe("./data/sources.json"),
      (state.syncCfg.pat || "").trim() ? Promise.resolve(null) : fetchJsonSafe(`./data/journal.json?t=${Date.now()}`),
    ]);

    if (uiCfg && typeof uiCfg === "object") {
      state.uiConfig = { ...DEFAULT_UI_CONFIG, ...uiCfg };
      const kf = state.uiConfig.kr_filters || {};
      state.minChg = Number(kf.strong_default_min_change_pct ?? 10);
      state.minVal = Number(kf.strong_default_min_trading_value_eok ?? 1000);
      state.topN = Number(kf.top_value_default_count ?? 20);
      $("filter-min-chg").value = state.minChg;
      $("filter-min-val").value = state.minVal;
      $("filter-top-n").value = state.topN;
      updateTopNPills();
    }

    if (srcData && typeof srcData === "object") {
      state.sourcesData = {
        youtube: Array.isArray(srcData.youtube) ? srcData.youtube : [],
        naver_blog: Array.isArray(srcData.naver_blog) ? srcData.naver_blog : [],
        telegram_public: Array.isArray(srcData.telegram_public) ? srcData.telegram_public : [],
      };
    }

    if (state.realtimeExpanded) renderTradingViewTicker(true);

    if (idxData && Array.isArray(idxData.dates)) {
      state.indexData = idxData;
    }
    if (evData && Array.isArray(evData.events)) {
      state.eventsData = evData;
    }

    const params = new URLSearchParams(window.location.search);
    const paramDate = params.get("date");
    const initialDate =
      (paramDate && /^\d{4}-\d{2}-\d{2}$/.test(paramDate) ? paramDate : null) ||
      state.indexData.latest_date ||
      todayKstStr();

    state.calCursorDate = initialDate;
    state.selectedCalDate = initialDate;

    await loadDateData(initialDate);
    await initJournalSync(repoJournal);
    renderCalendarAndJournal();
  }

  async function loadDateData(dateStr) {
    state.currentDate = dateStr;
    $("date-picker").value = dateStr;
    updateDateNavButtons();

    state.realtimeExpanded = false;
    state.newsFeedExpanded = false;

    const daily = await fetchJsonSafe(`./data/daily/${dateStr}.json`);
    state.dailyData = daily;

    renderHeaderStatus();
    renderMarketBar();
    ensureLiveQuotePolling();
    renderTab1();
    renderTab2();
    updateTabCounts();
  }

  function updateDateNavButtons() {
    const dates = (state.indexData.dates || []).map((d) => d.date);
    const idx = dates.indexOf(state.currentDate);
    $("btn-prev-date").disabled = dates.length === 0 || (idx !== -1 && idx >= dates.length - 1);
    $("btn-next-date").disabled = dates.length === 0 || idx <= 0;
  }

  function stepArchivedDate(delta) {
    const dates = (state.indexData.dates || []).map((d) => d.date);
    if (!dates.length) return;
    const idx = dates.indexOf(state.currentDate);
    if (idx === -1) {
      loadDateData(dates[0]);
      return;
    }
    const nextIdx = delta < 0 ? idx + 1 : idx - 1;
    if (nextIdx >= 0 && nextIdx < dates.length) {
      loadDateData(dates[nextIdx]);
    }
  }

  // ---------- Header Stage Status (with Safeguard & Time Subtext) ----------
  function evaluateStageState(daily, stageKey, info) {
    const rule = STAGE_RULES[stageKey];
    if (!info || !info.completed) {
      return { isDone: false, timeText: "", tooltip: `${rule.label} · 대기 중` };
    }

    const updatedAt = info.updated_at || "";
    const updatedDate = updatedAt.slice(0, 10);
    const updatedHHMM = extractHHMM(updatedAt);
    const isToday = daily.date === todayKstStr();

    if (isToday) {
      if (nowKstHHMM() < rule.cutoff) {
        return {
          isDone: false,
          timeText: "",
          tooltip: `${rule.label} · 예정 시각(${rule.sched}) 전으로 완료 제외`,
        };
      }
      if (updatedDate === daily.date && updatedHHMM && updatedHHMM < rule.cutoff) {
        return {
          isDone: false,
          timeText: "",
          tooltip: `${rule.label} · 예정 시각 전 테스트 기록(${updatedHHMM}) 제외`,
        };
      }
    }

    return {
      isDone: true,
      timeText: updatedHHMM,
      tooltip: `${rule.label} 완료 · 갱신 ${formatIsoTime(updatedAt)}`,
    };
  }

  function renderHeaderStatus() {
    const daily = state.dailyData;
    const updatedEl = $("last-updated-text");
    const items = document.querySelectorAll("#stage-badges .stage-item");

    if (!daily) {
      updatedEl.textContent = `${state.currentDate} 없음`;
      items.forEach((el) => {
        el.classList.remove("done");
        const tEl = el.querySelector(".stage-time");
        if (tEl) tEl.textContent = "";
        const key = el.getAttribute("data-stage");
        el.title = `${STAGE_RULES[key]?.label || ""} · 데이터 없음`;
      });
      return;
    }

    const timePart = extractHHMM(daily.updated_at);
    updatedEl.textContent = timePart ? `${daily.date.slice(5)} ${timePart} 갱신` : daily.date;

    const stages = daily.stages || {};
    items.forEach((el) => {
      const key = el.getAttribute("data-stage");
      const evaluated = evaluateStageState(daily, key, stages[key]);
      el.classList.toggle("done", evaluated.isDone);
      el.title = evaluated.tooltip;
      const tEl = el.querySelector(".stage-time");
      if (tEl) tEl.textContent = evaluated.isDone && evaluated.timeText ? evaluated.timeText : "";
    });
  }

  // ---------- Indices Bar (3 Groups: US / KR / Global Cards + Live Green / Closed Gray Dots) ----------
  function renderIndexCard(itemDef, snapMap, night, openMap) {
    let closeVal = null;
    let chgVal = null;
    let pctVal = null;
    let isLive = false;
    let subMetaHtml = "";

    if (itemDef.key === "night_futures") {
      if (night && night.close !== null && night.close !== undefined) {
        closeVal = night.close;
        chgVal = night.change;
        pctVal = night.change_pct;
        if (night.regular_close) {
          subMetaHtml = `<div class="snap-sub num">정규 ${formatNumber(night.regular_close, 2)}</div>`;
        }
      }
    } else {
      const snap = snapMap[itemDef.key];
      const liveQ = itemDef.cnbc ? state.liveQuotes[itemDef.cnbc] : null;
      const canUseLive = Boolean(openMap.isLiveView && openMap[itemDef.kind] && liveQ && liveQ.close !== null);
      if (canUseLive) {
        closeVal = liveQ.close;
        chgVal = liveQ.change;
        pctVal = liveQ.change_pct;
        isLive = true;
      } else if (snap) {
        closeVal = snap.close;
        chgVal = snap.change;
        pctVal = snap.change_pct;
      }
    }

    const hasVal = closeVal !== null && closeVal !== undefined && !Number.isNaN(Number(closeVal));
    const cls = hasVal ? trendClass(pctVal) : "flat";
    const stateHtml = isLive
      ? `<span class="snap-state live"><span class="status-dot live" aria-hidden="true"></span>실시간</span>`
      : `<span class="snap-state"><span class="status-dot closed" aria-hidden="true"></span>마감</span>`;

    const chgHtml = hasVal
      ? `${formatSigned(chgVal, itemDef.decimals)} (${formatSigned(pctVal, 2, "%")})${subMetaHtml}`
      : `<span class="snap-sub">데이터 대기 중</span>`;

    return `
      <div class="snap-card">
        <div class="snap-label">
          <span class="snap-name">${escapeHtml(itemDef.name)}</span>
          ${stateHtml}
        </div>
        <div class="snap-value num">${hasVal ? formatNumber(closeVal, itemDef.decimals) : "-"}</div>
        <div class="snap-change num ${cls}">${chgHtml}</div>
      </div>
    `;
  }

  function renderMarketBar() {
    const daily = state.dailyData;
    const banner = $("holiday-banner");
    const groupsContainer = $("indices-groups-container");
    const fallbackBox = $("realtime-fallback-box");
    const tvWrap = $("tv-wrap");
    const toggleBtn = $("btn-toggle-realtime");

    if (!groupsContainer) return;

    if (!daily) {
      if (banner) banner.classList.add("hidden");
      if (fallbackBox) fallbackBox.classList.add("hidden");
      groupsContainer.innerHTML = `<div class="empty-state">선택된 날짜(${escapeHtml(
        state.currentDate
      )})의 브리핑 데이터가 없습니다.</div>`;
      return;
    }

    // 1. Holiday Notice
    const ms = daily.market_status || {};
    if (banner) {
      if (ms.kr_open === false && ms.holiday_notice) {
        banner.textContent = ms.holiday_notice;
        banner.classList.remove("hidden");
      } else {
        banner.classList.add("hidden");
      }
    }

    // 2. Build Lookup Maps & Open Status
    const openMap = getMarketOpenByKind(daily);
    const snapMap = {};
    for (const s of (daily.indices || {}).snapshots || []) {
      if (s && s.key) snapMap[s.key] = s;
    }
    const night = (daily.indices || {}).kospi200_night_futures;

    const usGroup = INDEX_GROUPS[0];
    const krGroup = INDEX_GROUPS[1];
    const globalGroup = INDEX_GROUPS[2];

    const renderGroupBlock = (grp) => `
      <div class="index-group-block">
        <div class="index-group-head">
          <span class="index-group-title">${escapeHtml(grp.label)}</span>
        </div>
        <div class="snap-grid ${escapeHtml(grp.gridClass)}">
          ${grp.items.map((itemDef) => renderIndexCard(itemDef, snapMap, night, openMap)).join("")}
        </div>
      </div>
    `;

    groupsContainer.innerHTML = `
      ${renderGroupBlock(usGroup)}
      <div class="indices-secondary-row">
        ${renderGroupBlock(krGroup)}
        ${renderGroupBlock(globalGroup)}
      </div>
    `;

    // 3. Auxiliary Fallback TradingView Toggle ONLY if live CORS quote fetch failed while markets are open
    const anyMarketOpen = openMap.isLiveView && (openMap.kr_cash || openMap.us_fut || openMap.us_cash || openMap.global_fut);
    if (fallbackBox && tvWrap && toggleBtn) {
      if (anyMarketOpen && state.liveQuoteStatus === "error") {
        fallbackBox.classList.remove("hidden");
        toggleBtn.textContent = state.realtimeExpanded ? "실시간 시세 접기 ▴" : "실시간 시세 펼치기 ▾";
        toggleBtn.setAttribute("aria-expanded", String(state.realtimeExpanded));
        tvWrap.classList.toggle("hidden", !state.realtimeExpanded);
      } else {
        fallbackBox.classList.add("hidden");
        tvWrap.classList.add("hidden");
      }
    }
  }

  function isSourceAllowedForDate(item, dailyDate) {
    if (!item) return false;
    if (item.kind === "youtube" && dailyDate && item.published_at) {
      return String(item.published_at).slice(0, 10) === dailyDate;
    }
    return true;
  }

  function updateTabCounts() {
    const daily = state.dailyData;
    if (daily) {
      const nBuckets = Object.values(daily.news || {}).flat();
      const sBuckets = Object.values(daily.sources || {})
        .flat()
        .filter((it) => isSourceAllowedForDate(it, daily.date));
      $("tab-count-news").textContent = String(nBuckets.length + sBuckets.length);
    } else {
      $("tab-count-news").textContent = "0";
    }
    $("tab-count-events").textContent = String((state.eventsData.events || []).length);
  }

  // ---------- TAB 1: Market / Sectors / Featured Stocks ----------
  function renderTab1() {
    renderUsStocks();
    renderSectors();
    renderKrStrongStocks();
    renderKrTopValueStocks();
    renderKrNxtStocks();
  }

  function renderUsStocks() {
    const container = $("us-stocks-container");
    const daily = state.dailyData;
    if (!daily || !daily.us_stocks) {
      container.innerHTML = `<div class="empty-state" style="grid-column:1/-1">미국 종목 데이터가 없습니다.</div>`;
      return;
    }

    const groupDefs = [
      { key: "m8", label: "M8" },
      { key: "semiconductors", label: "반도체" },
      { key: "watchlist", label: "관심종목" },
    ];

    const list = [];
    for (const g of groupDefs) {
      if (state.usGroup !== "all" && state.usGroup !== g.key) continue;
      for (const item of daily.us_stocks[g.key] || []) {
        list.push({ ...item, groupLabel: g.label });
      }
    }

    if (!list.length) {
      container.innerHTML = `<div class="empty-state" style="grid-column:1/-1">표시할 미국 종목이 없습니다.</div>`;
      return;
    }

    // Strictly Name, Ticker, Close, Change & Change % ONLY (NO news links!)
    container.innerHTML = list
      .map((s) => {
        const cls = trendClass(s.change_pct);
        const quoteHref = safeUrl(s.url);
        const titleEl = quoteHref
          ? `<a class="us-row-name" href="${escapeHtml(quoteHref)}" target="_blank" rel="noopener noreferrer">${escapeHtml(
              s.name
            )}</a>`
          : `<span class="us-row-name">${escapeHtml(s.name)}</span>`;

        return `
          <div class="us-row">
            <div class="us-row-left">
              ${titleEl}
              <span class="us-row-sub num">${escapeHtml(s.symbol)} · ${escapeHtml(s.groupLabel)}</span>
            </div>
            <div class="us-row-right">
              <div class="us-row-price num">$${formatNumber(s.close, 2)}</div>
              <div class="us-row-chg num ${cls}">${formatSigned(s.change, 2)} (${formatSigned(
          s.change_pct,
          2,
          "%"
        )})</div>
            </div>
          </div>
        `;
      })
      .join("");
  }

  function getSectorMetrics(sec, containerMinVal = null) {
    const stocks = Array.isArray(sec && sec.stocks) ? sec.stocks : [];
    const hasAvg = sec && Number.isFinite(Number(sec.filtered_avg_change_pct));
    const hasTv = sec && Number.isFinite(Number(sec.filtered_trading_value));
    const hasScore = sec && Number.isFinite(Number(sec.composite_score));

    const tradingValueEok = hasTv
      ? Number(sec.filtered_trading_value)
      : stocks.reduce((acc, s) => acc + Math.max(0, Number(s && s.trading_value_eok ? s.trading_value_eok : 0)), 0);

    const avgChangePct = hasAvg
      ? Number(sec.filtered_avg_change_pct)
      : stocks.length
      ? stocks.reduce((acc, s) => acc + Number(s && s.change_pct !== undefined ? s.change_pct : 0), 0) / stocks.length
      : Number((sec && sec.change_pct) ?? 0);

    const compositeScore = hasScore
      ? Number(sec.composite_score)
      : avgChangePct * Math.pow(Math.log10(Math.max(tradingValueEok, 1)), 2);

    const minValRaw =
      sec && sec.min_trading_value_eok !== undefined && sec.min_trading_value_eok !== null
        ? sec.min_trading_value_eok
        : containerMinVal;
    const minTradingValueEok =
      minValRaw !== undefined && minValRaw !== null && Number.isFinite(Number(minValRaw))
        ? Number(minValRaw)
        : null;

    const stockCount =
      sec && Number.isFinite(Number(sec.filtered_stock_count)) ? Number(sec.filtered_stock_count) : stocks.length;

    const riseCount =
      sec && hasAvg && Number.isFinite(Number(sec.rise_count))
        ? Number(sec.rise_count)
        : hasAvg && stocks.length
        ? stocks.filter((s) => Number(s.change_pct ?? 0) > 0).length
        : Number((sec && sec.rise_count) ?? 0);
    const steadyCount =
      sec && hasAvg && Number.isFinite(Number(sec.steady_count))
        ? Number(sec.steady_count)
        : hasAvg && stocks.length
        ? stocks.filter((s) => Number(s.change_pct ?? 0) === 0).length
        : Number((sec && sec.steady_count) ?? 0);
    const fallCount =
      sec && hasAvg && Number.isFinite(Number(sec.fall_count))
        ? Number(sec.fall_count)
        : hasAvg && stocks.length
        ? stocks.filter((s) => Number(s.change_pct ?? 0) < 0).length
        : Number((sec && sec.fall_count) ?? 0);

    return {
      avgChangePct,
      tradingValueEok,
      compositeScore,
      minTradingValueEok,
      stockCount,
      riseCount,
      steadyCount,
      fallCount,
    };
  }

  function renderSectors() {
    const container = $("sectors-container");
    const filterMetaEl = $("sector-filter-meta");
    const daily = state.dailyData;
    const sectorsObj = (daily && daily.sectors) || {};
    const items = Array.isArray(sectorsObj.items) ? sectorsObj.items : [];
    const containerMinVal =
      sectorsObj.min_trading_value_eok !== undefined && sectorsObj.min_trading_value_eok !== null
        ? Number(sectorsObj.min_trading_value_eok)
        : items.length && items[0].min_trading_value_eok !== undefined
        ? Number(items[0].min_trading_value_eok)
        : null;

    if (filterMetaEl) {
      if (Number.isFinite(containerMinVal) && containerMinVal > 0) {
        filterMetaEl.textContent = `${formatNumber(containerMinVal)}억 초과 종목 기준`;
        filterMetaEl.classList.remove("hidden");
      } else if (items.length) {
        filterMetaEl.textContent = "기존 전체 기준";
        filterMetaEl.classList.remove("hidden");
      } else {
        filterMetaEl.textContent = "";
        filterMetaEl.classList.add("hidden");
      }
    }

    if (!items.length) {
      const msg =
        daily && daily.market_status && daily.market_status.kr_open === false
          ? "한국 증시 휴장일에는 강세 섹터 데이터를 수집하지 않습니다."
          : "장중 브리핑(11:30~12:00) 이후 강세 섹터/테마가 표시됩니다.";
      container.innerHTML = `<div class="empty-state" style="grid-column:1/-1">${msg}</div>`;
      return;
    }

    const enriched = items.map((sec) => ({
      sec,
      metrics: getSectorMetrics(sec, containerMinVal),
    }));

    const rankBy = state.sectorRankBy || "composite";
    enriched.sort((a, b) => {
      if (rankBy === "trading_value") {
        return (
          b.metrics.tradingValueEok - a.metrics.tradingValueEok ||
          b.metrics.compositeScore - a.metrics.compositeScore ||
          b.metrics.avgChangePct - a.metrics.avgChangePct
        );
      }
      if (rankBy === "change_pct") {
        return (
          b.metrics.avgChangePct - a.metrics.avgChangePct ||
          b.metrics.compositeScore - a.metrics.compositeScore ||
          b.metrics.tradingValueEok - a.metrics.tradingValueEok
        );
      }
      return (
        b.metrics.compositeScore - a.metrics.compositeScore ||
        b.metrics.tradingValueEok - a.metrics.tradingValueEok ||
        b.metrics.avgChangePct - a.metrics.avgChangePct
      );
    });

    const sortKey = state.sectorSort;
    container.innerHTML = enriched
      .map(({ sec, metrics }, idx) => {
        const cls = trendClass(metrics.avgChangePct);
        const sortedStocks = [...(sec.stocks || [])]
          .sort((a, b) => Number(b[sortKey] ?? 0) - Number(a[sortKey] ?? 0))
          .slice(0, 6);

        const rowsHtml = sortedStocks
          .map((stk) => {
            const sCls = trendClass(stk.change_pct);
            const href = safeUrl(stk.url);
            return `
              <tr>
                <td>
                  ${
                    href
                      ? `<a href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer">${escapeHtml(
                          stk.name
                        )}</a>`
                      : escapeHtml(stk.name)
                  }
                </td>
                <td class="num ${sCls}">${formatSigned(stk.change_pct, 2, "%")}</td>
                <td class="num">${formatEok(stk.trading_value_eok)}</td>
                <td class="num">${formatEok(stk.market_cap_eok)}</td>
              </tr>
            `;
          })
          .join("");

        const secUrl = sec.theme_no || sec.group_size_tag === "single" ? safeUrl(sec.url) : "";
        const sizeBadgeHtml =
          sec.group_size_tag === "single"
            ? `<span class="sector-size-badge is-single">단독</span>`
            : sec.group_size_tag === "small"
            ? `<span class="sector-size-badge is-small">소수</span>`
            : "";
        const relatedNewsHtml =
          Array.isArray(sec.related_news) && sec.related_news.length
            ? `
              <div class="sector-news-list">
                ${sec.related_news
                  .slice(0, 3)
                  .map((n) => {
                    const nHref = safeUrl(n.url);
                    const nDate = formatShortNewsTime(n.published_at);
                    const carryoverHtml = n.is_carryover
                      ? `<span class="sector-news-carryover">기존</span>`
                      : "";
                    return nHref
                      ? `<a class="sector-news-item" href="${escapeHtml(
                          nHref
                        )}" target="_blank" rel="noopener noreferrer">
                          <span class="sector-news-title">${escapeHtml(n.title || "")}</span>
                          ${carryoverHtml}
                          <span class="sector-news-date num">${escapeHtml(nDate)}</span>
                        </a>`
                      : `<div class="sector-news-item">
                          <span class="sector-news-title">${escapeHtml(n.title || "")}</span>
                          ${carryoverHtml}
                          <span class="sector-news-date num">${escapeHtml(nDate)}</span>
                        </div>`;
                  })
                  .join("")}
              </div>
            `
            : "";

        const countsLabel =
          metrics.tradingValueEok > 0
            ? `${metrics.stockCount}종목 (상승 ${metrics.riseCount} · 보합 ${metrics.steadyCount} · 하락 ${metrics.fallCount}) · 대금 ${formatEok(
                metrics.tradingValueEok
              )} · 점수 ${metrics.compositeScore.toFixed(1)}`
            : `상승 ${metrics.riseCount} · 보합 ${metrics.steadyCount} · 하락 ${metrics.fallCount}`;

        return `
          <article class="sector-item">
            <div class="sector-head">
              <div>
                <div class="sector-name">
                  <span class="sector-rank num">${idx + 1}</span>
                  ${
                    secUrl
                      ? `<a href="${escapeHtml(secUrl)}" target="_blank" rel="noopener noreferrer">${escapeHtml(
                          sec.name
                        )}</a>`
                      : escapeHtml(sec.name)
                  }
                  ${sizeBadgeHtml}
                </div>
                <div class="sector-counts num">${escapeHtml(countsLabel)}</div>
              </div>
              <div class="sector-pct num ${cls}">${formatSigned(metrics.avgChangePct, 2, "%")}</div>
            </div>
            ${sec.ai_summary ? `<div class="sector-ai-bg">${escapeHtml(sec.ai_summary)}</div>` : ""}
            ${relatedNewsHtml}
            <table class="sector-stocks-table">
              <thead>
                <tr>
                  <th>종목명</th>
                  <th>등락률</th>
                  <th>거래대금</th>
                  <th>시가총액</th>
                </tr>
              </thead>
              <tbody>${rowsHtml}</tbody>
            </table>
          </article>
        `;
      })
      .join("");
  }

  function renderKrStockTable(rows, emptyMsg, isNxt = false) {
    if (!rows.length) {
      return `<div class="empty-state">${escapeHtml(emptyMsg)}</div>`;
    }
    const bodyHtml = rows
      .map((stk, idx) => {
        const chg = isNxt ? stk.nxt_change_pct : stk.change_pct;
        const price = isNxt ? stk.nxt_price : stk.price;
        const val = isNxt ? stk.nxt_trading_value_eok : stk.trading_value_eok;
        const cls = trendClass(chg);
        const stkUrl = safeUrl(stk.url);
        const newsUrl = safeUrl(stk.news_url);
        const headline = stk.news_headline || "";

        const nxtSub =
          !isNxt && stk.nxt_change_pct !== null && stk.nxt_change_pct !== undefined
            ? `<div class="stk-meta num" style="margin-left:0">NXT ${formatSigned(stk.nxt_change_pct, 2, "%")}</div>`
            : isNxt && stk.krx_change_pct !== null && stk.krx_change_pct !== undefined
            ? `<div class="stk-meta num" style="margin-left:0">정규 ${formatSigned(stk.krx_change_pct, 2, "%")}</div>`
            : "";

        return `
          <tr>
            <td>
              <span class="stk-meta num" style="margin-left:0;margin-right:4px;">${idx + 1}.</span>
              ${
                stkUrl
                  ? `<a class="stk-name" href="${escapeHtml(stkUrl)}" target="_blank" rel="noopener noreferrer">${escapeHtml(
                      stk.name
                    )}</a>`
                  : `<span class="stk-name">${escapeHtml(stk.name)}</span>`
              }
              <span class="stk-meta num">${escapeHtml(stk.code)} · ${escapeHtml(stk.market)}</span>
            </td>
            <td class="num" style="font-weight:600;">${formatNumber(price)}원</td>
            <td class="num">
              <span class="pct-text ${cls}">${formatSigned(chg, 2, "%")}</span>
              ${nxtSub}
            </td>
            <td class="num">${formatEok(val)}</td>
            <td class="num">${formatEok(stk.market_cap_eok)}</td>
            <td class="col-reason">
              ${
                headline && newsUrl
                  ? `<a class="reason-link" href="${escapeHtml(newsUrl)}" target="_blank" rel="noopener noreferrer">${escapeHtml(
                      headline
                    )} ↗</a>`
                  : `<span class="stk-meta">관련 뉴스 없음</span>`
              }
            </td>
          </tr>
        `;
      })
      .join("");

    return `
      <table class="data-table">
        <thead>
          <tr>
            <th>종목</th>
            <th>${isNxt ? "NXT 현재가" : "현재가"}</th>
            <th>등락률</th>
            <th>거래대금</th>
            <th>시가총액</th>
            <th class="col-reason">관련 뉴스</th>
          </tr>
        </thead>
        <tbody>${bodyHtml}</tbody>
      </table>
    `;
  }

  function renderKrStrongStocks() {
    const daily = state.dailyData;
    const pool = (daily && daily.kr_stocks && daily.kr_stocks.strong_pool) || [];
    const filtered = pool.filter(
      (s) => Number(s.change_pct ?? 0) >= state.minChg && Number(s.trading_value_eok ?? 0) >= state.minVal
    );
    $("strong-pool-meta").textContent = `ETF·ETN·스팩 제외 · 풀 ${pool.length}종목 중 ${filtered.length}종목`;

    const msg =
      daily && daily.market_status && daily.market_status.kr_open === false
        ? "한국 증시 휴장일입니다."
        : pool.length === 0
        ? "장중 브리핑(11:30~12:00) 이후 강세 특징주가 표시됩니다."
        : `상승률 ${state.minChg}% 이상 & 거래대금 ${state.minVal}억 이상 종목이 없습니다.`;

    $("kr-strong-container").innerHTML = renderKrStockTable(filtered, msg, false);
  }

  function renderKrTopValueStocks() {
    const daily = state.dailyData;
    const pool = (daily && daily.kr_stocks && daily.kr_stocks.top_value_pool) || [];
    const count = Math.min(Math.max(1, state.topN), 50);
    const sliced = pool.slice(0, count);
    $("top-value-meta").textContent = `상위 ${sliced.length}종목`;

    const msg =
      daily && daily.market_status && daily.market_status.kr_open === false
        ? "한국 증시 휴장일입니다."
        : "장중 브리핑(11:30~12:00) 이후 거래대금 상위 종목이 표시됩니다.";

    $("kr-topval-container").innerHTML = renderKrStockTable(sliced, msg, false);
  }

  function renderKrNxtStocks() {
    const daily = state.dailyData;
    const nxtList = (daily && daily.kr_stocks && daily.kr_stocks.nxt_after_market) || [];
    const capturedAt = daily && daily.kr_stocks && daily.kr_stocks.after_market_captured_at;
    $("nxt-meta").textContent = capturedAt
      ? `스냅샷 ${formatIsoTime(capturedAt)} · 상위 ${nxtList.length}종목`
      : "19:00 이후 활성화";

    const msg =
      daily && daily.market_status && daily.market_status.kr_open === false
        ? "한국 증시 휴장일에는 NXT 애프터마켓 데이터가 없습니다."
        : "19:00 장후 브리핑 이후 NXT 애프터마켓 특징주가 표시됩니다.";

    $("kr-nxt-container").innerHTML = renderKrStockTable(nxtList, msg, true);
  }

  function updateTopNPills() {
    document.querySelectorAll("#top-n-presets .pill").forEach((btn) => {
      const val = Number(btn.getAttribute("data-top-n"));
      btn.classList.toggle("active", val === state.topN);
    });
  }

  // ---------- TAB 2: News & Subscription Sources ----------
  function renderTab2() {
    applyMobileNewsSwitch();
    renderNewsColumn();
    renderSourcesColumn();
  }

  function applyMobileNewsSwitch() {
    const newsCol = $("news-col");
    const srcCol = $("sources-col");
    if (window.innerWidth > 1024 || state.mobileNewsView === "both") {
      newsCol.classList.remove("hidden");
      srcCol.classList.remove("hidden");
    } else if (state.mobileNewsView === "news") {
      newsCol.classList.remove("hidden");
      srcCol.classList.add("hidden");
    } else {
      newsCol.classList.add("hidden");
      srcCol.classList.remove("hidden");
    }
  }

  function formatInlineMarkdown(text) {
    return escapeHtml(text)
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
  }

  function renderSafeMarkdown(rawText) {
    const lines = String(rawText ?? "").replace(/\r\n/g, "\n").split("\n");
    const html = [];
    let listDepth = 0;

    const closeListsTo = (targetDepth) => {
      while (listDepth > targetDepth) {
        if (listDepth > 1) {
          html.push("</ul></li>");
        } else {
          html.push("</ul>");
        }
        listDepth--;
      }
    };

    for (const rawLine of lines) {
      const trimmed = rawLine.trim();
      if (!trimmed) {
        closeListsTo(0);
        continue;
      }

      if (/^#{1,4}\s+/.test(trimmed)) {
        closeListsTo(0);
        html.push(`<h3>${formatInlineMarkdown(trimmed.replace(/^#{1,4}\s+/, ""))}</h3>`);
        continue;
      }

      const bulletMatch = rawLine.match(/^([ \t]*)(?:[-*•]|\d+\.)\s+(.*)$/);
      if (bulletMatch) {
        const rawIndent = bulletMatch[1].replace(/\t/g, "  ").length;
        const nextDepth = rawIndent >= 2 ? 2 : 1;
        const bodyHtml = formatInlineMarkdown(bulletMatch[2].trim());

        if (nextDepth === 1) {
          if (listDepth === 2) {
            html.push("</ul></li>");
            listDepth = 1;
          } else if (listDepth === 0) {
            html.push('<ul class="md-list">');
            listDepth = 1;
          } else {
            html.push("</li>");
          }
          html.push(`<li>${bodyHtml}`);
        } else {
          if (listDepth === 0) {
            html.push('<ul class="md-list"><li>');
            listDepth = 1;
          }
          if (listDepth === 1) {
            html.push('<ul class="md-sublist">');
            listDepth = 2;
          } else {
            html.push("</li>");
          }
          html.push(`<li>${bodyHtml}`);
        }
        continue;
      }

      closeListsTo(0);
      html.push(`<p>${formatInlineMarkdown(trimmed)}</p>`);
    }

    if (listDepth > 0) {
      html.push("</li>");
      closeListsTo(0);
    }
    return html.join("");
  }

  function sourceKindMeta(kind) {
    if (kind === "youtube") return { label: "유튜브", css: "youtube" };
    if (kind === "naver_blog") return { label: "네이버 블로그", css: "naver_blog" };
    if (kind === "telegram" || kind === "telegram_public") return { label: "텔레그램", css: "telegram" };
    return { label: "구독 소스", css: "telegram" };
  }

  function renderFeedRow(item, isSource = false, sourceKey = "") {
    const href = safeUrl(item.url);
    const stageBadge = item.stage_badge || "당일";
    const isAfter = stageBadge.includes("장후") || item.stage === "after_market" || item.stage === "final_close";
    const timeStr = formatIsoTime(item.published_at);

    if (isSource) {
      const { label: kindLabel, css: kindCss } = sourceKindMeta(item.kind);
      const transcriptHint =
        item.kind === "youtube" ? (item.transcript_used ? "자막 기반" : "설명글 기반") : "";
      const overviewText = item.overview_summary || item.ai_summary || item.description || "";
      const sid = sourceKey || item.id || "";

      return `
        <article class="feed-row">
          <div class="feed-meta">
            <span class="platform-badge platform-${escapeHtml(kindCss)}">${escapeHtml(kindLabel)}</span>
            ${item.source ? `<strong class="source-channel-name">${escapeHtml(item.source)}</strong>` : ""}
            ${timeStr ? `<span class="source-datetime num">${escapeHtml(timeStr)}</span>` : ""}
            <span class="${isAfter ? "meta-after" : ""}">${escapeHtml(stageBadge)}</span>
            ${transcriptHint ? `<span>· ${escapeHtml(transcriptHint)}</span>` : ""}
          </div>
          <h3 class="feed-title">
            <button type="button" class="feed-title-btn" data-open-source-id="${escapeHtml(sid)}">
              ${escapeHtml(item.title)}
            </button>
          </h3>
          <p class="feed-summary">${escapeHtml(overviewText)}</p>
          <div class="feed-actions">
            <button type="button" class="feed-detail-link" data-open-source-id="${escapeHtml(sid)}">심층 정리 보기</button>
            ${
              href
                ? `<a class="ext-link" href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer">원문 보기 ↗</a>`
                : ""
            }
          </div>
        </article>
      `;
    }

    const metaParts = [];
    metaParts.push(
      isAfter
        ? `<span class="meta-after">${escapeHtml(stageBadge)}</span>`
        : `<span>${escapeHtml(stageBadge)}</span>`
    );
    if (item.source) metaParts.push(`<span>${escapeHtml(item.source)}</span>`);
    if (timeStr) metaParts.push(`<span class="num">${escapeHtml(timeStr)}</span>`);

    return `
      <article class="feed-row">
        <div class="feed-meta">${metaParts.join(" · ")}</div>
        <h3 class="feed-title">
          ${
            href
              ? `<a href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer">${escapeHtml(item.title)}</a>`
              : escapeHtml(item.title)
          }
        </h3>
        <p class="feed-summary">${escapeHtml(item.ai_summary || item.description || "")}</p>
        ${
          href
            ? `<div class="feed-actions" style="justify-content:flex-end"><a class="ext-link" href="${escapeHtml(
                href
              )}" target="_blank" rel="noopener noreferrer">원문 보기 ↗</a></div>`
            : ""
        }
      </article>
    `;
  }

  function renderKeyNewsSection(daily) {
    const box = $("key-news-section");
    if (!box) return;
    const keyItems = (daily && Array.isArray(daily.key_news) ? daily.key_news : []).slice(0, 5);
    if (!keyItems.length) {
      box.classList.add("hidden");
      box.innerHTML = "";
      return;
    }

    const cardsHtml = keyItems
      .map((item, idx) => {
        const href = safeUrl(item.url);
        const timeStr = formatIsoTime(item.published_at);
        const srcMeta = [item.press, item.source_title].filter(Boolean).join(" · ");
        return `
          <article class="key-news-card">
            <div class="key-news-meta">
              <div class="key-news-badges">
                <span class="key-news-rank num">${idx + 1}</span>
                ${item.impact_tag ? `<span class="impact-tag">${escapeHtml(item.impact_tag)}</span>` : ""}
                ${item.session ? `<span class="key-news-session">${escapeHtml(item.session)}</span>` : ""}
              </div>
              ${timeStr ? `<span class="key-news-time num">${escapeHtml(timeStr)}</span>` : ""}
            </div>
            <h3 class="key-news-headline">
              ${
                href
                  ? `<a href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer">${escapeHtml(item.headline)}</a>`
                  : escapeHtml(item.headline)
              }
            </h3>
            <p class="key-news-summary">${escapeHtml(item.summary || "")}</p>
            <div class="key-news-footer">
              <span class="key-news-source" title="${escapeHtml(srcMeta)}">${escapeHtml(srcMeta)}</span>
              ${
                href
                  ? `<a class="ext-link" href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer">원문 보기 ↗</a>`
                  : ""
              }
            </div>
          </article>
        `;
      })
      .join("");

    box.innerHTML = `
      <div class="key-news-header">
        <h3 class="key-news-title">오늘의 핵심 뉴스 TOP ${keyItems.length}</h3>
        <span class="key-news-sub">AI 중복 통합 · 핵심 선별</span>
      </div>
      <div class="key-news-list">${cardsHtml}</div>
    `;
    box.classList.remove("hidden");
  }

  function renderNewsColumn() {
    const daily = state.dailyData;
    const diffBox = $("news-after-diff-box");
    const listBox = $("news-list-container");
    const moreWrap = $("news-more-wrap");

    renderKeyNewsSection(daily);

    if (!daily || !daily.news) {
      diffBox.innerHTML = "";
      listBox.innerHTML = `<div class="empty-state">수집된 뉴스가 없습니다.</div>`;
      if (moreWrap) {
        moreWrap.classList.add("hidden");
        moreWrap.innerHTML = "";
      }
      return;
    }

    const q = state.newsQuery.trim().toLowerCase();
    const matchesQuery = (it) =>
      !q ||
      (it.title || "").toLowerCase().includes(q) ||
      (it.ai_summary || "").toLowerCase().includes(q) ||
      (it.source || "").toLowerCase().includes(q);

    const pre = (daily.news.pre_market || []).filter(matchesQuery);
    const midday = (daily.news.midday || []).filter(matchesQuery);
    const reg = (daily.news.regular_close || []).filter(matchesQuery);
    const afterDiff = [...(daily.news.after_market_diff || []), ...(daily.news.final_diff || [])].filter(matchesQuery);

    diffBox.innerHTML = "";

    let items = [];
    if (state.newsStageFilter === "all") {
      items = [...afterDiff, ...reg, ...midday, ...pre];
    } else if (state.newsStageFilter === "pre_market") {
      items = pre;
    } else if (state.newsStageFilter === "midday") {
      items = midday;
    } else if (state.newsStageFilter === "regular_close") {
      items = reg;
    } else if (state.newsStageFilter === "after_diff") {
      items = afterDiff;
    }

    const dedupMap = new Map();
    for (const it of items) {
      const k = it.id || it.url || it.title;
      if (k && !dedupMap.has(k)) dedupMap.set(k, it);
    }
    const orderedItems = [...dedupMap.values()].sort((a, b) =>
      String(b.published_at || "").localeCompare(String(a.published_at || ""))
    );

    if (!orderedItems.length) {
      listBox.innerHTML = `<div class="empty-state">조건에 해당하는 뉴스 기사가 없습니다.</div>`;
      if (moreWrap) {
        moreWrap.classList.add("hidden");
        moreWrap.innerHTML = "";
      }
      return;
    }

    const DEFAULT_LIMIT = 10;
    const totalCount = orderedItems.length;
    const visibleItems = state.newsFeedExpanded ? orderedItems : orderedItems.slice(0, DEFAULT_LIMIT);
    listBox.innerHTML = visibleItems.map((it) => renderFeedRow(it, false)).join("");

    if (moreWrap) {
      if (totalCount > DEFAULT_LIMIT) {
        const remain = totalCount - DEFAULT_LIMIT;
        moreWrap.innerHTML = state.newsFeedExpanded
          ? `<button type="button" class="btn-outline btn-more-feed" id="btn-toggle-news-more">접기 (10개만 보기)</button>`
          : `<button type="button" class="btn-outline btn-more-feed" id="btn-toggle-news-more">더보기 (+${remain}건)</button>`;
        moreWrap.classList.remove("hidden");
      } else {
        moreWrap.classList.add("hidden");
        moreWrap.innerHTML = "";
      }
    }
  }

  function renderSourcesColumn() {
    const daily = state.dailyData;
    const container = $("sources-list-container");
    const syncMetaEl = $("news-sync-time-meta");
    if (syncMetaEl) {
      const syncTs = daily && (daily.news_synced_at || daily.updated_at);
      syncMetaEl.textContent = syncTs ? `동기화 ${formatShortNewsTime(syncTs)}` : "";
    }
    state.renderedSourceMap = {};
    if (!daily || !daily.sources) {
      container.innerHTML = `<div class="empty-state">구독 소스 데이터가 없습니다.</div>`;
      return;
    }

    const allSources = [
      ...(daily.sources.final_diff || []),
      ...(daily.sources.after_market_diff || []),
      ...(daily.sources.regular_close || []),
      ...(daily.sources.midday || []),
      ...(daily.sources.pre_market || []),
    ].filter((it) => isSourceAllowedForDate(it, daily.date));

    const filtered = allSources.filter((it) => {
      if (state.sourceKindFilter === "all") return true;
      return it.kind === state.sourceKindFilter;
    });

    if (!filtered.length) {
      container.innerHTML = `<div class="empty-state">당일 조건에 해당하는 구독 소스 게시물이 없습니다.</div>`;
      return;
    }

    container.innerHTML = filtered
      .map((it, idx) => {
        const key = String(it.id || `src_${idx}`);
        state.renderedSourceMap[key] = it;
        return renderFeedRow(it, true, key);
      })
      .join("");
  }

  function openSourceDetailModal(sourceId) {
    const item = state.renderedSourceMap[sourceId];
    if (!item) return;

    const { label: kindLabel, css: kindCss } = sourceKindMeta(item.kind);
    const timeStr = formatIsoTime(item.published_at);
    const href = safeUrl(item.url);

    const isTranscriptMissing =
      item.transcript_unavailable === true ||
      (item.kind === "youtube" && item.transcript_used === false);

    $("source-detail-meta").innerHTML = `
      <span class="platform-badge platform-${escapeHtml(kindCss)}">${escapeHtml(kindLabel)}</span>
      ${item.source ? `<strong class="source-channel-name">${escapeHtml(item.source)}</strong>` : ""}
      ${timeStr ? `<span class="source-datetime num">${escapeHtml(timeStr)}</span>` : ""}
      ${
        isTranscriptMissing
          ? `<span class="transcript-warn-badge">자막 미확보 · 설명란 기반</span>`
          : ""
      }
    `;
    $("source-detail-title").textContent = item.title || "";
    const subParts = [];
    if (item.stage_badge) subParts.push(item.stage_badge);
    if (item.kind === "youtube") {
      subParts.push(isTranscriptMissing ? "영상 설명란 요약" : "유튜브 자막 기반 심층 노트");
    } else if (item.kind === "naver_blog") {
      subParts.push("블로그 본문 기반 심층 노트");
    }
    $("source-detail-submeta").textContent = subParts.join(" · ");

    const extBtn = $("source-detail-ext-link");
    if (href) {
      extBtn.href = href;
      extBtn.classList.remove("hidden");
    } else {
      extBtn.classList.add("hidden");
    }

    const richBody = item.detailed_summary || item.overview_summary || item.ai_summary || item.description || "";
    $("source-detail-content").innerHTML = richBody
      ? renderSafeMarkdown(richBody)
      : `<p>상세 요약 내용이 없습니다.</p>`;

    $("source-detail-modal").classList.remove("hidden");
    syncBodyModalClass();
  }

  function closeSourceDetailModal() {
    $("source-detail-modal").classList.add("hidden");
    syncBodyModalClass();
  }

  function syncBodyModalClass() {
    const anyOpen = ["settings-modal", "source-detail-modal", "sources-modal"].some((id) => {
      const el = $(id);
      return el && !el.classList.contains("hidden");
    });
    document.body.classList.toggle("has-modal", anyOpen);
  }

  // ---------- Subscription Sources Manager Modal ----------
  function cloneSources(src) {
    const data = src && typeof src === "object" ? src : {};
    return {
      youtube: Array.isArray(data.youtube) ? data.youtube.map((x) => ({ ...x })) : [],
      naver_blog: Array.isArray(data.naver_blog) ? data.naver_blog.map((x) => ({ ...x })) : [],
      telegram_public: Array.isArray(data.telegram_public) ? data.telegram_public.map((x) => ({ ...x })) : [],
    };
  }

  function setSourceAddError(msg) {
    const errEl = $("source-add-error");
    if (!errEl) return;
    if (msg) {
      errEl.textContent = msg;
      errEl.classList.remove("hidden");
    } else {
      errEl.textContent = "";
      errEl.classList.add("hidden");
    }
  }

  async function openSourcesModal() {
    if (!state.sourcesData || (!state.sourcesData.youtube.length && !state.sourcesData.naver_blog.length && !state.sourcesData.telegram_public.length)) {
      const fresh = await fetchJsonSafe("./data/sources.json");
      if (fresh) state.sourcesData = cloneSources(fresh);
    }
    state.sourcesDraft = cloneSources(state.sourcesData);
    setSourceAddError("");
    $("sources-modal-feedback").textContent = "";
    renderSourcesManagerList();
    $("sources-modal").classList.remove("hidden");
    syncBodyModalClass();
  }

  function closeSourcesModal() {
    $("sources-modal").classList.add("hidden");
    syncBodyModalClass();
  }

  function parseSourceEntry(kind, name, rawIdOrUrl) {
    const cleanName = name.trim();
    const raw = rawIdOrUrl.trim();
    if (!cleanName || !raw) return { error: "채널명과 ID / 핸들 / URL을 모두 입력해 주세요." };

    if (kind === "youtube") {
      const ucMatch = raw.match(/(UC[A-Za-z0-9_-]{15,})/);
      if (ucMatch) {
        return {
          entry: { name: cleanName, channel_id: ucMatch[1], enabled: true },
        };
      }
      const handleUrlMatch = raw.match(/youtube\.com\/(@[^/?#\s]+)/i);
      if (handleUrlMatch) {
        const handle = decodeURIComponent(handleUrlMatch[1]);
        return {
          entry: {
            name: cleanName,
            handle,
            url: `https://www.youtube.com/${handle}`,
            enabled: true,
          },
        };
      }
      if (/^@[^\s/?#]{2,}$/.test(raw)) {
        return {
          entry: {
            name: cleanName,
            handle: raw,
            url: `https://www.youtube.com/${raw}`,
            enabled: true,
          },
        };
      }
      if (/^https?:\/\/(?:www\.|m\.)?youtube\.com\/(?:c|user)\/[^/?#\s]+/i.test(raw)) {
        return {
          entry: {
            name: cleanName,
            url: raw.split(/[?#]/)[0],
            enabled: true,
          },
        };
      }
      return {
        error: "유튜브 채널 ID(UC...), @핸들(예: @futuresnow), 또는 https://www.youtube.com/@... URL을 입력해 주세요.",
      };
    }

    if (kind === "naver_blog") {
      const blogMatch = raw.match(/blog\.naver\.com\/([A-Za-z0-9_.-]+)/i);
      const blogId = blogMatch ? blogMatch[1] : raw.replace(/^@/, "").split(/[/?#]/)[0];
      if (!blogId || /^https?:/i.test(blogId)) {
        return { error: "올바른 네이버 블로그 ID 또는 https://blog.naver.com/... URL을 입력해 주세요." };
      }
      return {
        entry: { name: cleanName, blog_id: blogId, enabled: true },
      };
    }

    const tgMatch = raw.match(/t\.me\/(?:s\/)?([A-Za-z0-9_]+)/i);
    const channel = tgMatch ? tgMatch[1] : raw.replace(/^@/, "").split(/[/?#]/)[0];
    if (!channel || /^https?:/i.test(channel)) {
      return { error: "올바른 공개 텔레그램 채널명 또는 https://t.me/s/... URL을 입력해 주세요." };
    }
    return {
      entry: { name: cleanName, channel, enabled: true },
    };
  }

  function formatSourceUrl(kind, entry) {
    if (kind === "youtube") {
      if (entry.channel_id && String(entry.channel_id).startsWith("UC")) {
        return `https://www.youtube.com/channel/${entry.channel_id}`;
      }
      if (entry.url) return entry.url;
      if (entry.handle) return `https://www.youtube.com/${entry.handle}`;
      return `https://www.youtube.com/${entry.channel_id || ""}`;
    }
    if (kind === "naver_blog") return `https://blog.naver.com/${entry.blog_id || ""}`;
    return `https://t.me/s/${entry.channel || ""}`;
  }

  function renderSourcesManagerList() {
    const draft = state.sourcesDraft || cloneSources(state.sourcesData);
    const categories = [
      { key: "youtube", label: "유튜브 채널" },
      { key: "naver_blog", label: "네이버 블로그" },
      { key: "telegram_public", label: "공개 텔레그램" },
    ];

    $("sources-manager-list").innerHTML = categories
      .map(({ key, label }) => {
        const list = draft[key] || [];
        const rowsHtml = list.length
          ? list
              .map((entry, idx) => {
                const url = formatSourceUrl(key, entry);
                const enabled = entry.enabled !== false;
                return `
                  <div class="source-mgr-row">
                    <div class="source-mgr-info">
                      <div class="source-mgr-name">${escapeHtml(entry.name || "(이름 없음)")}</div>
                      <div class="source-mgr-url num">
                        <a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(url)} ↗</a>
                      </div>
                    </div>
                    <div class="source-mgr-actions">
                      <button type="button" class="pill ${enabled ? "active" : ""}" data-src-toggle="${escapeHtml(key)}:${idx}">
                        ${enabled ? "활성" : "비활성"}
                      </button>
                      <button type="button" class="btn-danger-ghost" data-src-del="${escapeHtml(key)}:${idx}">삭제</button>
                    </div>
                  </div>
                `;
              })
              .join("")
          : `<div class="source-mgr-row"><span class="stk-meta">등록된 구독 소스가 없습니다.</span></div>`;

        return `
          <div class="source-cat-group">
            <div class="source-cat-title">
              <span>${escapeHtml(label)}</span>
              <span class="num">${list.length}개</span>
            </div>
            ${rowsHtml}
          </div>
        `;
      })
      .join("");
  }

  function toUtf8Base64(str) {
    const bytes = new TextEncoder().encode(str);
    let binary = "";
    for (let i = 0; i < bytes.length; i++) {
      binary += String.fromCharCode(bytes[i]);
    }
    return btoa(binary);
  }

  function fromUtf8Base64(b64) {
    const bin = atob(String(b64 || "").replace(/\s+/g, ""));
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) {
      bytes[i] = bin.charCodeAt(i);
    }
    return new TextDecoder().decode(bytes);
  }

  async function readGitHubRepoFile(path, pat) {
    const url = `${getGitHubApiOrigin()}/repos/${GITHUB_OWNER}/${GITHUB_REPO}/contents/${path}?ref=${GITHUB_BRANCH}&t=${Date.now()}`;
    const res = await fetch(url, {
      cache: "no-store",
      headers: {
        Accept: "application/vnd.github+json",
        Authorization: `Bearer ${pat}`,
      },
    });
    if (res.status === 404) {
      return { exists: false, sha: "", text: "", status: 404 };
    }
    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      const err = new Error(errData.message || `HTTP ${res.status}`);
      err.status = res.status;
      throw err;
    }
    const data = await res.json();
    const text = data.content ? fromUtf8Base64(data.content) : "";
    return { exists: true, sha: data.sha || "", text, status: res.status };
  }

  async function upsertGitHubRepoFile(path, contentStr, message, pat, knownSha = null) {
    const baseUrl = `${getGitHubApiOrigin()}/repos/${GITHUB_OWNER}/${GITHUB_REPO}/contents/${path}`;
    const headers = {
      Accept: "application/vnd.github+json",
      Authorization: `Bearer ${pat}`,
      "Content-Type": "application/json",
    };

    let sha = knownSha;
    if (sha === null) {
      const getRes = await fetch(`${baseUrl}?ref=${GITHUB_BRANCH}&t=${Date.now()}`, {
        cache: "no-store",
        headers,
      });
      if (getRes.ok) {
        const getData = await getRes.json();
        sha = getData.sha || "";
      } else {
        sha = "";
      }
    }

    const body = {
      message,
      content: toUtf8Base64(contentStr),
      branch: GITHUB_BRANCH,
    };
    if (sha) body.sha = sha;

    const putRes = await fetch(baseUrl, {
      method: "PUT",
      headers,
      body: JSON.stringify(body),
    });
    if (!putRes.ok) {
      const errData = await putRes.json().catch(() => ({}));
      const err = new Error(errData.message || `HTTP ${putRes.status}`);
      err.status = putRes.status;
      throw err;
    }
    return putRes.json();
  }

  async function commitSourcesToGitHub() {
    const fb = $("sources-modal-feedback");
    const pat = (state.syncCfg.pat || "").trim();
    if (!pat) {
      fb.textContent = "설정(우측 상단 ⚙)에 GitHub PAT(repo 권한)가 없어 바로 반영할 수 없습니다. 'JSON 복사' 후 GitHub에서 직접 편집해 주세요.";
      return;
    }

    const payloadText = `${JSON.stringify(state.sourcesDraft || state.sourcesData, null, 2)}\n`;
    fb.textContent = "GitHub 저장소에 sources.json 반영 중...";
    try {
      await upsertGitHubRepoFile("sources.json", payloadText, "chore: update sources.json from dashboard", pat);
      await upsertGitHubRepoFile("docs/data/sources.json", payloadText, "chore: sync docs/data/sources.json from dashboard", pat);
      state.sourcesData = cloneSources(state.sourcesDraft);
      fb.textContent = "GitHub 저장소(sources.json & docs/data/sources.json)에 반영했습니다. 다음 파이프라인 실행부터 적용됩니다.";
    } catch (err) {
      fb.textContent = `GitHub 반영 실패(${err.message}). PAT에 repo 권한이 있는지 확인하거나 'JSON 복사'를 이용해 주세요.`;
    }
  }

  // ---------- TAB 3: Calendar & Permanent Trading Journal ----------
  function isPatAuthorized() {
    return Boolean((state.syncCfg.pat || "").trim()) && state.patValid;
  }

  function isJournalLocked() {
    return Boolean(state.journalStore && state.journalStore.privacy_lock) && !isPatAuthorized();
  }

  function renderCalendarAndJournal() {
    renderCalendarGrid();
    renderSelectedDayPanel();
    renderJournalArchive();
    applyPrivacyLockControl();
    updateSyncStatusUI();
    updateLocalModeBanner();
  }

  function shiftDateDays(dateStr, deltaDays) {
    const [y, m, d] = dateStr.split("-").map(Number);
    const dt = new Date(Date.UTC(y, m - 1, d + deltaDays));
    return dt.toISOString().slice(0, 10);
  }

  function shiftCalendarPeriod(delta) {
    if (state.calView === "week") {
      state.calCursorDate = shiftDateDays(state.calCursorDate, delta * 7);
    } else {
      const [y, m] = state.calCursorDate.split("-").map(Number);
      const dt = new Date(Date.UTC(y, m - 1 + delta, 1));
      state.calCursorDate = dt.toISOString().slice(0, 10);
    }
    renderCalendarGrid();
  }

  function getFilteredEventsByDate() {
    const map = {};
    for (const ev of state.eventsData.events || []) {
      if (!state.activeCategories.has(ev.category)) continue;
      if (!map[ev.date]) map[ev.date] = [];
      map[ev.date].push(ev);
    }
    return map;
  }

  function renderCalendarGrid() {
    const grid = $("calendar-grid");
    const cursor = state.calCursorDate || todayKstStr();
    const [y, m, d] = cursor.split("-").map(Number);
    const todayStr = todayKstStr();
    const eventsByDate = getFilteredEventsByDate();
    const journalEntries = state.journalStore.entries || {};

    const cells = [];
    if (state.calView === "week") {
      const curDt = new Date(Date.UTC(y, m - 1, d));
      const dow = curDt.getUTCDay();
      const startDt = new Date(Date.UTC(y, m - 1, d - dow));
      const endDt = new Date(Date.UTC(y, m - 1, d + (6 - dow)));
      $("cal-period-title").textContent = `${startDt.toISOString().slice(5, 10)} ~ ${endDt
        .toISOString()
        .slice(5, 10)}`;
      for (let i = 0; i < 7; i++) {
        const cDt = new Date(startDt.getTime() + i * 86400000);
        const ds = cDt.toISOString().slice(0, 10);
        cells.push({ dateStr: ds, dayNum: cDt.getUTCDate(), inMonth: true });
      }
    } else {
      $("cal-period-title").textContent = `${y}년 ${m}월`;
      const firstDt = new Date(Date.UTC(y, m - 1, 1));
      const startDow = firstDt.getUTCDay();
      const daysInMonth = new Date(Date.UTC(y, m, 0)).getUTCDate();
      const totalCells = Math.ceil((startDow + daysInMonth) / 7) * 7;

      for (let i = 0; i < totalCells; i++) {
        const offset = i - startDow + 1;
        const cDt = new Date(Date.UTC(y, m - 1, offset));
        const ds = cDt.toISOString().slice(0, 10);
        cells.push({
          dateStr: ds,
          dayNum: cDt.getUTCDate(),
          inMonth: cDt.getUTCMonth() === m - 1,
        });
      }
    }

    const maxChips = state.calView === "week" ? 6 : 3;
    const locked = isJournalLocked();
    grid.innerHTML = cells
      .map((cell) => {
        const dayEvents = eventsByDate[cell.dateStr] || [];
        const hasJournal =
          !locked &&
          Boolean(
            journalEntries[cell.dateStr] &&
              (journalEntries[cell.dateStr].content || journalEntries[cell.dateStr].title)
          );
        const classes = ["cal-cell"];
        if (!cell.inMonth) classes.push("other-month");
        if (cell.dateStr === todayStr) classes.push("today");
        if (cell.dateStr === state.selectedCalDate) classes.push("selected");

        const chipsHtml = dayEvents
          .slice(0, maxChips)
          .map(
            (ev) =>
              `<div class="cal-ev-chip ${categoryCssKey(ev.category)}" title="${escapeHtml(ev.title)}">${escapeHtml(
                ev.title
              )}</div>`
          )
          .join("");
        const moreHtml =
          dayEvents.length > maxChips ? `<div class="cal-more">+${dayEvents.length - maxChips}</div>` : "";

        return `
          <button type="button" class="${classes.join(" ")}" data-cal-date="${cell.dateStr}">
            <div class="cal-cell-head">
              <span class="num">${cell.dayNum}</span>
              ${hasJournal ? `<span class="cal-journal-icon" title="매매일지 작성됨">📝</span>` : ""}
            </div>
            <div class="cal-events-stack">
              ${chipsHtml}
              ${moreHtml}
            </div>
          </button>
        `;
      })
      .join("");
  }

  function renderSelectedDayPanel() {
    const ds = state.selectedCalDate || todayKstStr();
    $("selected-day-events-title").textContent = `${ds} 일정`;
    $("selected-day-journal-title").textContent = `${ds} 매매일지`;

    const evs = (state.eventsData.events || []).filter(
      (ev) => ev.date === ds && state.activeCategories.has(ev.category)
    );
    const evList = $("selected-day-events-list");
    if (!evs.length) {
      evList.innerHTML = `<div class="empty-state">등록된 일정이 없습니다.</div>`;
    } else {
      evList.innerHTML = evs
        .map((ev) => {
          const href = safeUrl(ev.url);
          const cKey = categoryCssKey(ev.category);
          return `
            <div class="feed-row" style="padding:14px 4px;">
              <div class="feed-meta">
                <span class="cat-pill ${cKey}">${escapeHtml(ev.category)}</span>
                ${ev.time ? `<span class="num">${escapeHtml(ev.time)}</span>` : ""}
                ${ev.importance === "high" ? `<span class="up" style="font-weight:700;">중요</span>` : ""}
              </div>
              <div style="font-weight:700;font-size:14.5px;">${escapeHtml(ev.title)}</div>
              ${
                ev.description
                  ? `<div style="font-size:13px;color:var(--text-secondary);line-height:1.55;">${escapeHtml(
                      ev.description
                    )}</div>`
                  : ""
              }
              ${
                href
                  ? `<div class="feed-actions"><a class="ext-link" href="${escapeHtml(
                      href
                    )}" target="_blank" rel="noopener noreferrer">상세 보기 ↗</a></div>`
                  : ""
              }
            </div>
          `;
        })
        .join("");
    }

    const locked = isJournalLocked();
    const lockBox = $("journal-locked-notice");
    const formEl = $("journal-editor-form");
    const delBtn = $("btn-delete-journal");
    if (lockBox && formEl && delBtn) {
      lockBox.classList.toggle("hidden", !locked);
      formEl.classList.toggle("hidden", locked);
      delBtn.classList.toggle("hidden", locked);
    }

    if (locked) {
      $("journal-save-indicator").textContent = "비공개 잠금";
      return;
    }

    const entry = (state.journalStore.entries || {})[ds] || { title: "", mood: "복기", content: "" };
    $("journal-title-input").value = entry.title || "";
    $("journal-mood-select").value = entry.mood || "복기";
    $("journal-content-input").value = entry.content || "";
    if (entry.updatedAt) {
      const label = state.journalSyncState === "saved" ? "저장됨" : "로컬 임시 저장";
      $("journal-save-indicator").textContent = `${label} · ${formatIsoTime(entry.updatedAt)}`;
    } else {
      $("journal-save-indicator").textContent = state.syncCfg.pat ? "GitHub 자동 동기화" : "로컬 임시 저장";
    }
  }

  // ---------- Journal Persistence & GitHub Repo Sync (docs/data/journal.json) ----------
  function normalizeJournalEntriesMap(rawEntries) {
    const out = {};
    const idBest = {};
    const list = Array.isArray(rawEntries)
      ? rawEntries
      : rawEntries && typeof rawEntries === "object"
      ? Object.entries(rawEntries).map(([k, v]) => ({ ...(v || {}), date: (v && v.date) || k }))
      : [];

    for (const raw of list) {
      if (!raw || typeof raw !== "object") continue;
      const ds = String(raw.date || "").trim();
      if (!/^\d{4}-\d{2}-\d{2}$/.test(ds)) continue;
      const id = String(raw.id || `journal_${ds}`).trim();
      const normalized = {
        id,
        date: ds,
        title: String(raw.title || ""),
        mood: String(raw.mood || "복기"),
        content: String(raw.content || ""),
        updatedAt: String(raw.updatedAt || raw.updated_at || ""),
      };
      if (!normalized.title.trim() && !normalized.content.trim()) continue;

      const prevByDate = out[ds];
      if (prevByDate && prevByDate.updatedAt > normalized.updatedAt) continue;

      const prevById = idBest[id];
      if (prevById && prevById.date !== ds) {
        if (prevById.updatedAt > normalized.updatedAt) continue;
        delete out[prevById.date];
      }
      out[ds] = normalized;
      idBest[id] = normalized;
    }
    return out;
  }

  function normalizeJournalStore(raw) {
    const obj = raw && typeof raw === "object" ? raw : {};
    return {
      version: Number(obj.version || 1),
      updated_at: String(obj.updated_at || ""),
      lockUpdatedAt: String(obj.lockUpdatedAt || ""),
      privacy_lock: Boolean(obj.privacy_lock),
      entries: normalizeJournalEntriesMap(obj.entries),
      deleted: obj.deleted && typeof obj.deleted === "object" ? { ...obj.deleted } : {},
      deletedIds: obj.deletedIds && typeof obj.deletedIds === "object" ? { ...obj.deletedIds } : {},
    };
  }

  function loadLocalJournalAndSyncCfg() {
    try {
      const rawJ = localStorage.getItem(JOURNAL_KEY);
      if (rawJ) {
        state.journalStore = normalizeJournalStore(JSON.parse(rawJ));
      }
    } catch (e) {}

    try {
      const rawC = localStorage.getItem(SYNC_CFG_KEY);
      if (rawC) {
        const parsed = JSON.parse(rawC);
        if (parsed && typeof parsed === "object") {
          state.syncCfg = {
            pat: parsed.pat || "",
            gistId: parsed.gistId || "",
            lastSyncAt: parsed.lastSyncAt || "",
            verifiedPat: parsed.verifiedPat || "",
          };
        }
      }
    } catch (e) {}

    state.patValid = Boolean(state.syncCfg.pat && state.syncCfg.verifiedPat === state.syncCfg.pat);
    state.journalSyncState = state.syncCfg.pat ? "syncing" : "local";
  }

  function saveJournalStoreLocal() {
    try {
      localStorage.setItem(JOURNAL_KEY, JSON.stringify(state.journalStore));
    } catch (e) {}
  }

  function saveSyncCfgLocal() {
    try {
      localStorage.setItem(SYNC_CFG_KEY, JSON.stringify(state.syncCfg));
    } catch (e) {}
    updateSyncStatusUI();
  }

  function updateLocalModeBanner() {
    const banner = $("journal-local-banner");
    if (!banner) return;
    const hasPat = Boolean((state.syncCfg.pat || "").trim());
    banner.classList.toggle("hidden", hasPat);
  }

  function setJournalSyncStatus(syncState, detail = "") {
    state.journalSyncState = syncState;
    state.journalSyncDetail = detail;
    updateSyncStatusUI();
    updateLocalModeBanner();
  }

  function applyPrivacyLockControl() {
    const chk = $("toggle-privacy-lock");
    if (!chk) return;
    chk.checked = Boolean(state.journalStore.privacy_lock);
    chk.disabled = isJournalLocked();
  }

  function updateSyncStatusUI() {
    const dot = $("sync-status-dot");
    const globalPill = $("journal-global-status");
    const globalDot = $("journal-global-dot");
    const globalText = $("journal-global-status-text");
    const hasPat = Boolean((state.syncCfg.pat || "").trim());

    if (dot) dot.classList.toggle("connected", hasPat && state.patValid);
    if (!globalPill || !globalDot || !globalText) return;

    globalPill.classList.remove("is-saved", "is-syncing", "is-error");
    globalDot.classList.remove("live", "closed");

    if (state.journalSyncState === "syncing") {
      globalPill.classList.add("is-syncing");
      globalDot.classList.add("live");
      globalText.textContent = "동기화 중";
      globalPill.title = "GitHub 저장소(docs/data/journal.json)와 동기화하는 중입니다.";
    } else if (state.journalSyncState === "saved" && hasPat) {
      globalPill.classList.add("is-saved");
      globalDot.classList.add("live");
      globalText.textContent = "저장됨";
      globalPill.title = state.syncCfg.lastSyncAt
        ? `GitHub docs/data/journal.json 동기화 완료 (${formatIsoTime(state.syncCfg.lastSyncAt)})`
        : "GitHub docs/data/journal.json 저장 완료";
    } else if (state.journalSyncState === "error") {
      globalPill.classList.add("is-error");
      globalDot.classList.add("closed");
      globalText.textContent = "로컬 임시 저장 (동기화 실패)";
      globalPill.title = state.journalSyncDetail || "GitHub 저장소 동기화에 실패해 로컬에 임시 저장했습니다.";
    } else {
      globalDot.classList.add("closed");
      globalText.textContent = "로컬 임시 저장";
      globalPill.title = "GitHub 토큰 미등록 상태 — 브라우저 localStorage에 임시 저장됩니다.";
    }
  }

  function handleJournalInputChange() {
    if (isJournalLocked()) return;
    const ds = state.selectedCalDate || todayKstStr();
    const title = $("journal-title-input").value.trim();
    const mood = $("journal-mood-select").value;
    const content = $("journal-content-input").value;
    const nowIso = new Date().toISOString();
    const hasPat = Boolean((state.syncCfg.pat || "").trim());

    $("journal-save-indicator").textContent = hasPat ? "동기화 중..." : "저장 중...";
    clearTimeout(state.saveTimer);
    state.saveTimer = setTimeout(() => {
      if (!title && !content.trim()) {
        const prevEmpty = state.journalStore.entries[ds];
        state.journalStore.deletedIds = state.journalStore.deletedIds || {};
        if (prevEmpty && prevEmpty.id) {
          state.journalStore.deletedIds[prevEmpty.id] = nowIso;
        }
        delete state.journalStore.entries[ds];
        state.journalStore.deleted[ds] = nowIso;
      } else {
        delete state.journalStore.deleted[ds];
        const prev = state.journalStore.entries[ds];
        state.journalStore.entries[ds] = {
          id:
            (prev && prev.id) ||
            `journal_${ds}_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
          date: ds,
          title,
          mood,
          content,
          updatedAt: nowIso,
        };
      }
      state.journalStore.updated_at = nowIso;
      saveJournalStoreLocal();
      renderCalendarGrid();
      renderJournalArchive();

      if (hasPat) {
        setJournalSyncStatus("syncing");
        $("journal-save-indicator").textContent = "동기화 중...";
        clearTimeout(state.repoPushTimer);
        state.repoPushTimer = setTimeout(() => {
          commitJournalToRepo({ silent: true, indicatorEl: $("journal-save-indicator") });
        }, 1000);
      } else {
        setJournalSyncStatus("local");
        $("journal-save-indicator").textContent = `로컬 임시 저장 (${new Date().toLocaleTimeString("ko-KR")})`;
      }

      if (hasPat && state.syncCfg.gistId) {
        clearTimeout(state.gistPushTimer);
        state.gistPushTimer = setTimeout(() => {
          pushJournalToGist({ silent: true });
        }, 1400);
      }
    }, 300);
  }

  function deleteCurrentDayJournal() {
    if (isJournalLocked()) return;
    const ds = state.selectedCalDate || todayKstStr();
    const prev = state.journalStore.entries[ds];
    if (!prev) return;
    if (prev.id) {
      state.journalStore.deletedIds = state.journalStore.deletedIds || {};
      state.journalStore.deletedIds[prev.id] = new Date().toISOString();
    }
    const nowIso = new Date().toISOString();
    delete state.journalStore.entries[ds];
    state.journalStore.deleted[ds] = nowIso;
    state.journalStore.updated_at = nowIso;
    saveJournalStoreLocal();
    renderSelectedDayPanel();
    renderCalendarGrid();
    renderJournalArchive();

    const hasPat = Boolean((state.syncCfg.pat || "").trim());
    if (hasPat) {
      setJournalSyncStatus("syncing");
      $("journal-save-indicator").textContent = "동기화 중...";
      commitJournalToRepo({ silent: true, indicatorEl: $("journal-save-indicator") });
    } else {
      setJournalSyncStatus("local");
      $("journal-save-indicator").textContent = `로컬 임시 저장 (${new Date().toLocaleTimeString("ko-KR")})`;
    }
    if (hasPat && state.syncCfg.gistId) {
      pushJournalToGist({ silent: true });
    }
  }

  function renderJournalArchive() {
    const listEl = $("journal-archive-list");
    const countEl = $("journal-archive-count");
    const toolbarEl = $("journal-backup-toolbar");

    if (isJournalLocked()) {
      if (toolbarEl) toolbarEl.classList.add("hidden");
      countEl.textContent = "비공개 잠금";
      listEl.innerHTML = `
        <div class="journal-locked-box" style="margin-top:8px;">
          <div class="locked-icon" aria-hidden="true">🔒</div>
          <p class="locked-title">매매일지가 비공개 잠금 상태입니다</p>
          <p class="locked-desc">설정(⚙)에 유효한 GitHub Personal Access Token을 등록하면 저장된 매매일지 목록을 열람할 수 있습니다.</p>
          <button type="button" class="btn-outline btn-sm" id="btn-open-settings-from-archive">⚙ 토큰 설정 열기</button>
        </div>
      `;
      return;
    }

    if (toolbarEl) toolbarEl.classList.remove("hidden");
    const entries = Object.values(state.journalStore.entries || {}).sort((a, b) =>
      (b.date || "").localeCompare(a.date || "")
    );

    const q = state.journalSearch.trim().toLowerCase();
    const moodF = state.journalMoodFilter;
    const filtered = entries.filter((e) => {
      if (moodF !== "all" && e.mood !== moodF) return false;
      if (!q) return true;
      return (
        (e.date || "").includes(q) ||
        (e.title || "").toLowerCase().includes(q) ||
        (e.content || "").toLowerCase().includes(q) ||
        (e.mood || "").toLowerCase().includes(q)
      );
    });

    countEl.textContent =
      filtered.length !== entries.length ? `${entries.length}건 중 ${filtered.length}건` : `${entries.length}건`;

    if (!filtered.length) {
      listEl.innerHTML = `<div class="empty-state">저장된 매매일지가 없습니다. 일정 캘린더에서 날짜를 클릭해 작성해 보세요.</div>`;
      return;
    }

    listEl.innerHTML = filtered
      .map(
        (e) => `
      <article class="feed-row">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
            <strong class="num" style="font-size:14px;">${escapeHtml(e.date)}</strong>
            <span class="mood-pill ${escapeHtml(e.mood || "복기")}">${escapeHtml(e.mood || "복기")}</span>
            <span style="font-weight:700;font-size:15px;">${escapeHtml(e.title || "(제목 없음)")}</span>
          </div>
          <div style="display:flex;gap:6px;">
            <button type="button" class="btn-ghost btn-sm" data-jump-cal="${escapeHtml(e.date)}">수정</button>
            <button type="button" class="btn-ghost btn-sm" data-jump-briefing="${escapeHtml(
              e.date
            )}">해당일 브리핑</button>
          </div>
        </div>
        <div style="white-space:pre-wrap;font-size:13.5px;color:var(--text-secondary);line-height:1.65;">${escapeHtml(
          e.content || ""
        )}</div>
      </article>
    `
      )
      .join("");
  }

  function mergeJournalStores(localRaw, remoteRaw) {
    const localStore = normalizeJournalStore(localRaw);
    const remoteStore = normalizeJournalStore(remoteRaw);
    const mergedEntries = { ...localStore.entries };
    const mergedDeleted = { ...localStore.deleted };
    const mergedDeletedIds = { ...(localStore.deletedIds || {}) };
    const remDeletedIds = remoteStore.deletedIds || {};

    for (const [ds, remEntry] of Object.entries(remoteStore.entries || {})) {
      const locEntry = mergedEntries[ds];
      const remId = remEntry.id || "";
      const locDelId = remId ? mergedDeletedIds[remId] : "";
      if (locDelId && locDelId >= (remEntry.updatedAt || "")) continue;
      const isLegacyId = !remId || remId === `journal_${ds}`;
      const locDel = isLegacyId ? mergedDeleted[ds] : "";
      if (locDel && locDel >= (remEntry.updatedAt || "")) continue;
      if (!locEntry || (remEntry.updatedAt || "") >= (locEntry.updatedAt || "")) {
        mergedEntries[ds] = remEntry;
        if (remId) delete mergedDeletedIds[remId];
        if (isLegacyId) delete mergedDeleted[ds];
      }
    }

    for (const [delId, remDelAt] of Object.entries(remDeletedIds)) {
      if (!mergedDeletedIds[delId] || remDelAt > mergedDeletedIds[delId]) {
        mergedDeletedIds[delId] = remDelAt;
      }
      for (const [ds, entry] of Object.entries(mergedEntries)) {
        if (entry && entry.id === delId && remDelAt >= (entry.updatedAt || "")) {
          delete mergedEntries[ds];
        }
      }
    }

    for (const [ds, remDelAt] of Object.entries(remoteStore.deleted || {})) {
      if (!mergedDeleted[ds] || remDelAt > mergedDeleted[ds]) {
        mergedDeleted[ds] = remDelAt;
      }
      const locEntry = mergedEntries[ds];
      const isLegacyLoc = locEntry && (!locEntry.id || locEntry.id === `journal_${ds}`);
      if (locEntry && isLegacyLoc && remDelAt >= (locEntry.updatedAt || "")) {
        delete mergedEntries[ds];
      }
    }

    const dedupedEntries = normalizeJournalEntriesMap(mergedEntries);
    const localLockAt = localStore.lockUpdatedAt || localStore.updated_at || "";
    const remoteLockAt = remoteStore.lockUpdatedAt || remoteStore.updated_at || "";
    const useRemoteLock = Boolean(remoteRaw) && remoteLockAt >= localLockAt;
    const privacyLock = useRemoteLock ? remoteStore.privacy_lock : localStore.privacy_lock;
    const latestUpdated =
      localStore.updated_at >= remoteStore.updated_at ? localStore.updated_at : remoteStore.updated_at;

    return {
      version: 1,
      updated_at: latestUpdated,
      lockUpdatedAt: useRemoteLock ? remoteLockAt : localLockAt,
      privacy_lock: Boolean(privacyLock),
      entries: dedupedEntries,
      deleted: mergedDeleted,
      deletedIds: mergedDeletedIds,
    };
  }

  function serializeJournalForRepo(store) {
    const cleanEntries = normalizeJournalEntriesMap(store.entries);
    const orderedEntries = {};
    for (const key of Object.keys(cleanEntries).sort()) {
      orderedEntries[key] = cleanEntries[key];
    }
    return `${JSON.stringify(
      {
        version: 1,
        updated_at: store.updated_at || new Date().toISOString(),
        lockUpdatedAt: store.lockUpdatedAt || store.updated_at || "",
        privacy_lock: Boolean(store.privacy_lock),
        entries: orderedEntries,
        deleted: store.deleted || {},
        deletedIds: store.deletedIds || {},
      },
      null,
      2
    )}\n`;
  }

  function hasStoreContentDifferences(aRaw, bRaw) {
    const a = normalizeJournalStore(aRaw);
    const b = normalizeJournalStore(bRaw);
    if (Boolean(a.privacy_lock) !== Boolean(b.privacy_lock)) return true;
    const aKeys = Object.keys(a.entries).sort();
    const bKeys = Object.keys(b.entries).sort();
    if (aKeys.length !== bKeys.length) return true;
    for (let i = 0; i < aKeys.length; i++) {
      const k = aKeys[i];
      if (k !== bKeys[i]) return true;
      const ae = a.entries[k];
      const be = b.entries[k];
      if (
        ae.id !== be.id ||
        ae.title !== be.title ||
        ae.mood !== be.mood ||
        ae.content !== be.content ||
        ae.updatedAt !== be.updatedAt
      ) {
        return true;
      }
    }
    return (
      JSON.stringify(a.deleted) !== JSON.stringify(b.deleted) ||
      JSON.stringify(a.deletedIds || {}) !== JSON.stringify(b.deletedIds || {})
    );
  }

  async function initJournalSync(staticRemoteJournal) {
    const pat = (state.syncCfg.pat || "").trim();
    if (!pat) {
      if (staticRemoteJournal && staticRemoteJournal.privacy_lock) {
        state.journalStore.privacy_lock = true;
        if (staticRemoteJournal.lockUpdatedAt || staticRemoteJournal.updated_at) {
          state.journalStore.lockUpdatedAt = staticRemoteJournal.lockUpdatedAt || staticRemoteJournal.updated_at;
        }
        saveJournalStoreLocal();
      } else if (staticRemoteJournal && typeof staticRemoteJournal === "object") {
        state.journalStore = mergeJournalStores(state.journalStore, staticRemoteJournal);
        saveJournalStoreLocal();
      }
      setJournalSyncStatus("local");
      return;
    }

    await syncJournalWithRepo({ silent: true, fallbackStaticRemote: staticRemoteJournal });
  }

  async function syncJournalWithRepo({ silent = false, fallbackStaticRemote = null } = {}) {
    const pat = (state.syncCfg.pat || "").trim();
    const fb = $("modal-sync-feedback");
    if (!pat) {
      state.patValid = false;
      setJournalSyncStatus("local");
      if (!silent && fb) fb.textContent = "GitHub PAT를 입력해 주세요.";
      return false;
    }

    setJournalSyncStatus("syncing");
    try {
      let didUpload = false;
      for (let attempt = 0; attempt < 2; attempt++) {
        const fileInfo = await readGitHubRepoFile(JOURNAL_REPO_PATH, pat);
        state.patValid = true;
        state.syncCfg.verifiedPat = pat;

        let remoteObj = fallbackStaticRemote || {
          version: 1,
          privacy_lock: false,
          entries: {},
          deleted: {},
          deletedIds: {},
        };
        if (fileInfo.exists && fileInfo.text) {
          try {
            remoteObj = JSON.parse(fileInfo.text);
          } catch (e) {}
        }

        const merged = mergeJournalStores(state.journalStore, remoteObj);
        const needsUpload = !fileInfo.exists || hasStoreContentDifferences(merged, remoteObj);
        state.journalStore = merged;
        saveJournalStoreLocal();

        if (!needsUpload) {
          break;
        }

        state.journalStore.updated_at = new Date().toISOString();
        saveJournalStoreLocal();
        try {
          await upsertGitHubRepoFile(
            JOURNAL_REPO_PATH,
            serializeJournalForRepo(state.journalStore),
            `chore(journal): sync trading journal (${todayKstStr()})`,
            pat,
            fileInfo.exists ? fileInfo.sha : ""
          );
          didUpload = true;
          break;
        } catch (putErr) {
          if ((putErr.status === 409 || putErr.status === 422) && attempt === 0) {
            continue;
          }
          throw putErr;
        }
      }

      state.syncCfg.lastSyncAt = new Date().toISOString();
      saveSyncCfgLocal();
      setJournalSyncStatus("saved");
      renderCalendarAndJournal();

      if (state.syncCfg.gistId) {
        await pushJournalToGist({ silent: true });
      }
      if (!silent && fb) {
        fb.textContent = didUpload
          ? "저장소(docs/data/journal.json)에 병합·저장되었습니다."
          : "저장소(docs/data/journal.json)와 최신 상태로 동기화되었습니다.";
      }
      return true;
    } catch (err) {
      if (err && (err.status === 401 || err.status === 403)) {
        state.patValid = false;
        state.syncCfg.verifiedPat = "";
        saveSyncCfgLocal();
        let lockFallback = fallbackStaticRemote;
        if (!lockFallback) {
          lockFallback = await fetchJsonSafe(`./data/journal.json?t=${Date.now()}`);
        }
        if (lockFallback && lockFallback.privacy_lock) {
          state.journalStore.privacy_lock = true;
        }
      }
      setJournalSyncStatus("error", err ? err.message : "");
      renderCalendarAndJournal();
      if (!silent && fb) {
        fb.textContent = `저장소 동기화 오류: ${err.message}. PAT에 repo 권한이 있는지 확인해 주세요.`;
      }
      return false;
    }
  }

  function commitJournalToRepo({ silent = true, indicatorEl = null } = {}) {
    const pat = (state.syncCfg.pat || "").trim();
    if (!pat) {
      setJournalSyncStatus("local");
      return Promise.resolve(false);
    }

    state.journalCommitChain = state.journalCommitChain
      .catch(() => {})
      .then(async () => {
        setJournalSyncStatus("syncing");
        for (let attempt = 0; attempt < 2; attempt++) {
          const fileInfo = await readGitHubRepoFile(JOURNAL_REPO_PATH, pat);
          state.patValid = true;
          state.syncCfg.verifiedPat = pat;

          let mergedWithRemote = false;
          if (fileInfo.exists && fileInfo.text) {
            try {
              const latestRemote = JSON.parse(fileInfo.text);
              const nextStore = mergeJournalStores(state.journalStore, latestRemote);
              mergedWithRemote = hasStoreContentDifferences(nextStore, state.journalStore);
              state.journalStore = nextStore;
              saveJournalStoreLocal();
            } catch (e) {}
          }

          if (mergedWithRemote) {
            renderCalendarGrid();
            renderJournalArchive();
            applyPrivacyLockControl();
          }

          const payloadText = serializeJournalForRepo(state.journalStore);
          try {
            await upsertGitHubRepoFile(
              JOURNAL_REPO_PATH,
              payloadText,
              `chore(journal): update trading journal (${todayKstStr()})`,
              pat,
              fileInfo.exists ? fileInfo.sha : ""
            );
            state.syncCfg.lastSyncAt = new Date().toISOString();
            saveSyncCfgLocal();
            setJournalSyncStatus("saved");
            if (indicatorEl) {
              indicatorEl.textContent = `저장됨 · ${new Date().toLocaleTimeString("ko-KR")}`;
            }
            return true;
          } catch (putErr) {
            if ((putErr.status === 409 || putErr.status === 422) && attempt === 0) {
              continue;
            }
            throw putErr;
          }
        }
        return false;
      })
      .catch((err) => {
        if (err && (err.status === 401 || err.status === 403)) {
          state.patValid = false;
          state.syncCfg.verifiedPat = "";
        }
        setJournalSyncStatus("error", err ? err.message : "");
        if (indicatorEl) {
          indicatorEl.textContent = "로컬 임시 저장 (동기화 오류)";
        }
        if (!silent) {
          alert(`GitHub 저장소 반영 실패: ${err.message}`);
        }
        return false;
      });

    return state.journalCommitChain;
  }

  async function syncJournalWithGist({ silent = false } = {}) {
    const { pat, gistId } = state.syncCfg;
    const fb = $("modal-sync-feedback");
    if (!pat || !gistId) {
      if (!silent && fb) fb.textContent = "PAT와 Gist ID를 모두 입력해 주세요.";
      return;
    }

    try {
      const res = await fetch(`https://api.github.com/gists/${encodeURIComponent(gistId)}`, {
        headers: {
          Authorization: `Bearer ${pat}`,
          Accept: "application/vnd.github+json",
        },
      });
      if (!res.ok) throw new Error(`Gist 조회 실패 (HTTP ${res.status})`);
      const gist = await res.json();
      const fileObj = gist.files && gist.files[GIST_FILENAME];
      let remoteStore = { entries: {}, deleted: {} };
      if (fileObj && fileObj.content) {
        try {
          const parsed = JSON.parse(fileObj.content);
          remoteStore = { entries: parsed.entries || {}, deleted: parsed.deleted || {} };
        } catch (e) {}
      }

      const merged = mergeJournalStores(state.journalStore, remoteStore);
      state.journalStore = merged;
      saveJournalStoreLocal();

      await pushJournalToGist({ silent: true });
      state.syncCfg.lastSyncAt = new Date().toISOString();
      saveSyncCfgLocal();
      renderCalendarAndJournal();

      if (!silent && fb) fb.textContent = "Gist 동기화가 완료되었습니다.";
    } catch (err) {
      if (!silent && fb) fb.textContent = `동기화 오류: ${err.message}`;
    }
  }

  async function pushJournalToGist({ silent = false } = {}) {
    const { pat, gistId } = state.syncCfg;
    const fb = $("modal-sync-feedback");
    if (!pat || !gistId) return;

    try {
      const res = await fetch(`https://api.github.com/gists/${encodeURIComponent(gistId)}`, {
        method: "PATCH",
        headers: {
          Authorization: `Bearer ${pat}`,
          Accept: "application/vnd.github+json",
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          files: {
            [GIST_FILENAME]: {
              content: JSON.stringify(state.journalStore, null, 2),
            },
          },
        }),
      });
      if (!res.ok) throw new Error(`Gist 저장 실패 (HTTP ${res.status})`);
      state.syncCfg.lastSyncAt = new Date().toISOString();
      saveSyncCfgLocal();
      if (!silent && fb) fb.textContent = "Gist에 업로드했습니다.";
    } catch (err) {
      if (!silent && fb) fb.textContent = `업로드 오류: ${err.message}`;
    }
  }

  async function createPrivateGist() {
    const pat = $("cfg-github-pat").value.trim();
    const fb = $("modal-sync-feedback");
    if (!pat) {
      fb.textContent = "먼저 GitHub Personal Access Token(gist 권한)을 입력해 주세요.";
      return;
    }
    fb.textContent = "새 비밀 Gist를 생성하는 중...";
    try {
      const res = await fetch("https://api.github.com/gists", {
        method: "POST",
        headers: {
          Authorization: `Bearer ${pat}`,
          Accept: "application/vnd.github+json",
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          description: "Stock Briefing Trading Journal Backup",
          public: false,
          files: {
            [GIST_FILENAME]: {
              content: JSON.stringify(state.journalStore, null, 2),
            },
          },
        }),
      });
      if (!res.ok) throw new Error(`Gist 생성 실패 (HTTP ${res.status})`);
      const data = await res.json();
      $("cfg-gist-id").value = data.id;
      state.syncCfg.pat = pat;
      state.syncCfg.gistId = data.id;
      state.syncCfg.lastSyncAt = new Date().toISOString();
      saveSyncCfgLocal();
      fb.textContent = `새 비밀 Gist가 생성 및 연결되었습니다 (${data.id}).`;
    } catch (err) {
      fb.textContent = `Gist 생성 오류: ${err.message}`;
    }
  }

  function exportJournalJson() {
    if (isJournalLocked()) return;
    const blob = new Blob([serializeJournalForRepo(state.journalStore)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `stock-briefing-journal-${todayKstStr()}.json`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  }

  function importJournalJson(file) {
    if (!file || isJournalLocked()) return;
    const reader = new FileReader();
    reader.onload = () => {
      try {
        const parsed = JSON.parse(String(reader.result || "{}"));
        const imported = normalizeJournalStore(parsed);
        state.journalStore = mergeJournalStores(state.journalStore, imported);
        state.journalStore.updated_at = new Date().toISOString();
        saveJournalStoreLocal();
        renderCalendarAndJournal();
        if ((state.syncCfg.pat || "").trim()) {
          commitJournalToRepo({ silent: true, indicatorEl: $("journal-save-indicator") });
        }
        alert("매매일지 JSON 백업을 성공적으로 병합했습니다.");
      } catch (e) {
        alert("올바른 JSON 백업 파일이 아닙니다.");
      }
    };
    reader.readAsText(file, "utf-8");
  }

  // ---------- Event Bindings ----------
  function switchMainTab(tabName) {
    document.querySelectorAll(".tab-btn").forEach((b) => {
      b.classList.toggle("active", b.getAttribute("data-tab") === tabName);
    });
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.classList.toggle("active", p.id === `tab-${tabName}`);
    });
  }

  function bindEvents() {
    $("btn-theme-toggle").addEventListener("click", () => {
      applyTheme(getCurrentTheme() === "dark" ? "light" : "dark");
    });

    $("btn-toggle-realtime").addEventListener("click", () => {
      state.realtimeExpanded = !state.realtimeExpanded;
      renderMarketBar();
      if (state.realtimeExpanded) {
        renderTradingViewTicker(true);
      }
    });

    $("btn-prev-date").addEventListener("click", () => stepArchivedDate(-1));
    $("btn-next-date").addEventListener("click", () => stepArchivedDate(1));
    $("btn-latest-date").addEventListener("click", () => {
      if (state.indexData.latest_date) loadDateData(state.indexData.latest_date);
    });
    $("date-picker").addEventListener("change", (e) => {
      if (e.target.value) loadDateData(e.target.value);
    });

    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchMainTab(btn.getAttribute("data-tab")));
    });

    document.querySelectorAll("#us-group-filters .pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.usGroup = btn.getAttribute("data-us-group");
        document.querySelectorAll("#us-group-filters .pill").forEach((b) => b.classList.toggle("active", b === btn));
        renderUsStocks();
      });
    });

    document.querySelectorAll("#sector-rank-controls .pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.sectorRankBy = btn.getAttribute("data-sector-rank");
        document.querySelectorAll("#sector-rank-controls .pill").forEach((b) => b.classList.toggle("active", b === btn));
        renderSectors();
      });
    });

    document.querySelectorAll("#sector-sort-controls .pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.sectorSort = btn.getAttribute("data-sector-sort");
        document.querySelectorAll("#sector-sort-controls .pill").forEach((b) => b.classList.toggle("active", b === btn));
        renderSectors();
      });
    });

    $("filter-min-chg").addEventListener("input", (e) => {
      state.minChg = Number(e.target.value || 0);
      renderKrStrongStocks();
    });
    $("filter-min-val").addEventListener("input", (e) => {
      state.minVal = Number(e.target.value || 0);
      renderKrStrongStocks();
    });
    $("btn-reset-strong-filter").addEventListener("click", () => {
      const kf = state.uiConfig.kr_filters || {};
      state.minChg = Number(kf.strong_default_min_change_pct ?? 10);
      state.minVal = Number(kf.strong_default_min_trading_value_eok ?? 1000);
      $("filter-min-chg").value = state.minChg;
      $("filter-min-val").value = state.minVal;
      renderKrStrongStocks();
    });

    document.querySelectorAll("#top-n-presets .pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.topN = Number(btn.getAttribute("data-top-n"));
        $("filter-top-n").value = state.topN;
        updateTopNPills();
        renderKrTopValueStocks();
      });
    });
    $("filter-top-n").addEventListener("input", (e) => {
      const v = Math.min(Math.max(1, Number(e.target.value || 20)), 50);
      state.topN = v;
      updateTopNPills();
      renderKrTopValueStocks();
    });

    document.querySelectorAll("#mobile-news-switch .pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.mobileNewsView = btn.getAttribute("data-news-view");
        document.querySelectorAll("#mobile-news-switch .pill").forEach((b) => b.classList.toggle("active", b === btn));
        applyMobileNewsSwitch();
      });
    });

    window.addEventListener("resize", () => {
      applyMobileNewsSwitch();
      renderTradingViewTicker(false);
    });

    document.querySelectorAll("#news-stage-filters .pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.newsStageFilter = btn.getAttribute("data-stage-filter");
        state.newsFeedExpanded = false;
        document.querySelectorAll("#news-stage-filters .pill").forEach((b) => b.classList.toggle("active", b === btn));
        renderNewsColumn();
      });
    });
    $("news-search-input").addEventListener("input", (e) => {
      state.newsQuery = e.target.value;
      state.newsFeedExpanded = false;
      renderNewsColumn();
    });
    const newsMoreWrap = $("news-more-wrap");
    if (newsMoreWrap) {
      newsMoreWrap.addEventListener("click", (e) => {
        const btn = e.target.closest("#btn-toggle-news-more");
        if (!btn) return;
        state.newsFeedExpanded = !state.newsFeedExpanded;
        renderNewsColumn();
      });
    }
    document.querySelectorAll("#source-kind-filters .pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.sourceKindFilter = btn.getAttribute("data-source-kind");
        document.querySelectorAll("#source-kind-filters .pill").forEach((b) => b.classList.toggle("active", b === btn));
        renderSourcesColumn();
      });
    });

    document.querySelectorAll("#calendar-subtabs .pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.calSubtab = btn.getAttribute("data-cal-subtab");
        document.querySelectorAll("#calendar-subtabs .pill").forEach((b) => b.classList.toggle("active", b === btn));
        $("cal-subview-calendar").classList.toggle("hidden", state.calSubtab !== "calendar");
        $("cal-subview-journal").classList.toggle("hidden", state.calSubtab !== "journal");
        if (state.calSubtab === "journal") renderJournalArchive();
      });
    });

    document.querySelectorAll("#cal-view-mode .pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.calView = btn.getAttribute("data-cal-view");
        document.querySelectorAll("#cal-view-mode .pill").forEach((b) => b.classList.toggle("active", b === btn));
        renderCalendarGrid();
      });
    });

    $("btn-cal-prev").addEventListener("click", () => shiftCalendarPeriod(-1));
    $("btn-cal-next").addEventListener("click", () => shiftCalendarPeriod(1));
    $("btn-cal-today").addEventListener("click", () => {
      const t = todayKstStr();
      state.calCursorDate = t;
      state.selectedCalDate = t;
      renderCalendarGrid();
      renderSelectedDayPanel();
    });

    document.querySelectorAll("#cal-category-filters .cat-chip").forEach((btn) => {
      btn.addEventListener("click", () => {
        const cat = btn.getAttribute("data-cat");
        if (state.activeCategories.has(cat)) {
          state.activeCategories.delete(cat);
          btn.classList.remove("active");
        } else {
          state.activeCategories.add(cat);
          btn.classList.add("active");
        }
        renderCalendarGrid();
        renderSelectedDayPanel();
      });
    });

    $("calendar-grid").addEventListener("click", (e) => {
      const cell = e.target.closest("[data-cal-date]");
      if (!cell) return;
      state.selectedCalDate = cell.getAttribute("data-cal-date");
      renderCalendarGrid();
      renderSelectedDayPanel();
    });

    $("journal-title-input").addEventListener("input", handleJournalInputChange);
    $("journal-mood-select").addEventListener("change", handleJournalInputChange);
    $("journal-content-input").addEventListener("input", handleJournalInputChange);
    $("btn-delete-journal").addEventListener("click", deleteCurrentDayJournal);

    $("journal-search-input").addEventListener("input", (e) => {
      state.journalSearch = e.target.value;
      renderJournalArchive();
    });
    $("journal-archive-mood").addEventListener("change", (e) => {
      state.journalMoodFilter = e.target.value;
      renderJournalArchive();
    });

    $("journal-archive-list").addEventListener("click", (e) => {
      if (e.target.closest("#btn-open-settings-from-archive")) {
        openSettingsModal();
        return;
      }
      const calBtn = e.target.closest("[data-jump-cal]");
      if (calBtn) {
        const ds = calBtn.getAttribute("data-jump-cal");
        state.calCursorDate = ds;
        state.selectedCalDate = ds;
        document.querySelector('#calendar-subtabs .pill[data-cal-subtab="calendar"]').click();
        renderCalendarGrid();
        renderSelectedDayPanel();
        return;
      }
      const brBtn = e.target.closest("[data-jump-briefing]");
      if (brBtn) {
        const ds = brBtn.getAttribute("data-jump-briefing");
        switchMainTab("market");
        loadDateData(ds);
      }
    });

    const lockSettingsBtn = $("btn-open-settings-from-lock");
    if (lockSettingsBtn) {
      lockSettingsBtn.addEventListener("click", openSettingsModal);
    }

    const privacyToggle = $("toggle-privacy-lock");
    if (privacyToggle) {
      privacyToggle.addEventListener("change", (e) => {
        if (isJournalLocked()) {
          e.target.checked = true;
          openSettingsModal();
          return;
        }
        const nextLocked = Boolean(e.target.checked);
        const pat = (state.syncCfg.pat || "").trim();
        if (nextLocked && !pat) {
          e.target.checked = false;
          openSettingsModal();
          $("modal-sync-feedback").textContent =
            "비공개 잠금을 켜려면 먼저 유효한 GitHub PAT(repo 권한)를 등록해 주세요.";
          return;
        }
        const nowIso = new Date().toISOString();
        state.journalStore.privacy_lock = nextLocked;
        state.journalStore.lockUpdatedAt = nowIso;
        state.journalStore.updated_at = nowIso;
        saveJournalStoreLocal();
        renderCalendarAndJournal();
        if (pat) {
          commitJournalToRepo({ silent: false, indicatorEl: $("journal-save-indicator") });
        }
      });
    }

    $("btn-export-journal").addEventListener("click", exportJournalJson);
    $("btn-modal-export").addEventListener("click", exportJournalJson);
    $("input-import-journal").addEventListener("change", (e) => {
      importJournalJson(e.target.files[0]);
      e.target.value = "";
    });
    $("btn-sync-now-inline").addEventListener("click", () => {
      if (!(state.syncCfg.pat || "").trim()) {
        openSettingsModal();
      } else {
        syncJournalWithRepo({ silent: false });
      }
    });

    $("btn-settings").addEventListener("click", openSettingsModal);
    $("btn-close-settings").addEventListener("click", closeSettingsModal);
    $("settings-modal").addEventListener("click", (e) => {
      if (e.target === $("settings-modal")) closeSettingsModal();
    });

    $("sources-list-container").addEventListener("click", (e) => {
      const btn = e.target.closest("[data-open-source-id]");
      if (btn) openSourceDetailModal(btn.getAttribute("data-open-source-id"));
    });
    $("btn-close-source-detail").addEventListener("click", closeSourceDetailModal);
    $("source-detail-modal").addEventListener("click", (e) => {
      if (e.target === $("source-detail-modal")) closeSourceDetailModal();
    });

    $("btn-manage-sources").addEventListener("click", openSourcesModal);
    $("btn-close-sources-modal").addEventListener("click", closeSourcesModal);
    $("sources-modal").addEventListener("click", (e) => {
      if (e.target === $("sources-modal")) closeSourcesModal();
    });
    $("new-source-kind").addEventListener("change", () => {
      setSourceAddError("");
      const kind = $("new-source-kind").value;
      $("new-source-id").placeholder =
        kind === "youtube"
          ? "UC..., @핸들 또는 https://www.youtube.com/@..."
          : kind === "naver_blog"
          ? "블로그 ID 또는 https://blog.naver.com/..."
          : "채널명 또는 https://t.me/s/...";
    });
    $("new-source-name").addEventListener("input", () => setSourceAddError(""));
    $("new-source-id").addEventListener("input", () => setSourceAddError(""));

    $("add-source-form").addEventListener("submit", (e) => {
      e.preventDefault();
      const kind = $("new-source-kind").value;
      const name = $("new-source-name").value;
      const rawId = $("new-source-id").value;
      const parsed = parseSourceEntry(kind, name, rawId);
      const fb = $("sources-modal-feedback");
      if (parsed.error) {
        setSourceAddError(parsed.error);
        return;
      }
      setSourceAddError("");
      state.sourcesDraft[kind].push(parsed.entry);
      $("new-source-name").value = "";
      $("new-source-id").value = "";
      fb.textContent = "목록에 추가했습니다. 'GitHub에 바로 반영' 또는 'JSON 복사'로 저장하세요.";
      renderSourcesManagerList();
    });
    $("sources-manager-list").addEventListener("click", (e) => {
      const toggleBtn = e.target.closest("[data-src-toggle]");
      if (toggleBtn) {
        const [kind, idxStr] = toggleBtn.getAttribute("data-src-toggle").split(":");
        const entry = (state.sourcesDraft[kind] || [])[Number(idxStr)];
        if (entry) {
          entry.enabled = entry.enabled === false;
          renderSourcesManagerList();
        }
        return;
      }
      const delBtn = e.target.closest("[data-src-del]");
      if (delBtn) {
        const [kind, idxStr] = delBtn.getAttribute("data-src-del").split(":");
        const arr = state.sourcesDraft[kind] || [];
        arr.splice(Number(idxStr), 1);
        renderSourcesManagerList();
      }
    });
    $("btn-commit-sources-github").addEventListener("click", commitSourcesToGitHub);
    $("btn-copy-sources-json").addEventListener("click", async () => {
      const text = `${JSON.stringify(state.sourcesDraft || state.sourcesData, null, 2)}\n`;
      const fb = $("sources-modal-feedback");
      try {
        await navigator.clipboard.writeText(text);
        fb.textContent = "sources.json 내용을 클립보드에 복사했습니다.";
      } catch (err) {
        fb.textContent = "클립보드 복사에 실패했습니다. 브라우저 권한을 확인해 주세요.";
      }
    });

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        closeSourceDetailModal();
        closeSourcesModal();
        closeSettingsModal();
      }
    });
    $("btn-create-gist").addEventListener("click", createPrivateGist);
    $("btn-save-sync-cfg").addEventListener("click", async () => {
      const nextPat = $("cfg-github-pat").value.trim();
      const nextGistId = $("cfg-gist-id").value.trim();
      if (nextPat !== state.syncCfg.pat) {
        state.patValid = false;
        state.syncCfg.verifiedPat = "";
      }
      state.syncCfg.pat = nextPat;
      state.syncCfg.gistId = nextGistId;
      saveSyncCfgLocal();
      await syncJournalWithRepo({ silent: false });
    });
    const bannerBtn = $("btn-open-settings-from-banner");
    if (bannerBtn) {
      bannerBtn.addEventListener("click", openSettingsModal);
    }
    $("btn-clear-sync-cfg").addEventListener("click", () => {
      state.syncCfg = { pat: "", gistId: "", lastSyncAt: "", verifiedPat: "" };
      state.patValid = false;
      setJournalSyncStatus("local");
      $("cfg-github-pat").value = "";
      $("cfg-gist-id").value = "";
      saveSyncCfgLocal();
      renderCalendarAndJournal();
      $("modal-sync-feedback").textContent = "저장된 GitHub 토큰과 동기화 연결을 초기화했습니다.";
    });
  }

  function openSettingsModal() {
    $("cfg-github-pat").value = state.syncCfg.pat || "";
    $("cfg-gist-id").value = state.syncCfg.gistId || "";
    $("modal-sync-feedback").textContent = "";
    $("settings-modal").classList.remove("hidden");
    syncBodyModalClass();
  }

  function closeSettingsModal() {
    $("settings-modal").classList.add("hidden");
    syncBodyModalClass();
  }

  document.addEventListener("DOMContentLoaded", init);
})();
