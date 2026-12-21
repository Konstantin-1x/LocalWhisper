"""GPU-only recognizer. Owned by one worker at a time."""

import gc
from dataclasses import replace

from src.audio import RATE, windows
from src.core import Cancelled, Settings
from src.models import folder, installed


def is_oom(error):
    return any(
        token in str(error).lower()
        for token in ("out of memory", "out_of_memory", "alloc_failed", "cudaerrormemoryallocation")
    )


class Engine:
    def __init__(self):
        self.key = self.model = None

    def release(self):
        if self.model is not None:
            self.model = self.key = None
            gc.collect()

    def load(self, settings: Settings):
        key = folder(settings.model), settings.compute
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
        if not ct.get_cuda_device_count() or settings.compute not in ct.get_supported_compute_types(
            "cuda", 0
        ):
            raise RuntimeError(f"CUDA 0 не поддерживает {settings.compute}. Проверьте драйвер NVIDIA.")
        model = WhisperModel(
            str(folder(settings.model)),
            device="cuda",
            device_index=0,
            compute_type=settings.compute,
            local_files_only=True,
        )
        if model.model.device != "cuda" or model.model.compute_type != settings.compute:
            raise RuntimeError("CTranslate2 изменил устройство или точность")
        self.key, self.model = key, model

    def _infer(self, audio, offset, settings, language, progress, cancel, partial=None):
        from faster_whisper import BatchedInferencePipeline

        pipeline = BatchedInferencePipeline(model=self.model)
        duration = len(audio) / RATE
        clips = None
        if not settings.vad:
            clips = [
                dict(start=i / RATE, end=min(duration, i / RATE + 29))
                for i in range(0, len(audio), 29 * RATE)
            ]
        stream, info = pipeline.transcribe(
            audio,
            language=language,
            batch_size=settings.batch,
            beam_size=settings.beam,
            word_timestamps=settings.words or settings.diarize,
            vad_filter=settings.vad,
            clip_timestamps=clips,
            without_timestamps=False,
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
                if partial:
                    partial(output[-1].copy())
            progress(offset + min(duration, s.end))
        return output, info.language

    def run(self, path, settings, progress, cancel, retry=True, partial=None):
        if cancel.is_set():
            raise Cancelled()
        self.load(settings)
        segments = []
        language = settings.language
        duration = 0
        for offset, audio, total in windows(path, cancel):
            duration = offset + len(audio) / RATE

            def tick(done):
                progress(done, max(duration, total))

            tick(offset)
            while True:
                if cancel.is_set():
                    raise Cancelled()
                try:
                    parts, detected = self._infer(
                        audio, offset, settings, language, tick, cancel, partial
                    )
                    break
                except RuntimeError as exc:
                    if not retry or settings.batch <= 1 or not is_oom(exc):
                        raise
                # Drop traceback references before releasing CUDA buffers.
                settings = replace(settings, batch=settings.batch // 2)
                if partial:
                    partial(None)
                self.release()
                self.load(settings)
            segments.extend(parts)
            if parts:
                language = detected
            tick(duration)
        if cancel.is_set():
            raise Cancelled()
        if segments and settings.diarize:
            from src.diarization import assign

            assign(path, segments, cancel, audio=audio if offset == 0 else None)
        progress(duration, duration)
        return dict(segments=segments, duration=duration, language=language, batch=settings.batch)
