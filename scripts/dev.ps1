$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$frontend = Join-Path $root "frontend"
$python = (Get-Command python -ErrorAction Stop).Source
$node = (Get-Command node.exe -ErrorAction SilentlyContinue).Source

if (-not $node -or $node -like "*WindowsApps*") {
    $fallback = "C:\Program Files\nodejs\node.exe"
    if (Test-Path $fallback) {
        $node = $fallback
    } else {
        throw "node.exe was not found. Install Node.js 20+ and reopen the terminal."
    }
}

$vite = Join-Path $frontend "node_modules\vite\bin\vite.js"
if (-not (Test-Path $vite)) {
    throw "Frontend dependencies are missing. Run 'npm install' in the frontend directory."
}

$apiArgs = @(
    "-m", "uvicorn", "sabr_platform.api:app",
    "--app-dir", (Join-Path $root "backend"),
    "--host", "127.0.0.1",
    "--port", "8765"
)

Write-Host "Starting Curve Lab..." -ForegroundColor Cyan
Write-Host "Dashboard: http://127.0.0.1:5173"
Write-Host "API:       http://127.0.0.1:8765"
Write-Host "Press Ctrl+C to stop both processes." -ForegroundColor DarkGray

$api = Start-Process -FilePath $python -ArgumentList $apiArgs -WorkingDirectory $root -PassThru -NoNewWindow
$web = Start-Process -FilePath $node -ArgumentList @($vite, "--host", "127.0.0.1", "--port", "5173", "--strictPort") -WorkingDirectory $frontend -PassThru -NoNewWindow

try {
    while (-not $api.HasExited -and -not $web.HasExited) {
        Start-Sleep -Milliseconds 500
        $api.Refresh()
        $web.Refresh()
    }
    if ($api.HasExited) {
        throw "Curve Lab API stopped unexpectedly with exit code $($api.ExitCode)."
    }
    throw "Curve Lab frontend stopped unexpectedly with exit code $($web.ExitCode)."
}
finally {
    foreach ($process in @($api, $web)) {
        if ($process -and -not $process.HasExited) {
            & taskkill.exe /PID $process.Id /T /F 2>$null | Out-Null
        }
    }
    Write-Host "Curve Lab stopped." -ForegroundColor DarkGray
}
