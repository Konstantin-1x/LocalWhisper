$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (-not (Test-Path '.\.venv\Scripts\python.exe')) { throw 'Run install.ps1 first' }
& .\.venv\Scripts\python.exe -X utf8 main.py
exit $LASTEXITCODE
