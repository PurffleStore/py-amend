# Starts the application on http://127.0.0.1:8100 (this computer only).
# The first start also installs the packages and builds the interface; that needs Python 3.12 and Node.js.
$ErrorActionPreference = 'Stop'
if (-not (Test-Path "$PSScriptRoot\backend\web\index.html")) {
    Set-Location "$PSScriptRoot\frontend"
    npm ci
    if ($LASTEXITCODE) { throw 'The packages of the interface could not be installed.' }
    npm run build
    if ($LASTEXITCODE) { throw 'The interface could not be built.' }
}
Set-Location "$PSScriptRoot\backend"
if (-not (Test-Path .venv)) {
    py -3.12 -m venv .venv
    if ($LASTEXITCODE) { throw 'Python 3.12 was not found.' }
    .venv\Scripts\python.exe -m pip install -r requirements-dev.txt
    if ($LASTEXITCODE) { throw 'The packages of the backend could not be installed.' }
}
.venv\Scripts\python.exe -m uvicorn app.server:app --host 127.0.0.1 --port 8100
