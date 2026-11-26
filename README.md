# YouTube 정보 수집

## 개발 환경

- Windows PowerShell
- Python 3.11 이상
- Node.js 22 이상

### 백엔드

```powershell
python -m venv .venv
$env:PYTHONUTF8 = "1"
Set-Location backend
..\.venv\Scripts\python.exe -m pip install --upgrade pip
..\.venv\Scripts\python.exe -m pip install -e ".[dev]"
..\.venv\Scripts\python.exe -m playwright install chromium
Set-Location ..
# 개발 중에만 --reload 사용. 시연 때는 scripts\start-demo.ps1 (--reload 없음)
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --reload --host 127.0.0.1 --port 8000
```

백엔드 상태 확인: <http://127.0.0.1:8000/api/health>

### 프론트엔드

별도 PowerShell 창에서 실행합니다.

```powershell
Set-Location frontend
npm install
npm run dev
```

프론트엔드 개발 서버는 `/api` 요청을 로컬 백엔드로 전달합니다.

### 데이터 계약·저장소

- `backend/app/schemas.py`가 작업, 항목, SSE 이벤트의 Pydantic 계약 기준입니다.
- 첫 저장 작업에서 SQLite 스키마가 초기화되고 `data/app.db`에 작업·항목이 저장됩니다.
- 항목별 원본 JSON은 UTF-8로 `data/raw/`에 원자적으로 기록하고, DB에는 프로젝트 기준 상대 경로를 저장합니다.
- `collection_jobs.collected_at`은 작업 시작 시각이며, 항목별 `collected_at`은 각 항목의 실제 저장 시각입니다.
- `source_type`은 작업 생성 시점에 정해지고 이후 바뀌지 않습니다. 화면의 작업은 `live`, `scripts\prefetch.ps1`로 실행한 작업은 처음부터 `prefetched`로 저장됩니다. live 작업을 prefetched로 다시 라벨링하는 기능은 없습니다.
- SSE 이벤트는 전송만 하며 DB에는 보관하지 않습니다.

### API 수집·진행 이벤트

- `POST /api/jobs`로 `query`, `max_items`, `methods`(`api` | `crawl` | `both`)를 전달해 수집 작업을 시작합니다. 동시에 한 작업만 실행합니다.
- `GET /api/jobs?source_type=live|prefetched`로 작업 목록, `GET /api/jobs/{job_id}` 및 `/items`로 작업·항목, `/events`로 SSE 진행 이벤트를 받습니다.
- `GET /api/items/{item_id}`, `/raw`(원본 JSON), `/capture`(페이지 캡처 PNG)로 수집 기록을 조회합니다.
- API 단독 모드에서 쿼터 오류(`quotaExceeded`, `dailyLimitExceeded`, `rateLimitExceeded`)가 나면 `method_switched` 이벤트를 보내고 남은 건수를 크롤링 경로로 수집합니다.
- API 쿼터 사용량은 응답을 받은 요청의 공식 단위 비용 합계입니다. `search.list`는 호출당 1단위이며 기본 별도 한도는 하루 100회, `videos.list`는 호출당 1단위입니다. 응답을 받지 못한 요청은 사용량에 더하지 않고 `quota_update.confirmed=false`로 불확실성을 전달합니다. 자동 재시도는 하지 않습니다. [공식 쿼터 기준](https://developers.google.com/youtube/v3/determine_quota_cost)
- API 키는 URL 쿼리가 아닌 `X-Goog-Api-Key` 헤더로 전송해 URL·요청 경로 로그 노출을 피합니다.
- SSE 이벤트는 DB에 저장하지 않습니다. 최근 작업 50개와 작업별 최근 이벤트 1,000개를 메모리에만 보관하므로 오래된 기록 또는 서버 재시작 후 스트림은 복구되지 않습니다.
- `platform_ad_label`은 상세 응답에 `paidProductPlacementDetails.hasPaidProductPlacement`의 명시적 Boolean 값이 있을 때만 기록합니다. 없으면 `null`입니다.

### 크롤링 경로

- 크롤러는 FastAPI 프로세스 밖의 별도 워커(`backend/workers/crawl_worker.py`)로 실행되고 결과를 JSON Lines로 넘깁니다.
- 브라우저 1개·페이지 1개 순차 실행, 페이지 이동 간격 3초 이상, 작업당 20페이지 상한(검색 결과 페이지 포함)입니다. 로그인·쿠키 주입·CAPTCHA 우회·프록시·지문 위장을 하지 않습니다.
- 차단·CAPTCHA·동의 화면·구조 변경이 감지되면 재시도 없이 중단하고 작업 오류로 기록합니다. 단일 시청 페이지 열기 실패는 해당 항목만 오류로 기록합니다.
- 시청 페이지의 `ytInitialPlayerResponse`에서 값을 읽습니다. 댓글 수는 페이지 초기 데이터에 없어 `null`입니다.
- `platform_ad_label`: 시청 페이지에 `paidContentOverlay`(표시 문구 예: "유료 프로모션 포함")가 있으면 `true`, 없으면 확인 불가로 보고 `null`입니다.
- 병행(`both`) 모드는 API 경로를 먼저 실행하고, API가 찾은 같은 `video_id`의 시청 페이지를 크롤링합니다. API 경로가 실패하면 크롤링은 자체 검색 결과로 진행합니다.

### 시연 준비

```powershell
.\scripts\preflight.ps1            # 사전 점검 (쿼터 사용 없음)
.\scripts\preflight.ps1 -CheckApi  # API 호출 1회 포함 (쿼터 1단위)
.\scripts\prefetch.ps1 -Query "검색어" -MaxItems 20 -Methods both   # 사전 수집
.\scripts\start-demo.ps1           # 시연용 실행 (--reload 없음)
```

백엔드 테스트:

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m pytest
```

### 환경 변수

필요한 경우 `.env.example`을 `.env`로 복사해 사용합니다. API 키는 `.env`에만 저장하며 커밋하지 않습니다.
