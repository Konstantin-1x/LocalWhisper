# LocalWhisper 1.0

[Русский](README.md) · [Windows releases](https://github.com/Konstantin-1x/LocalWhisper/releases) · [RTX 5070 measurements](docs/results.md)

Offline audio and video transcription for Windows with Faster Whisper, CTranslate2, Qt and optional NVIDIA CUDA. The UI is in Russian. Choose Russian, English or automatic language detection. Queue files or folders, edit synchronized segments, search and replace text, rename speakers, change timestamps, split and merge segments, then export plain or timestamped TXT, SRT, VTT, JSON, CSV, DOCX or PDF.

![Waveform and transcript editor](docs/screens/editor.png)

## Start

On Windows 10/11 x64, download [LocalWhisper-Online-Setup-x64.exe](https://github.com/Konstantin-1x/LocalWhisper/releases/download/v1.0.0/LocalWhisper-Online-Setup-x64.exe). Setup verifies app.zip and optionally cuda.zip against embedded SHA-256 values. A new installation defaults to CPU INT8. Select CUDA to use an NVIDIA GPU with a compatible driver. PCs with AMD or Intel graphics run transcription on the CPU. Choose models during setup or add them later. The first installation needs internet access. Check SHA256SUMS.txt before running this unsigned release.

The first-run wizard checks GPU and runtime availability. Select a storage directory and confirm a model download, or skip setup. The catalogue includes tiny, base, small, medium, large-v3 and large-v3-turbo. Model weights are not bundled. First use adds Silero VAD. Optional speaker separation uses sherpa-onnx on CPU and requires two additional ONNX files. Network access is needed for installation and model retrieval. Media and transcripts are processed locally.

Drop a file, select options and click «Расшифровать». Open the result, click a phrase to seek and double-click to edit. History and full file paths are stored unencrypted under %LOCALAPPDATA%\LocalWhisper\database. Settings, logs, cache, temp and models use separate subdirectories. You can export the full history manually in Settings. Use the ⏸ history entry to resume after a completed window or retry speaker separation. Choose an output folder for automatic exports. Custom model folders and original recordings survive uninstall.

If CUDA is missing, check your NVIDIA driver and use the CUDA download button in the status bar. Select CPU INT8 or a CUDA device in advanced settings. Optional batch tuning measures 4, 8 and 16 on the first eligible recording. Reduce batch size or choose INT8_FLOAT16 when VRAM is limited. Failed downloads can resume if the server supports ranges. Check logs/desktop.log for errors.

## Model updates and benchmarks

Choose «Выбрать папку…» for an individual model directory. LocalWhisper remembers each location separately and leaves existing files in place. Select one or more installed models in Benchmark. In the editor, scroll the zoomed waveform with Shift + wheel, the scrollbar or a right-button drag. Seeking also scrolls the transcript while speech tracking is enabled.

Select «Обновить каталог» to discover compatible multilingual Faster Whisper models from SYSTRAN and Dropbox Dash on Hugging Face or enable «Проверять раз в сутки» for daily metadata checks while running. Automatic checks are off by default. Downloading weights requires approval. Verified revisions can be rolled back offline. Open a previous results.json from the Benchmark screen to inspect measurements and apply the recommendation.

## Validation and development

On 144.8 seconds of synthesized Russian speech, large-v3 FP16 at batch 8, beam 5 achieved 56.53× real time. Turbo INT8_FLOAT16 at batch 8, beam 1 achieved 143.38×. These single-run measurements are not predictions for natural conversations. Speaker overlap, unusual codecs and cuts between long audio windows can affect output.

For release builds, use CPython 3.12.10 x64, a clean virtual environment and pip install --no-deps -r requirements-lock.txt followed by pip check. Run python main.py, python -m pytest -q, ruff check . and ruff format --check . . Build with python -m scripts.compiler, python -m scripts.reproduce and python -m scripts.check_setup. Two isolated builds on the same host must match byte for byte before release. Different hosts and Python builds can still produce different binaries. The compiler helper verifies and extracts portable Inno Setup. CI tests do not require a GPU. See [build instructions](README.md#разработка-и-сборка) and [test report](docs/testing.md).

LocalWhisper source code is available under the [MIT license](LICENSE). [Third-party notices](packaging/THIRD_PARTY.md) apply separately.
