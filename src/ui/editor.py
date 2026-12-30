import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QEventLoop, QPointF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QIcon, QKeySequence, QPainter, QPixmap, QPolygonF, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QDialog,
    QFileDialog,
    QInputDialog,
    QLineEdit,
    QListWidget,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QSizePolicy,
    QStackedLayout,
    QStyledItemDelegate,
    QTableView,
    QWidget,
)

from src.exporters import FORMATS, export

from .editor_model import Transcript, seconds, stamp
from .editor_waveform import Waveform
from .widgets import BLUE, INSET, Select, button, clock, column, combo, label, row


def plain_text(segments):
    return "\n".join((s["speaker"] + ": " if s.get("speaker") else "") + s["text"] for s in segments)


class SpeedSelect(Select):
    def showPopup(self):
        super().showPopup()
        view = self.view()
        popup = view.window()
        selected = view.visualRect(self.model().index(self.currentIndex(), 0))
        offset = view.viewport().mapTo(popup, selected.center()).y()
        target = self.mapToGlobal(self.rect().center()).y() - offset
        screen = self.screen().availableGeometry()
        popup.move(popup.x(), max(screen.top(), min(target, screen.bottom() - popup.height() + 1)))


def transport_icon(playing):
    image = QPixmap(48, 48)
    image.fill(Qt.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(Qt.white)
    if playing:
        p.drawRect(9, 6, 11, 36)
        p.drawRect(28, 6, 11, 36)
    else:
        p.drawPolygon(QPolygonF([QPointF(11, 5), QPointF(42, 24), QPointF(11, 43)]))
    p.end()
    return QIcon(image)


class TextDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        if index.model().active == index.row():
            from PySide6.QtGui import QColor

            tint = QColor(BLUE)
            tint.setAlpha(32)
            painter.fillRect(option.rect, tint)
            if index.column() == 0:
                tint.setAlpha(255)
                painter.fillRect(option.rect.left(), option.rect.top(), 3, option.rect.height(), tint)

    def createEditor(self, parent, option, index):
        return QPlainTextEdit(parent)

    def setEditorData(self, editor, index):
        # Background changes from the player must not reset an in-progress edit.
        if not editor.property("loaded"):
            editor.setPlainText(index.data())
            editor.setProperty("loaded", True)

    def setModelData(self, editor, model, index):
        model.setData(index, editor.toPlainText())


class Editor(QWidget):
    browse = Signal()

    def __init__(self, history):
        super().__init__()
        self.history = history
        self.player = self.model = self.key = None
        self.dirty = False
        self.writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="autosave")
        self.job = None
        self.flushing = False
        self.timer = QTimer(self, singleShot=True, interval=350)
        self.timer.timeout.connect(self.autosave)
        self.pages = QStackedLayout(self)
        self.pages.setContentsMargins(0, 0, 0, 0)
        empty, content = QWidget(), QWidget()
        self.pages.addWidget(empty)
        self.pages.addWidget(content)
        info = column(empty)
        info.addStretch()
        info.addWidget(label("Откройте расшифровку", "section"), 0, Qt.AlignCenter)
        info.addWidget(
            label("Выберите готовую запись в истории или обработайте новый файл.", "muted"),
            0,
            Qt.AlignCenter,
        )
        info.addWidget(button("Открыть историю", self.browse.emit, "primary"), 0, Qt.AlignCenter)
        info.addStretch()
        layout = column(content, INSET)
        self.name = label("", "section")
        self.name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.status = label("", "muted")
        self.read_mode = button("Читать", self.toggle_reading)
        self.read_mode.setCheckable(True)
        self.search_toggle = button("Поиск", self.toggle_search)
        self.search_toggle.setToolTip("Поиск и замена (Ctrl+F, Ctrl+H)")
        header = row(self.name, self.status, self.search_toggle, self.read_mode)
        header.setStretch(0, 1)
        layout.addLayout(header)
        self.wave = Waveform()
        self.wave.seek.connect(self.jump)
        layout.addWidget(self.wave)
        layout.addWidget(self.wave.scroll)
        self.play = button("Слушать", self.toggle, "primary")
        self.play.setIcon(transport_icon(False))
        self.play.setToolTip("Воспроизведение или пауза (пробел)")
        self.position = label("", "muted")
        self.speed = SpeedSelect()
        for rate in (0.5, 0.75, 1, 1.25, 1.5, 1.75, 2):
            self.speed.addItem(f"{rate:g}×", rate)
        self.speed.setCurrentIndex(2)
        self.speed.setAccessibleName("Скорость воспроизведения")
        self.speed.currentIndexChanged.connect(self.change_speed)
        self.follow = QCheckBox("Следить за речью")
        self.follow.setChecked(True)
        self.follow.toggled.connect(
            lambda enabled: enabled and self.set_position(self.wave.position, seek=True)
        )
        layout.addLayout(
            row(
                self.play,
                button("−5 с", lambda: self.skip(-5000)),
                button("+5 с", lambda: self.skip(5000)),
                self.position,
                self.speed,
                None,
                self.follow,
                button("−", lambda: self.wave.scale(0.5)),
                button("+", lambda: self.wave.scale(2)),
            )
        )
        self.search = QLineEdit(placeholderText="Найти текст или спикера")
        self.search.setClearButtonEnabled(True)
        self.search.returnPressed.connect(self.find)
        self.search.textChanged.connect(lambda: self.found.clear())
        self.found = label("", "small")
        self.replacement = QLineEdit(placeholderText="Заменить текст на…")
        self.replacement.returnPressed.connect(self.replace_one)
        self.search_panel = QWidget()
        layout.addWidget(self.search_panel)
        self.search_panel.hide()
        self.search_panel.setLayout(
            row(
                self.search,
                self.found,
                button("Далее", self.find),
                self.replacement,
                button("Заменить", self.replace_one),
                button("Заменить всё", self.replace_all),
            )
        )
        self.view = QTableView()
        self.view.setShowGrid(False)
        self.view.verticalHeader().hide()
        self.view.verticalHeader().setDefaultSectionSize(54)
        self.view.horizontalHeader().setStretchLastSection(True)
        self.view.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.view.setSelectionMode(QAbstractItemView.SingleSelection)
        self.view.setItemDelegate(TextDelegate(self.view))
        self.view.clicked.connect(self.click)
        self.view.doubleClicked.connect(lambda index: self.edit_time() if index.column() == 0 else None)
        self.view.viewport().installEventFilter(self)
        self.resize_timer = QTimer(self, interval=60, singleShot=True)
        self.resize_timer.timeout.connect(self.fit_rows)
        self.view.verticalScrollBar().valueChanged.connect(lambda: self.resize_timer.start())
        self.undo = button("Отменить", lambda: self.move_history(False))
        self.redo = button("Повторить", lambda: self.move_history(True))
        self.rename = button("Спикеры", self.speaker_menu)
        self.rename.setToolTip("Переименовать или объединить спикеров во всей записи")
        self.retime = button("Метки", self.edit_time)
        self.join = button("Объединить", self.merge)
        self.join.setToolTip("Объединить со следующей фразой")
        self.divide = button("Разделить", self.split)
        self.search_panel.layout().setContentsMargins(0, 0, 0, 0)
        self.tools = QWidget()
        layout.addWidget(self.tools)
        self.tools.setLayout(
            row(self.undo, self.redo, None, self.rename, self.retime, self.divide, self.join)
        )
        self.tools.layout().setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.view, 1)
        self.reading = QPlainTextEdit(readOnly=True)
        self.reading.hide()
        layout.addWidget(self.reading, 1)
        self.hint = label("Двойной щелчок меняет текст или время.", "small")
        self.hint.setWordWrap(True)
        self.format = combo(FORMATS)
        footer = row(
            self.hint,
            button("Копировать", self.copy),
            self.format,
            button("Экспорт", self.write, "primary"),
        )
        footer.setStretch(0, 1)
        layout.addLayout(footer)
        for key, action in (
            ("Ctrl+F", lambda: self.show_search(False)),
            ("Ctrl+H", lambda: self.show_search(True)),
            ("Ctrl+Shift+C", self.copy),
            ("Ctrl+E", self.write),
        ):
            shortcut = QShortcut(QKeySequence(key), content)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(action)
        for key, action in (
            ("Ctrl+Z", self.undo.click),
            ("Ctrl+Y", self.redo.click),
            ("Space", self.play.click),
        ):
            shortcut = QShortcut(QKeySequence(key), self.view)
            shortcut.setContext(Qt.WidgetShortcut)
            shortcut.activated.connect(action)

    def eventFilter(self, watched, event):
        if event.type() == event.Type.Resize and hasattr(self, "resize_timer"):
            self.resize_timer.start()
        return False

    def fit_rows(self):
        if self.model is None:
            return
        first = max(0, self.view.rowAt(0))
        for i in range(first, min(first + 40, len(self.model.segments))):
            height = max(54, self.view.sizeHintForRow(i) + 6)
            if self.view.rowHeight(i) != height:
                self.view.setRowHeight(i, height)

    def toggle_reading(self, enabled):
        self.hint.setText(
            "Копировать весь текст — Ctrl+Shift+C. Экспорт — Ctrl+E."
            if enabled
            else "Двойной щелчок меняет текст или время."
        )
        self.tools.setVisible(not enabled)
        self.view.setVisible(not enabled)
        self.reading.setVisible(enabled)
        self.read_mode.setText("Редактировать" if enabled else "Читать")
        if enabled:
            self.search_panel.hide()
            self.reading.setPlainText(plain_text(self.model.segments))
            self.reading.setFocus()
        else:
            self.view.setFocus()
            self.resize_timer.start()

    def toggle_search(self):
        if self.search_panel.isHidden():
            self.show_search(False)
        else:
            self.search_panel.hide()
            self.view.setFocus()

    def show_search(self, replace):
        if self.read_mode.isChecked():
            self.read_mode.click()
        self.search_panel.show()
        target = self.replacement if replace else self.search
        target.setFocus()
        target.selectAll()

    def reset(self):
        if self.read_mode.isChecked():
            self.read_mode.click()
        self.reading.clear()
        self.search_panel.hide()
        self.wave.stop()
        self.timer.stop()
        if self.player:
            self.player.stop()
            self.player.setSource(QUrl())
        self.pages.setCurrentIndex(0)
        self.view.setModel(None)
        if self.model:
            self.model.undo.clear()
            self.model.deleteLater()
        self.model = self.key = None
        self.saved_rows = self.saving_rows = []
        self.dirty = False

    def shutdown(self):
        self.wave.stop()
        if self.player:
            self.player.stop()
            self.player.setSource(QUrl())
        self.writer.shutdown(wait=True)
        self.wave.pool.waitForDone()

    def open(self, key):
        if not self.save():
            return False
        rec = self.history.get(key)
        self.reset()
        self.key = key
        self.path = Path(rec["path"])
        result = rec["result"]
        self.duration = round(result["duration"] * 1000)
        self.pending = 0
        self.name.setText(rec.get("title") or self.path.name)
        self.name.setToolTip(str(self.path))
        self.status.setText("Сохранено")
        self.search.clear()
        self.replacement.clear()
        self.model = Transcript(result["segments"])
        self.saved_rows = self.model.segments.copy()
        self.view.setModel(self.model)
        self.view.setColumnWidth(0, max(130, self.fontMetrics().horizontalAdvance("000:00:00.000") + 28))
        self.view.setColumnWidth(1, 115)
        speakers = any(x.get("speaker") for x in self.model.segments)
        self.view.setColumnHidden(1, not speakers)
        self.rename.setVisible(speakers)
        self.model.modified.connect(self.changed)
        self.model.undo.canUndoChanged.connect(self.undo.setEnabled)
        self.model.undo.canRedoChanged.connect(self.redo.setEnabled)
        self.view.selectionModel().currentChanged.connect(self.actions)
        self.resize_timer.start()
        self.play.setEnabled(self.path.is_file())
        self.play.setText("Слушать" if self.play.isEnabled() else "Нет файла")
        self.pages.setCurrentIndex(1)
        self.wave.load(self.path, self.duration)
        self.set_position(0)
        if self.model.segments:
            self.view.setCurrentIndex(self.model.index(0, 2))
        self.actions()
        return True

    def actions(self, *_):
        if self.model is None:
            return
        i = self.view.currentIndex().row()
        self.undo.setEnabled(self.model.undo.canUndo())
        self.redo.setEnabled(self.model.undo.canRedo())
        self.retime.setEnabled(i >= 0)
        self.divide.setEnabled(i >= 0 and len(self.model.segments[i]["text"].strip()) > 1)
        self.join.setEnabled(0 <= i < len(self.model.segments) - 1)

    def move_history(self, forward):
        i = self.view.currentIndex().row()
        stack = self.model.undo
        stack.redo() if forward else stack.undo()
        self.select(min(max(0, i), self.model.rowCount() - 1))

    def select(self, i):
        self.view.setCurrentIndex(self.model.index(i, 2))

    def changed(self):
        self.dirty = True
        self.status.setText("Сохранение…")
        self.timer.start(350)
        self.resize_timer.start()
        self.found.clear()
        self.model.highlight(self.model.at(self.wave.position / 1000))
        self.actions()

    def autosave(self):
        if self.flushing:
            return
        if self.job and not self.job.done():
            self.timer.start(80)
            return
        if self.job and not self.finish_job():
            return
        if self.dirty:
            # Commands replace whole dicts. A shallow list copy is a stable snapshot.
            snapshot = self.model.segments.copy()
            changed = (
                None
                if len(snapshot) != len(self.saved_rows)
                else [i for i, row in enumerate(snapshot) if row is not self.saved_rows[i]]
            )
            self.job = self.writer.submit(self.history.update, self.key, snapshot, changed)
            self.saving_rows = snapshot
            self.dirty = False
            self.timer.start(60)

    def finish_job(self):
        job, self.job = self.job, None
        try:
            if not job.done():
                # Keep painting and processing worker signals while SQLite is busy.
                self.flushing = True
                loop = QEventLoop()
                poll = QTimer(interval=15)
                poll.timeout.connect(lambda: loop.quit() if job.done() else None)
                poll.start()
                try:
                    loop.exec(QEventLoop.ExcludeUserInputEvents)
                finally:
                    poll.stop()
                    self.flushing = False
            job.result()
            self.saved_rows = self.saving_rows
            self.saving_rows = []
        except Exception as e:
            self.dirty = True
            self.status.setText("Не сохранено")
            QMessageBox.warning(self, "Ошибка сохранения", str(e))
            return False
        if not self.dirty:
            self.status.setText("Сохранено")
        return True

    def save(self):
        if self.flushing:
            return False
        self.timer.stop()
        if self.job and not self.finish_job():
            return False
        if self.model is None or not self.dirty:
            return True
        self.autosave()
        self.timer.stop()
        return self.finish_job()

    def speaker_menu(self):
        menu = QMenu(self)
        menu.addAction("Переименовать во всей записи…", self.change_name)
        merge = menu.addAction("Объединить спикеров…", self.merge_speakers)
        merge.setEnabled(len({s.get("speaker") for s in self.model.segments if s.get("speaker")}) > 1)
        review = menu.addAction("Следующая фраза с одновременной речью", self.next_overlap)
        review.setEnabled(any(seg.get("overlaps") for seg in self.model.segments))
        menu.exec(self.rename.mapToGlobal(self.rename.rect().bottomLeft()))
        menu.deleteLater()

    def next_overlap(self):
        rows = self.model.segments
        start = self.view.currentIndex().row() + 1
        for offset in range(len(rows)):
            index = (start + offset) % len(rows)
            if intervals := rows[index].get("overlaps"):
                self.select(index)
                self.jump(round(intervals[0][0] * 1000), from_table=True)
                self.view.scrollTo(self.model.index(index, 2), QAbstractItemView.PositionAtCenter)
                return

    def merge_speakers(self):
        names = list(dict.fromkeys(s["speaker"] for s in self.model.segments if s.get("speaker")))
        if len(names) < 2:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Объединить спикеров")
        dialog.setMinimumWidth(360)
        layout = column(dialog, margins=16)
        keep = combo(names)
        index = self.view.currentIndex().row()
        if index >= 0:
            keep.setCurrentText(self.model.segments[index].get("speaker", ""))
        layout.addWidget(label("Какое имя оставить?"))
        layout.addWidget(keep)
        layout.addWidget(label("Какие голоса принадлежат этому человеку?"))
        choices = QListWidget()
        choices.setSelectionMode(QAbstractItemView.MultiSelection)
        layout.addWidget(choices)
        apply = button("Объединить", dialog.accept, "primary")
        layout.addLayout(row(button("Отмена", dialog.reject), None, apply))

        def refresh():
            choices.clear()
            choices.addItems([name for name in names if name != keep.currentText()])
            apply.setEnabled(False)

        keep.currentTextChanged.connect(refresh)
        choices.itemSelectionChanged.connect(lambda: apply.setEnabled(bool(choices.selectedItems())))
        refresh()
        if dialog.exec() == QDialog.Accepted:
            self.replace_speakers({item.text() for item in choices.selectedItems()}, keep.currentText())
        dialog.deleteLater()

    def replace_speakers(self, sources, target):
        if not target or target in sources:
            return
        merge = any(s.get("speaker") == target for s in self.model.segments)
        changes = {
            i: {"speaker": target}
            for i, s in enumerate(self.model.segments)
            if s.get("speaker") in sources
        }
        if (
            merge
            and QMessageBox.question(
                self,
                "Объединить спикеров",
                f"Перенести реплики ({len(changes)}) к спикеру «{target}» во всей записи? Изменение можно отменить.",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        if changes:
            self.model.patch("Объединение спикеров" if merge else "Переименование", changes)

    def change_name(self):
        names = list(dict.fromkeys(s["speaker"] for s in self.model.segments if s.get("speaker")))
        selected = self.view.currentIndex().row()
        speaker = self.model.segments[selected].get("speaker") if selected >= 0 else ""
        old, ok = QInputDialog.getItem(
            self,
            "Спикеры",
            "Кого переименовать?",
            names,
            names.index(speaker) if speaker in names else 0,
            False,
        )
        if ok:
            new, ok = QInputDialog.getText(self, "Переименовать", "Новое имя", text=old)
            if ok and new.strip():
                self.replace_speakers({old}, new.strip())

    def find(self):
        token = self.search.text().casefold()
        if not token:
            self.search.setFocus()
            return
        hits = [
            i
            for i, s in enumerate(self.model.segments)
            if token in (s.get("speaker", "") + " " + s["text"]).casefold()
        ]
        if not hits:
            self.found.setText("Нет совпадений")
            return
        i = next((n for n in hits if n > self.view.currentIndex().row()), hits[0])
        self.select(i)
        self.found.setText(f"{hits.index(i) + 1} из {len(hits)}")

    def replace_one(self):
        self.replace(False)

    def replace_all(self):
        self.replace(True)

    def replace(self, every):
        token = self.search.text()
        if not token:
            self.search.setFocus()
            return
        pattern = re.compile(re.escape(token), re.IGNORECASE)
        replacement = self.replacement.text()
        count = self.model.rowCount()
        start = max(0, self.view.currentIndex().row())
        changes = {}
        total = 0
        for offset in range(count):
            i = (offset + start) % count
            text, hits = pattern.subn(
                lambda _: replacement, self.model.segments[i]["text"], count=0 if every else 1
            )
            if hits:
                changes[i] = {"text": text}
                total += hits
                if not every:
                    self.select(i)
                    break
        self.model.patch("Замена", changes)
        self.found.setText(f"Заменено {total}")

    def merge(self):
        i = self.view.currentIndex().row()
        a, b = self.model.segments[i : i + 2]
        if a.get("speaker") != b.get("speaker"):
            if (
                QMessageBox.question(
                    self, "Разные спикеры", "Объединить реплики под именем первого спикера?"
                )
                != QMessageBox.Yes
            ):
                return
        self.model.merge(i)
        self.select(i)

    def edit_time(self):
        self.timing_dialog(False)

    def split(self):
        self.timing_dialog(True)

    def timing_dialog(self, split):
        i = self.view.currentIndex().row()
        if i < 0:
            return
        seg = self.model.segments[i]
        dlg = QDialog(self)
        dlg.setWindowTitle("Разделить фразу" if split else "Временные метки")
        dlg.setMinimumWidth(444)
        box = column(dlg, INSET)
        if split:
            midpoint = (seg["start"] + seg["end"]) / 2
            current = self.wave.position / 1000
            split_time = current if seg["start"] < current < seg["end"] else midpoint
            field = QLineEdit(stamp(split_time))
            box.addLayout(row(label("Место разделения"), field))
            box.addWidget(label("Установите курсор между частями фразы.", "muted"))
            text = QPlainTextEdit(seg["text"])
            text.setReadOnly(True)
            text.setTextInteractionFlags(Qt.TextSelectableByKeyboard | Qt.TextSelectableByMouse)
            text.setCursorWidth(2)
            cursor = text.textCursor()
            mid = len(seg["text"]) // 2
            spaces = [m.start() for m in re.finditer(r"\s+", seg["text"])]
            cut = min(spaces, key=lambda n: abs(n - mid)) if spaces else mid
            cursor.setPosition(len(seg["text"][:cut].encode("utf-16-le")) // 2)
            text.setTextCursor(cursor)
            box.addWidget(text)
            preview = label("", "accent")
            preview.setWordWrap(True)

            def show_split():
                cursor = text.textCursor()
                cursor.setPosition(0, cursor.MoveMode.KeepAnchor)
                n = len(cursor.selectedText())
                preview.setText(seg["text"][max(0, n - 24) : n] + "   |   " + seg["text"][n : n + 24])
                return n

            text.cursorPositionChanged.connect(show_split)
            show_split()
        else:
            start, end = QLineEdit(stamp(seg["start"])), QLineEdit(stamp(seg["end"]))
            box.addLayout(row(label("Начало"), start, label("Конец"), end))
        if split:
            box.addWidget(preview)
        error = label("", "error")
        error.setWordWrap(True)
        box.addWidget(error)

        def apply():
            try:
                if split:
                    self.model.split(i, show_split(), seconds(field.text()))
                else:
                    self.model.retime(
                        i, seconds(start.text()), seconds(end.text()), self.duration / 1000
                    )
            except ValueError as exc:
                error.setText(str(exc))
                return
            self.select(i + int(split))
            dlg.accept()

        ok = button("Разделить" if split else "Применить", apply, "primary")
        ok.setDefault(True)
        box.addLayout(row(None, button("Отмена", dlg.reject), ok))
        dlg.exec()

    def click(self, index):
        if index.isValid():
            self.jump(round(1000 * self.model.segments[index.row()]["start"]), from_table=True)
            if index.column() == 0 and self.play.isEnabled():
                self.start_player()
                self.player.play()

    def set_position(self, ms, *, seek=False, from_table=False):
        self.wave.set_position(ms, seek=seek)
        self.position.setText(clock(ms / 1000) + " / " + clock(self.duration / 1000))
        if self.model is None:
            return
        current = self.model.at(ms / 1000)
        changed = current != self.model.active
        self.model.highlight(current)
        if (
            from_table
            or not self.follow.isChecked()
            or self.view.state() == QAbstractItemView.EditingState
        ):
            return
        if seek and current < 0:
            current = self.model.nearest(ms / 1000)
        if current >= 0 and (seek or changed):
            self.select(current)
            if seek:
                self.view.scrollTo(self.model.index(current, 2), QAbstractItemView.PositionAtCenter)

    def skip(self, delta):
        self.jump(self.wave.position + delta)

    def jump(self, ms, *, from_table=False):
        self.pending = max(0, min(self.duration, ms))
        self.set_position(self.pending, seek=True, from_table=from_table)
        if self.player and self.player.isSeekable():
            self.player.setPosition(self.pending)

    def change_speed(self):
        if self.player:
            self.player.setPlaybackRate(self.speed.currentData())

    def start_player(self):
        if not self.player:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

            self.player = QMediaPlayer(self)
            self.output = QAudioOutput(self)
            self.player.setAudioOutput(self.output)
            self.change_speed()
            self.player.positionChanged.connect(self.set_position)
            self.player.seekableChanged.connect(
                lambda ready: ready and self.player.setPosition(self.pending)
            )
            self.player.playbackStateChanged.connect(self.playback_changed)
            self.player.errorOccurred.connect(
                lambda _, msg: QMessageBox.warning(self, "Воспроизведение", msg)
            )
        if self.player.source().isEmpty():
            self.player.setSource(QUrl.fromLocalFile(str(self.path)))

    def playback_changed(self):
        playing = self.player.isPlaying()
        self.play.setText("Пауза" if playing else "Слушать")
        self.play.setIcon(transport_icon(playing))

    def toggle(self):
        self.start_player()
        self.player.pause() if self.player.isPlaying() else self.player.play()

    def hideEvent(self, event):
        if self.player:
            self.player.pause()
        super().hideEvent(event)

    def copy(self):
        QApplication.clipboard().setText(plain_text(self.model.segments))

    def write(self):
        fmt = self.format.currentText()
        ext = FORMATS[fmt]
        path, _ = QFileDialog.getSaveFileName(
            self, "Экспорт", str(self.path.with_suffix("." + ext)), f"{ext.upper()} (*.{ext})"
        )
        if path:
            try:
                export(Path(path), fmt, self.model.segments)
            except Exception as e:
                QMessageBox.warning(self, "Ошибка экспорта", str(e))
