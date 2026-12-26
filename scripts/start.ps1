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
        Write-Host "提示：未检测到 gin-vue-admin (:8888)。如需使用该示例目标，请先在本机启动 gin-vue-admin 服务。"
        Write-Host "      也可跳过此步，直接在控制台接入你自己的 OpenAPI / HTTP 测试目标。"
    }
}

Write-Host "启动 TestPilot 后端 + 控制台 :8000 ..."
$server = Start-Process -FilePath $python -ArgumentList @("-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", "8000") -WorkingDirectory $root -PassThru
$ready = $false
for ($i = 0; $i -lt 30; $i++) {
    if ($server.HasExited) { break }
    try {
        $null = Invoke-RestMethod "http://127.0.0.1:8000/health" -TimeoutSec 2
        $ready = $true
        break
    } catch {
        Start-Sleep -Seconds 1
    }
}

Write-Host ""
if (-not $ready) {
    Write-Host "后端启动失败或等待超时。请检查 8000 端口是否被占用，或手动运行 uvicorn backend.main:app --host 127.0.0.1 --port 8000 查看错误。"
    exit 1
}
Write-Host "已启动："
Write-Host "  TestPilot 控制台 : http://127.0.0.1:8000/ui/"
Write-Host "  FastAPI 文档     : http://127.0.0.1:8000/docs"
if ($Mock) { Write-Host "  Mock API 文档    : http://127.0.0.1:8001/docs" }
Write-Host "管理接口默认需要认证：浏览器通过本机 loopback 会话自动完成引导；外部脚本请使用 ADMIN_API_TOKEN 或读取本机 data/admin_token。"