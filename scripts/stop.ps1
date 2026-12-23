# Stop only TestPilot processes started from this project's virtual environment.
$root = (Split-Path -Parent $PSScriptRoot).ToLower()
Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object {
    $cmd = $_.CommandLine
    $cmd -and $cmd.ToLower().Contains($root) -and ($cmd -match "mock_api\.main:app|backend\.main:app|frontend[/\\]app\.py|streamlit")
} | ForEach-Object {
    Write-Host "Stopping PID $($_.ProcessId): $($_.CommandLine)"
    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
}
Write-Host "Done."