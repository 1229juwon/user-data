# API 쿼터 기록

## 공식 기준 확인 (2026-11-26)

출처: <https://developers.google.com/youtube/v3/determine_quota_cost>, videos.list 레퍼런스

| 항목 | 공식 문서 내용 |
|---|---|
| `search.list` | 별도 버킷. 기본 **하루 100회**, 호출당 1 |
| `videos.list` | 호출당 **1단위** |
| 그 밖의 엔드포인트 합산 | 기본 하루 10,000단위 |
| 초기화 시점 | 태평양 시간(PT) 자정 = 한국 시간 오후 4시 또는 5시 (서머타임 기준에 따라 다름) |
| `paidProductPlacementDetails` | `videos.list`의 유효한 `part` 값 |

앱의 쿼터 표시는 **응답을 받은 요청 수 × 위 단가**로 계산한 값이다. Google이 남은 쿼터를 응답으로 알려주지는 않는다.
응답을 받지 못한 요청(타임아웃·네트워크 오류)은 더하지 않고 `quota_update.confirmed=false`로 따로 표시한다.

## 작업당 예상 사용량

| 수집 건수 상한 | search.list | videos.list |
|---|---|---|
| 1~50건 | 1회 | 1회 |
| 51~100건 | 2회 | 2회 |

`search.list` 한 페이지가 50건보다 적게 돌려줄 수 있어(실측 44건) 경계값 근처에서는 1회 더 쓸 수 있다.
크롤링 경로는 API 쿼터를 쓰지 않는다.

## 시연 예산 (제안)

`search.list` 하루 100회가 실제 한도다. 리허설 1회(실시간 수집 2~3회) ≈ search.list 3회.
발표 당일 오전부터 PT 자정 초기화 전까지 search.list 사용을 30회 이하로 유지한다.

## 사용 기록

| 일시 (KST) | 목적 | search.list | videos.list | 비고 |
|---|---|---|---|---|
| 2026-11-26 | 필드 확인 (paidProductPlacementDetails 실응답) | 1 | 1 | 10건 중 1건 `true` 확인 |
| 2026-11-26 | 수집기 버그 재현 (상한 < 50, 다음 페이지 존재) | 2 | 1 | 첫 실행은 videos.list 누락 → 수정 |
| 2026-11-26 | 통합 확인 (Vite 경유 API 1회, 병행 2회) | 3 | 3 | — |
| 2026-11-26 | preflight -CheckApi | 0 | 1 | — |
| 2026-11-26 | 브라우저 화면 실시간 흐름 확인 (API 3건) | 1 | 1 | — |
