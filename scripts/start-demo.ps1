# 시연용 실행: 백엔드(--reload 없음)와 프론트엔드를 각각 새 창에서 실행한다.
$root = Split-Path -Parent $PSScriptRoot
$backend = "`$env:PYTHONUTF8='1'; Set-Location '$root'; .\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000"
$frontend = "Set-Location '$root\frontend'; npm run dev -- --host 127.0.0.1 --port 5173 --strictPort"
Start-Process powershell -ArgumentList "-NoExit", "-Command", $backend
Start-Process powershell -ArgumentList "-NoExit", "-Command", $frontend
Write-Host "백엔드: http://127.0.0.1:8000/api/health"
Write-Host "화면:   http://127.0.0.1:5173"
