"""Local transcript formats with atomic replacement on successful export."""

import csv
import json
from html import escape
from pathlib import Path
from tempfile import NamedTemporaryFile

FORMATS = {
    "TXT · Чистый текст": "txt",
    "TXT · С временными метками": "txt",
    "SRT": "srt",
    "WebVTT": "vtt",
    "JSON": "json",
    "CSV": "csv",
    "DOCX": "docx",
    "PDF": "pdf",
}


def _timestamp(ms: int, sep: str = "") -> str:
    seconds, milliseconds = divmod(ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    value = f"{hours:02}:{minutes:02}:{seconds:02}"
    return value + (f"{sep}{milliseconds:03}" if sep else "")


def _line(segment: dict) -> str:
    speaker = segment.get("speaker")
    return (f"{speaker}: " if speaker else "") + segment["text"].strip()


def _csv_text(value: str) -> str:
    # Spreadsheet applications must not evaluate speech as a formula.
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value


def _docx(path, segments):
    from docx import Document
    from docx.shared import Pt, RGBColor

    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(11)
    style.paragraph_format.space_after = Pt(7)
    doc.core_properties.title = "Расшифровка"
    doc.core_properties.author = "LocalWhisper"
    doc.add_heading("Расшифровка", level=0)
    for s in segments:
        paragraph = doc.add_paragraph()
        stamp = paragraph.add_run(_timestamp(int(s["start"] * 1000)) + "   ")
        stamp.font.color.rgb = RGBColor.from_string("52657A")
        stamp.font.size = Pt(9)
        if s.get("speaker"):
            paragraph.add_run(s["speaker"] + ": ").bold = True
        paragraph.add_run(s["text"].strip())
    doc.save(path)


def _write(path, format_name, segments):
    ext = FORMATS[format_name]
    if ext == "pdf":
        from .pdf import write_pdf

        write_pdf(path, segments, _timestamp)
        return
    if ext == "docx":
        _docx(path, segments)
        return
    encoding = "utf-8-sig" if ext == "csv" else "utf-8"
    with path.open("w", encoding=encoding, newline="") as out:
        if ext == "json":
            json.dump(segments, out, ensure_ascii=False, indent=2, allow_nan=False)
            return
        if ext == "csv":
            writer = csv.writer(out)
            writer.writerow(["start", "end", "speaker", "text"])
            for s in segments:
                writer.writerow(
                    [s["start"], s["end"], _csv_text(s.get("speaker") or ""), _csv_text(s["text"])]
                )
            return
        if ext == "vtt":
            out.write("WEBVTT\n\n")
        number = 0
        for s in segments:
            if not s["text"].strip():
                continue
            start = max(0, round(s["start"] * 1000))
            end = max(start + 1, round(s["end"] * 1000))
            if ext == "txt":
                if format_name == "TXT · Чистый текст":
                    out.write(s["text"].strip() + "\n")
                else:
                    out.write(f"[{_timestamp(start)}] {_line(s)}\n")
                continue
            number += 1
            sep = "," if ext == "srt" else "."
            if ext == "srt":
                out.write(f"{number}\n")
            out.write(f"{_timestamp(start, sep)} --> {_timestamp(end, sep)}\n")
            line = "\n".join(x.strip() for x in _line(s).splitlines() if x.strip())
            out.write(escape(line, quote=False) + "\n\n")


def export(path: Path, format_name: str, segments: list[dict]):
    path = Path(path)
    with NamedTemporaryFile(dir=path.parent, delete=False) as file:
        temp = Path(file.name)
    try:
        _write(temp, format_name, segments)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
