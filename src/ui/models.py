"""Model catalogue and background transfers shared by the first-run wizard."""

from datetime import datetime
from pathlib import Path
from threading import Event
from time import monotonic, time

from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QTableWidgetItem,
    QWidget,
)

from src import models as catalog
from src.core import Cancelled, model_root, set_model_root, vad_ready
from src.models import catalog as remote

from .widgets import button, column, label, row, table


def title(name):
    return "Диаризация" if name == "speaker" else name


def extra_vad(name):
    return "  +  1,2 МБ Silero VAD" if name != "speaker" and not vad_ready() else ""


def directory_field():
    edit = QLineEdit(str(model_root()))
    edit.setReadOnly(True)
    edit.setAccessibleName("Папка моделей")
    edit.setToolTip(edit.text())
    return edit


def choose_directory(parent, edit):
    path = QFileDialog.getExistingDirectory(parent, "Выберите папку с каталогами моделей", edit.text())
    if not path:
        return False
    try:
        set_model_root(Path(path))
    except (OSError, ValueError) as exc:
        QMessageBox.warning(parent, "Папка недоступна", str(exc))
        return False
    edit.setText(str(model_root()))
    edit.setToolTip(edit.text())
    return True


class CatalogCheck(QThread):
    def __init__(self, parent):
        super().__init__(parent)
        self.cancel = Event()
        self.result = None
        self.error = ""

    def run(self):
        try:
            self.result = remote.refresh(self.cancel)
        except Cancelled:
            self.cancel.set()
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__


class Transfer(QThread):
    update = Signal(int, str)
    phase = Signal(str)

    def __init__(self, parent, name, operation, target=None):
        super().__init__(parent)
        self.name = name
        self.operation = operation
        self.target = target
        self.cancel = Event()
        self.error = ""
        self.last = None
        self.previous = 0

    def report(self, done, total):
        now = monotonic()
        if self.last is not None and now - self.last < 0.15 and done != total:
            return
        speed = ""
        if (
            self.last is not None
            and now > self.last
            and done > self.previous
            and self.operation not in ("verify", "rollback")
        ):
            speed = f"  ·  {(done - self.previous) / (now - self.last) / 1e6:.1f} МБ/с"
        self.last = now
        self.previous = done
        self.update.emit(
            int(1000 * done / total),
            f"{title(self.name)}  ·  {done / 1e6:.1f} из {total / 1e6:.1f} МБ{speed}",
        )

    def run(self):
        try:
            if self.operation == "verify":
                catalog.verify(self.name, self.report, self.cancel)
            elif self.operation == "rollback":
                catalog.download(self.name, self.report, self.cancel, rollback=True)
            elif self.target:
                catalog.download(self.name, self.report, self.cancel, target=self.target)
            else:
                catalog.download(self.name, self.report, self.cancel)
            if self.operation == "setup" and not self.cancel.is_set():
                from src.core import Settings
                from src.transcription import Engine

                self.phase.emit("Проверяем загрузку модели на GPU…")
                engine = Engine()
                try:
                    engine.load(Settings(model=self.name))
                finally:
                    engine.release()
        except Cancelled:
            self.cancel.set()
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__


