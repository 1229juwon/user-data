# AI 시장감시 PoC — YouTube 정보수집

> 이 파일은 모든 에이전트와 모든 작업에 적용되는 공통 원칙이다.
> 발표용 PPT가 곧 요구사항이다. PPT에서 약속한 범위만, 약속한 수준 그대로 만든다.

---

## 1. 프로젝트 한 줄 정의

공공기관(한국소비자원) 대상 AI 시장감시 PoC.
**YouTube에서 특정 검색어로 광고성 영상 정보를 실시간 수집하고, 진행상황과 수집 결과를 화면으로 보여준다.**
분석·탐지·분류·보고서는 이번 PoC 범위가 아니다.

- 발표일: **2026-11-30(월)** — 개발 환경: **Windows**
- 방식: **A안(내부 단독 구현)**, 로컬 우선 구축 → 시간이 남으면 Docker로 클라우드 배포

---

## 2. 범위

### 구현 대상 (STEP 1~2)

| STEP | 내용 | 상태 라벨 |
|---|---|---|
| STEP 1 | 검색어, 수집 방식(API / 크롤링 / 병행), 수집 건수 상한 설정 후 수집 시작 | 실시간 실행 |
| STEP 2 | 진행률, 수집 건수, 성공·오류 건수, 쿼터 사용량을 실시간 표시 | 실시간 실행 |
| 결과 확인 | 수집 목록, 항목 상세, 수집 기록(URL, 수집 시점, 수집 방식, 페이지 캡처, 원본 JSON) | 실시간 실행 / 실제 데이터 시연 |

### 구현하지 않는 것 (STEP 3~5)

허위·과장 광고 탐색, 의심 사례 분류·표시, 탐지 근거, 보고서 생성, 증빙 패키지, 다크패턴 모니터링.
이 기능들은 코드, 화면, 메뉴, 버튼, 비활성 탭 어디에도 만들지 않는다. "곧 지원 예정" 같은 자리표시자도 두지 않는다.
이 기능들의 안내는 PPT의 "최종 구축 단계에서 구현하는 기능" 장표가 맡는다.

### 구분이 애매할 때

"수집한 원본 값을 그대로 보여주는 것"은 구현 대상이고, "수집한 값을 해석·판정·점수화하는 것"은 비대상이다.
판단이 서지 않으면 만들지 말고 사용자에게 묻는다.

---

## 3. 상태 라벨과 데이터 출처

화면과 문서에서 쓰는 라벨은 아래 3개뿐이다. 임의로 추가하지 않는다. (시연용 가짜 데이터가 없으므로 `기능 시연` 라벨은 쓰지 않는다.)

| 라벨 | 의미 | `source_type` |
|---|---|---|
| 실시간 실행 | 발표 당일 수집기가 실제로 동작해 가져온 결과 | `live` |
| 실제 데이터 시연 | 사전에 실제로 수집해 저장해 둔 결과를 화면으로 확인 | `prefetched` |
| 향후 구축 | 현재 기능이 아님 (PPT에서만 언급) | — |

- 모든 수집 레코드와 작업(job)에 `source_type`, `collected_at`을 저장한다.
- 화면에는 화면 상단과 항목 상세에 눈에 띄는 배지로 `source_type`을 항상 표시한다.
- `prefetched` 데이터는 반드시 과거에 실제로 수집한 것이어야 한다. 값을 손으로 만들거나 수정하거나 복제해서 늘리지 않는다.
- 실시간 수집이 실패해 `prefetched`로 전환하면 배지가 즉시 바뀌어야 하고, 발표자가 구두로도 알린다.

---

## 4. 기술 스택 (확정)

| 영역 | 선택 |
|---|---|
| 언어 | Python 3.11+ (백엔드·수집), TypeScript (화면) |
| 백엔드 | FastAPI + Uvicorn |
| 실시간 전송 | SSE (Server-Sent Events) |
| 저장소 | SQLite + 원본 JSON 병행 저장 (`data/raw/`) |
| 수집 ① | YouTube Data API v3 (공식 API, 1차 경로) |
| 수집 ② | Playwright(Chromium) 기반 페이지 수집 (보완·대체 경로) |
| 화면 | React + Vite + TypeScript, 스타일은 Tailwind CSS, 무거운 UI 라이브러리 금지 |
| 배포(선택) | Docker Compose — 로컬이 안정화된 뒤에만 착수 |

