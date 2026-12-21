from collections import defaultdict
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QLineEdit,
    QMessageBox,
    QTableWidgetItem,
    QToolTip,
    QWidget,
)

from .widgets import MEDIA, button, column, combo, label, row, table


class Graph(QWidget):
    def __init__(self, axis):
        super().__init__()
        self.axis = axis
        self.setMinimumHeight(162)
        self.setMouseTracking(True)
        self.points = []
        self.rows = []

    def mouseMoveEvent(self, event):
        for pt, text in self.points:
            if (event.position() - pt).manhattanLength() < 10:
                QToolTip.showText(event.globalPosition().toPoint(), text, self)
                return
        QToolTip.hideText()

    def paintEvent(self, event):
        self.points.clear()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        ink = self.palette().text().color()
        p.setPen(ink)
        batch = self.axis == "batch"
        p.drawText(0, 15, "Ускорение ×  /  " + ("Батч" if batch else "Видеопамять, МиБ"))
        rows = [r for r in self.rows if r.get(self.axis) and r.get("speed") and not r.get("error")]
        if not rows:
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
                prev = pt
                self.points.append(
                    (pt, f"{model} · {compute} · beam {beam} · batch {r['batch']} · {r['speed']:.2f}×")
                )
        p.end()


class Benchmark(QWidget):
    def __init__(self, launch, cancel, apply):
        super().__init__()
        self.launch = launch
        layout = column(self)
        self.media = QLineEdit(placeholderText="Один файл для всех конфигураций")
        self.ref = QLineEdit(placeholderText="Эталон в UTF-8 для WER и CER (необязательно)")
        layout.addLayout(row(self.media, button("Запись…", lambda: self.choose(self.media, MEDIA))))
        layout.addLayout(row(self.ref, button("Текст…", lambda: self.choose(self.ref, "Текст (*.txt)"))))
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
        self.note = label("Потребуются обе модели large-v3 и large-v3-turbo.", "muted")
        self.note.setWordWrap(True)
        layout.addLayout(row(self.start, self.stop, self.note, None, self.folder))
        self.rows = []
        self.charts = [Graph("batch"), Graph("peak_mb")]
        layout.addLayout(row(*self.charts))
        layout.addWidget(
            label(
                "Зелёный — large-v3     Синий — turbo     Пунктир — INT8_FLOAT16     Сплошная — FP16",
                "small",
            )
        )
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
        self.table.horizontalHeader().setMinimumSectionSize(54)
        self.table.setMinimumHeight(130)
        self.table.horizontalHeader().setSectionResizeMode(
            0, self.table.horizontalHeader().ResizeMode.ResizeToContents
        )
        layout.addWidget(self.table, 1)
        self.result = label("", "accent")
        self.result.setWordWrap(True)
        self.apply = button("Применить", lambda: apply(self.best))
        self.apply.hide()
        layout.addLayout(row(self.result, self.apply))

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
            item = QTableWidgetItem(text)
            item.setToolTip(text)
            self.table.setItem(i, j, item)
        self.table.scrollToBottom()
        for graph in self.charts:
            graph.rows = self.rows
            graph.update()

    def set_controls(self, enabled):
        for widget in (self.media, self.ref, self.language, self.vad, self.words):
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
