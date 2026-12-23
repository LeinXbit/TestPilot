param(
    [switch]$Offline
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    Write-Host "未找到虚拟环境，请先执行：python -m venv .venv; .\.venv\Scripts\python.exe -m pip install -e ."
    exit 1
}
if ($Offline) { $env:LLM_MODE = "offline" }

Write-Host "启动 Mock 电商 API :8001 ..."
Start-Process -FilePath $python -ArgumentList @("-m", "uvicorn", "mock_api.main:app", "--host", "127.0.0.1", "--port", "8001") -WorkingDirectory $root | Out-Null
Start-Sleep -Seconds 2
Write-Host "启动 TestPilot 后端 :8000 ..."
Start-Process -FilePath $python -ArgumentList @("-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", "8000") -WorkingDirectory $root | Out-Null
Start-Sleep -Seconds 3
Write-Host "启动 Streamlit 工作台 :8501 ..."
Start-Process -FilePath $python -ArgumentList @("-m", "streamlit", "run", "frontend/app.py", "--server.port", "8501", "--server.headless", "true") -WorkingDirectory $root | Out-Null

Write-Host ""
Write-Host "已启动："
Write-Host "  Streamlit 工作台 : http://127.0.0.1:8501"
Write-Host "  FastAPI 文档     : http://127.0.0.1:8000/docs"
Write-Host "  Mock API 文档    : http://127.0.0.1:8001/docs"
Write-Host "停止服务：关闭对应的三个 python 进程，或执行 scripts\stop.ps1"