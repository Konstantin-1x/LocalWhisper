"""LocalWhisper desktop shell."""
from pathlib import Path
from time import monotonic

from PySide6.QtCore import Qt, QSettings, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QMainWindow, QFrame, QWidget, QApplication, QStackedWidget, QScrollArea,
    QFileDialog, QMessageBox, QListWidget, QProgressBar, QTableWidgetItem,
    QCheckBox, QAbstractItemView,
)

from src.core import DATA, Settings
from src import gpu, models
from src.storage import History
from .benchmark import Benchmark
from .editor import Editor
from .worker import Worker
from .widgets import (
    MEDIA, EXTENSIONS, DropArea, button, clock, column, combo, field, label,
    mark, row, table, theme, nav_icon, Number,
)

PAGES = ["Расшифровка", "Очередь задач", "История", "Модели", "Тестирование", "Настройки", "Редактор"]
PRESETS = [
    ("Максимальное качество", "large-v3", "float16", 8, 5),
    ("Баланс", "large-v3-turbo", "float16", 8, 5),
    ("Максимальная скорость", "large-v3-turbo", "int8_float16", 8, 1),
]


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        QApplication.setStyle("Fusion")
        self.setWindowTitle("LocalWhisper")
        self.setWindowIcon(mark())
        self.resize(1140, 790)
        self.setMinimumSize(910, 580)
        self.history = History()
        self.prefs = QSettings(str(DATA / "ui.ini"), QSettings.IniFormat)
        self.worker = Worker(self.history)
        self.worker.progress.connect(self.on_progress)
        self.worker.done.connect(self.on_done)
        self.active = None
        self.closing = False
        self.pending = []
        self.selected = []
        self.last_path = None
        self.last_key = None
        self.records = []
        self.canvas = QWidget(objectName="canvas")
        self.setCentralWidget(self.canvas)
        root = row()
        root.setSpacing(0)
        root.setContentsMargins(0, 0, 0, 0)
        self.canvas.setLayout(root)
        sidebar = QFrame(objectName="sidebar")
        sidebar.setFixedWidth(212)
        side = column(sidebar, 15, 5)
        logo = label("")
        logo.setPixmap(self.windowIcon().pixmap(34, 34))
        side.addSpacing(9)
        side.addLayout(row(logo, label("LocalWhisper", "brand"), None))
        side.addSpacing(28)
        self.nav = []
        for i, title in enumerate(PAGES):
            if i == 3:
                side.addSpacing(18)
            b = button(title, lambda checked=False, n=i: self.show_page(n), "nav")
            b.setCheckable(True)
            self.nav.append(b)
            side.addWidget(b)
        self.nav[-1].hide()
        side.addStretch()
        self.gpu_name = label("", "section")
        self.gpu_name.setWordWrap(True)
        self.gpu_info = label("", "muted")
        side.addWidget(self.gpu_name)
        side.addWidget(self.gpu_info)
        side.addSpacing(12)
        side.addWidget(label("●  Локальная обработка", "accent"))
        root.addWidget(sidebar)
        panel = column(margins=26, spacing=17)
        root.addLayout(panel, 1)
        self.title = label("", "title")
        self.busy = button("", self.show_active, "link")
        self.busy.hide()
        heading = QWidget()
        header = row(self.title, None, self.busy)
        header.setContentsMargins(0, 0, 0, 0)
        heading.setLayout(header)
        heading.setFixedHeight(40)
        panel.addWidget(heading)
        self.stack = QStackedWidget()
        panel.addWidget(self.stack)
        self.bench = Benchmark(self.start_bench, self.cancel, self.apply_result)
        self.editor = Editor(self.history)
        for page in [self.home(), self.queue_page(), self.history_page(), self.model_page(),
                     self.bench, self.settings_page(), self.editor]:
            scroller = QScrollArea()
            scroller.setWidgetResizable(True)
            scroller.setWidget(page)
            self.stack.addWidget(scroller)
        self.show_page(0)
        self.timer = QTimer(self, interval=750)
        self.timer.timeout.connect(self.tick)
        self.tick()
        self.timer.start()
        self.worker.start()

    def show_page(self, i):
        if self.stack.currentIndex() == 6 and not self.editor.save():
            return
        if i == 2:
            self.refresh_history()
        elif i == 3:
            self.refresh_models()
        self.title.setText(PAGES[i] if i != 4 else "Тестирование производительности")
        self.stack.setCurrentIndex(i)
        for n, b in enumerate(self.nav):
            b.setChecked(n == i)

    def show_active(self):
        self.show_page({"download": 3, "benchmark": 4}.get(self.active, 1))

    def home(self):
        page = QWidget()
        layout = column(page, spacing=13)
        self.drop = DropArea()
        self.drop.files.connect(self.add_files)
        self.drop.browse.connect(self.choose)
        layout.addWidget(self.drop, 1)
        self.files_box = QWidget()
        files = column(self.files_box, spacing=5)
        self.count = label("", "section")
        files.addLayout(row(self.count, None, button("Убрать выбранные", self.remove_files, "link"),
                            button("Очистить", lambda: self.set_files([]), "link")))
        self.files = QListWidget()
        self.files.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.files.setFixedHeight(78)
        files.addWidget(self.files)
        layout.addWidget(self.files_box)
        self.files_box.hide()
        self.preset = combo([p[0] for p in PRESETS] + ["Вручную"])
        self.model = combo([key for key in models.MODELS if key != "speaker"])
        self.lang = combo([("Русский", "ru"), ("Английский", "en"), ("Автоопределение", None)])
        layout.addLayout(row(field("Режим", self.preset), field("Модель", self.model), field("Язык", self.lang)))
        self.more = button("+  Расширенные настройки", self.toggle_options, "link")
        self.diarize = QCheckBox("Разделить по спикерам")
        self.diarize.setToolTip("Нужны install.ps1 -Diarization и модель для разделения речи.")
        layout.addLayout(row(self.more, None, self.diarize))
        self.advanced = QWidget()
        options = column(self.advanced)
        self.compute = combo([("FP16", "float16"), ("INT8_FLOAT16", "int8_float16")])
        self.batch = combo([1, 2, 4, 8, 16, 32])
        self.beam = Number(minimum=1, maximum=20)
        options.addLayout(row(field("Вычисления", self.compute), field("Батч", self.batch), field("Beam size", self.beam)))
        self.vad = QCheckBox("Фильтровать тишину (VAD)")
        self.vad.setChecked(True)
        self.words = QCheckBox("Метки слов")
        options.addLayout(row(self.vad, self.words, None))
        self.advanced.hide()
        layout.addWidget(self.advanced)
        self.preset.activated.connect(self.apply_preset)
        for control in (self.model, self.compute, self.batch):
            control.activated.connect(self.manual)
        self.beam.valueChanged.connect(self.manual)
        self.apply_preset(0)
        self.state = label("Выберите запись для расшифровки", "section")
        self.state.setWordWrap(True)
        self.percent = label("0 %", "accent")
        self.percent.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.percent.setFixedWidth(58)
        layout.addSpacing(4)
        layout.addLayout(row(self.state, self.percent))
        self.bar = QProgressBar(textVisible=False)
        self.bar.setValue(0)
        layout.addWidget(self.bar)
        self.metrics = label("Прошло  —             Осталось  —             Скорость  —", "muted")
        layout.addWidget(self.metrics)
        self.repeat = button("Повторить", self.retry)
        self.repeat.setEnabled(False)
        self.stop = button("Отменить", self.cancel)
        self.stop.setEnabled(False)
        self.start = button("Расшифровать", self.enqueue, "primary")
        self.start.setEnabled(False)
        self.open_last = button("Открыть результат", self.open_result, "link")
        self.open_last.hide()
        layout.addLayout(row(self.open_last, None, self.repeat, self.stop, self.start))
        return page

    def toggle_options(self):
        expanded = self.advanced.isHidden()
        self.advanced.setVisible(expanded)
        self.more.setText(("−" if expanded else "+") + "  Расширенные настройки")

    def manual(self, *_):
        self.preset.setCurrentIndex(len(PRESETS))

    def apply_preset(self, index):
        if index < len(PRESETS):
            _, model, compute, batch, beam = PRESETS[index]
            self.model.setCurrentText(model)
            self.compute.setCurrentIndex(self.compute.findData(compute))
            self.batch.setCurrentIndex(self.batch.findData(batch))
            self.beam.setValue(beam)
            self.preset.setCurrentIndex(index)

    def choose(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Выберите записи", "", MEDIA)
        self.add_files(paths)

    def add_files(self, paths):
        good = [p for p in paths if Path(p).suffix.lower()[1:] in EXTENSIONS and Path(p).is_file()]
        self.set_files(list(dict.fromkeys(self.selected + good)))
        if len(good) != len(paths):
            QMessageBox.warning(self, "Выбор файлов", "Некоторые записи недоступны или их формат не поддерживается.")

    def set_files(self, paths):
        self.selected = paths
        self.files.clear()
        self.files.addItems(paths)
        self.count.setText(f"Выбрано файлов  ·  {len(paths)}")
        self.files_box.setVisible(bool(paths))
        self.start.setEnabled(bool(paths))
        if self.active != "transcribe":
            self.state.setText("Готово к запуску" if paths else "Выберите запись для расшифровки")
            self.bar.setValue(0)
            self.percent.setText("0 %")
            self.metrics.setText("Прошло  —             Осталось  —             Скорость  —")

    def remove_files(self):
        remove = {item.text() for item in self.files.selectedItems()}
        self.set_files([p for p in self.selected if p not in remove])

    def retry(self):
        self.enqueue_single(self.last_path)

    def enqueue_single(self, path):
        saved = self.selected
        self.set_files([path])
        self.enqueue()
        self.set_files(saved)

    def enqueue(self):
        settings = Settings(model=self.model.currentText(), language=self.lang.currentData(),
                            compute=self.compute.currentData(), batch=self.batch.currentData(),
                            beam=self.beam.value(), words=self.words.isChecked(),
                            vad=self.vad.isChecked(), diarize=self.diarize.isChecked())
        if not self.ready([settings.model] + (["speaker"] if settings.diarize else [])):
            return
        for path in self.selected:
            i = self.tasks.rowCount()
            self.tasks.insertRow(i)
            for j, text in enumerate([Path(path).name, settings.model, "Ожидание"]):
                item = QTableWidgetItem(text)
                item.setToolTip(path)
                self.tasks.setItem(i, j, item)
            self.pending.append((i, path, settings))
        self.set_files([])
        self.next_job()

    def ready(self, names):
        missing = [m for m in names if not models.installed(m)]
        if missing:
            self.show_page(3)
            QMessageBox.information(self, "Нужны модели", "Сначала скачайте модели: " + ", ".join(missing))
            return False
        return True

    def next_job(self):
        if self.pending and not self.active and not self.closing:
            self.index, self.last_path, settings = self.pending.pop(0)
            self.start_time = monotonic()
            self.elapsed_media = self.total = 0
            self.state.setText(Path(self.last_path).name)
            self.percent.setText("0 %")
            self.bar.setValue(0)
            self.tasks.item(self.index, 2).setText("Подготовка…")
            self.stop.setEnabled(True)
            self.repeat.setEnabled(False)
            self.start.setText("В очередь")
            self.dispatch("transcribe", self.last_path, settings)

    def queue_page(self):
        page = QWidget()
        layout = column(page)
        self.tasks = table(["Файл", "Модель", "Состояние"])
        layout.addWidget(self.tasks)
        self.tasks.cellDoubleClicked.connect(lambda *_: self.queue_result())
        self.cancel_all = button("Отменить всё", self.clear_queue)
        layout.addLayout(row(self.cancel_all, button("Отменить выбранную", self.cancel_selected),
                             None, button("Открыть результат", self.queue_result)))
        return page

    def queue_result(self):
        i = self.tasks.currentRow()
        if i >= 0:
            key = self.tasks.item(i, 2).data(Qt.UserRole)
            if key:
                self.open_result(key=key)

    def clear_queue(self):
        for i, *_ in self.pending:
            self.tasks.item(i, 2).setText("Отменено")
        self.pending.clear()
        if self.active == "transcribe":
            self.cancel()

    def cancel_selected(self):
        i = self.tasks.currentRow()
        if self.active == "transcribe" and i == self.index:
            self.cancel()
        for item in list(self.pending):
            if item[0] == i:
                self.pending.remove(item)
                self.tasks.item(i, 2).setText("Отменено")

    def history_page(self):
        page = QWidget()
        layout = column(page)
        self.log = table(["Файл", "Модель", "Дата"])
        self.log.cellDoubleClicked.connect(lambda *_: self.open_history())
        layout.addWidget(self.log)
        layout.addLayout(row(button("Удалить из истории", self.delete), None,
                             button("Повторить с текущими настройками", self.reprocess),
                             button("Открыть", self.open_history, "primary")))
        return page

    def refresh_history(self):
        self.records = self.history.list()
        self.log.setRowCount(len(self.records))
        for i, rec in enumerate(self.records):
            for j, value in enumerate([Path(rec["path"]).name, rec["model"], rec["created"]]):
                item = QTableWidgetItem(value)
                item.setToolTip(rec["path"])
                self.log.setItem(i, j, item)
        if self.records:
            self.log.selectRow(0)

    def open_result(self, checked=False, key=None):
        try:
            self.editor.open(key or self.last_key)
            self.nav[6].show()
            self.show_page(6)
        except KeyError:
            QMessageBox.information(self, "История", "Эта запись уже удалена.")

    def open_history(self):
        if self.log.currentRow() >= 0:
            self.open_result(key=self.records[self.log.currentRow()]["id"])

    def delete(self):
        if self.log.currentRow() < 0:
            return
        if QMessageBox.question(self, "История", "Удалить расшифровку? Исходный файл останется на диске.") == QMessageBox.Yes:
            key = self.records[self.log.currentRow()]["id"]
            if getattr(self.editor, "key", None) == key:
                self.nav[6].hide()
                self.editor.model = None
            if self.last_key == key:
                self.open_last.hide()
            self.history.delete(key)
            self.refresh_history()

    def reprocess(self):
        if self.log.currentRow() >= 0:
            self.show_page(0)
            self.enqueue_single(self.records[self.log.currentRow()]["path"])

    def model_page(self):
        page = QWidget()
        layout = column(page)
        self.model_table = table(["Модель", "Размер", "На диске", "Действие"])
        self.model_table.setRowCount(len(models.MODELS))
        self.model_table.horizontalHeader().setMinimumSectionSize(130)
        layout.addWidget(self.model_table)
        self.download_note = label("Загрузка по запросу. Для обычной расшифровки достаточно одной модели.", "muted")
        self.download_note.setWordWrap(True)
        self.download_bar = QProgressBar(textVisible=False)
        self.download_bar.setValue(0)
        self.download_cancel = button("Отменить загрузку", self.cancel)
        self.download_cancel.hide()
        layout.addLayout(row(self.download_note, self.download_cancel))
        layout.addWidget(self.download_bar)
        note = label("Разделение спикеров необязательно. Установите дополнительные зависимости через install.ps1 -Diarization. Токен не нужен.", "muted")
        note.setWordWrap(True)
        layout.addWidget(note)
        return page

    def refresh_models(self):
        for i, (name, size) in enumerate(models.MODELS.items()):
            local = models.installed(name)
            for j, value in enumerate(["Разделение спикеров" if name == "speaker" else name,
                                       size, "Установлена" if local else "Нет"]):
                self.model_table.setItem(i, j, QTableWidgetItem(value))
            action = button("Готово" if local else "Скачать", lambda checked=False, n=name: self.download(n))
            action.setEnabled(not local and self.active is None)
            self.model_table.setCellWidget(i, 3, action)

    def download(self, name):
        self.dispatch("download", name)
        self.download_cancel.show()
        self.download_note.setText(f"{name}  ·  Подключение…")
        self.download_bar.setValue(0)
        self.refresh_models()

    def settings_page(self):
        page = QWidget()
        layout = column(page, spacing=16)
        self.color = combo(["Светлая", "Тёмная"])
        self.color.setCurrentIndex(self.prefs.value("dark", 0, type=int))
        self.set_theme(self.color.currentIndex())
        self.color.currentIndexChanged.connect(self.set_theme)
        layout.addLayout(field("Тема интерфейса", self.color))
        self.idle = Number(minimum=1, maximum=120, suffix=" мин")
        self.idle.setValue(self.prefs.value("idle", 5, type=int))
        self.worker.idle_minutes = self.idle.value()
        self.idle.valueChanged.connect(self.set_timeout)
        layout.addLayout(field("Освобождать видеопамять после простоя", self.idle))
        layout.addWidget(button("Выгрузить модель после текущей задачи",
                                lambda: self.worker.jobs.put(("release", ()))),
                         0, Qt.AlignLeft)
        layout.addSpacing(16)
        layout.addWidget(label("Локальное хранилище", "section"))
        path = label(str(DATA), "muted")
        path.setWordWrap(True)
        path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(path)
        layout.addWidget(button("Открыть папку", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(DATA)))),
                         0, Qt.AlignLeft)
        description = label("Расшифровки и пути к записям сохраняются в базе SQLite на этом компьютере. Интернет используется только для загрузки моделей.", "muted")
        description.setWordWrap(True)
        layout.addWidget(description)
        layout.addStretch()
        return page

    def set_timeout(self, minutes):
        self.worker.idle_minutes = minutes
        self.prefs.setValue("idle", minutes)
        if not self.active:
            self.worker.jobs.put(("release", ()))

    def set_theme(self, index):
        theme(bool(index))
        for i, nav in enumerate(self.nav):
            nav.setIcon(nav_icon(i, bool(index)))
        self.prefs.setValue("dark", index)

    def apply_result(self, config):
        self.manual()
        self.model.setCurrentText(config["model"])
        self.compute.setCurrentIndex(self.compute.findData(config["compute"]))
        self.lang.setCurrentIndex(self.lang.findData(config["language"]))
        self.batch.setCurrentIndex(self.batch.findData(config["batch"]))
        self.beam.setValue(config["beam"])
        self.words.setChecked(config["words"])
        self.vad.setChecked(config["vad"])
        self.diarize.setChecked(False)
        self.show_page(0)
        if self.advanced.isHidden():
            self.toggle_options()

    def start_bench(self, path, ref, options):
        if self.active:
            QMessageBox.information(self, "Занято", "Дождитесь завершения текущей задачи.")
            return False
        if not self.ready(["large-v3", "large-v3-turbo"]):
            return False
        self.dispatch("benchmark", path, ref, options)
        return True

    def dispatch(self, kind, *args):
        self.active = kind
        self.busy.setText({"transcribe": "Расшифровка", "download": "Загрузка модели",
                           "benchmark": "Тестирование"}[kind] + "  →")
        self.busy.show()
        self.worker.cancel.clear()
        self.worker.jobs.put((kind, args))
        if self.stack.currentIndex() == 3:
            self.refresh_models()

    def cancel(self):
        if self.active:
            self.busy.setText("Отмена…")
            self.worker.cancel.set()

    def on_progress(self, values):
        if self.active == "benchmark":
            self.bench.append(*values)
            return
        done, total = values
        percent = min(100, int(done*100/total)) if total else 0
        if self.active == "download":
            self.download_note.setText(f"{percent} %  ·  {done/1e6:.1f} из {total/1e6:.1f} МБ")
            self.download_bar.setValue(percent)
        elif self.active == "transcribe":
            self.elapsed_media, self.total = done, total
            self.percent.setText(f"{percent} %")
            self.bar.setValue(percent)
            self.tasks.item(self.index, 2).setText(f"{percent} %")
            if percent == 100:
                self.state.setText("Завершение обработки…")

    def tick(self):
        g = gpu.snapshot()
        self.gpu_name.setText((g["name"] or "GPU недоступен").replace("NVIDIA GeForce ", ""))
        def read(key):
            return str(g[key]) if g[key] is not None else "—"
        self.gpu_info.setText(f"GPU  {read('util')} %     {read('temp')} °C\nПамять  {read('used')} / {read('total')} МиБ")
        if self.active == "transcribe":
            self.update_metrics()

    def update_metrics(self):
        elapsed = max(monotonic()-self.start_time, .001)
        speed = self.elapsed_media/elapsed
        eta = clock((self.total-self.elapsed_media)/speed) if speed else "—"
        self.metrics.setText(f"Прошло  {clock(elapsed)}          Осталось  {eta}          Скорость  {speed:.2f}×")

    def on_done(self, result, error, cancelled):
        kind = self.active
        self.active = None
        self.busy.hide()
        status = "Отменено" if cancelled else "Ошибка" if error else "Готово"
        if kind == "benchmark":
            self.bench.finish(result)
        elif kind == "download":
            self.download_cancel.hide()
            self.download_note.setText(status)
            self.download_bar.setValue(100 if result is None and not cancelled and not error else 0)
        else:
            item = self.tasks.item(self.index, 2)
            self.stop.setEnabled(False)
            self.repeat.setEnabled(True)
            self.start.setText("Расшифровать")
            if result:
                self.last_key, batch, duration = result
                self.elapsed_media = self.total = duration
                self.update_metrics()
                item.setData(Qt.UserRole, self.last_key)
                status += f"  ·  батч {batch}"
                self.open_last.show()
                self.bar.setValue(100)
                self.percent.setText("100 %")
                if self.stack.currentIndex() == 2:
                    self.refresh_history()
            item.setText(status)
            item.setToolTip(error or status)
            self.state.setText(status + "  ·  " + Path(self.last_path).name)
        if self.stack.currentIndex() == 3:
            self.refresh_models()
        if self.closing:
            self.close()
            return
        self.next_job()
        if error and not cancelled:
            box = QMessageBox(QMessageBox.Warning, "Ошибка обработки", error, QMessageBox.Ok, self)
            box.setTextFormat(Qt.PlainText)
            box.setAttribute(Qt.WA_DeleteOnClose)
            box.show()

    def closeEvent(self, event):
        if QApplication.focusWidget():
            QApplication.focusWidget().clearFocus()
        if not self.editor.save():
            event.ignore()
            self.closing = False
            return
        if self.active:
            event.ignore()
            if self.closing:
                return
            if QMessageBox.question(self, "Завершение", "Остановить обработку и выйти?") != QMessageBox.Yes:
                return
            self.closing = True
            self.pending.clear()
            if self.active:
                self.cancel()
                return
            QTimer.singleShot(0, self.close)
            return
        self.timer.stop()
        self.worker.jobs.put(("exit", ()))
        self.worker.wait()
        event.accept()


