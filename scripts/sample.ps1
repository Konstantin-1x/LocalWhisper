param([int]$Repeat = 1, [string]$Name = 'sample')
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
$folder = Join-Path $PSScriptRoot '..\data'
New-Item -ItemType Directory -Force $folder | Out-Null
try {
    $ru = $voice.GetInstalledVoices().VoiceInfo | Where-Object { $_.Culture.Name -eq 'ru-RU' } | Select-Object -First 1
    if ($ru) {
        $voice.SelectVoice($ru.Name)
        $lines = Get-Content (Join-Path $PSScriptRoot 'speech.txt') -Encoding UTF8
    } else {
        $lines = @('Today we are testing speech recognition on a local computer.', 'The train leaves the station early in the morning.', 'Please check your calendar before the meeting.')
    }
    $lines = $lines * $Repeat
    $voice.SetOutputToWaveFile((Join-Path $folder "$Name.wav"))
    foreach ($line in $lines) { $voice.Speak($line) }
    [IO.File]::WriteAllText((Join-Path $folder "$Name.txt"), ($lines -join ' '))
} finally { $voice.Dispose() }
