"""LocalWhisper desktop shell."""

from pathlib import Path
from time import monotonic

from PySide6.QtCore import QSettings, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QFileDialog,
    QFrame,
    QInputDialog,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTableWidgetItem,
    QWidget,
)

from src import gpu
from src import models as catalog
from src.core import DATA, SETTINGS_DIR, VERSION, Settings
from src.exporters import FORMATS
from src.storage import History

from .benchmark import Benchmark
from .editor import Editor, plain_text
from .models import ModelsPage, install_selected
from .widgets import (
    BAR,
    EXTENSIONS,
    FOOTER,
    INSET,
    INSPECTOR,
    MEDIA,
    NAV,
    PANEL_GAP,
    PANEL_PAD,
    RAIL,
    SPACE,
    DropArea,
    Number,
    button,
    clock,
    column,
    combo,
    field,
    label,
    mark,
    nav_icon,
    row,
    table,
    theme,
)
from .worker import Inspector, Worker

PAGES = ["Расшифровка", "Очередь", "История", "Модели", "Тест скорости", "Настройки", "Редактор"]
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
        available = self.screen().availableGeometry()
        self.resize(min(1200, available.width() - 24), min(760, available.height() - 48))
        self.setMinimumSize(550, 300)
        self.history = History()
        self.prefs = QSettings(str(SETTINGS_DIR / "ui.ini"), QSettings.IniFormat)
        self.worker = Worker(self.history)
        self.worker.progress.connect(self.on_progress)
        self.worker.phase.connect(self.on_phase)
        self.worker.partial.connect(self.show_partial)
        self.worker.done.connect(self.on_done)
        self.inspector = Inspector()
        self.search_seq = 0
        self.inspector.history_rows.connect(self.history_results)
        self.inspector.hardware.connect(self.hardware)
        self.inspector.metadata.connect(self.metadata)
        self.inspector.found.connect(self.add_files)
        self.inspector.failed.connect(self.report_problem)
        self.active = None
        self.closing = False
        self.pending = []
        self.selected = []
        self.metadata_cache = {}
        self.last_path = self.last_key = None
        self.records = []
        self.canvas = QWidget(objectName="canvas")
        self.setCentralWidget(self.canvas)
        shell = column(self.canvas, spacing=0)
        header = QFrame(objectName="header")
        header.setFixedHeight(BAR)
        logo = label("")
        logo.setPixmap(self.windowIcon().pixmap(24, 24))
        self.collapse = button("", self.toggle_menu, "nav")
        self.collapse.setAccessibleName("Свернуть или развернуть меню")
        self.title = label("", "title")
        self.busy = button("", self.show_active, "link")
        self.busy.hide()
        brand = label("LocalWhisper", "brand")
        brand.setFixedWidth(117)
        self.local_label = label("Локальная обработка", "muted")
        strip = row(
            logo,
            brand,
            self.collapse,
            self.title,
            None,
            self.busy,
            self.local_label,
        )
        strip.setContentsMargins(INSET, 0, INSET, 0)
        header.setLayout(strip)
        shell.addWidget(header)
        root = row()
        root.setSpacing(0)
        shell.addLayout(root, 1)
        self.sidebar = QFrame(objectName="sidebar")
        side = column(self.sidebar, SPACE, 4)
        self.nav = []
        for i, title in enumerate(PAGES):
            b = button(title, lambda checked=False, n=i: self.show_page(n), "nav")
            b.setCheckable(True)
            b.setAccessibleName(title)
            b.setToolTip(title)
            b.setIconSize(QSize(18, 18))
            self.nav.append(b)
        for i in (0, 1, 2, 6, 3, 4, 5):
            if i == 3:
                side.addSpacing(SPACE)
                side.addWidget(QFrame(objectName="divider"))
                side.addSpacing(SPACE)
            if i == 5:
                side.addStretch()
            side.addWidget(self.nav[i])
        self.collapsed = self.prefs.value("compact", self.width() < 960, type=bool)
        self.layout_menu()
        root.addWidget(self.sidebar)
        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)
        footer = QFrame(objectName="footer")
        footer.setFixedHeight(FOOTER)
        self.app_status = label("Готово", "small")
        self.gpu_name = label("", "small")
        self.cuda = label("Проверка CUDA…", "small")
        self.install_cuda = button("Скачать и установить CUDA", self.cuda_action, "link")
        self.install_cuda.hide()
        self.cuda_ready = None
        status = row(self.app_status, None, self.gpu_name, self.cuda, self.install_cuda)
        status.setContentsMargins(INSET, 0, INSET, 0)
        status.setSpacing(INSET)
        footer.setLayout(status)
        shell.addWidget(footer)
        self.bench = Benchmark(self.start_bench, self.cancel, self.apply_result)
        self.editor = Editor(self.history)
        self.editor.browse.connect(lambda: self.show_page(2))
        self.models_page = ModelsPage(self)
        for page in [
            self.home(),
            self.queue_page(),
            self.history_page(),
            self.models_page,
            self.bench,
            self.settings_page(),
            self.editor,
        ]:
            scroller = QScrollArea()
            scroller.setWidgetResizable(True)
            scroller.setWidget(page)
            if page != self.home_page:
                page.layout().setContentsMargins(*([INSET] * 4))
            self.stack.addWidget(scroller)
        self.show_page(0)
        self.timer = QTimer(self, interval=750)
        self.timer.timeout.connect(self.tick)
        self.tick()
        self.timer.start()
        self.worker.start()
        self.inspector.start()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "install_cuda"):
            return
        if not self.prefs.contains("compact") and self.collapsed != (self.width() < 960):
            self.collapsed = self.width() < 960
            self.layout_menu()
        self.local_label.setVisible(self.width() >= 940)
        self.gpu_name.setVisible(self.width() >= 680)
        self.fit_inspector()
        if self.height() < 430:
            for b in self.nav:
                b.setFixedHeight(max(21, (self.height() - 135) // 7))
        else:
            for b in self.nav:
                b.setFixedHeight(34)

    def cuda_action(self):
        if self.active == "cuda":
            self.cancel()
            self.install_cuda.setEnabled(False)
            return
        if self.active or self.models_page.busy():
            self.report_problem("Дождитесь завершения текущей задачи.")
            return
        if (
            QMessageBox.question(
                self,
                "Установка CUDA",
                "Скачать библиотеки NVIDIA с GitHub (1,23 ГиБ)? Для установки нужно 3,4 ГБ свободного места.",
            )
            == QMessageBox.Yes
        ):
            self.install_cuda.setText("Отменить")
            self.dispatch("cuda")

    def hardware(self, info):
        self.cuda_ready = info["cuda"]
        missing = info.get("missing", False) and info.get("count", 0) > 0
        self.install_cuda.setVisible(missing)
        self.install_cuda.setEnabled(True)
        self.install_cuda.setText("Скачать и установить CUDA")
        for index in range(1, info.get("count", 1)):
            if self.device.findData(f"cuda:{index}") < 0:
                self.device.addItem(f"CUDA {index}", f"cuda:{index}")
        if info["cuda"]:
            preferred = self.prefs.value("device", "cuda:0")
            self.device.setCurrentIndex(max(0, self.device.findData(preferred)))
        for i in range(self.device.count()):
            if self.device.itemData(i) != "cpu":
                self.device.model().item(i).setEnabled(info["cuda"])
        if not info["cuda"]:
            self.device.setCurrentIndex(self.device.findData("cpu"))
        self.device_changed()
        self.cuda.setText(
            "CUDA доступна"
            if info["cuda"]
            else "CPU"
            if missing or not info.get("name")
            else "CUDA недоступна"
        )
        self.cuda.setObjectName("success" if info["cuda"] else "warning")
        self.cuda.setToolTip(info.get("error") or ", ".join(info.get("compute", [])))
        self.cuda.style().polish(self.cuda)

    def toggle_menu(self):
        self.collapsed = not self.collapsed
        self.prefs.setValue("compact", self.collapsed)
        self.layout_menu()

    def layout_menu(self):
        self.sidebar.setFixedWidth(RAIL if self.collapsed else NAV)
        self.collapse.setToolTip("Развернуть меню" if self.collapsed else "Свернуть меню")
        for i, b in enumerate(self.nav):
            b.setText("" if self.collapsed else " " + PAGES[i])
        self.fit_inspector()

    def fit_inspector(self):
        if not hasattr(self, "control_panel"):
            return
        available = self.width() - self.sidebar.width() - INSET * 3
        width = max(324, min(INSPECTOR, round(available * 0.45)))
        self.control_panel.setFixedWidth(width)
        inset = PANEL_PAD if width >= 350 else INSET
        self.control_panel.layout().setContentsMargins(*([inset] * 4))

    def report_problem(self, message):
        box = QMessageBox(QMessageBox.Warning, "LocalWhisper", "", QMessageBox.Ok, self)
        box.setTextFormat(Qt.PlainText)
        box.setText(message)
        box.setAttribute(Qt.WA_DeleteOnClose)
        box.show()

    def show_page(self, i):
        if self.stack.currentIndex() == 6 and not self.editor.save():
            return
        if i == 0:
            self.refresh_recent()
        elif i == 1:
            self.sync_queue_result(select_latest=True)
        elif i == 2:
            self.refresh_history()
        elif i == 3:
            self.models_page.refresh()
        self.title.setText(PAGES[i])
        self.stack.setCurrentIndex(i)
        for n, b in enumerate(self.nav):
            b.setChecked(n == i)

    def show_active(self):
        if self.active in ("updates", "upgrade"):
            self.show_page(5)
            return
        if self.active == "cuda":
            self.install_cuda.setFocus()
            return
        self.show_page({"download": 3, "benchmark": 4}.get(self.active, 1))

    def home(self):
        self.home_page = page = QWidget()
        work = row()
        work.setContentsMargins(INSET, INSET, INSET, INSET)
        work.setSpacing(INSET)
        page.setLayout(work)
        self.source_layout = layout = column(spacing=SPACE)
        work.addLayout(layout, 1)
        self.drop = DropArea()
        self.drop.files.connect(self.add_files)
        self.drop.browse.connect(self.choose)
        self.drop.folder.connect(self.choose_folder)
        layout.addWidget(self.drop)
        self.files_box = QWidget()
        files = column(self.files_box, spacing=4)
        self.count = label("", "section")
        self.remove = button("Убрать выбранные", self.remove_files, "link")
        self.remove.setEnabled(False)
        files.addLayout(
            row(self.count, None, self.remove, button("Очистить", lambda: self.set_files([]), "link"))
        )
        self.files = table(["Запись", "Размер", "Длительность"])
        self.files.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.files.itemSelectionChanged.connect(
            lambda: self.remove.setEnabled(bool(self.files.selectedItems()))
        )
        self.files.setMinimumHeight(85)
        files.addWidget(self.files)
        layout.addWidget(self.files_box, 1)
        self.files_box.hide()
        self.recent_box = QWidget()
        recent = column(self.recent_box)
        recent.addLayout(
            row(
                label("Последние расшифровки", "section"),
                None,
                button("Вся история", lambda: self.show_page(2), "link"),
            )
        )
        self.recent = table(["Файл", "Модель", "Дата"])
        self.recent.cellDoubleClicked.connect(
            lambda i, _: self.open_result(key=self.recent.item(i, 0).data(Qt.UserRole))
        )
        recent.addWidget(self.recent)
        layout.addWidget(self.recent_box, 1)
        self.preview = QPlainTextEdit(readOnly=True, maximumBlockCount=150)
        self.preview.setPlaceholderText("Здесь появятся распознанные фрагменты")
        self.preview.setMinimumHeight(84)
        layout.addWidget(self.preview, 1)
        self.preview.hide()
        self.state = label("Ожидание записи", "section")
        self.state.setMinimumWidth(0)
        self.state.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.percent = label("", "accent")
        self.percent.hide()
        layout.addLayout(row(self.state, self.percent))
        self.bar = QProgressBar(textVisible=False)
        self.bar.setValue(0)
        layout.addWidget(self.bar)
        self.bar.hide()
        self.state.hide()
        self.metrics = label("", "small")
        self.metrics.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout.addWidget(self.metrics)
        self.metrics.hide()
        self.repeat = button("Повторить", self.retry)
        self.repeat.setEnabled(False)
        self.stop = button("Отменить", self.cancel)
        self.stop.setEnabled(False)
        self.open_last = button("Открыть", self.open_result, "primary")
        self.copy_last = button("Копировать", self.copy_result)
        self.export_last = button("Экспорт", self.export_result)
        self.result_actions(False)
        self.actions = QWidget()
        actions = row(self.open_last, self.copy_last, self.export_last, None, self.repeat, self.stop)
        actions.setContentsMargins(0, 0, 0, 0)
        self.actions.setLayout(actions)
        layout.addWidget(self.actions)
        self.actions.hide()
        self.output_link = button("", self.show_output, "link")
        self.output_link.hide()
        layout.addWidget(self.output_link)
        self.preset = combo([p[0] for p in PRESETS] + ["Вручную"])
        self.model = combo([key for key in catalog.MODELS if key != "speaker"])
        self.lang = combo([("Русский", "ru"), ("Английский", "en"), ("Автоопределение", None)])
        self.control_panel = inspector = QFrame(objectName="inspector")
        work.addWidget(inspector)
        right = column(inspector, PANEL_PAD, PANEL_GAP)
        self.fit_inspector()
        scroll = QScrollArea(objectName="controlScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("controls")
        scroll.setWidget(body)
        right.addWidget(scroll, 1)
        self.params = params = column(body, spacing=PANEL_GAP)
        params.addLayout(
            row(
                label("Распознавание", "section"),
                None,
                button("Модели", lambda: self.show_page(3), "link"),
            )
        )
        for title, widget in (
            ("Режим качества", self.preset),
            ("Язык", self.lang),
        ):
            params.addLayout(field(title, widget))
        self.mode_hint = label("", "muted")
        self.mode_hint.setWordWrap(True)
        params.addWidget(self.mode_hint)
        self.model.currentTextChanged.connect(self.describe_mode)
        self.preset.currentIndexChanged.connect(self.describe_mode)
        self.device = combo([("CUDA 0", "cuda:0"), ("CPU · INT8", "cpu")])
        params.addLayout(field("Устройство", self.device))
        self.cpu_warning = button(
            "Выбран CPU · Перейти на видеокарту", lambda: self.device.setCurrentIndex(0), "link"
        )
        self.cpu_warning.setToolTip("На процессоре большие модели работают значительно медленнее.")
        params.addWidget(self.cpu_warning)
        self.cpu_warning.hide()
        self.diarize = QCheckBox("Разделить по спикерам")
        self.diarize.setToolTip("Если понадобится модель спикеров, перед загрузкой покажем её размер.")
        self.words = QCheckBox("Временные метки слов")
        params.addWidget(self.diarize)
        self.speaker_options = QWidget()
        speakers = column(self.speaker_options)
        speakers.setContentsMargins(0, 0, 0, 0)
        self.speaker_count = combo(
            [("Автоматически", 0), ("2 — Диалог", 2), 3, 4, 5, 6, ("Указать вручную", -1)]
        )
        self.speaker_count.setToolTip(
            "Если число участников известно, укажите его для более точного разделения."
        )
        speakers.addLayout(field("Участников", self.speaker_count))
        self.custom_count = Number(minimum=1, maximum=32, value=7)
        self.custom_count.setAccessibleName("Количество участников")
        speakers.addWidget(self.custom_count)
        self.custom_count.hide()
        self.speaker_count.currentIndexChanged.connect(
            lambda: self.custom_count.setVisible(self.speaker_count.currentData() == -1)
        )
        self.speaker_options.hide()
        self.diarize.toggled.connect(self.speaker_options.setVisible)
        params.addWidget(self.speaker_options)
        params.addWidget(self.words)
        self.more = button("Расширенные параметры", self.toggle_options, "link")
        self.more.setIcon(nav_icon(11, True))
        params.addWidget(self.more)
        self.advanced = QWidget()
        options = column(self.advanced)
        options.addLayout(field("Модель", self.model))
        self.compute = combo([("FP16", "float16"), ("INT8_FLOAT16", "int8_float16")])
        self.auto_batch = QCheckBox("Автоподбор батча для видеокарты")
        self.auto_batch.setToolTip(
            "Сравнить 4, 8 и 16 на фрагменте до 90 с и запомнить самый быстрый вариант."
        )
        options.addWidget(self.auto_batch)
        self.batch = combo([1, 2, 4, 8, 16, 32])
        self.device.currentIndexChanged.connect(self.device_changed)
        self.auto_batch.toggled.connect(self.device_changed)
        self.beam = Number(minimum=1, maximum=20)
        for widget, width in ((self.compute, 144), (self.batch, 58), (self.beam, 56)):
            widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            widget.setMinimumWidth(width)
        options.addLayout(
            row(field("Вычисления", self.compute), field("Батч", self.batch), field("Beam", self.beam))
        )
        self.vad = QCheckBox("Фильтровать тишину (VAD)")
        self.vad.setChecked(True)
        options.addWidget(self.vad)
        self.denoise = QCheckBox("Подавлять фоновый шум")
        self.denoise.setToolTip(
            "Для постоянного шума. Может приглушать тихую речь. Исходный файл не меняется."
        )
        options.addWidget(self.denoise)
        self.advanced.hide()
        params.addWidget(self.advanced)
        params.addWidget(QFrame(objectName="divider"))
        params.addSpacing(1)
        params.addWidget(label("Сохранение", "section"))
        self.format = combo(["Только в истории", *FORMATS])
        self.output = QLineEdit(placeholderText="Папка для экспорта")
        self.folder = button("Обзор…", self.choose_output, "browse")
        params.addWidget(self.format)
        params.addLayout(row(self.output, self.folder))
        self.format.currentIndexChanged.connect(self.update_output)
        self.update_output()
        params.addStretch()
        self.start = button("Расшифровать", self.enqueue, "primary")
        self.start.setEnabled(False)
        self.start.setToolTip("Добавьте аудио или видео для запуска")
        right.addWidget(self.start)
        self.preset.activated.connect(self.apply_preset)
        for control in (self.model, self.compute, self.batch):
            control.activated.connect(self.manual)
        self.beam.valueChanged.connect(self.manual)
        self.restore_options()
        return page

    def show_output(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(self.target).parent)))

    def refresh_recent(self):
        empty = not self.selected and self.active != "transcribe" and self.preview.isHidden()
        self.drop.symbol.setVisible(empty)
        self.source_layout.setStretch(0, 1 if empty else 0)
        if self.selected or self.active == "transcribe" or not self.preview.isHidden():
            self.recent_box.hide()
            return
        records = self.history.list(limit=12)
        self.recent_box.setVisible(bool(records))
        self.recent.setRowCount(len(records))
        for i, rec in enumerate(records):
            for j, text in enumerate(
                (
                    ("⏸ " if rec["state"] != "done" else "") + (rec["title"] or Path(rec["path"]).name),
                    rec["model"],
                    rec["created"],
                )
            ):
                item = QTableWidgetItem(text)
                item.setData(Qt.UserRole, rec["id"])
                item.setToolTip(rec["path"])
                self.recent.setItem(i, j, item)

    def device_changed(self):
        cpu = self.device.currentData() == "cpu"
        self.compute.setEnabled(not cpu)
        self.auto_batch.setEnabled(not cpu)
        self.batch.setEnabled(cpu or not self.auto_batch.isChecked())
        self.cpu_warning.setVisible(cpu and bool(self.cuda_ready))

    def restore_options(self):
        index = self.prefs.value("preset", 1, type=int)
        if index < 0:
            index = 1
        self.apply_preset(index if index < len(PRESETS) else 1)
        for key in ("model", "lang", "compute", "batch", "format"):
            widget = getattr(self, key)
            widget.setCurrentText(self.prefs.value(key, widget.currentText()))
        self.beam.setValue(self.prefs.value("beam", self.beam.value(), type=int))
        self.custom_count.setValue(self.prefs.value("custom_count", 7, type=int))
        self.speaker_count.setCurrentIndex(
            max(0, self.speaker_count.findData(self.prefs.value("speaker_count", 0, type=int)))
        )
        for key in ("vad", "words", "diarize", "denoise"):
            ctl = getattr(self, key)
            ctl.setChecked(self.prefs.value(key, ctl.isChecked(), type=bool))
        self.sync_preset()
        self.describe_mode()
        self.output.setText(self.prefs.value("output", ""))
        self.device.setCurrentIndex(max(0, self.device.findData(self.prefs.value("device", "cuda:0"))))
        self.auto_batch.setChecked(self.prefs.value("auto_batch", False, type=bool))

    def save_options(self):
        for key in ("model", "lang", "compute", "batch", "format"):
            self.prefs.setValue(key, getattr(self, key).currentText())
        for key in ("vad", "words", "diarize", "denoise"):
            self.prefs.setValue(key, getattr(self, key).isChecked())
        self.prefs.setValue("beam", self.beam.value())
        self.prefs.setValue("speaker_count", self.speaker_count.currentData())
        self.prefs.setValue("custom_count", self.custom_count.value())
        self.prefs.setValue("preset", self.preset.currentIndex())
        self.prefs.setValue("output", self.output.text())
        # Temporary fallback must not overwrite the preferred GPU.
        if self.cuda_ready or self.device.currentData() != "cpu":
            self.prefs.setValue("device", self.device.currentData())
        self.prefs.setValue("auto_batch", self.auto_batch.isChecked())
        self.prefs.sync()

    def update_output(self):
        enabled = self.format.currentIndex() > 0
        self.output.setVisible(enabled)
        self.folder.setVisible(enabled)

    def choose_output(self):
        path = QFileDialog.getExistingDirectory(self, "Папка для расшифровок", self.output.text())
        if path:
            self.output.setText(path)
        return path

    def select_model(self, name):
        if self.model.findText(name) >= 0:
            self.model.setCurrentText(name)
            self.sync_preset()
            self.save_options()
            self.show_page(0)

    def choose_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Папка с записями")
        if path:
            self.add_files([path])

    def show_partial(self, seg):
        if seg is None:
            self.preview.clear()
        else:
            self.preview.appendPlainText(f"{clock(seg['start'])}    {seg['text']}")

    def toggle_options(self):
        expanded = self.advanced.isHidden()
        self.advanced.setVisible(expanded)
        self.params.setSpacing(9 if expanded else PANEL_GAP)
        self.more.setIcon(nav_icon(12 if expanded else 11, self.dark))

    def manual(self, *_):
        self.preset.setCurrentIndex(len(PRESETS))

    def sync_preset(self):
        values = (
            self.model.currentText(),
            self.compute.currentData(),
            self.batch.currentData(),
            self.beam.value(),
        )
        self.preset.setCurrentIndex(
            next((i for i, p in enumerate(PRESETS) if p[1:] == values), len(PRESETS))
        )

    def describe_mode(self):
        name = self.model.currentText()
        descriptions = [
            "Для сложной речи и записей с шумом",
            "Для лекций и встреч",
            "Для быстрого черновика",
            "Свои параметры",
        ]
        self.mode_hint.setText(f"{descriptions[self.preset.currentIndex()]} · {name}")

    def apply_preset(self, index):
        if index == len(PRESETS) and self.advanced.isHidden():
            self.toggle_options()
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
        good = []
        for path in map(Path, paths):
            if str(path).startswith("\\\\"):
                self.report_problem("Выберите файл или папку на локальном диске.")
            elif path.is_dir():
                self.inspector.jobs.put(("folder", path))
            elif path.suffix.lower()[1:] in EXTENSIONS and path.is_file():
                good.append(str(path))
        if good:
            self.set_files(list(dict.fromkeys(self.selected + good)))
        elif paths and not any(Path(p).is_dir() for p in paths):
            self.report_problem("Нет доступных записей поддерживаемого формата.")

    def set_files(self, paths):
        if self.active != "transcribe":
            self.actions.hide()
            self.output_link.hide()
        self.selected = paths
        self.files.setRowCount(len(paths))
        self.file_rows = {p: i for i, p in enumerate(paths)}
        for i, path in enumerate(paths):
            item = QTableWidgetItem(Path(path).name)
            item.setToolTip(path)
            self.files.setItem(i, 0, item)
            if path in self.metadata_cache:
                self.metadata(path, *self.metadata_cache[path])
            else:
                self.files.setItem(i, 1, QTableWidgetItem("…"))
                self.files.setItem(i, 2, QTableWidgetItem("…"))
                self.inspector.jobs.put(("file", path))
        self.count.setText(f"Выбрано файлов  ·  {len(paths)}")
        self.files_box.setVisible(bool(paths))
        self.start.setEnabled(bool(paths))
        self.start.setToolTip("" if paths else "Добавьте аудио или видео для запуска")
        if self.active != "transcribe":
            self.state.setVisible(bool(paths))
            self.bar.hide()
            self.state.setText("Готово к запуску" if paths else "Ожидание записи")
            self.bar.setValue(0)
            self.percent.clear()
            self.percent.hide()
            self.preview.hide()
            self.metrics.hide()
            self.refresh_recent()

    def metadata(self, path, size, seconds):
        self.metadata_cache[path] = size, seconds
        i = self.file_rows.get(path)
        if i is not None:
            size_text = f"{size / 1e6:.1f} МБ" if size >= 1e6 else f"{size / 1024:.1f} КБ"
            self.files.setItem(i, 1, QTableWidgetItem(size_text))
            self.files.setItem(i, 2, QTableWidgetItem(clock(seconds) if seconds is not None else "—"))

    def remove_files(self):
        remove = {i.row() for i in self.files.selectionModel().selectedRows()}
        self.set_files([p for i, p in enumerate(self.selected) if i not in remove])

    def retry(self):
        self.enqueue_single(self.last_path)

    def enqueue_single(self, path):
        saved = self.selected
        self.set_files([path])
        self.enqueue()
        self.set_files(saved)

    def enqueue(self):
        if self.active in ("updates", "upgrade"):
            self.report_problem("Дождитесь окончания проверки или отмените обновление.")
            return
        if self.active == "cuda":
            self.report_problem("Дождитесь завершения установки CUDA или отмените её.")
            return
        if self.models_page.busy():
            self.report_problem("Завершите операцию с моделями перед началом обработки.")
            return
        output = ""
        if self.format.currentIndex() > 0:
            output = self.output.text().strip() or self.choose_output()
            if not output:
                return
            if not Path(output).is_absolute() or output.startswith("\\\\"):
                self.report_problem("Выберите локальную папку для экспорта.")
                return
        self.save_options()
        settings = Settings(
            model=self.model.currentText(),
            language=self.lang.currentData(),
            compute="int8" if self.device.currentData() == "cpu" else self.compute.currentData(),
            device=self.device.currentData(),
            calibrate=self.device.currentData() != "cpu" and self.auto_batch.isChecked(),
            hotwords=self.dictionary_terms(),
            batch=self.batch.currentData(),
            beam=self.beam.value(),
            words=self.words.isChecked(),
            vad=self.vad.isChecked(),
            denoise=self.denoise.isChecked(),
            aliases=self.terms.toPlainText()
            if self.use_terms.isChecked() and "=>" in self.terms.toPlainText()
            else "",
            diarize=self.diarize.isChecked(),
            speaker_count=(
                self.custom_count.value()
                if self.speaker_count.currentData() == -1
                else self.speaker_count.currentData()
            )
            if self.diarize.isChecked()
            else 0,
        )
        if not self.ready(
            [settings.model] + (["speaker"] if settings.diarize and settings.speaker_count != 1 else [])
        ):
            return
        for path in self.selected:
            i = self.tasks.rowCount()
            self.tasks.insertRow(i)
            for j, text in enumerate([Path(path).name, settings.model, "Ожидание"]):
                item = QTableWidgetItem(text)
                item.setToolTip(path)
                self.tasks.setItem(i, j, item)
            self.pending.append((i, path, settings, output, self.format.currentText()))
        self.set_files([])
        self.next_job()

    def confirm_download(self, missing):
        from src.core import vad_ready

        sizes = [
            ("Разделение по спикерам" if m == "speaker" else m, catalog.byte_size(m)) for m in missing
        ]
        if any(m != "speaker" for m in missing) and not vad_ready():
            sizes.append(("Фильтр тишины", 1200000))
        details = "\n".join(f"{name} · {catalog.size_text(size)}" for name, size in sizes)
        total = catalog.size_text(sum(size for _, size in sizes))
        box = QMessageBox(self)
        box.setWindowTitle("Нужны модели")
        box.setTextFormat(Qt.PlainText)
        box.setText(f"Скачать около {total} и продолжить?")
        box.setInformativeText(details + "\n\nЗаписи останутся на этом компьютере.")
        yes = box.addButton("Скачать и продолжить", QMessageBox.AcceptRole)
        box.addButton("Отмена", QMessageBox.RejectRole)
        box.exec()
        return box.clickedButton() is yes

    def ready(self, names):
        missing = [m for m in dict.fromkeys(names) if not catalog.installed(m)]
        if not missing:
            return True
        if self.models_page.busy() or not self.confirm_download(missing):
            return False
        return install_selected(missing, setup=False) == 0

    def next_job(self):
        if self.pending and not self.active and not self.closing:
            self.index, self.last_path, settings, output, fmt, *resume = self.pending.pop(0)
            self.job_device = settings.device
            self.preview.clear()
            self.preview.show()
            self.bar.show()
            self.state.show()
            self.drop.symbol.hide()
            self.source_layout.setStretch(0, 0)
            self.recent_box.hide()
            self.metrics.show()
            self.result_actions(False)
            self.stop.show()
            self.repeat.hide()
            self.actions.show()
            self.output_link.hide()
            self.start_time = monotonic()
            self.elapsed_media = self.total = 0
            self.state.setText("Подготовка аудио…")
            self.percent.setText("")
            self.percent.show()
            self.bar.setValue(0)
            self.tasks.item(self.index, 2).setText("Подготовка…")
            self.stop.setEnabled(True)
            self.repeat.setEnabled(False)
            self.start.setText("В очередь")
            self.dispatch("transcribe", self.last_path, settings, output, fmt, *resume)

    def queue_page(self):
        page = QWidget()
        layout = column(page)
        self.tasks = table(["Файл", "Модель", "Состояние"])
        layout.addWidget(self.tasks)
        self.open_queue = button("Открыть результат", self.queue_result)
        self.tasks.itemSelectionChanged.connect(self.sync_queue_result)
        self.tasks.cellDoubleClicked.connect(lambda i, _: self.open_queue_row(i))
        self.sync_queue_result()
        self.cancel_all = button("Отменить всё", self.clear_queue)
        layout.addLayout(
            row(
                self.cancel_all,
                button("Отменить выбранную", self.cancel_selected),
                None,
                self.open_queue,
            )
        )
        return page

    def queue_key(self, i):
        item = self.tasks.item(i, 2) if i >= 0 else None
        return item.data(Qt.UserRole) if item else None

    def sync_queue_result(self, *, select_latest=False):
        rows = self.tasks.selectionModel().selectedRows()
        if not rows and select_latest:
            for i in reversed(range(self.tasks.rowCount())):
                if self.queue_key(i):
                    self.tasks.selectRow(i)
                    return
        ready = bool(rows and self.queue_key(rows[0].row()))
        self.open_queue.setEnabled(ready)
        self.open_queue.setToolTip(
            "Открыть выбранную расшифровку" if ready else "Выберите готовую запись в очереди"
        )

    def queue_result(self):
        rows = self.tasks.selectionModel().selectedRows()
        if rows:
            self.open_queue_row(rows[0].row())

    def open_queue_row(self, i):
        key = self.queue_key(i)
        if key:
            self.open_result(key=key)

    def forget_result(self, key):
        if self.last_key == key:
            self.result_actions(False)
            self.last_key = None
        for i in range(self.tasks.rowCount()):
            if self.queue_key(i) == key:
                item = self.tasks.item(i, 2)
                item.setData(Qt.UserRole, None)
                item.setText("Удалено из истории")
                item.setToolTip(item.text())
        self.sync_queue_result()
        self.refresh_recent()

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
        self.history_search = QLineEdit(placeholderText="Поиск по названию, файлу или тексту")
        self.history_search.setClearButtonEnabled(True)
        self.search_timer = QTimer(self, interval=250, singleShot=True)
        self.search_timer.timeout.connect(self.filter_history)
        self.history_search.textChanged.connect(self.schedule_search)
        layout.addWidget(self.history_search)
        self.log = table(["Запись", "Длительность", "Статус", "Модель", "Дата"])
        self.log.verticalHeader().setDefaultSectionSize(56)
        self.log.setContextMenuPolicy(Qt.CustomContextMenu)
        self.log.customContextMenuRequested.connect(self.history_menu)
        self.resume_button = button("Продолжить", self.resume_job)
        self.log.currentCellChanged.connect(self.history_selection)
        self.log.cellDoubleClicked.connect(lambda *_: self.open_history())
        layout.addWidget(self.log)
        self.page_offset = 0
        self.previous_page = button("Назад", lambda: self.history_page_move(-100))
        self.next_page = button("Далее", lambda: self.history_page_move(100))
        self.range_label = label("")
        layout.addLayout(
            row(
                self.previous_page,
                self.range_label,
                self.next_page,
                None,
                self.resume_button,
            )
        )
        self.history_actions = QWidget()
        self.history_actions.setLayout(
            row(
                button("Удалить", self.delete),
                button("Переименовать", self.rename_record),
                None,
                button("Повторить", self.reprocess),
                button("Открыть", self.open_history, "primary"),
            )
        )
        self.history_actions.layout().setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.history_actions)
        return page

    def schedule_search(self):
        self.search_seq += 1
        self.set_history_busy(True)
        self.search_timer.start()

    def set_history_busy(self, busy):
        self.log.setEnabled(not busy)
        self.history_actions.setEnabled(not busy and bool(self.records))
        self.resume_button.setEnabled(not busy and not self.active)
        if busy:
            self.previous_page.setEnabled(False)
            self.next_page.setEnabled(False)

    def filter_history(self):
        self.page_offset = 0
        self.refresh_history()

    def history_selection(self, *_):
        i = self.log.currentRow()
        self.resume_button.setVisible(0 <= i < len(self.records) and self.records[i]["state"] != "done")

    def history_menu(self, pos):
        i = self.log.rowAt(pos.y())
        if i < 0:
            return
        self.log.selectRow(i)
        menu = QMenu(self.log)
        menu.addAction("Открыть", self.open_history)
        menu.addAction("Переименовать", self.rename_record)
        if self.records[i]["state"] != "done":
            menu.addAction("Продолжить", self.resume_job)
        menu.addAction("Повторить", self.reprocess)
        menu.addSeparator()
        menu.addAction("Удалить из истории", self.delete)
        menu.exec(self.log.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def rename_record(self):
        i = self.log.currentRow()
        if i < 0:
            return
        rec = self.records[i]
        name, ok = QInputDialog.getText(
            self,
            "Название записи",
            "Исходный файл не изменится",
            text=rec["title"] or Path(rec["path"]).name,
        )
        if ok:
            self.history.rename(rec["id"], name)
            if self.editor.key == rec["id"]:
                self.editor.name.setText(name.strip() or Path(rec["path"]).name)
            self.refresh_history()

    def history_page_move(self, delta):
        self.page_offset = max(0, self.page_offset + delta)
        self.refresh_history()

    def refresh_history(self):
        self.search_timer.stop()
        self.search_seq += 1
        query = self.history_search.text().strip()
        if query:
            self.set_history_busy(True)
            self.range_label.setText("Поиск…")
            self.inspector.jobs.put(("search", (self.search_seq, self.history, query, self.page_offset)))
        else:
            self.history_results(
                self.search_seq, self.history.list(limit=101, offset=self.page_offset), ""
            )

    def history_results(self, seq, rows, error):
        if seq != self.search_seq:
            return
        if error:
            self.set_history_busy(False)
            self.range_label.setText("Ошибка поиска")
            self.report_problem(error)
            return
        if not rows and self.page_offset:
            self.page_offset = 0
            self.refresh_history()
            return
        self.records = rows[:100]
        self.set_history_busy(False)
        self.previous_page.setEnabled(self.page_offset > 0)
        self.next_page.setEnabled(len(rows) > 100)
        self.range_label.setText(
            f"{self.page_offset + 1}–{self.page_offset + len(self.records)}" if rows else "Нет записей"
        )
        self.log.setRowCount(len(self.records))
        for i, rec in enumerate(self.records):
            for j, value in enumerate(
                [
                    (rec["title"] or Path(rec["path"]).name)
                    + "\n"
                    + " ".join(rec["preview"].split())[:140],
                    clock(rec["duration"]) if rec["duration"] is not None else "—",
                    "Готово" if rec["state"] == "done" else "Черновик",
                    rec["model"],
                    rec["created"],
                ]
            ):
                item = QTableWidgetItem(value)
                item.setToolTip(rec["path"])
                self.log.setItem(i, j, item)
        if self.records:
            self.log.selectRow(0)
        self.history_selection()

    def result_actions(self, visible):
        for widget in (self.open_last, self.copy_last, self.export_last):
            widget.setVisible(visible)

    def copy_result(self):
        if self.last_key and self.editor.save():
            record = self.history.get(self.last_key)
            QApplication.clipboard().setText(plain_text(record["result"]["segments"]))
            self.copy_last.setText("Скопировано")
            QTimer.singleShot(1600, self.copy_last, lambda: self.copy_last.setText("Копировать"))

    def export_result(self):
        if self.last_key and self.editor.save():
            record = self.history.get(self.last_key)
            formats = {f"{fmt} (*.{ext})": fmt for fmt, ext in FORMATS.items()}
            path, selected = QFileDialog.getSaveFileName(
                self, "Экспорт", str(Path(record["path"]).with_suffix("")), ";;".join(formats)
            )
            if path:
                from src.exporters import export

                fmt = formats[selected]
                target = Path(path)
                if target.suffix.lower() != "." + FORMATS[fmt]:
                    target = Path(path + "." + FORMATS[fmt])
                    if (
                        target.exists()
                        and QMessageBox.question(self, "Экспорт", f"Заменить {target.name}?")
                        != QMessageBox.Yes
                    ):
                        return
                try:
                    export(target, fmt, record["result"]["segments"])
                except Exception as exc:
                    self.report_problem(f"Не удалось сохранить файл. {exc}")

    def open_result(self, checked=False, key=None):
        try:
            if self.active and self.history.incomplete(key or self.last_key):
                self.report_problem("Дождитесь окончания обработки перед редактированием черновика.")
                return
            if self.editor.open(key or self.last_key) is False:
                return
            self.nav[6].show()
            self.show_page(6)
        except KeyError:
            self.forget_result(key or self.last_key)
            QMessageBox.information(self, "История", "Эта запись уже удалена.")

    def open_history(self):
        if self.log.currentRow() >= 0:
            self.open_result(key=self.records[self.log.currentRow()]["id"])

    def delete(self):
        if self.log.currentRow() < 0:
            return
        record = self.records[self.log.currentRow()]
        key = record["id"]
        if (
            QMessageBox.question(
                self, "История", "Удалить расшифровку? Исходный файл останется на диске."
            )
            == QMessageBox.Yes
        ):
            if self.active and record["state"] != "done":
                self.report_problem("Завершите обработку перед удалением черновика.")
                return
            if getattr(self.editor, "key", None) == key:
                self.editor.reset()
            self.history.delete(key)
            self.forget_result(key)
            self.refresh_history()

    def resume_job(self):
        if self.log.currentRow() < 0 or self.active or self.models_page.busy():
            return
        row = self.records[self.log.currentRow()]
        if row["state"] == "done":
            self.report_problem("Выберите прерванную запись со значком ⏸.")
            return
        if getattr(self.editor, "key", None) == row["id"]:
            if not self.editor.save():
                return
            self.editor.reset()
        record = self.history.get(row["id"])
        settings = Settings(**record["settings"])
        if self.cuda_ready is False and settings.device.startswith("cuda"):
            settings.device, settings.compute, settings.calibrate = "cpu", "int8", False
        if not self.ready(
            [settings.model] + (["speaker"] if settings.diarize and settings.speaker_count != 1 else [])
        ):
            return
        i = self.tasks.rowCount()
        self.tasks.insertRow(i)
        for j, value in enumerate([Path(record["path"]).name, settings.model, "Продолжение"]):
            self.tasks.setItem(i, j, QTableWidgetItem(value))
        self.pending.append((i, record["path"], settings, "", "", row["id"]))
        self.show_page(1)
        self.next_job()

    def export_history(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Копия истории", "LocalWhisper-history.sqlite3", "SQLite (*.sqlite3)"
        )
        if path:
            try:
                self.history.backup(path)
            except Exception as exc:
                self.report_problem(str(exc))

    def reprocess(self):
        if self.log.currentRow() >= 0:
            self.show_page(0)
            self.enqueue_single(self.records[self.log.currentRow()]["path"])

    def check_updates(self):
        if self.active in ("updates", "upgrade"):
            self.cancel()
            self.update_button.setEnabled(False)
            self.update_status.setText("Отмена…")
            return
        if self.active or self.pending or self.models_page.busy():
            self.report_problem("Дождитесь завершения текущих задач.")
            return
        self.update_status.setText("Проверка GitHub…")
        self.update_button.setText("Отменить")
        self.dispatch("updates")

    def update_done(self, kind, result, error, cancelled):
        import shutil
        import sys

        from src import updates

        self.update_button.setText("Проверить обновления")
        self.update_button.setEnabled(True)
        if error or cancelled or self.closing:
            if result and kind == "upgrade":
                shutil.rmtree(result, ignore_errors=True)
            self.update_status.setText("Отменено" if cancelled else "Обновление прервано")
            return
        if kind == "updates":
            if not result:
                self.update_status.setText("Новых версий нет")
                return
            self.update_status.setText(f"Доступна версия {result.version}")
            box = QMessageBox(self)
            box.setWindowTitle("Обновление LocalWhisper")
            box.setTextFormat(Qt.PlainText)
            box.setText(f"LocalWhisper {result.version} · {result.size / 2**20:.1f} МиБ")
            box.setDetailedText(result.notes or "Описание отсутствует.")
            if not result.compatible or not getattr(sys, "frozen", False):
                box.setInformativeText("Для обновления этой сборки используйте Online Setup.")
                box.exec()
                return
            box.setInformativeText(
                "Скачать приложение и перезапустить его для установки? При ошибке проверки программа вернёт прежнюю версию."
            )
            box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
            box.setDefaultButton(QMessageBox.No)
            if (
                box.exec() == QMessageBox.Yes
                and not self.active
                and not self.pending
                and not self.models_page.busy()
            ):
                self.update_version = result.version
                self.update_status.setText("Загрузка…")
                self.update_button.setText("Отменить")
                self.dispatch("upgrade", result)
            return
        if self.models_page.busy() or self.pending or not self.editor.save():
            shutil.rmtree(result, ignore_errors=True)
            self.update_status.setText("Завершите задачи и повторите обновление.")
            return
        try:
            updates.launch(result, self.update_version)
        except OSError as exc:
            shutil.rmtree(result, ignore_errors=True)
            self.update_status.setText("Не удалось запустить обновление")
            self.report_problem(str(exc))
            return
        self.close()

    def dictionary_terms(self):
        if not self.use_terms.isChecked():
            return ""
        terms = {}
        for line in self.terms.toPlainText().splitlines():
            text = " ".join(line.rsplit("=>", 1)[-1].split())
            if text:
                terms.setdefault(text.casefold(), text)
        return ", ".join(terms.values())

    def save_dictionary(self):
        self.prefs.setValue("dictionary/enabled", self.use_terms.isChecked())
        self.prefs.setValue("dictionary/terms", self.terms.toPlainText())
        self.terms.setEnabled(self.use_terms.isChecked())

    def settings_page(self):
        page = QWidget()
        layout = column(page, spacing=16)
        self.update_button = button("Проверить обновления", self.check_updates)
        self.update_status = label("По запросу · GitHub", "muted")
        layout.addLayout(
            row(
                label(f"LocalWhisper {VERSION}", "section"), None, self.update_status, self.update_button
            )
        )
        self.color = combo(["Светлая", "Тёмная", "Системная"])
        self.color.setCurrentIndex(self.prefs.value("dark", 1, type=int))
        self.set_theme(self.color.currentIndex())
        self.color.currentIndexChanged.connect(self.set_theme)
        QApplication.styleHints().colorSchemeChanged.connect(self.system_theme)
        layout.addLayout(field("Тема интерфейса", self.color))
        self.idle = Number(minimum=1, maximum=120, suffix=" мин")
        self.idle.setValue(self.prefs.value("idle", 5, type=int))
        self.worker.idle_minutes = self.idle.value()
        self.idle.valueChanged.connect(self.set_timeout)
        layout.addLayout(field("Освобождать видеопамять после простоя", self.idle))
        layout.addWidget(
            button(
                "Выгрузить модель после текущей задачи", lambda: self.worker.jobs.put(("release", ()))
            ),
            0,
            Qt.AlignLeft,
        )
        layout.addSpacing(16)
        layout.addWidget(label("Словарь распознавания", "section"))
        self.use_terms = QCheckBox("Использовать подсказки для новых записей")
        self.use_terms.setChecked(self.prefs.value("dictionary/enabled", False, type=bool))
        layout.addWidget(self.use_terms)
        self.terms = QPlainTextEdit()
        self.terms.setPlaceholderText("По одному имени или термину в строке")
        self.terms.setFixedHeight(90)
        self.terms.setPlainText(self.prefs.value("dictionary/terms", ""))
        self.terms.setEnabled(self.use_terms.isChecked())
        self.use_terms.toggled.connect(self.save_dictionary)
        self.terms.textChanged.connect(self.save_dictionary)
        layout.addWidget(self.terms)
        tip = label(
            "Один термин на строку. Для точной замены целых слов укажите «айфон => iPhone» или «эйч ар => HR». Короткие списки работают лучше.",
            "muted",
        )
        tip.setWordWrap(True)
        layout.addWidget(tip)
        layout.addWidget(label("Локальное хранилище", "section"))
        path = label(str(DATA), "muted")
        path.setWordWrap(True)
        path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(path)
        layout.addWidget(
            button("Открыть папку", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(DATA)))),
            0,
            Qt.AlignLeft,
        )
        layout.addWidget(button("Экспорт всей истории SQLite…", self.export_history), 0, Qt.AlignLeft)
        description = label(
            "Расшифровки и пути к записям сохраняются в базе SQLite на этом компьютере. По запросу программа обращается в интернет за моделями, каталогом, CUDA и обновлениями приложения.",
            "muted",
        )
        description.setWordWrap(True)
        layout.addWidget(description)
        layout.addStretch()
        return page

    def set_timeout(self, minutes):
        self.worker.idle_minutes = minutes
        self.prefs.setValue("idle", minutes)
        if not self.active:
            self.worker.jobs.put(("release", ()))

    def system_theme(self, scheme):
        if self.color.currentIndex() == 2:
            self.set_theme(2)

    def set_theme(self, index):
        dark = index == 1 or (
            index == 2 and QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
        )
        theme(dark)
        self.dark = dark
        self.drop.set_theme(dark)
        self.more.setIcon(nav_icon(11 if self.advanced.isHidden() else 12, dark))
        self.collapse.setIcon(nav_icon(7, dark))
        for i, nav in enumerate(self.nav):
            nav.setIcon(nav_icon(i, dark))
        self.prefs.setValue("dark", index)

    def apply_result(self, config):
        self.manual()
        self.model.setCurrentText(config["model"])
        if self.cuda_ready is not False:
            self.device.setCurrentIndex(0)
        self.auto_batch.setChecked(False)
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
        if self.cuda_ready is False:
            self.report_problem("Для тестирования нужна доступная CUDA.")
            return False
        if self.active or self.models_page.busy():
            QMessageBox.information(self, "Занято", "Дождитесь завершения текущей задачи.")
            return False
        if not self.ready(options["models"]):
            return False
        self.dispatch("benchmark", path, ref, options)
        return True

    def dispatch(self, kind, *args):
        self.active = kind
        self.busy.setText(
            {
                "updates": "Проверка версии",
                "upgrade": "Обновление",
                "cuda": "Установка CUDA",
                "transcribe": "Расшифровка",
                "download": "Загрузка модели",
                "benchmark": "Тестирование",
            }[kind]
            + "  →"
        )
        self.busy.show()
        self.app_status.setText(self.busy.text().strip(" →"))
        self.worker.cancel.clear()
        self.worker.jobs.put((kind, args))
        if self.stack.currentIndex() == 3:
            self.models_page.refresh()

    def cancel(self):
        if self.active:
            self.busy.setText("Отмена…")
            self.worker.cancel.set()

    def on_phase(self, text):
        if self.active == "transcribe":
            device = "CPU" if self.job_device == "cpu" else self.job_device.upper()
            self.state.setText(f"{text} · {device}")
            self.state.setToolTip(self.last_path)
            self.tasks.item(self.index, 2).setText(text)

    def on_progress(self, values):
        if self.active == "benchmark":
            self.bench.append(*values)
            return
        done, total = values
        percent = min(100, int(done * 100 / total)) if total else 0
        if self.active == "upgrade":
            self.update_status.setText(
                "Проверка и распаковка…" if percent == 100 else f"Загрузка {percent}%"
            )
            return
        if self.active == "cuda":
            self.cuda.setText(f"Установка CUDA {percent}%")
            return
        if self.active == "transcribe":
            self.elapsed_media, self.total = done, total
            self.percent.setText(f"{percent} %")
            self.bar.setValue(percent)
            self.tasks.item(self.index, 2).setText(f"{percent} %")
            if percent == 100:
                self.state.setText("Завершение обработки…")

    def tick(self):
        device = (
            self.job_device if self.active == "transcribe" else self.device.currentData() or "cuda:0"
        )
        g = gpu.snapshot(int(device.partition(":")[2] or 0))
        self.gpu_name.setText((g["name"] or "").replace("NVIDIA GeForce ", ""))

        def read(key):
            return str(g[key]) if g[key] is not None else "—"

        count = len(self.pending) + int(self.active == "transcribe")
        caption = PAGES[1] + (f" ({count})" if count else "")
        self.nav[1].setText("" if self.collapsed else " " + caption)
        self.nav[1].setToolTip(caption)
        self.gpu_name.setToolTip(
            f"VRAM  {read('used')} / {read('total')} МиБ      GPU  {read('util')} %      {read('temp')} °C"
        )
        if device == "cpu":
            self.gpu_name.setText(
                "Обработка на CPU"
                if self.active == "transcribe"
                else "Выбран CPU"
                if self.cuda_ready
                else ""
            )
            self.gpu_name.setToolTip("")
        if self.models_page.busy():
            self.app_status.setText("Работа с моделями")
        elif self.active:
            self.app_status.setText(self.busy.text().strip(" →"))
        else:
            self.app_status.setText("Готово")
        if self.active == "transcribe":
            self.update_metrics()

    def update_metrics(self):
        elapsed = max(monotonic() - self.start_time, 0.001)
        if not self.total:
            self.metrics.setText(f"Прошло {clock(elapsed)}")
            return
        speed = self.elapsed_media / elapsed
        eta = clock((self.total - self.elapsed_media) / speed) if speed else "—"
        media = f"{clock(self.elapsed_media)} / {clock(self.total)}    ·    {speed:.2f}×"
        times = f"Прошло {clock(elapsed)}    ·    Осталось {eta}"
        summary = f"{media}    ·    {times}"
        fits = self.metrics.fontMetrics().horizontalAdvance(summary) <= self.metrics.width()
        self.metrics.setText(summary if fits else f"{media}\n{times}")

    def on_done(self, result, error, cancelled):
        kind = self.active
        self.active = None
        self.app_status.setText("Готово")
        self.busy.hide()
        status = "Отменено" if cancelled else "Ошибка" if error else "Готово"
        if kind in ("updates", "upgrade"):
            self.update_done(kind, result, error, cancelled or self.worker.cancel.is_set())
            if self.closing:
                self.close()
            elif error and not cancelled:
                self.report_problem(error)
            return
        if kind == "cuda":
            self.install_cuda.setEnabled(True)
            self.install_cuda.setText("Скачать и установить CUDA")
            self.cuda.setText("CPU")
            if result:
                self.hardware(result)
                if result["cuda"]:
                    self.device.setCurrentIndex(0)
                    self.prefs.setValue("device", "cuda:0")
                else:
                    error = "Библиотеки установлены. Перезапустите LocalWhisper. " + result.get(
                        "error", ""
                    )
        elif kind == "benchmark":
            self.bench.finish(result)
        else:
            item = self.tasks.item(self.index, 2)
            self.stop.hide()
            self.repeat.show()
            self.repeat.setEnabled(True)
            self.start.setText("Расшифровать")
            if result:
                self.last_key, batch, duration, self.target, warning = result
                if warning:
                    self.report_problem(warning)
                if self.target:
                    self.output_link.setText("Открыть папку с результатом")
                    self.output_link.setToolTip(self.target)
                    self.output_link.show()
                self.elapsed_media = self.total = duration
                self.update_metrics()
                item.setData(Qt.UserRole, self.last_key)
                self.sync_queue_result(select_latest=self.stack.currentIndex() == 1)
                status = "Сохранено в истории"
                self.result_actions(True)
                self.bar.setValue(100)
                self.percent.setText("100 %")
            if self.stack.currentIndex() == 2:
                self.refresh_history()
            item.setText(status)
            item.setToolTip(error or status)
            self.state.setText(status + "  ·  " + Path(self.last_path).name)
        if self.stack.currentIndex() == 3:
            self.models_page.refresh()
        if self.closing:
            self.close()
            return
        if error and not cancelled:
            if kind == "transcribe":
                reason = (
                    "Проверьте доступ к файлу и нажмите «Повторить»."
                    if not Path(self.last_path).is_file()
                    else "Если сохранился черновик, его можно продолжить в истории."
                )
                if self.pending:
                    reason = "Очередь продолжит работу. Проверьте черновик в истории."
                message = f"Не удалось обработать {Path(self.last_path).name}. {error[:300]}\n{reason}"
            else:
                message = error
            box = QMessageBox(QMessageBox.Warning, "Ошибка обработки", message, QMessageBox.Ok, self)
            if message != error:
                box.setDetailedText(error)
            box.setTextFormat(Qt.PlainText)
            box.setAttribute(Qt.WA_DeleteOnClose)
            box.show()
        self.next_job()

    def closeEvent(self, event):
        if QApplication.focusWidget():
            QApplication.focusWidget().clearFocus()
        if not self.editor.save():
            event.ignore()
            self.closing = False
            return
        if self.models_page.busy():
            event.ignore()
            if (
                self.closing
                or QMessageBox.question(self, "Завершение", "Остановить операцию с моделью и выйти?")
                == QMessageBox.Yes
            ):
                self.closing = True
                self.models_page.cancel()
                QTimer.singleShot(200, self.close)
            return
        if self.active:
            event.ignore()
            if self.closing:
                return
            if (
                QMessageBox.question(self, "Завершение", "Остановить обработку и выйти?")
                != QMessageBox.Yes
            ):
                return
            self.closing = True
            self.pending.clear()
            if self.active:
                self.cancel()
                return
            QTimer.singleShot(0, self.close)
            return
        self.save_options()
        self.timer.stop()
        self.models_page.shutdown()
        self.editor.shutdown()
        self.inspector.stop()
        self.worker.jobs.put(("exit", ()))
        self.worker.wait()
        event.accept()
