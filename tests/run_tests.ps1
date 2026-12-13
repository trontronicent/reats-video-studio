# Runs the studio's tests. From the studio folder:
#   powershell -ExecutionPolicy Bypass -File tests\run_tests.ps1        (unit tests: Python, JavaScript, translations)
#   powershell -ExecutionPolicy Bypass -File tests\run_tests.ps1 -Ui    (the same plus the browser tests in tests\ui)
#   powershell -ExecutionPolicy Bypass -File tests\run_tests.ps1 -OnlyUi
# The Python of the studio is taken from .env (STUDIO_PYTHON, written by install.bat). Nothing here touches your
# library, drafts or settings: the unit tests work in temporary folders, the browser tests start their own copy.
param([switch]$Ui, [switch]$OnlyUi)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$failed = @()

function Get-StudioPython {
    $envFile = Join-Path $root '.env'
    if (Test-Path $envFile) {
        foreach ($line in Get-Content $envFile -Encoding UTF8) {
            if ($line -match '^\s*STUDIO_PYTHON\s*=\s*"?([^"]+?)"?\s*$' -and (Test-Path $Matches[1])) { return $Matches[1] }
        }
    }
    foreach ($p in @((Join-Path $root '..\venv\Scripts\python.exe'), (Join-Path $root 'venv\Scripts\python.exe'))) {
        if (Test-Path $p) { return (Resolve-Path $p).Path }
    }
    throw 'No studio Python found. Run install.bat once first.'
}

function Invoke-Step([string]$name, [scriptblock]$run) {
    Write-Host ''
    Write-Host "== $name" -ForegroundColor Cyan
    & $run
    if ($LASTEXITCODE -ne 0) { $script:failed += $name; Write-Host "   ${name}: FAILED" -ForegroundColor Red }
    else { Write-Host "   ${name}: ok" -ForegroundColor Green }
}

if (-not $OnlyUi) {
    $py = Get-StudioPython
    Invoke-Step 'Python unit tests' { & $py -m unittest discover -s tests -p 'test_*.py' }
    Invoke-Step 'Translations (de/en)' { & $py -I tests\check_i18n.py }
    if (Get-Command node -ErrorAction SilentlyContinue) {
        Invoke-Step 'JavaScript unit tests' { node --test 'tests/*.test.cjs' }
    } else {
        Write-Host 'Node.js is not installed: JavaScript and browser tests are skipped (https://nodejs.org).' -ForegroundColor Yellow
    }
}

if ($Ui -or $OnlyUi) {
    if (-not (Get-Command node -ErrorAction SilentlyContinue)) { throw 'The browser tests need Node.js (https://nodejs.org).' }
    Push-Location (Join-Path $root 'tests\ui')
    try {
        if (-not (Test-Path 'node_modules\@playwright\test')) {
            Invoke-Step 'Install the browser test tools (once)' { npm install --no-fund --no-audit }
        }
        Invoke-Step 'Browser tests' { npx playwright test }
    } finally { Pop-Location }
}

Write-Host ''
if ($failed.Count) { Write-Host ("Failed: " + ($failed -join ', ')) -ForegroundColor Red; exit 1 }
Write-Host 'All tests passed.' -ForegroundColor Green
exit 0
