# 시연 PC 사전 점검. 결과를 PASS / WARN / FAIL로 출력한다.
# 사용: .\scripts\preflight.ps1            (쿼터를 쓰지 않는 점검만)
#       .\scripts\preflight.ps1 -CheckApi  (videos.list 1회 호출, 쿼터 1단위 사용)
param([switch]$CheckApi)
$root = Split-Path -Parent $PSScriptRoot
$env:PYTHONUTF8 = "1"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$python = Join-Path $root ".venv\Scripts\python.exe"
$failed = 0

function Write-Result([string]$status, [string]$name, [string]$detail = "") {
    $color = @{ PASS = "Green"; WARN = "Yellow"; FAIL = "Red" }[$status]
    Write-Host ("[{0}] {1} {2}" -f $status, $name, $detail) -ForegroundColor $color
    if ($status -eq "FAIL") { $script:failed++ }
}

# 1. Python 가상환경과 패키지
if (Test-Path $python) {
    $version = & $python -c "import sys; print('%d.%d' % sys.version_info[:2])"
    Write-Result "PASS" "Python 가상환경" $version
    & $python -c "import fastapi, uvicorn, httpx, dotenv, playwright" 2>$null
    if ($LASTEXITCODE -eq 0) { Write-Result "PASS" "백엔드 패키지" } else { Write-Result "FAIL" "백엔드 패키지" "pip install -e backend 필요" }
} else {
    Write-Result "FAIL" "Python 가상환경" "$python 없음"
}

# 2. Playwright Chromium
$browsers = Join-Path $env:LOCALAPPDATA "ms-playwright"
if (Get-ChildItem $browsers -Directory -Filter "chromium*" -ErrorAction SilentlyContinue) {
    Write-Result "PASS" "Playwright Chromium"
} else {
    Write-Result "FAIL" "Playwright Chromium" "python -m playwright install chromium 필요"
}

# 3. 프론트엔드 의존성
if (Test-Path (Join-Path $root "frontend\node_modules")) { Write-Result "PASS" "프론트엔드 node_modules" } else { Write-Result "FAIL" "프론트엔드 node_modules" "frontend에서 npm install 필요" }

# 4. API 키 (값은 출력하지 않음)
$envFile = Join-Path $root ".env"
$hasKey = (Test-Path $envFile) -and ((Get-Content $envFile -Encoding UTF8) -match "^YOUTUBE_API_KEY=.+")
if ($hasKey) { Write-Result "PASS" "YOUTUBE_API_KEY 설정" } else { Write-Result "FAIL" "YOUTUBE_API_KEY 설정" ".env 확인" }
$hasSubKey = (Test-Path $envFile) -and ((Get-Content $envFile -Encoding UTF8) -match "^YOUTUBE_API_KEY_SUB=.+")
if ($hasSubKey) { Write-Result "PASS" "YOUTUBE_API_KEY_SUB 설정" } else { Write-Result "WARN" "YOUTUBE_API_KEY_SUB 설정" "보조 키 없음: 기본 키 한도 초과 시 바로 크롤링 경로로 전환" }

# 4-1. 영상 다운로드(yt-dlp, ffmpeg)
$ytdlp = & $python -m yt_dlp --version 2>$null
if ($LASTEXITCODE -eq 0) { Write-Result "PASS" "yt-dlp $ytdlp" } else { Write-Result "WARN" "yt-dlp" "영상 다운로드 불가: pip install yt-dlp" }
$ffmpeg = & $python -c "import sys; sys.path.insert(0, r'$root\backend'); from app.services.video_download import find_ffmpeg; print(find_ffmpeg() or '')" 2>$null
if ($ffmpeg) { Write-Result "PASS" "ffmpeg" } else { Write-Result "WARN" "ffmpeg" "없으면 영상·음성 분리 포맷만 있는 영상은 다운로드 실패 (pip install imageio-ffmpeg)" }

# 5. 포트
foreach ($port in 8000, 5173) {
    $listener = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    if ($listener) { Write-Result "WARN" "포트 $port" "이미 사용 중 (PID $($listener[0].OwningProcess)). 시연 서버가 아니면 종료" } else { Write-Result "PASS" "포트 $port 비어 있음" }
}

# 6. 네트워크
foreach ($target in "www.youtube.com", "www.googleapis.com") {
    if (Test-NetConnection $target -Port 443 -InformationLevel Quiet -WarningAction SilentlyContinue) { Write-Result "PASS" "네트워크 $target" } else { Write-Result "WARN" "네트워크 $target" "연결 불가 → 실제 데이터 시연 모드로 진행" }
}

# 7. 사전 수집 데이터
$prefetched = & $python (Join-Path $root "scripts\check_prefetched.py")
$parts = "$prefetched".Split(" ")
if ([int]$parts[0] -gt 0) { Write-Result "PASS" "사전 수집 데이터" "완료 작업 $($parts[0])개, 성공 레코드 $($parts[1])건" } else { Write-Result "FAIL" "사전 수집 데이터" "scripts\prefetch.ps1 실행 필요" }

# 8. 절전 설정 (AC 전원)
$sleep = powercfg /query SCHEME_CURRENT SUB_SLEEP STANDBYIDLE 2>$null | Select-String "Current AC Power Setting Index|현재 AC 전원 설정 (색인|인덱스)"
if ($sleep -and ($sleep.ToString() -match "0x([0-9a-fA-F]+)")) {
    $seconds = [Convert]::ToInt32($Matches[1], 16)
    if ($seconds -eq 0) { Write-Result "PASS" "절전 모드" "사용 안 함" } else { Write-Result "WARN" "절전 모드" "$([int]($seconds/60))분 후 절전 → 발표 중 해제 권장" }
} else {
    Write-Result "WARN" "절전 모드" "확인 불가, 수동 확인"
}

# 9. 백엔드 테스트
Push-Location (Join-Path $root "backend")
& $python -m pytest -q 2>&1 | Select-Object -Last 1 | ForEach-Object { $line = $_ }
$testCode = $LASTEXITCODE
Pop-Location
if ($testCode -eq 0) { Write-Result "PASS" "백엔드 테스트" "$line" } else { Write-Result "FAIL" "백엔드 테스트" "$line" }

# 10. (선택) 실제 API 호출 1회
if ($CheckApi) {
    $result = & $python (Join-Path $root "scripts\check_api.py")
    if ("$result" -like "OK*") { Write-Result "PASS" "YouTube API 호출" "videos.list 1단위 사용" } else { Write-Result "FAIL" "YouTube API 호출" "$result" }
}

Write-Host ""
Write-Host "수동 확인: 방화벽 허용 팝업, Windows 업데이트 알림, 알림 끄기(집중 모드), 화면 해상도/배율, 브라우저 확대 100%"
if ($failed -gt 0) { Write-Host "FAIL $failed 건" -ForegroundColor Red; exit 1 } else { Write-Host "FAIL 없음" -ForegroundColor Green; exit 0 }
