"""Paginate plain transcript text without interpreting markup or loading remote resources."""

import os
from pathlib import Path

from PySide6.QtCore import QFile, QIODevice, QMarginsF, QPointF
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QPageSize,
    QPainter,
    QPdfWriter,
    QTextLayout,
    QTextOption,
)
from PySide6.QtWidgets import QApplication


def write_pdf(path, segments, timestamp):
    # Normal exports run inside the GUI. Standalone scripts also need a font database.
    app = QApplication.instance() or QApplication([])
    if app and not QFontDatabase.families():
        fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
        for name in ("segoeui.ttf", "seguisb.ttf"):
            QFontDatabase.addApplicationFont(str(fonts / name))
    if not QFontDatabase.families():
        raise RuntimeError("Недоступны системные шрифты")
    output = QFile(str(path))
    if not output.open(QIODevice.WriteOnly):
        raise OSError(output.errorString())
    try:
        doc = QPdfWriter(output)
        doc.setCreator("LocalWhisper")
        doc.setTitle("Расшифровка")
        doc.setResolution(144)
        doc.setPageSize(QPageSize(QPageSize.A4))
        doc.setPageMargins(QMarginsF(18, 16, 18, 16))
        painter = QPainter()
        if not painter.begin(doc):
            raise OSError("Не удалось начать запись PDF")
        try:
            _pages(doc, painter, segments, timestamp)
        finally:
            painter.end()
        if not output.flush() or output.error() != QFile.NoError:
            raise OSError(output.errorString())
    finally:
        output.close()


def _pages(doc, painter, segments, timestamp):
    width, height = doc.width(), doc.height()
    muted, ink = QColor("#48617a"), QColor("#182b40")
    body = QFont("Segoe UI", 11)
    small = QFont("Segoe UI", 9)
    heading = QFont("Segoe UI", 16, QFont.DemiBold)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
    page = 0

    def header():
        nonlocal page
        if page and not doc.newPage():
            raise OSError("Не удалось добавить страницу PDF")
        page += 1
        painter.setPen(ink)
        painter.setFont(heading)
        painter.drawText(0, 34, "Расшифровка")
        painter.setFont(small)
        painter.setPen(muted)
        painter.drawText(width - 136, 32, "LocalWhisper")
        painter.drawText(0, height - 8, f"Страница {page}")
        painter.setPen(QColor("#c9d6e0"))
        painter.drawLine(0, 56, width, 56)
        return 82

    y = header()
    left = 128
    for segment in segments:
        stamp = timestamp(round(segment["start"] * 1000))
        speaker = segment.get("speaker")
        text = (f"{speaker}: " if speaker else "") + segment["text"].strip()
        layout = QTextLayout("\u2028".join(text.splitlines()), body, doc)
        layout.setTextOption(option)
        layout.beginLayout()
        while (line := layout.createLine()).isValid():
            line.setLineWidth(width - left)
        layout.endLayout()
        for i in range(layout.lineCount()):
            line = layout.lineAt(i)
            if y + line.height() > height - 54:
                y = header()
            if i == 0:
                painter.setFont(small)
                painter.setPen(muted)
                painter.drawText(QPointF(0, y + line.ascent()), stamp)
            painter.setPen(ink)
            line.draw(painter, QPointF(left, y))
            y += line.height() + 4
        y += 15
