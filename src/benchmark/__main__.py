import argparse
import sys
from pathlib import Path
from threading import Event

from . import run


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(description="LocalWhisper · CUDA benchmark")
    parser.add_argument("media", type=Path)
    parser.add_argument("--reference", type=Path, help="Эталонный TXT в UTF-8")
    parser.add_argument("--warmup", type=Path, help="Короткая запись для прогрева")
    parser.add_argument("--language", choices=["ru", "en", "auto"], default="ru")
    parser.add_argument("--no-vad", action="store_true")
    parser.add_argument("--words", action="store_true")
    args = parser.parse_args()
    for item in (args.media, args.reference, args.warmup):
        if item and not item.is_file():
            parser.error(f"Отсутствует файл {item}")

    def progress(n, total, row):
        outcome = row["error"] or f"{row['speed']:.2f}x · {row['peak_mb']} MiB"
        print(
            f"{n}/{total} {row['model']} {row['compute']} "
            f"beam={row['beam']} batch={row['batch']} {outcome}",
            flush=True,
        )

    reference = args.reference.read_text(encoding="utf-8-sig") if args.reference else ""
    report = run(
        str(args.media.resolve()),
        reference,
        progress,
        Event(),
        language=None if args.language == "auto" else args.language,
        vad=not args.no_vad,
        words=args.words,
        warmup=str(args.warmup.resolve()) if args.warmup else None,
    )
    print(report["directory"], report["recommendation"], sep="\n")
    return 0 if any(not r["error"] and r["segments"] for r in report["rows"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
