"""Local recognizer. Owned by one worker at a time."""

import gc
from dataclasses import replace
from time import monotonic

from src.audio import RATE, windows
from src.core import Cancelled, Settings
from src.models import folder, installed


def is_oom(error):
    return isinstance(error, MemoryError) or any(
        token in str(error).lower()
        for token in (
            "out of memory",
            "out_of_memory",
            "alloc_failed",
            "cudaerrormemoryallocation",
            "std::bad_alloc",
        )
    )


class Engine:
    def __init__(self):
        self.key = self.model = None

    def release(self):
        if self.model is not None:
            self.model = self.key = None
            gc.collect()

    def load(self, settings: Settings):
        key = folder(settings.model), settings.compute, settings.device
        if self.key == key:
            return
        self.release()
        if not installed(settings.model):
            raise FileNotFoundError(f"Сначала скачайте {settings.model} в разделе «Модели»")
        import sys

        import ctranslate2 as ct
        from faster_whisper import WhisperModel

        if getattr(sys, "frozen", False):
            import faster_whisper.vad as vad

            from src.core import model_root

            vad.get_assets_path = lambda: str(model_root() / "silero")
        device, _, number = settings.device.partition(":")
        index = int(number or 0)
        if device not in ("cpu", "cuda") or (
            device == "cuda" and not 0 <= index < ct.get_cuda_device_count()
        ):
            raise RuntimeError(
                f"Недоступно устройство {settings.device}. Выберите CPU или другую видеокарту."
            )
        if settings.compute not in ct.get_supported_compute_types(device, index):
            raise RuntimeError(f"{settings.device} не поддерживает {settings.compute}")
        model = WhisperModel(
            str(folder(settings.model)),
            device=device,
            device_index=index,
            compute_type=settings.compute,
            local_files_only=True,
        )
        if model.model.device != device or (
            model.model.compute_type != settings.compute
            and not (device == "cpu" and model.model.compute_type == "int8_float32")
        ):
            raise RuntimeError("CTranslate2 изменил устройство или точность")
        self.key, self.model = key, model

    def _infer(
        self, audio, offset, settings, language, progress, cancel, partial=None, *, calibration=False
    ):
        from faster_whisper import BatchedInferencePipeline

        pipeline = BatchedInferencePipeline(model=self.model)
        duration = len(audio) / RATE
        clips = None
        if calibration:
            # Explicit clips prevent VAD from merging a 90 s probe into just three requests.
            clips = [dict(start=i * duration / 16, end=(i + 1) * duration / 16) for i in range(16)]
        elif not settings.vad:
            clips = [
                dict(start=i / RATE, end=min(duration, i / RATE + 29))
                for i in range(0, len(audio), 29 * RATE)
            ]
        from .enhance import dictionary, suppress_noise

        correct = dictionary(settings.aliases)
        if settings.denoise and not calibration:
            audio = suppress_noise(audio, cancel)
        stream, info = pipeline.transcribe(
            audio,
            language=language,
            batch_size=settings.batch,
            beam_size=settings.beam,
            word_timestamps=settings.words or settings.diarize,
            vad_filter=settings.vad,
            clip_timestamps=clips,
            without_timestamps=False,
            hotwords=settings.hotwords or None,
        )
        output = []
        for s in stream:
            if cancel.is_set():
                raise Cancelled()
            if s.text.strip():

                def at(t):
                    return round(offset + min(max(0, t), duration), 3)

                words = [
                    dict(start=at(w.start), end=at(w.end), word=w.word, probability=float(w.probability))
                    for w in s.words or ()
                ]
                output.append(
                    dict(start=at(s.start), end=at(s.end), text=s.text.strip(), speaker="", words=words)
                )
                if correct:
                    correct(output[-1])
                if partial:
                    partial(output[-1].copy())
            progress(offset + min(duration, s.end))
        return output, info.language

    def tune(self, audio, settings, cancel, phase=None):
        import hashlib
        import json
        import platform
        from time import perf_counter

        from src.core import SETTINGS_DIR
        from src.gpu import snapshot

        if len(audio) < 30 * RATE:
            return settings
        profile = (
            str(self.key),
            platform.processor(),
            "clips16-v1",
            snapshot(int(settings.device.partition(":")[2] or 0))["name"]
            if settings.device != "cpu"
            else None,
            settings.model,
            settings.device,
            settings.compute,
            settings.beam,
            settings.words,
            settings.vad,
            settings.diarize,
            settings.language,
        )
        key = hashlib.sha256(json.dumps(profile).encode()).hexdigest()
        target = SETTINGS_DIR / f"batch-{key}.txt"
        if target.exists() and (value := target.read_text().strip()) in {"4", "8", "16"}:
            return replace(settings, batch=int(value))
        if phase:
            phase("Автоподбор · прогрев модели")
        # Warm up the decoder outside the timed runs.
        self._infer(
            audio[: 15 * RATE],
            0,
            replace(settings, batch=1, vad=False),
            settings.language,
            lambda _: None,
            cancel,
        )
        timings = []
        for step, size in enumerate((4, 8, 16), 1):
            if phase:
                phase(f"Автоподбор · тест {step} из 3")
            if cancel.is_set():
                raise Cancelled()
            sample = replace(settings, batch=size)
            try:
                start = perf_counter()
                parts, _ = self._infer(
                    audio[: 90 * RATE],
                    0,
                    sample,
                    settings.language,
                    lambda _: None,
                    cancel,
                    calibration=True,
                )
                if parts:
                    timings.append((perf_counter() - start, size))
            except RuntimeError as exc:
                if not is_oom(exc):
                    raise
                self.release()
                self.load(settings)
                break
        if not timings:
            return settings
        best = min(timings)[1]
        try:
            target.write_text(str(best))
        except OSError:
            import logging

            logging.warning("Could not cache batch calibration", exc_info=True)
        return replace(settings, batch=best)

    def run(
        self,
        path,
        settings,
        progress,
        cancel,
        retry=True,
        partial=None,
        checkpoint=None,
        resume=None,
        phase=None,
    ):
        from contextlib import ExitStack
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from src.core import TEMP

        with ExitStack() as stack:
            pcm = None
            if settings.diarize and settings.speaker_count != 1:
                folder = stack.enter_context(TemporaryDirectory(dir=TEMP))
                pcm = stack.enter_context((Path(folder) / "speech.pcm").open("wb"))
            return self._run(
                path, settings, progress, cancel, retry, partial, checkpoint, resume, pcm, phase
            )

    def _run(self, path, settings, progress, cancel, retry, partial, checkpoint, resume, pcm, phase):
        from src.audio import Peaks, anchor

        if cancel.is_set():
            raise Cancelled()
        resume = resume or {}
        if resume.get("batch"):
            settings = replace(settings, batch=resume["batch"])
        loaded = False
        segments = resume.get("segments", []).copy()
        language = resume.get("language", settings.language)
        boundary = resume.get("duration", 0)
        window_end = resume.get("window_end")
        rms = None
        tuned = False
        duration = 0
        # Speaker clustering needs the complete PCM. Only skip audio when it is not needed.
        seek = pcm is None and boundary >= 4 and resume.get("anchor")
        if phase:
            phase("Подготовка аудио")
        chunks = windows(path, cancel, resume=resume) if seek else windows(path, cancel)
        for offset, audio, total in chunks:
            if duration == 0:
                skipped = offset > 0
                if skipped:
                    boundary = 0
            chunk_start = offset
            duration = offset + len(audio) / RATE

            if checkpoint and not skipped:
                if rms is None:
                    rms = Peaks(total or duration)
                rms.add(audio)
            original = audio
            if boundary:
                if duration <= boundary + 0.5 / RATE:
                    if pcm is not None:
                        pcm.write(audio)
                    progress(duration, max(duration, total))
                    if abs(duration - boundary) < 0.5 / RATE:
                        boundary = 0
                    continue
                if (
                    window_end is None
                    or abs(window_end - duration) > 0.5 / RATE
                    or not offset < boundary < duration
                ):
                    raise RuntimeError("Изменились границы аудио. Запустите обработку заново.")
                audio = audio[round((boundary - offset) * RATE) :]
                offset, boundary = boundary, 0
            if not loaded:
                if phase:
                    phase(f"Загрузка модели {settings.model}")
                self.load(settings)
                loaded = True
            if not tuned:
                if settings.calibrate and settings.device.startswith("cuda") and not resume.get("batch"):
                    settings = self.tune(audio, settings, cancel, phase)
                tuned = True
                if phase:
                    phase("Распознавание речи")

            def tick(done):
                progress(done, max(duration, total))

            saved_at = monotonic()
            committed = len(segments)
            restart_at = offset

            def receive(segment):
                if partial:
                    partial(segment)
                pending.append(segment)
                if monotonic() - saved_at >= 45:
                    save_pending()

            def save_pending():
                nonlocal saved_at, committed, restart_at
                if not pending or not checkpoint:
                    return
                end = pending[-1]["end"]
                if not restart_at < end <= duration:
                    return
                checkpoint(
                    dict(
                        segments=segments + pending,
                        duration=end,
                        window_end=duration,
                        anchor=anchor(original, chunk_start, end),
                        language=language,
                        batch=settings.batch,
                    )
                )
                restart_at = end
                committed = len(segments) + len(pending)
                saved_at = monotonic()

            tick(offset)
            while True:
                pending = []
                if cancel.is_set():
                    raise Cancelled()
                try:
                    parts, detected = self._infer(
                        audio,
                        offset,
                        settings,
                        language,
                        tick,
                        cancel,
                        receive if checkpoint else partial,
                    )
                    break
                except Cancelled:
                    save_pending()
                    raise
                except (RuntimeError, MemoryError) as exc:
                    if not is_oom(exc):
                        raise
                    # Preserve completed phrases even before the first 45-second timer.
                    save_pending()
                    if not retry or settings.batch <= 1 or isinstance(exc, MemoryError):
                        raise
                # Drop traceback references before releasing CUDA buffers.
                if committed > len(segments):
                    segments.extend(pending[: committed - len(segments)])
                    audio = audio[round((restart_at - offset) * RATE) :]
                    offset = restart_at
                    if not len(audio):
                        parts, detected = [], language
                        break
                settings = replace(settings, batch=settings.batch // 2)
                if partial:
                    partial(None)
                self.release()
                self.load(settings)
            segments.extend(parts)
            if parts:
                language = detected
            if checkpoint:
                checkpoint(
                    dict(
                        segments=segments,
                        duration=duration,
                        language=language,
                        batch=settings.batch,
                        anchor=anchor(original, chunk_start, duration),
                    )
                )
            if pcm is not None:
                pcm.write(original)
            tick(duration)
        if boundary:
            raise RuntimeError("Исходная запись стала короче")
        if rms is not None:
            from src.audio import fingerprint

            rms.cache(fingerprint(path))
        if cancel.is_set():
            raise Cancelled()
        if segments and settings.diarize:
            from src.diarization import assign

            if phase:
                phase("Разделение по спикерам")
            if pcm is not None:
                pcm.close()
            assign(
                path,
                segments,
                cancel,
                prepared=pcm.name if pcm is not None else None,
                speaker_count=settings.speaker_count,
            )
        progress(duration, duration)
        return dict(segments=segments, duration=duration, language=language, batch=settings.batch)
