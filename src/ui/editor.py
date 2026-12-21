from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl, QAbstractTableModel
from html import escape
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QInputDialog, QLineEdit, QMessageBox, QSlider,
    QTableView, QWidget, QAbstractItemView, QStyledItemDelegate,
    QPlainTextEdit,
)

from src.exporters import export, FORMATS
from .widgets import button, clock, column, combo, label, row


class Transcript(QAbstractTableModel):
    """One editable record per phrase. Keep source word offsets intact."""
    def __init__(self, segments):
        super().__init__()
        self.segments = segments

    def rowCount(self, parent=None):
        return 0 if parent and parent.isValid() else len(self.segments)

    def columnCount(self, parent=None):
        return 3

    def headerData(self, section, orientation, role):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return ("Время", "Спикер", "Текст")[section]

    def data(self, index, role):
        if not index.isValid():
            return
        seg = self.segments[index.row()]
        if role in (Qt.DisplayRole, Qt.EditRole):
            if index.column() == 0:
                return clock(seg["start"])
            return seg.get("speaker" if index.column() == 1 else "text", "")
        if role == Qt.ToolTipRole:
            if index.column() == 2:
                return "<qt>" + escape(seg["text"]) + "</qt>"
            if index.column() == 0:
                lines = ["Перейти к началу фразы"]
                if seg.get("words"):
                    lines.append("Исходные метки слов")
                    for word in seg["words"]:
                        stamp = int(round(word["start"] * 1000))
                        lines.append(f"{clock(stamp//1000)}.{stamp%1000:03}   {word['word'].strip()}")
                return "\n".join(lines)

    def flags(self, index):
        flags = super().flags(index)
        return flags | Qt.ItemIsEditable if index.column() == 2 else flags

    def setData(self, index, value, role=Qt.EditRole):
        if role != Qt.EditRole or index.column() != 2:
            return False
        self.segments[index.row()]["text"] = value
        self.dataChanged.emit(index, index)
        return True


class TextDelegate(QStyledItemDelegate):
    def createEditor(self, parent, option, index):
        return QPlainTextEdit(parent)

    def setEditorData(self, editor, index):
        editor.setPlainText(index.data())

    def setModelData(self, editor, model, index):
        model.setData(index, editor.toPlainText())


