param(
    [string]$GvaRoot = "D:\gin-vue-admin",
    [string]$GvaBinary = "",
    [int]$RedisPort = 6380
)

# Start a local gin-vue-admin server with Redis-backed cache so TestPilot can read
# deterministic CAPTCHA answers from Docker Redis (key CAPTCHA_<captchaId>).
# Nothing is modified inside D:\gin-vue-admin: a derived config is written under data/.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$sourceConfig = Join-Path $GvaRoot "server\config.yaml"
if (-not (Test-Path $sourceConfig)) { throw "未找到 $sourceConfig" }
if (-not $GvaBinary) {
    $candidates = @((Join-Path $root "data\gva_server.exe"), (Join-Path $GvaRoot "server\gva_server.exe"))
    $GvaBinary = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $GvaBinary -or -not (Test-Path $GvaBinary)) { throw "未找到 gva_server.exe，请用 -GvaBinary 指定路径或先在 D:\gin-vue-admin 构建" }

$dataDir = Join-Path $root "data"
$logDir = Join-Path $dataDir "logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null

$content = Get-Content -Raw -Encoding UTF8 $sourceConfig
$content = $content -replace 'use-redis:\s*false', 'use-redis: true'
$content = $content -replace 'addr:\s*127\.0\.0\.1:6379', "addr: 127.0.0.1:$RedisPort"
$derivedConfig = Join-Path $dataDir "gva.redis.yaml"
Set-Content -Path $derivedConfig -Value $content -Encoding UTF8

$pidFile = Join-Path $logDir "gva.pid"
if (Test-Path $pidFile) {
    $raw = Get-Content $pidFile -Raw
    if ($raw -match '(\d+)') {
        $old = Get-Process -Id ([int]$Matches[1]) -ErrorAction SilentlyContinue
        if ($old -and $old.ProcessName -like "gva_server*") {
            Stop-Process -Id $old.Id -Force
            Start-Sleep -Seconds 1
        }
    }
}

$proc = Start-Process -FilePath $GvaBinary `
    -ArgumentList @("-c", $derivedConfig) `
    -WorkingDirectory (Join-Path $GvaRoot "server") `
    -RedirectStandardOutput (Join-Path $logDir "gva.out.log") `
    -RedirectStandardError (Join-Path $logDir "gva.err.log") `
    -PassThru -WindowStyle Hidden
Set-Content -Path $pidFile -Value $proc.Id
Write-Host "gin-vue-admin 启动中 pid=$($proc.Id)，Redis 缓存配置：$derivedConfig"

for ($i = 0; $i -lt 15; $i++) {
    Start-Sleep -Seconds 2
    try {
        $health = (Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:8888/health" -TimeoutSec 3).Content
        if ($health) {
            Write-Host "gin-vue-admin 就绪: $health"
            exit 0
        }
    } catch { }
}
Write-Host "健康检查超时，请查看日志：$logDir\gva.out.log / gva.err.log"
exit 1