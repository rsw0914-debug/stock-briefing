# 개인용 일일 주식 브리핑 & 매매일지 대시보드

유지비 **0원**으로 운영하는 개인용 일일 증시 브리핑 및 매매일지 아카이브 대시보드입니다.
GitHub Actions가 평일 1일 4회 국내외 시황·섹터·특징주·뉴스·구독 소스·주요 일정을 자동 수집 및 AI 요약하여 정적 JSON으로 저장하고, GitHub Pages(`docs/`)를 통해 PC와 모바일 어디서나 열람할 수 있습니다.

---

## 주요 기능

1. **1일 4회 자동 업데이트 파이프라인 (한국 거래일 평일 기준, 휴장일 예외 처리)**
   - **장전 브리핑 (`07:30 KST` / `pre_market`)**: 미국 증시 마감(지수·M8·반도체·관심종목), **코스피200 야간선물 종가 스냅샷**, 장전 뉴스·구독 소스 요약, 일정 캘린더 갱신.
   - **본장 브리핑 (`16:05 KST` / `regular_close`)**: 코스피·코스닥 마감, 네이버페이 증권 **강세 섹터/테마 10개**(소속 종목 상승률순/거래대금순/시총순 정렬 + AI 1줄 상승 배경), 국내 특징주(ETF·ETN·스팩 제외), 본장 뉴스·구독 소스(`seen_news.json` 기록).
   - **장후 브리핑 (`19:30 KST` / `after_market`)**: **NXT 애프터마켓 특징주 스냅샷** 및 `16:05` 이후 신규 뉴스·구독 소스 **Diff 추출**.
   - **장 마감 브리핑 (`20:05 KST` / `final_close`)**: 기존 `16:05` + `19:30` AI 요약 재사용(중복 호출 방지), `19:30` 이후 신규 소식만 추가 요약 후 `20:00` 마감 수치로 확정본 저장.
2. **실시간 + 스냅샷 지수 혼합**
   - 최상단 **TradingView 무료 티커 바**(실시간) + 선택 날짜의 **코스피200 야간선물 및 글로벌 지수 종가 카드**.
3. **종목·섹터·특징주 동적 필터**
   - 웹 UI에서 강세 특징주 기준(`상승률 ≥ %`, `거래대금 ≥ 억`)과 거래대금 상위 개수(`1~50`개), 섹터 내 종목 정렬(`상승률순`·`거래대금순`·`시총순`)을 즉시 조절 가능.
4. **뉴스·구독 소스 AI Batch 요약**
   - `google-genai` 공식 SDK로 뉴스·유튜브·네이버 블로그·공개 텔레그램 게시물을 회차별 Batch JSON 응답으로 요약하고, 모든 항목에 원문 링크를 표시.
5. **주요 일정 달력 + 영구 매매일지**
   - `월간 보기`/`주간 보기`, 4대 카테고리(`거시지표`·`실적발표`·`주요 이벤트`·`수동 일정`) 색상 태그.
   - 날짜별 매매일지 `localStorage` 즉시 자동 저장 + **GitHub Gist 클라우드 동기화** + JSON 내보내기/불러오기.

---

## 디렉토리 구조

```text
stock-briefing/
├── .github/workflows/daily_briefing.yml   # 평일 1일 4회 자동 수집·커밋 워크플로우
├── scripts/
│   ├── utils.py                           # 공용 설정/환경변수/HTTP/ETF·스팩 필터
│   ├── collect_market.py                  # 미국 주가·지수, 야간선물, 국내 특징주, 테마, NXT 수집
│   ├── collect_news_sources.py            # NAVER API HUB, Google RSS, 유튜브/블로그/텔레그램 Diff
│   ├── collect_events.py                  # 거시지표, 빅테크 실적, AI 주간 이벤트, 수동 일정 병합
│   ├── summarize_ai.py                    # Gemini Batch JSON 요약 및 일정 추출
│   └── run_pipeline.py                    # 4개 실행 모드 통합 오케스트레이션
├── docs/                                  # GitHub Pages 배포 루트
│   ├── index.html
│   ├── style.css
│   ├── app.js
│   └── data/
│       ├── index.json                     # 아카이브 날짜 인덱스
│       ├── ui_config.json                 # 프론트엔드 설정 동기화본
│       ├── events.json                    # 영구 보관 일정 데이터
│       ├── seen_news.json                 # 뉴스/소스 중복 제거 기록
│       └── daily/YYYY-MM-DD.json          # 날짜별 일일 브리핑 확정본
├── config.json                            # 종목, TradingView 심볼, 필터 기본값, 보관 일수 설정
├── sources.json                           # 구독 소스(유튜브·네이버 블로그·공개 텔레그램) 목록
├── custom_events.json                     # 수동 일정 입력 파일
├── requirements.txt
├── .env.example
└── .gitignore
```

---

## GitHub 배포 및 자동화 설정 (`https://github.com/rsw0914-debug/stock-briefing.git`)

