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
Set-Location ..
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
- `collection_jobs.collected_at`은 작업 시작 시각이며, 항목별 `collected_at`은 각 항목의 실제 저장 시각입니다. 작업 출처는 현재 모드로 갱신하고, 항목은 실제 수집 출처를 유지합니다.
- SSE 이벤트는 전송만 하며 DB에는 보관하지 않습니다.

### API 수집·진행 이벤트

- `POST /api/jobs`로 `query`, `max_items`, `methods: "api"`를 전달해 수집 작업을 시작합니다.
- `GET /api/jobs/{job_id}` 및 `/items`에서 작업·항목을 조회하고, `/events`의 SSE 스트림에서 진행 이벤트를 받습니다.
- 현재 이 단계에서 실행 가능한 방식은 `api`뿐입니다. `crawl` 또는 `both` 요청은 명시적으로 거부됩니다.
- API 쿼터 사용량은 응답을 받은 요청의 공식 단위 비용 합계입니다. `search.list`는 호출당 1단위이며 기본 별도 한도는 하루 100회, `videos.list`는 호출당 1단위입니다. 응답을 받지 못한 요청은 사용량에 더하지 않고 `quota_update.confirmed=false`로 불확실성을 전달합니다. 자동 재시도는 하지 않습니다. [공식 쿼터 기준](https://developers.google.com/youtube/v3/determine_quota_cost)
- API 키는 URL 쿼리가 아닌 `X-Goog-Api-Key` 헤더로 전송해 URL·요청 경로 로그 노출을 피합니다.
- SSE 이벤트는 DB에 저장하지 않습니다. 최근 작업 50개와 작업별 최근 이벤트 1,000개를 메모리에만 보관하므로 오래된 기록 또는 서버 재시작 후 스트림은 복구되지 않습니다.
- `platform_ad_label`은 상세 응답에 `paidProductPlacementDetails.hasPaidProductPlacement`의 명시적 Boolean 값이 있을 때만 기록합니다. 없으면 `null`입니다.

백엔드 테스트:

```powershell
Set-Location backend
..\.venv\Scripts\python.exe -m pytest
```

### 환경 변수

필요한 경우 `.env.example`을 `.env`로 복사해 사용합니다. API 키는 `.env`에만 저장하며 커밋하지 않습니다.