---

## 5. 폴더 구조

```
/
├─ CLAUDE.md
├─ .claude/agents/               # 서브에이전트 4개
├─ .env                          # 비밀값 (커밋 금지)
├─ .env.example
├─ backend/
│  ├─ app/
│  │  ├─ main.py                 # FastAPI 진입점
│  │  ├─ api/                    # jobs, items, events(SSE), health
│  │  ├─ collectors/
│  │  │  ├─ youtube_api.py       # 공식 API 수집기
│  │  │  ├─ youtube_crawl.py     # Playwright 수집기
│  │  │  └─ base.py              # 공통 인터페이스
│  │  ├─ services/               # job 실행, 쿼터 관리, 이벤트 발행
│  │  ├─ db.py / models.py
│  │  └─ schemas.py              # 데이터 계약(Pydantic)
│  ├─ workers/crawl_worker.py    # 크롤러를 별도 프로세스로 실행 (6장 참고)
│  └─ tests/
├─ frontend/                     # React + Vite
├─ data/
│  ├─ app.db
│  ├─ raw/                       # 원본 JSON
│  └─ captures/                  # 페이지 캡처
├─ scripts/                      # preflight.ps1, prefetch.ps1 등
└─ docs/
   ├─ demo-script.md
   ├─ quota-log.md
   └─ scope-report.md            # scope-guard 검수 결과
```

---

## 6. 수집 방식: API + 크롤링 병행

두 경로를 모두 구현하고, 사용자가 수집 시작 화면에서 `API` / `크롤링` / `병행` 중 선택한다.

**역할 분담**
- **API 경로(1차):** 검색어 기반 영상 목록(`search.list`)과 상세(`videos.list`, 1회 최대 50개 ID)를 가져온다. 구조화된 값이 안정적이다.
- **크롤링 경로(보완·대체):** 검색 결과 페이지와 영상 시청 페이지에서 API가 주지 않거나 쿼터 때문에 얻기 어려운 값과 화면 캡처를 가져온다. API 쿼터 소진 시 대체 경로로도 쓴다.
- **병행 시:** 같은 `video_id`에 대해 두 경로의 레코드를 각각 저장하고(`method`로 구분), 화면에서는 `video_id` 기준으로 묶어 보여주되 어느 값이 어느 경로에서 왔는지 표시한다. 값이 서로 다르면 하나로 합치지 않고 둘 다 보여준다.

**크롤링 운영 규칙 (필수)**
1. 로그인, 쿠키 주입, CAPTCHA 우회, 프록시·IP 회전, 지문 위장 등 차단 회피 행위를 하지 않는다.
2. 동시 실행 1개, 페이지 간 고정 간격(기본 3초 이상), 작업당 페이지 수 상한(시연 기본 20)을 둔다.
3. 차단·CAPTCHA·구조 변경으로 실패하면 재시도 폭주 없이 중단하고 `error` 이벤트로 기록한 뒤 API 경로 또는 `prefetched`로 전환한다. 실패를 숨기지 않는다.
4. 파싱하지 못한 필드는 `null`로 둔다. 추정값이나 기본값으로 채우지 않는다.
5. YouTube 이용약관은 자동화된 페이지 수집을 제한한다. 크롤링 경로는 PoC 한정이며 이 사실은 사용자가 이미 알고 결정한 사항으로 두되, 발표 Q&A 대비 문구를 `docs/demo-script.md`에 포함한다.

