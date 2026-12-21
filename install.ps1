param([switch]$Diarization, [switch]$Both, [switch]$Offline, [switch]$CheckGPU)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
New-Item -ItemType Directory -Force data | Out-Null
Start-Transcript -Path data\install.log -Force
function Assert-ExitCode {
    if ($LASTEXITCODE -ne 0) { throw "Command failed ($LASTEXITCODE)" }
}
try {
    if (-not [Environment]::Is64BitOperatingSystem) { throw 'Windows x64 required' }
    nvidia-smi --query-gpu=name,driver_version,compute_cap,memory.total --format=csv
    Assert-ExitCode
    $python = '.\.venv\Scripts\python.exe'
    if (-not $Offline) {
        $packages = @('-r','requirements.txt')
        if ($Diarization) { $packages += 'sherpa-onnx==2.0.4' }
        if (Get-Command uv -ErrorAction SilentlyContinue) {
            if (-not (Test-Path $python)) {
                uv venv --python 3.12 .venv
                Assert-ExitCode
            }
            uv pip install --python $python @packages
        } else {
            if (-not (Test-Path $python)) {
                if (Get-Command py -ErrorAction SilentlyContinue) { py -3.12 -m venv .venv }
                else { python -m venv .venv }
                Assert-ExitCode
            }
            & $python -m pip install @packages
        }
        Assert-ExitCode
    }
    if (-not ($CheckGPU -or $Both -or $Offline)) { return }
    if (-not (Test-Path data\sample.wav)) { & .\scripts\sample.ps1 }
    $flags = @()
    if ($Both) { $flags += '--both' }
    if ($Offline) { $flags += '--offline' }
    if ($Diarization) { $flags += '--diarization' }
    & $python -X utf8 -m scripts.check @flags
    Assert-ExitCode
} finally { Stop-Transcript }