class ModelsPage(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.shell = parent
        self.job = None
        self.failed = set()
        self.latest, self.checked_at = remote.cached()
        self.check_job = None
        self.stopping = False
        self.names = list(catalog.MODELS)
        layout = column(self, spacing=8)
        self.path = directory_field()
        self.browse = button("Изменить…", self.choose)
        layout.addLayout(row(label("Общая папка", "muted"), self.path, self.browse))
        self.auto = QCheckBox("Проверять раз в сутки")
        self.auto.setToolTip(
            "Поиск новых моделей и обновлений на Hugging Face. Веса скачиваются с подтверждением."
        )
        self.auto.setChecked(self.shell.prefs.value("catalog/daily", False, type=bool))
        self.auto.toggled.connect(self.toggle_auto)
        self.sync = button("Обновить каталог", self.synchronize)
        self.sync_note = label("", "small")
        self.check_status()
        layout.addLayout(row(self.sync, self.auto, None, self.sync_note))
        self.timer = QTimer(self, interval=600000)
        self.timer.timeout.connect(self.daily)
        self.timer.start()
        QTimer.singleShot(0, self.daily)
        self.grid = table(["Модель", "Качество", "Скорость", "VRAM", "Загрузка", "Статус"], 0)
        self.grid.setRowCount(len(self.names))
        self.grid.verticalHeader().setDefaultSectionSize(36)
        self.grid.setMinimumHeight(230)
        self.grid.currentCellChanged.connect(self.details)
        layout.addWidget(self.grid, 1)
        self.info = label("", "section")
        self.source = label("", "small")
        self.source.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.source.setWordWrap(True)
        self.note = label("", "muted")
        self.note.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.hide()
        self.destination = directory_field()
        self.destination.setAccessibleName("Папка выбранной модели")
        self.pick_folder = button("Выбрать папку…", self.change_location)
        self.reset_folder = button("Использовать общую", lambda: self.change_location(reset=True))
        self.pick_folder.setToolTip(
            "Выберите папку для этой модели. Уже загруженные файлы останутся на месте."
        )
        layout.addWidget(self.info)
        layout.addWidget(self.source)
        layout.addLayout(
            row(label("Папка модели", "muted"), self.destination, self.pick_folder, self.reset_folder)
        )
        for widget in (self.bar, self.note):
            layout.addWidget(widget)
        self.get = button("Скачать", lambda: self.start("download"), "primary")
        self.check = button("Проверить", lambda: self.start("verify"))
        self.delete = button("Удалить…", self.remove)
        self.use = button("Выбрать", lambda: self.shell.select_model(self.selected()), "primary")
        self.stop = button("Отменить", self.cancel)
        self.rollback = button("Вернуть версию…", lambda: self.start("rollback"))
        layout.addLayout(
            row(self.delete, self.check, self.rollback, None, self.stop, self.get, self.use)
        )
        self.grid.selectRow(self.names.index("large-v3"))
        self.refresh()

    def check_status(self):
        if self.checked_at:
            stamp = datetime.fromtimestamp(self.checked_at).strftime("%d.%m.%Y %H:%M")
            self.sync_note.setText(f"Каталог проверен {stamp}")
        else:
            self.sync_note.setText("Встроенный каталог · без подключения")

    def toggle_auto(self, enabled):
        self.shell.prefs.setValue("catalog/daily", enabled)
        if enabled:
            self.daily()
        elif self.check_job:
            self.check_job.cancel.set()

    def daily(self):
        if self.stopping or not self.auto.isChecked():
            return
        latest = max(self.checked_at, self.shell.prefs.value("catalog/attempt", 0, type=int))
        if time() - latest >= 86400:
            self.synchronize()

    def synchronize(self):
        if self.stopping or self.check_job or self.busy():
            return
        self.shell.prefs.setValue("catalog/attempt", int(time()))
        self.sync.setEnabled(False)
        self.sync_note.setText("Проверяем Hugging Face…")
        self.check_job = CatalogCheck(self)
        self.check_job.finished.connect(self.checked)
        self.check_job.start()

    def checked(self):
        job, self.check_job = self.check_job, None
        job.deleteLater()
        if self.stopping:
            return
        self.sync.setEnabled(not self.busy())
        if job.error:
            self.sync_note.setText("Проверка не удалась · сохранён локальный каталог")
            self.sync_note.setToolTip(job.error)
        else:
            if job.result:
                self.latest, self.checked_at = job.result
                catalog.register_discovered()
                self.names = list(catalog.MODELS)
                self.grid.setRowCount(len(self.names))
                for name in self.names:
                    if name != "speaker" and self.shell.model.findText(name) < 0:
                        self.shell.model.addItem(name)
            self.check_status()
            self.sync_note.setToolTip("")
            self.refresh()

    def update_for(self, name):
        spec = self.latest.get(name)
        return spec if spec and spec["revision"] != catalog.revisions(name)[0]["revision"] else None

    def download_size(self, name):
        if name == "speaker":
            return catalog.byte_size(name)
        spec = self.update_for(name) or catalog.revisions(name)[0]
        return sum(v[0] for v in spec["files"].values())

    def selected(self):
        return self.names[max(0, self.grid.currentRow())]

    def busy(self):
        return self.job is not None

    def refresh(self):
        self.path.setText(str(model_root()))
        self.path.setToolTip(self.path.text())
        for i, name in enumerate(self.names):
            _, quality, speed, memory = catalog.DETAILS[name]
            state = (
                "Установлена"
                if catalog.installed(name)
                else ("Не завершено" if catalog.present(name) else "Нет на диске")
            )
            if self.update_for(name) and catalog.installed(name):
                state = "Есть обновление"
            if self.job and name == self.job.name:
                state = "Проверка…" if self.job.operation == "verify" else "Загрузка…"
            size = self.download_size(name)
            for j, text in enumerate(
                [title(name), quality, speed, memory, catalog.size_text(size), state]
            ):
                item = QTableWidgetItem(text)
                item.setToolTip(f"{size:,} байт" if j == 4 else text)
                self.grid.setItem(i, j, item)
        self.details()

    def details(self, *_):
        name = self.selected()
        dest = catalog.location(name)
        self.destination.setText(str(dest))
        self.destination.setToolTip(str(catalog.folder(name)))
        self.reset_folder.setVisible(dest != model_root() / name)
        target = self.update_for(name)
        previous = None
        self.info.setText(catalog.DETAILS[name][0] + extra_vad(name))
        if name == "speaker":
            source = "GitHub · k2-fsa/sherpa-onnx · Pyannote 3.0 + TitaNet Small · ONNX"
        else:
            spec, previous = catalog.revisions(name)
            source = f"Hugging Face · {spec['repo']} · {spec['license']} · {spec['revision']}"
            if target:
                source += f" → {target['revision'][:10]}"
        self.source.setText(source)
        ready = catalog.installed(name)
        idle = not self.busy() and not getattr(self.shell, "active", None)
        for control in (
            self.get,
            self.check,
            self.use,
            self.delete,
            self.browse,
            self.rollback,
            self.pick_folder,
            self.reset_folder,
        ):
            control.setEnabled(bool(idle))
        self.sync.setEnabled(not self.check_job and not self.busy())
        self.rollback.setVisible(bool(previous) and not self.busy())
        self.get.setVisible((not ready or bool(target)) and not self.busy())
        self.get.setText(
            "Обновить"
            if target and ready
            else "Повторить"
            if name in self.failed
            else "Продолжить"
            if catalog.present(name)
            else "Скачать"
        )
        self.use.setVisible(ready and name != "speaker" and not self.busy())
        self.check.setVisible(ready and not self.busy())
        self.delete.setVisible(catalog.present(name) and not self.busy())
        self.stop.setVisible(self.busy())
        self.grid.setEnabled(not self.busy())
        if not self.busy():
            self.note.setText(
                "Качество, скорость и VRAM ориентировочны. Фактические показатели доступны в разделе «Тест скорости»."
            )

    def change_location(self, *, reset=False):
        name = self.selected()
        parent = None
        if not reset:
            selected = QFileDialog.getExistingDirectory(
                self, f"Выберите папку для «{title(name)}»", str(catalog.location(name).parent)
            )
            if not selected:
                return
            parent = Path(selected)
            if parent.name.casefold() == name.casefold():
                parent = parent.parent
        old = catalog.location(name)
        try:
            catalog.set_location(name, parent)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Папка недоступна", str(exc))
            return
        self.shell.worker.jobs.put(("release", ()))
        self.failed.discard(name)
        self.refresh()
        if old != catalog.location(name) and old.exists():
            self.note.setText(
                f"Прежние файлы остались в {old}. Чтобы снова использовать их, выберите эту папку."
            )

    def choose(self):
        if choose_directory(self, self.path):
            self.shell.worker.jobs.put(("release", ()))
            self.failed.clear()
            self.refresh()

    def remove(self):
        name = self.selected()
        answer = QMessageBox.question(
            self,
            "Удалить модель?",
            f"Удалить все версии «{title(name)}» из папки\n{catalog.location(name)}?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer == QMessageBox.Yes:
            self.shell.worker.jobs.put(("release", ()))
            try:
                catalog.remove(name)
                self.failed.discard(name)
            except OSError as exc:
                QMessageBox.warning(self, "Удаление не завершено", str(exc))
            self.refresh()

    def start(self, operation):
        if self.busy() or getattr(self.shell, "active", None):
            return
        name = self.selected()
        target = self.update_for(name) if operation == "download" else None
        if operation == "download":
            size = catalog.size_text(self.download_size(name))
            detail = (
                f"Версия {target['revision']}\nПредыдущая копия сохранится."
                if target
                else "Уже проверенные файлы сохранятся."
            )
            answer = QMessageBox.question(
                self,
                "Загрузка модели",
                f"Скачать «{title(name)}» ({size}{extra_vad(name)})?\n{catalog.location(name)}\n{detail}",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return
        if operation == "rollback":
            previous = catalog.revisions(name)[1]
            if (
                not previous
                or QMessageBox.question(
                    self,
                    "Локальная копия",
                    f"Вернуть «{name}» к версии {previous['revision']}?",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                != QMessageBox.Yes
            ):
                return
        if target or operation == "rollback":
            self.shell.worker.jobs.put(("release", ()))
        self.job = Transfer(self, name, operation, target)
        self.job.update.connect(self.progress)
        self.job.finished.connect(self.finished)
        self.bar.setValue(0)
        self.bar.show()
        self.stop.setEnabled(True)
        self.note.setText("Проверяем локальные файлы…")
        self.refresh()
        self.job.start()

    def progress(self, value, text):
        self.bar.setValue(value)
        self.note.setText(text)

    def cancel(self):
        if self.job:
            self.stop.setEnabled(False)
            self.job.cancel.set()
            self.note.setText("Отмена…")

    def finished(self):
        job, self.job = self.job, None
        job.deleteLater()
        self.bar.hide()
        self.refresh()
        if job.cancel.is_set():
            self.note.setText("Операция отменена.")
        elif job.error:
            self.failed.add(job.name)
            self.details()
            self.note.setText("Ошибка · " + job.error[:200])
            self.note.setToolTip(job.error)
        else:
            self.failed.discard(job.name)
            self.note.setText(f"{title(job.name)} · целостность подтверждена.")

    def shutdown(self):
        self.stopping = True
        self.timer.stop()
        if self.check_job:
            self.check_job.cancel.set()
            self.check_job.wait()
        if self.job:
            self.cancel()
            self.job.wait()


def install_selected(names, *, setup=True):
    """Second phase of Online Setup. Use the same verified resumable transfers as the UI."""
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QDialog, QProgressDialog

    from src.core import SETTINGS_DIR

    if not names or any(name not in catalog.MODELS for name in names):
        return 2
    for name in dict.fromkeys(names):
        dialog = QProgressDialog(title(name), "Отмена", 0, 1000)
        dialog.setWindowTitle("LocalWhisper · Установка моделей")
        dialog.setMinimumWidth(440)
        dialog.setAutoClose(False)
        dialog.setAutoReset(False)
        transfer = Transfer(dialog, name, "download")
        transfer.update.connect(
            lambda value, text, ui=dialog: (ui.setLabelText(text), ui.setValue(value))
        )
        dialog.canceled.connect(transfer.cancel.set)
        transfer.finished.connect(dialog.accept)
        transfer.start()
        if dialog.exec() != QDialog.Accepted:
            transfer.cancel.set()
        transfer.wait()
        if not setup and transfer.cancel.is_set():
            return 1
        if transfer.error or transfer.cancel.is_set():
            QMessageBox.warning(
                None,
                "LocalWhisper",
                (transfer.error or "Загрузка отменена.") + "\nПродолжите загрузку в разделе «Модели».",
            )
            return 1
    chosen = next((name for name in names if name != "speaker"), None)
    if chosen and setup:
        prefs = QSettings(str(SETTINGS_DIR / "ui.ini"), QSettings.IniFormat)
        prefs.setValue("model", chosen)
        prefs.setValue("setup/done", True)
        prefs.sync()
    return 0