**광고 관련 필드 처리**
- 플랫폼이 제공하는 광고 표시 값(예: 영상의 유료 광고 포함 표시)이 API 또는 페이지에서 확인되는 경우에만 `platform_ad_label`에 **원본 값 그대로** 저장한다. 값은 `true` / `false` / `null(확인 불가)`이며, API에서 명시적 값이 오지 않으면 `false`가 아니라 `null`이다.
- 해당 API 파트가 실제로 제공되는지, 응답에 값이 오는지는 구현 시 실제 호출로 먼저 확인한다. 확인 전에는 필드를 화면에 노출하지 않는다.
- 설명문에서 "광고", "협찬" 같은 단어를 찾아 광고성 여부를 스스로 판정하지 않는다. 그것은 분석 기능이며 범위 밖이다. 검색어는 사용자가 입력한 수집 조건일 뿐이다.

---

## 7. 데이터 계약

에이전트 간 인터페이스는 `backend/app/schemas.py`의 Pydantic 모델이 단일 기준이다. 변경 시 사용자에게 알리고 관련 에이전트가 함께 수정한다.

**collection_jobs**
`id, query, max_items, methods(api|crawl|both), status(queued|running|done|failed|cancelled), source_type, created_at, started_at, finished_at, api_quota_used, error_summary`

**items** (작업 × 영상 × 수집 방식당 1행)
`id, job_id, video_id, method(api|crawl), source_type, collected_at, url, title, description, channel_id, channel_title, published_at, view_count, like_count, comment_count, thumbnail_url, platform_ad_label, platform_ad_label_source, raw_path, capture_path, status(ok|error), error_message`

**job_events** (SSE로 그대로 전송)
`job_started, item_collected, item_failed, progress, quota_update, method_switched, job_finished, job_failed`
`progress` 이벤트는 `collected / target / ok / error / elapsed_sec`를 담는다. 모두 실측값이다.

---

## 8. 용어 규칙

### 금지 표현 (UI 문구, 코드 주석, 문서, 커밋 메시지 모두)

`자동 판별` · `자동 탐지` · `실시간 부당광고 판별` · `부당광고 탐지` · `의심 사례` · `다크패턴 탐지` · `완전 자동` · `완전 무인` · `자동 보고서` · `증빙` · `위반` · `AI가 찾아낸` · `위험도` · `점수`

### 사용 표현

`정보 수집` · `수집 지원` · `수집 기록` · `감시 대상 정보 수집` · `수집 진행 현황` · `플랫폼 제공 광고 표시(원본 값)` · `향후 구축`

- 이번 PoC는 **키워드 탐지가 아니라 검색어 기반 정보 수집**이다. 검색어는 "수집 조건"이라고 부른다.
- "AI"를 UI 문구에 쓰지 않는다. 이번 PoC에는 AI 분석 기능이 없다. AI 관련 설명은 PPT가 맡는다.

---

## 9. 수치 원칙

- 화면의 모든 숫자(수집 건수, 성공·오류 건수, 소요 시간, 쿼터)는 실제 측정값이다.
- 성공률, 평균 처리 시간, 대응 시간, 정확도 같은 파생 성과 수치는 사용자가 요청하고 측정 근거가 있을 때만 만든다.
- 목업 숫자, 하드코딩된 샘플 응답, 자리표시자 데이터를 화면 경로에 두지 않는다. 테스트용 fixture는 `backend/tests/`에만 두고 `fixture`라고 명시한다.

---

## 10. 미확인 정보 처리

- 모르는 것은 추정하지 않고 사용자에게 한 번에 모아서 묻는다.
- 확인 전까지 가정이 필요하면 코드나 문서에 `TODO(확인 필요): ...`로 남기고, 작업 요약에서 반드시 언급한다.
- 외부 API의 필드·쿼터·정책은 기억에 의존하지 않고 실제 호출 결과 또는 공식 문서로 확인한다.

---

## 11. Windows 환경 주의사항

