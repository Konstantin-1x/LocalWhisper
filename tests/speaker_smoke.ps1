# Run manually after installing the optional component and both ONNX models.
$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')
Add-Type -AssemblyName System.Speech
$voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
$sample = Join-Path ([IO.Path]::GetTempPath()) ("lw-" + [guid]::NewGuid().ToString() + ".wav")
try {
    try {
        $voices = $voice.GetInstalledVoices().VoiceInfo
        $ru = $voices | Where-Object { $_.Culture.Name -eq 'ru-RU' } | Select-Object -First 1
        $en = $voices | Where-Object { $_.Culture.Name -eq 'en-US' } | Select-Object -First 1
        if (!$ru -or !$en) { throw 'Install both ru-RU and en-US desktop voices for this smoke test.' }
        $lines = Get-Content scripts/speech.txt -Encoding utf8
        $voice.SetOutputToWaveFile($sample)
        $pause = '<speak version="1.0" xml:lang="en-US" xmlns="http://www.w3.org/2001/10/synthesis"><break time="1s"/></speak>'
        foreach ($i in 1..2) {
            $voice.SelectVoice($ru.Name)
            $voice.Speak(($lines[0..1] -join ' '))
            $voice.SpeakSsml($pause)
            $voice.SelectVoice($en.Name)
            $voice.Speak('A new train leaves the station at seven every morning. Please buy your ticket in advance.')
            $voice.SpeakSsml($pause)
        }
    } finally {
        $voice.Dispose()
    }
    $test = @'
import sys
from itertools import groupby
from threading import Event
from src.diarization import assign
from src.audio import windows, RATE

cancel = Event()
path = sys.argv[1]
audio = next(windows(path, cancel))[1]
for samples in (audio, None):
    segments = [dict(start=i, end=i+1, text='test') for i in range(len(audio)//RATE)]
    assign(path, segments, cancel, audio=samples)
    turns = [(name, len(list(group))) for name, group in groupby(s['speaker'] for s in segments)]
    print(turns)
    names = [name for name, _ in turns]
    assert len(set(names)) == 2 and len(names) == 4 and names[:2] == names[2:]
'@
    $test | & .\.venv\Scripts\python.exe - $sample
    if ($LASTEXITCODE) { throw "Diarization check failed: $LASTEXITCODE" }
} finally {
    if (Test-Path -LiteralPath $sample) { Remove-Item -LiteralPath $sample }
}