class Editor(QWidget):
    def __init__(self, history):
        super().__init__()
        self.history = history
        self.player = None
        self.model = None
        self.dirty = False
        self.timer = QTimer(self, singleShot=True, interval=400)
        self.timer.timeout.connect(self.save)
        layout = column(self)
        self.name = label("", "section")
        self.name.setWordWrap(True)
        self.status = label("", "muted")
        layout.addLayout(row(self.name, None, self.status))
        self.play = button("Слушать", self.toggle)
        self.seek = QSlider(Qt.Horizontal)
        self.seek.setRange(0, 0)
        self.seek.sliderMoved.connect(self.jump)
        self.seek.sliderReleased.connect(lambda: self.jump(self.seek.value()))
        self.seek.actionTriggered.connect(lambda _: self.jump(self.seek.sliderPosition()))
        self.position = label("", "muted")
        layout.addLayout(row(self.play, self.seek, self.position))
        self.search = QLineEdit(placeholderText="Найти в тексте или по имени")
        self.search.returnPressed.connect(self.find)
        self.search.textChanged.connect(lambda: self.found.clear())
        self.found = label("", "small")
        self.rename = button("Переименовать спикера", self.change_name)
        layout.addLayout(row(self.search, self.found, button("Найти далее", self.find), self.rename))
        self.view = QTableView()
        self.view.setShowGrid(False)
        self.view.verticalHeader().hide()
        self.view.verticalHeader().setDefaultSectionSize(68)
        self.view.horizontalHeader().setStretchLastSection(True)
        self.view.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.view.setSelectionMode(QAbstractItemView.SingleSelection)
        self.view.setItemDelegateForColumn(2, TextDelegate(self.view))
        self.view.clicked.connect(self.click)
        self.view.viewport().installEventFilter(self)
        self.resize_timer = QTimer(self, interval=60, singleShot=True)
        self.resize_timer.timeout.connect(self.fit_rows)
        self.view.verticalScrollBar().valueChanged.connect(lambda: self.resize_timer.start())
        layout.addWidget(self.view, 1)
        self.hint = label("", "muted")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        self.format = combo(FORMATS)
        layout.addLayout(row(button("Скопировать текст", self.copy), None, self.format,
                             button("Экспортировать", self.write, "primary")))

    def eventFilter(self, watched, event):
        if event.type() == event.Type.Resize and hasattr(self, "resize_timer"):
            self.resize_timer.start()
        return False

    def fit_rows(self):
        # Only measure visible rows, even in multi-hour recordings.
        if self.model is None:
            return
        first = max(0, self.view.rowAt(0))
        for i in range(first, min(first+30, len(self.model.segments))):
            height = max(66, self.view.sizeHintForRow(i) + 14)
            if self.view.rowHeight(i) != height:
                self.view.setRowHeight(i, height)

    def open(self, key):
        if not self.save():
            return
        rec = self.history.get(key)
        self.key = key
        self.path = Path(rec["path"])
        result = rec["result"]
        self.name.setText(self.path.name)
        self.name.setToolTip(str(self.path))
        self.status.setText("Сохранено")
        self.search.clear()
        self.model = Transcript(result["segments"])
        self.view.setModel(self.model)
        self.view.setColumnWidth(0, 95)
        self.view.setColumnWidth(1, 115)
        speakers = any(x.get("speaker") for x in self.model.segments)
        self.hint.setText("Двойной щелчок — правка текста. Нажмите на время для перехода."
                          + (" Наведите на время, чтобы увидеть метки слов."
                             if any(x.get("words") for x in self.model.segments) else ""))
        self.view.setColumnHidden(1, not speakers)
        self.rename.setVisible(speakers)
        self.model.dataChanged.connect(self.changed)
        self.resize_timer.start()
        self.duration = int(result["duration"] * 1000)
        self.seek.setRange(0, self.duration)
        self.pending = 0
        if self.player:
            self.player.stop()
            self.player.setSource(QUrl())
        self.play.setEnabled(self.path.is_file())
        self.play.setText("Слушать" if self.play.isEnabled() else "Файл недоступен")
        self.set_position(0)

    def changed(self, *_):
        self.dirty = True
        self.status.setText("Сохранение…")
        self.timer.start()
        self.resize_timer.start()

    def save(self):
        if self.model is None or not self.dirty:
            return True
        self.timer.stop()
        try:
            self.history.update(self.key, self.model.segments)
            self.dirty = False
            self.status.setText("Сохранено")
            return True
        except Exception as e:
            self.status.setText("Не сохранено")
            QMessageBox.warning(self, "Ошибка сохранения", str(e))
            return False

    def change_name(self):
        names = list(dict.fromkeys(s["speaker"] for s in self.model.segments if s.get("speaker")))
        selected = self.view.currentIndex().row()
        speaker = self.model.segments[selected].get("speaker") if selected >= 0 else ""
        old, ok = QInputDialog.getItem(self, "Спикеры", "Кого переименовать?", names,
                                       names.index(speaker) if speaker in names else 0, False)
        if ok:
            new, ok = QInputDialog.getText(self, "Переименовать", "Новое имя", text=old)
            if ok and new.strip():
                for s in self.model.segments:
                    if s.get("speaker") == old:
                        s["speaker"] = new.strip()
                self.model.dataChanged.emit(self.model.index(0, 1), self.model.index(len(self.model.segments)-1, 1))

    def find(self):
        token = self.search.text().strip().casefold()
        if not token:
            return
        hits = [i for i, s in enumerate(self.model.segments)
                if token in (s.get("speaker", "") + " " + s["text"]).casefold()]
        if not hits:
            self.found.setText("Нет совпадений")
            return
        i = next((n for n in hits if n > self.view.currentIndex().row()), hits[0])
        self.view.setCurrentIndex(self.model.index(i, 2))
        self.found.setText(f"{hits.index(i)+1} из {len(hits)}")

    def click(self, index):
        if index.column() == 0 and self.play.isEnabled():
            self.jump(int(1000*self.model.segments[index.row()]["start"]))
            self.start_player()
            self.player.play()

    def set_position(self, ms):
        if not self.seek.isSliderDown():
            self.seek.setValue(ms)
        self.position.setText(clock(ms/1000) + " / " + clock(self.duration/1000))

    def jump(self, ms):
        self.pending = ms
        self.set_position(ms)
        if self.player and self.player.isSeekable():
            self.player.setPosition(ms)

    def start_player(self):
        if not self.player:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
            self.player = QMediaPlayer(self)
            self.output = QAudioOutput(self)
            self.player.setAudioOutput(self.output)
            self.player.positionChanged.connect(self.set_position)
            self.player.seekableChanged.connect(lambda ready: ready and self.player.setPosition(self.pending))
            self.player.playbackStateChanged.connect(
                lambda state: self.play.setText("Пауза" if self.player.isPlaying() else "Слушать"))
            self.player.errorOccurred.connect(lambda _, msg: QMessageBox.warning(self, "Воспроизведение", msg))
        if self.player.source().isEmpty():
            self.player.setSource(QUrl.fromLocalFile(str(self.path)))

    def toggle(self):
        self.start_player()
        self.player.pause() if self.player.isPlaying() else self.player.play()

    def hideEvent(self, event):
        if self.player:
            self.player.pause()
        super().hideEvent(event)

    def copy(self):
        QApplication.clipboard().setText("\n".join(
            (s["speaker"] + ": " if s.get("speaker") else "") + s["text"] for s in self.model.segments))

    def write(self):
        fmt = self.format.currentText()
        ext = FORMATS[fmt]
        path, _ = QFileDialog.getSaveFileName(self, "Экспорт", str(self.path.with_suffix("." + ext)),
                                              f"{ext.upper()} (*.{ext})")
        if path:
            try:
                export(Path(path), fmt, self.model.segments)
            except Exception as e:
                QMessageBox.warning(self, "Ошибка экспорта", str(e))

