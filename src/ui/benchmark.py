import json
from collections import defaultdict
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QHeaderView,
    QLineEdit,
    QMessageBox,
    QTableWidgetItem,
    QToolTip,
    QWidget,
)

from src.core import DATA

from .widgets import MEDIA, button, column, combo, label, row, table


class ResultsHeader(QHeaderView):
    """Preserve room for model names and metrics, including with a vertical scrollbar."""

    widths = (111, 91, 51, 53, 65, 64, 57, 58, 62, 62, 60, 60, 96)

    def __init__(self, parent):
        super().__init__(Qt.Horizontal, parent)
        self.setMinimumSectionSize(40)
        self.setSectionResizeMode(QHeaderView.Fixed)
        self.setDefaultAlignment(Qt.AlignCenter)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    def fit(self):
        visible = [i for i in range(self.count()) if not self.isSectionHidden(i)]
        minimum = sum(self.widths[i] for i in visible)
        if not minimum:
            return
        width = max(minimum, self.viewport().width())
        edge = total = 0
        for i in visible:
            total += self.widths[i]
            right = round(width * total / minimum)
            self.resizeSection(i, right - edge)
            edge = right


class Graph(QWidget):
    picked = Signal(int)

    def __init__(self, axis):
        super().__init__()
        self.axis = axis
        self.setMinimumHeight(162)
        self.setMouseTracking(True)
        self.points = []
        self.rows = []
        self.selected = None
        self.indices = []

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.points:
            distances = [(event.position() - pt).manhattanLength() for pt, _ in self.points]
            if min(distances) < 11:
                self.picked.emit(self.indices[distances.index(min(distances))])
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        for pt, text in self.points:
            if (event.position() - pt).manhattanLength() < 10:
                QToolTip.showText(event.globalPosition().toPoint(), text, self)
                return
        QToolTip.hideText()

    def paintEvent(self, event):
        self.points.clear()
        self.indices.clear()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        ink = self.palette().text().color()
        p.setPen(ink)
        batch = self.axis == "batch"
        font = p.font()
        font.setBold(True)
        p.setFont(font)
        p.drawText(0, 15, "Ускорение ×  /  " + ("Размер батча" if batch else "Видеопамять, МиБ"))
        font.setBold(False)
        p.setFont(font)
        rows = [r for r in self.rows if r.get(self.axis) and r.get("speed") and not r.get("error")]
        if not rows:
            p.setPen(self.palette().mid().color())
            for i in range(4):
                y = 32 + i * (self.height() - 55) // 3
                p.drawLine(0, y, self.width(), y)
            p.setPen(self.palette().placeholderText().color())
            if batch:
                for i, n in enumerate((1, 2, 4, 8, 16, 32)):
                    p.drawText(
                        QRectF(i * (self.width() - 32) / 5, self.height() - 19, 32, 18),
                        Qt.AlignCenter,
                        str(n),
                    )
            p.drawText(self.rect(), Qt.AlignCenter, "Нет измерений")
            p.end()
            return
        w, h = self.width() - 76, self.height() - 57
        y_max = max(r["speed"] for r in rows)
        x_max = max(r[self.axis] for r in rows)
        for i in range(3):
            y = 30 + h * (1 - i / 2)
            p.setPen(ink)
            p.drawText(
                QRectF(0, y - 12, 41, 24), Qt.AlignVCenter | Qt.AlignRight, f"{i * y_max / 2:.1f}"
            )
            p.setPen(self.palette().mid().color())
            p.drawLine(47, int(y), w + 47, int(y))
        sizes = (1, 2, 4, 8, 16, 32)

        def x(value):
            return 47 + w * (sizes.index(value) / 5 if batch else value / x_max)

        p.setPen(ink)
        for n in sizes if batch else [0, x_max / 2, x_max]:
            p.drawText(QRectF(x(n) - 30, h + 32, 60, 24), Qt.AlignCenter, f"{n:.0f}")
        groups = defaultdict(list)
        focus = None
        for r in rows:
            groups[r["model"], r["compute"], r["beam"]].append(r)
        for (model, compute, beam), items in groups.items():
            color = QColor("#3996ee" if "turbo" in model else "#13a68d")
            p.setPen(QPen(color, 1.7, Qt.DotLine if "int8" in compute else Qt.SolidLine))
            prev = None
            for r in sorted(items, key=lambda a: a["batch"]):
                pt = QPointF(x(r[self.axis]), 30 + h * (1 - r["speed"] / y_max))
                if prev and batch:
                    p.drawLine(prev, pt)
                p.setBrush(color)
                p.drawEllipse(pt, 3, 3)
                self.indices.append(self.rows.index(r))
                if r is self.selected:
                    focus = pt
                prev = pt
                self.points.append(
                    (pt, f"{model} · {compute} · beam {beam} · batch {r['batch']} · {r['speed']:.2f}×")
                )
        if focus is not None:
            p.setPen(QPen(ink, 2))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(focus, 6, 6)
        p.end()


