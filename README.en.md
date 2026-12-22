# LocalWhisper

[Русский](README.md) · [Windows releases](https://github.com/Konstantin-1x/LocalWhisper/releases) · [RTX 5070 measurements](docs/results.md)

Offline audio and video transcription for Windows with Faster Whisper, CTranslate2, Qt and NVIDIA CUDA. The UI is in Russian. Choose Russian, English or automatic language detection. Queue files or folders, edit synchronized segments, search and replace text, rename speakers, change timestamps, split and merge segments, then export plain or timestamped TXT, SRT, VTT, JSON, CSV, DOCX or PDF.

![Waveform and transcript editor](docs/screens/editor.png)

## Start

Use Windows 10/11 x64 with an NVIDIA GPU that supports CUDA 12.9 and FP16. Tested on an RTX 5070 with driver 621.40. Allow about 10 GB for the app and both large models. Run LocalWhisper-Setup-x64.exe or extract the entire portable ZIP and double-click LocalWhisper.exe. Keep _internal in place. No Python or CUDA Toolkit installation is required. Check SHA256SUMS.txt before running this unsigned preview.

The first-run wizard checks GPU and runtime availability. Select a storage directory and confirm a model download, or skip setup. The catalogue includes tiny, base, small, medium, large-v3 and large-v3-turbo. Model weights are not bundled. First use adds Silero VAD. Optional speaker separation uses sherpa-onnx on CPU and requires two additional ONNX files. Network access is needed for installation and model retrieval. Media and transcripts are processed locally.

Drop a file, select options and click «Расшифровать». Open the result, click a phrase to seek and double-click to edit. History and full file paths are stored unencrypted under %LOCALAPPDATA%\LocalWhisper\database. Settings, logs, cache, temp and models use separate subdirectories. Portable and installed builds share the same default profile. Choose an output folder for automatic exports. Custom model folders and original recordings survive uninstall.

If CUDA is missing, check your driver and restore the full installation. Whisper does not silently switch to CPU. Reduce batch size or choose INT8_FLOAT16 when VRAM is limited. Failed downloads can resume if the server supports ranges. Check logs/desktop.log for errors.

## Model updates and benchmarks

Choose «Выбрать папку…» for an individual model directory. LocalWhisper remembers each location separately and leaves existing files in place. Select one or more installed models in Benchmark. In the editor, scroll the zoomed waveform with Shift + wheel, the scrollbar or a right-button drag. Seeking also scrolls the transcript while speech tracking is enabled.

Select «Обновить каталог» to discover compatible multilingual Faster Whisper models from SYSTRAN and Dropbox Dash on Hugging Face or enable «Проверять раз в сутки» for daily metadata checks while running. Automatic checks are off by default. Downloading weights requires approval. Verified revisions can be rolled back offline. Open a previous results.json from the Benchmark screen to inspect measurements and apply the recommendation.

## Validation and development

On 144.8 seconds of synthesized Russian speech, large-v3 FP16 at batch 8, beam 5 achieved 56.53× real time. Turbo INT8_FLOAT16 at batch 8, beam 1 achieved 143.38×. These single-run measurements are not predictions for natural conversations. Speaker overlap, unusual codecs and cuts between long audio windows can affect output.

Use Python 3.12 x64, create a virtual environment and install requirements-build.txt. Run python main.py, python -m pytest -q, ruff check . and ruff format --check . . Build with python -m scripts.compiler, python -m PyInstaller --noconfirm packaging/LocalWhisper.spec and python -m scripts.package. The compiler helper verifies and extracts portable Inno Setup. CI tests do not require a GPU. See [build instructions](README.md#разработка-и-сборка) and [test report](docs/testing.md).

No project license has been assigned. [Third-party notices](packaging/THIRD_PARTY.md) apply separately.
