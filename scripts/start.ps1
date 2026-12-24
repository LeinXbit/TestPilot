param(
    [switch]$Offline,
    [switch]$Mock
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

if ($Mock) {
    Write-Host "启动 Mock 电商 API :8001 ..."
    Start-Process -FilePath $python -ArgumentList @("-m", "uvicorn", "mock_api.main:app", "--host", "127.0.0.1", "--port", "8001") -WorkingDirectory $root | Out-Null
    Start-Sleep -Seconds 2
} else {
    $gva = Get-NetTCPConnection -LocalPort 8888 -State Listen -ErrorAction SilentlyContinue
    if ($gva) {
        Write-Host "检测到 gin-vue-admin :8888 已在运行"
    } else {
        Write-Host "提示：未检测到 gin-vue-admin (:8888)。请先在 D:\gin-vue-admin 启动服务，"
        Write-Host "      推荐使用 Redis 缓存配置（captcha 答案存于 docker Redis :6380）："
        Write-Host "      docker compose up -d redis; .\scripts\start-gva.ps1"
    }
}

Write-Host "启动 TestPilot 后端 + 控制台 :8000 ..."
Start-Process -FilePath $python -ArgumentList @("-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", "8000") -WorkingDirectory $root | Out-Null
Start-Sleep -Seconds 4

Write-Host ""
Write-Host "已启动："
Write-Host "  TestPilot 控制台 : http://127.0.0.1:8000/ui/"
Write-Host "  FastAPI 文档     : http://127.0.0.1:8000/docs"
if ($Mock) { Write-Host "  Mock API 文档    : http://127.0.0.1:8001/docs" }
Write-Host "真实 Ollama 模式默认使用 OLLAMA_BASE_URL/OLLAMA_MODEL；加 -Offline 可切换离线桩（仅自动化测试/演示）"