class Benchmark(QWidget):
    def __init__(self, launch, cancel, apply):
        super().__init__()
        self.launch = launch
        layout = column(self)
        self.media = QLineEdit(placeholderText="Один файл для всех конфигураций")
        self.ref = QLineEdit(placeholderText="Эталон в UTF-8 для WER и CER (необязательно)")
        self.browse_media = button("Запись…", lambda: self.choose(self.media, MEDIA))
        self.browse_ref = button("Эталон…", lambda: self.choose(self.ref, "Текст (*.txt)"))
        for b in (self.browse_media, self.browse_ref):
            b.setFixedWidth(100)
        layout.addLayout(row(self.media, self.browse_media))
        layout.addLayout(row(self.ref, self.browse_ref))
        self.language = combo([("Русский", "ru"), ("Английский", "en"), ("Автоопределение", None)])
        self.vad = QCheckBox("Фильтр тишины")
        self.vad.setChecked(True)
        self.words = QCheckBox("Метки слов")
        layout.addLayout(row(self.language, self.vad, self.words, None))
        self.start = button("Начать тест", self.run, "primary")
        self.stop = button("Остановить", cancel)
        self.stop.setEnabled(False)
        self.folder = button(
            "CSV и JSON ↗", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self.directory))
        )
        self.folder.hide()
        self.note = label("48 замеров  ·  large-v3 и large-v3-turbo", "muted")
        self.note.setWordWrap(True)
        self.load_report = button("Открыть отчёт…", self.load)
        actions = row(self.start, self.stop, self.note, self.load_report, self.folder)
        actions.setStretch(2, 1)
        layout.addLayout(actions)
        self.rows = []
        self.charts = [Graph("batch"), Graph("peak_mb")]
        layout.addLayout(row(*self.charts))
        legend = row()
        for name, color in (("large-v3", "#13a68d"), ("large-v3-turbo", "#3996ee")):
            swatch = QWidget()
            swatch.setFixedSize(12, 4)
            swatch.setStyleSheet(f"background:{color};border-radius:2px;")
            legend.addWidget(swatch)
            legend.addWidget(label(name, "small"))
            legend.addSpacing(12)
        legend.addStretch()
        legend.addWidget(label("Сплошная линия — FP16     Пунктир — INT8/FP16", "small"))
        layout.addLayout(legend)
        self.table = table(
            [
                "Модель",
                "Тип",
                "Батч",
                "Beam",
                "×",
                "RTF",
                "Сек.",
                "МиБ",
                "GPU %",
                "Пик %",
                "WER %",
                "CER %",
                "Ошибка",
            ]
        )
        self.header = ResultsHeader(self.table)
        self.table.setHorizontalHeader(self.header)
        self.table.setColumnHidden(12, True)
        self.table.setStyleSheet(
            "QHeaderView::section {padding: 8px 3px;} QTableView::item {padding: 3px 4px;}"
        )
        self.header.fit()
        for i, hint in enumerate(
            (
                "Модель Whisper",
                "Точность вычислений",
                "Размер батча",
                "Ширина поиска",
                "Ускорение относительно реального времени",
                "Время обработки / длительность записи",
                "Секунды обработки",
                "Пиковая видеопамять, МиБ",
                "Средняя загрузка GPU",
                "Пиковая загрузка GPU",
                "Ошибки слов, %",
                "Ошибки символов, %",
                "Причина ошибки",
            )
        ):
            self.table.horizontalHeaderItem(i).setToolTip(hint)
        self.table.setMinimumHeight(130)
        self.table.currentCellChanged.connect(self.highlight)
        for chart in self.charts:
            chart.picked.connect(self.table.selectRow)
        layout.addWidget(self.table, 1)
        self.result = label("", "accent")
        self.result.setWordWrap(True)
        self.apply = button("Применить", lambda: apply(self.best))
        self.apply.hide()
        bottom = row(self.result, self.apply)
        bottom.setStretch(0, 1)
        layout.addLayout(bottom)

    def highlight(self, index, *_):
        for chart in self.charts:
            chart.selected = self.rows[index] if 0 <= index < len(self.rows) else None
            chart.update()

    def load(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Открыть результаты Benchmark", str(DATA / "benchmarks"), "JSON (*.json)"
        )
        if path:
            try:
                self.restore_report(Path(path))
            except (
                OSError,
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
                OverflowError,
                RecursionError,
            ) as exc:
                QMessageBox.warning(self, "Не удалось прочитать отчёт", str(exc))

    def restore_report(self, path):
        from math import isfinite

        from src.benchmark import BATCHES, COMPUTE, MODELS, recommendation

        if path.stat().st_size > 2_000_000:
            raise ValueError("Слишком большой отчёт")
        rows = json.loads(path.read_text("utf-8-sig"))["rows"]
        if not isinstance(rows, list) or not 0 < len(rows) <= 48:
            raise ValueError("Ожидался отчёт LocalWhisper")
        for r in rows:
            if (
                r["model"] not in MODELS
                or r["compute"] not in COMPUTE
                or r["batch"] not in BATCHES
                or r["beam"] not in (1, 5)
                or r["language"] not in (None, "en", "ru")
                or not all(isinstance(r[k], bool) for k in ("vad", "words"))
                or not isinstance(r["error"], str)
                or (r["wer"] is None) != (r["cer"] is None)
                or not all(
                    r[k] is None or (isinstance(r[k], (int, float)) and isfinite(r[k]) and r[k] >= 0)
                    for k in (
                        "speed",
                        "peak_mb",
                        "wer",
                        "cer",
                        "segments",
                        "seconds",
                        "rtf",
                        "avg_gpu",
                        "peak_gpu",
                    )
                )
            ):
                raise ValueError("Некорректные параметры измерения")
        summary = recommendation(rows)
        self.rows.clear()
        self.table.setRowCount(0)
        self.table.setColumnHidden(12, True)
        for n, r in enumerate(rows, 1):
            self.append(n, len(rows), r)
        self.finish(dict(rows=rows, directory=path.parent, recommendation=summary))
        self.note.setText(f"Открыто измерений: {len(rows)}")
        self.table.scrollToTop()
        self.header.fit()

    def choose(self, widget, filt):
        path, _ = QFileDialog.getOpenFileName(self, "Выберите файл", "", filt)
        if path:
            widget.setText(path)

    def run(self):
        try:
            if not Path(self.media.text()).is_file():
                raise ValueError("Выберите существующую запись.")
            ref = Path(self.ref.text()).read_text(encoding="utf-8-sig") if self.ref.text() else ""
            options = dict(
                language=self.language.currentData(),
                vad=self.vad.isChecked(),
                words=self.words.isChecked(),
            )
            if self.launch(self.media.text(), ref, options):
                self.rows.clear()
                self.table.setRowCount(0)
                self.table.setColumnHidden(12, True)
                self.header.fit()
                self.result.clear()
                self.folder.hide()
                self.apply.hide()
                self.set_controls(False)
                self.note.setText("Подготовка моделей…")
                self.start.setEnabled(False)
                self.stop.setEnabled(True)
                for graph in self.charts:
                    graph.update()
        except Exception as e:
            QMessageBox.warning(self, "Не удалось начать тест", str(e))

    def append(self, done, total, data):
        self.note.setText(f"Измерения  {done} / {total}")
        self.rows.append(data)
        i = self.table.rowCount()
        self.table.insertRow(i)
        if data.get("error") and self.table.isColumnHidden(12):
            self.table.setColumnHidden(12, False)
            self.header.fit()
        for j, key in enumerate(
            "model compute batch beam speed rtf seconds peak_mb avg_gpu peak_gpu wer cer error".split()
        ):
            v = data.get(key)
            text = (
                f"{v:.4f}"
                if key == "rtf" and v is not None
                else f"{v:.2f}"
                if isinstance(v, float)
                else str(v)
                if v is not None
                else "—"
            )
            if key == "compute":
                text = {"float16": "FP16", "int8_float16": "INT8/FP16"}.get(v, text)
            item = QTableWidgetItem(text)
            item.setTextAlignment(Qt.AlignCenter)
            item.setToolTip(text)
            self.table.setItem(i, j, item)
        self.table.scrollToBottom()
        for graph in self.charts:
            graph.rows = self.rows
            graph.update()

    def set_controls(self, enabled):
        for widget in (
            self.media,
            self.ref,
            self.language,
            self.vad,
            self.words,
            self.browse_media,
            self.browse_ref,
            self.load_report,
        ):
            widget.setEnabled(enabled)

    def finish(self, result):
        self.set_controls(True)
        self.start.setEnabled(True)
        self.stop.setEnabled(False)
        self.note.setText("Тест завершён" if result else "Тест прерван")
        if result:
            from src.benchmark import best

            self.best = best(result["rows"])
            self.apply.setVisible(bool(self.best))
            self.result.setText(result["recommendation"])
            self.directory = str(result["directory"])
            self.folder.show()
