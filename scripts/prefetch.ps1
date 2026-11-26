# 사전 수집(prefetched) 실행. 실제 수집기를 그대로 돌려 source_type=prefetched로 저장한다.
# 사용: .\scripts\prefetch.ps1 -Query "검색어" -MaxItems 20 -Methods both
param(
    [Parameter(Mandatory = $true)][string]$Query,
    [int]$MaxItems = 20,
    [ValidateSet("api", "crawl", "both")][string]$Methods = "both"
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$env:PYTHONUTF8 = "1"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
& "$root\.venv\Scripts\python.exe" "$root\scripts\prefetch.py" --query $Query --max-items $MaxItems --methods $Methods
exit $LASTEXITCODE