- 셸은 PowerShell 기준이다. 스크립트는 `.ps1`로 작성하고, 경로는 `pathlib`로 다룬다.
- 파일 입출력은 항상 `encoding="utf-8"`을 지정한다. 실행 시 `PYTHONUTF8=1`을 설정한다. (Windows 기본 인코딩 때문에 한글이 깨질 수 있다.)
- 가상환경: `py -3.11 -m venv .venv` → `.\.venv\Scripts\Activate.ps1`
- Playwright 설치: `playwright install chromium`
- **Playwright와 Uvicorn 충돌 주의:** Windows에서 `uvicorn --reload`가 쓰는 이벤트 루프는 Playwright의 하위 프로세스 실행과 충돌해 `NotImplementedError`가 날 수 있다. 그래서 크롤러는 FastAPI 프로세스 안에서 돌리지 않고 **별도 워커 프로세스**(`workers/crawl_worker.py`)로 실행해 JSON Lines로 결과를 넘긴다. 시연 때는 `--reload` 없이 실행한다.
- 포트 충돌, 방화벽 팝업, 절전 모드, 윈도우 업데이트 알림은 시연 장애 요인이므로 리허설 점검표에 포함한다.
- API 키는 `.env`에만 둔다. 로그, 화면, 커밋에 노출하지 않는다.

---

## 12. 일정 (2026-11-26 목 기준 가정)

| 시점 | 목표 |
|---|---|
| 목~금 | 환경 구성, API 키 확인, DB·스키마, API 수집기, job 실행, SSE |
| 토 | 크롤링 수집기, React 화면(설정·진행·결과), 병행 모드 |
| 일 | 통합, 사전 수집(prefetched) 확보, 전체 리허설, 장애 시나리오 점검, **코드 동결** |
| 월(발표일) | 현장 점검만. 새 기능이나 리팩터링은 하지 않는다 |

**우선순위 원칙:** 시간이 부족하면 아래 순서로 자른다. (뒤에서부터 포기)
1. API 수집 + 진행상황 + 결과 목록 (이것만 되어도 시연 가능)
2. 항목 상세 + 수집 기록
3. 크롤링 경로
4. 병행 모드의 값 비교 표시
5. Docker/클라우드 배포 (발표 이후로 미뤄도 된다)

크롤링 경로가 발표 전까지 안정화되지 않으면 해당 경로는 시연에서 빼고, PPT 표현도 사용자와 협의해 조정한다. 불안정한 기능을 시연에 넣지 않는다.

---

## 13. 서브에이전트 사용 규칙

| 에이전트 | 맡기는 일 |
|---|---|
| `collector-engineer` | 수집기, job 실행, DB, SSE 이벤트 발행, 쿼터 관리 |
| `dashboard-engineer` | React 화면 전체 |
| `scope-guard` | 범위·용어·라벨·수치 검수 (읽기 전용) |
| `demo-rehearsal` | 점검 스크립트, 시연 대본, 사전 수집, 장애 대응 절차 |

- 기능 하나가 끝날 때마다 `scope-guard`를 실행한다. 특히 화면 문구가 바뀌었을 때, 코드 동결 직전에는 반드시 실행한다.
- 에이전트는 자기 영역 밖의 파일을 수정하지 않는다. 필요하면 메인 에이전트에게 요청한다.
- 스키마(`schemas.py`)와 이 파일(`CLAUDE.md`)은 사용자 승인 없이 바꾸지 않는다.

---

## 14. 완료 기준 (Definition of Done)

PoC는 아래를 모두 만족하면 완료다.

- [ ] 검색어를 입력하고 수집을 시작하면 실제 YouTube 데이터가 수집된다 (API 경로)
- [ ] 진행률·건수·성공/오류 건수·쿼터가 수집 중 실시간으로 갱신된다
- [ ] 수집 완료 후 목록과 항목 상세(URL, 수집 시점, 수집 방식, 원본 JSON)를 볼 수 있다
- [ ] 크롤링 경로로도 같은 흐름이 동작한다 (불가하면 사용자와 협의해 범위 조정)
- [ ] 모든 화면에 `source_type` 배지가 있다
- [ ] 사전 수집 데이터가 확보되어 있고, 한 번의 조작으로 `실제 데이터 시연` 모드로 전환된다
- [ ] 네트워크 차단 상태에서도 전환 후 시연이 끊기지 않는다
- [ ] `scope-guard` 검수에서 FAIL 항목이 없다
- [ ] 발표와 동일한 Windows PC·네트워크에서 처음부터 끝까지 리허설을 2회 이상 성공했다