### 1. 저장소 Secrets 등록
GitHub 저장소의 **Settings → Secrets and variables → Actions → New repository secret**에서 아래 3개 시크릿을 등록합니다.

| Secret 이름 | 설명 |
|---|---|
| `GEMINI_API_KEY` | Google AI Studio Gemini API 키 |
| `NAVER_CLIENT_ID` | NAVER Cloud Platform(API HUB) `X-NCP-APIGW-API-KEY-ID` |
| `NAVER_CLIENT_SECRET` | NAVER Cloud Platform(API HUB) `X-NCP-APIGW-API-KEY` |

> **보안 주의**: 로컬의 `.env` 또는 `API_note.env` 파일은 `.gitignore`에 의해 GitHub에 업로드되지 않도록 제외되어 있습니다. 절대 커밋하지 마세요.

### 2. GitHub Pages 및 Actions 권한 활성화
1. **Settings → Pages → Build and deployment**:
   - **Source**: `Deploy from a branch`
   - **Branch**: `main` / Folder: `/docs` 선택 후 **Save**
2. **Settings → Actions → General → Workflow permissions**:
   - **Read and write permissions** 선택 후 **Save** (워크플로우가 `docs/data/`를 자동 커밋할 수 있도록 허용)

### 3. 자동 스케줄 (UTC ↔ KST 변환)
`.github/workflows/daily_briefing.yml`은 한국 평일 거래일 기준으로 하루 4회 실행됩니다.

| 단계 | 실행 모드 | KST (한국 시간) | UTC Cron |
|---|---|---|---|
| 장전 브리핑 | `pre_market` | 평일 07:30 | `30 22 * * 0-4` |
| 본장 브리핑 | `regular_close` | 평일 16:05 | `5 7 * * 1-5` |
| 장후 브리핑 | `after_market` | 평일 19:30 | `30 10 * * 1-5` |
| 장 마감 브리핑 | `final_close` | 평일 20:05 | `5 11 * * 1-5` |

GitHub 저장소 **Actions → Daily Stock Briefing → Run workflow**에서 언제든 수동 실행도 가능합니다.

### 4. 초기 로컬 Push 예시 (최초 1회)
```powershell
git init
git branch -M main
git remote add origin https://github.com/rsw0914-debug/stock-briefing.git
git status   # .env / API_note.env / .venv 가 추적되지 않는지 확인
git add .
git commit -m "feat: initial stock briefing dashboard"
git push -u origin main
```

---

## 커스터마이징

- **`config.json`**:
  - `retention_days`: 일별 JSON 보관 일수 (`0` = 영구 보관, 양수 지정 시 해당 일수 경과 파일 자동 정리).
  - `tradingview_tickers`: 상단 TradingView 실시간 티커 심볼 추가/삭제.
  - `us_stocks`: `m8`, `semiconductors`, `watchlist` 종목 관리.
  - `kr_filters`: 강세 특징주 기본 필터(`10%`, `1000억`), 거래대금 상위 기본 개수(`20`), 제외 키워드 설정.
- **`sources.json`**:
  - `youtube`: `channel_id`(`UC...`) 또는 채널 URL(`https://www.youtube.com/@...`) 입력 후 `enabled: true`.
  - `naver_blog`: `blog_id` 입력 후 `enabled: true`.
  - `telegram_public`: 공개 채널 username 입력 후 `enabled: true`.
- **`custom_events.json`**:
  - `"events"` 배열에 `{"id", "date", "title", "category": "수동 일정", "importance", "description", "url"}` 형식으로 수동 일정 추가.

---

## 매매일지 클라우드 동기화 (GitHub Gist)

1. GitHub **Settings → Developer settings → Personal access tokens**에서 **`gist` 권한**을 가진 토큰을 발급합니다.
2. 대시보드 우측 상단 **`설정 · 백업`** 버튼을 눌러 토큰을 입력한 뒤 **`새 비밀 Gist 생성`**을 클릭하거나 기존 Gist ID를 입력하고 **`설정 저장 & 동기화`**를 누릅니다.
3. 이후 PC와 모바일 브라우저에서 동일한 토큰 + Gist ID를 입력하면 매매일지가 자동 양방향 동기화됩니다. (`JSON 내보내기/불러오기`도 상시 지원)

---

## 로컬 실행 방법 (Windows PowerShell)

```powershell
# 1. 가상환경 활성화 및 의존성 설치 (최초 1회)
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 2. 파이프라인 수동 실행 (전체 또는 특정 모드)
.\.venv\Scripts\python.exe scripts\run_pipeline.py --mode all
# AI 요약 없이 빠른 데이터 수집 테스트
.\.venv\Scripts\python.exe scripts\run_pipeline.py --mode regular_close --skip-ai

# 3. 정적 웹 대시보드 로컬 미리보기
.\.venv\Scripts\python.exe -m http.server 8765 --bind 127.0.0.1 --directory docs
```
브라우저에서 `http://127.0.0.1:8765`로 접속해 확인합니다.
