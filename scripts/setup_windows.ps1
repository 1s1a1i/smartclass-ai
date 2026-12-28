# One-time local setup for Windows PowerShell (run from the project folder).
# If scripts are blocked, first run:  Set-ExecutionPolicy -Scope Process Bypass
$ErrorActionPreference = "Stop"

python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt

if (-not (Test-Path ".env")) {
    Copy-Item .env.example .env
    Write-Host "Created .env from .env.example. Edit SECRET_KEY before sharing this machine."
}
$env:FLASK_APP = "run.py"
flask db upgrade
python -m scripts.seed_demo
Write-Host ""
Write-Host "Setup complete. Start the app with:  .\.venv\Scripts\Activate.ps1 ; python run.py"
Write-Host "Then open http://localhost:8000"
