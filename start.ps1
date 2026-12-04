param([ValidateRange(1, 65535)][int]$Port = 8000)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$appUrl = "http://127.0.0.1:$Port"

# Require a free port so this terminal owns the server it starts.
$portProbe = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $Port)
$portProbe.Server.ExclusiveAddressUse = $true
$portAvailable = $true
try {
    $portProbe.Start()
} catch [System.Net.Sockets.SocketException] {
    $portAvailable = $false
} finally {
    $portProbe.Stop()
}
if (-not $portAvailable) {
    $alternativePort = if ($Port -lt 65535) { $Port + 1 } else { 8000 }
    throw "Port $Port is already in use or unavailable. Stop the server in the terminal where it was started, or choose another port: .\start.ps1 -Port $alternativePort"
}

$uvCommand = Get-Command uv -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
$uvPath = if ($uvCommand) { $uvCommand.Source } else { Join-Path $PSScriptRoot '.runtime\uv\uv.exe' }
if (-not (Test-Path -LiteralPath $uvPath)) {
    throw 'uv is required. Install it from https://docs.astral.sh/uv/getting-started/installation/.'
}
$localPythonDir = Join-Path $PSScriptRoot '.runtime\python'
$backendPath = Join-Path $PSScriptRoot 'backend'
$cachePath = Join-Path $PSScriptRoot '.runtime\cache'
if (-not (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'frontend\dist\index.html'))) {
    Push-Location -LiteralPath (Join-Path $PSScriptRoot 'frontend')
    try {
        & npm.cmd run build
        if ($LASTEXITCODE -ne 0) { throw 'The React build failed.' }
    } finally { Pop-Location }
}
Write-Host "Starting Reqcheck at $appUrl" -ForegroundColor Green
Write-Host 'The app runs in this terminal. Press Ctrl+C to stop it.'
$previousPythonInstallDir = $env:UV_PYTHON_INSTALL_DIR
$previousProjectEnvironment = $env:UV_PROJECT_ENVIRONMENT
try {
    $env:UV_PROJECT_ENVIRONMENT = Join-Path $backendPath '.venv'
    if (-not $previousPythonInstallDir -and (Test-Path -LiteralPath $localPythonDir)) {
        $env:UV_PYTHON_INSTALL_DIR = $localPythonDir
    }
    & $uvPath run --project $backendPath --cache-dir $cachePath --locked --no-dev --no-active uvicorn backend.main:app --host 127.0.0.1 --port $Port
} finally {
    $env:UV_PYTHON_INSTALL_DIR = $previousPythonInstallDir
    $env:UV_PROJECT_ENVIRONMENT = $previousProjectEnvironment
}
exit $LASTEXITCODE
