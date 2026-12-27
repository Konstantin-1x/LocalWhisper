"""First launch. Network access is possible only after an explicit button press."""

from PySide6.QtCore import QThread
from PySide6.QtWidgets import QDialog, QProgressBar, QWidget

from src import gpu
from src import models as catalog

from .models import Transfer, choose_directory, directory_field, extra_vad
from .widgets import button, column, combo, label, row


class Probe(QThread):
    def run(self):
        try:
            self.result = gpu.runtime()
        except Exception as exc:
            self.result = dict(name=None, total=None, cuda=False, error=str(exc))


class Wizard(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Первый запуск · LocalWhisper")
        self.resize(610, 340)
        self.ready = False
        self.selected_model = None
        self.job = None
        self.pending_close = False
        layout = column(self, margins=20, spacing=10)
        layout.addWidget(label("Начало работы", "title"))
        layout.addWidget(label("Аудио и видео обрабатываются на вашем компьютере.", "section"))
        self.device = label("Проверяем, как лучше обрабатывать записи…")
        self.device.setWordWrap(True)
        layout.addWidget(self.device)
        layout.addWidget(label("Модель распознавания", "section"))
        self.details_button = button("Изменить модель или папку", self.toggle_details, "link")
        self.details_button.setCheckable(True)
        self.details = QWidget()
        controls = column(self.details)
        self.path = directory_field()
        self.browse = button("Изменить…", self.choose)
        controls.addLayout(row(self.path, self.browse))
        self.model = combo(
            [
                (f"{name}   ·   {catalog.MODELS[name]}", name)
                for name in catalog.DETAILS
                if name != "speaker"
            ]
        )
        self.model.setCurrentIndex(self.model.findData("large-v3"))
        self.model.currentIndexChanged.connect(self.update_model)
        controls.addWidget(self.model)
        self.detail = label("", "muted")
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)
        layout.addWidget(self.details_button)
        layout.addWidget(self.details)
        self.details.hide()
        self.status = label("Можно открыть приложение без загрузки моделей.", "muted")
        self.status.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setRange(0, 1000)
        self.bar.hide()
        layout.addStretch()
        layout.addWidget(self.bar)
        layout.addWidget(self.status)
        self.later = button("Настроить позже", self.reject)
        self.action = button("Скачать", self.start, "primary")
        layout.addLayout(row(self.later, None, self.action))
        self.recommended = None
        self.update_model()
        self.details_button.setEnabled(False)
        self.probe = Probe(self)
        self.probe.finished.connect(self.detected)
        self.probe.start()

    def toggle_details(self, checked):
        self.details.setVisible(checked)
        self.details_button.setText("Скрыть настройки" if checked else "Изменить модель или папку")
        self.update_model()

    def detected(self):
        if self.pending_close:
            super().reject()
            return
        data = self.probe.result
        total = data["total"] or 0
        self.ready = bool(data["cuda"])
        description = data["name"] or "GPU не определён"
        if total:
            description += f"  ·  {total / 1024:.0f} ГБ"
        if self.ready:
            description += "  ·  Ускорение на видеокарте доступно"
        elif data.get("missing"):
            description += (
                "\nВыбран CPU. После настройки нажмите «Скачать и установить CUDA» внизу окна."
            )
        elif data["name"]:
            description += "\nВыбран CPU. Проверьте драйвер NVIDIA. " + data["error"][:180]
        else:
            description = "Распознавание на процессоре · CPU INT8"
        self.device.setText(description)
        self.recommended = "large-v3-turbo" if self.ready and total >= 6000 else "small"
        self.details_button.setEnabled(True)
        self.pick()

    def pick(self):
        name = self.recommended or "large-v3"
        if not catalog.installed(name):
            name = next(
                (
                    key
                    for key in catalog.INDEX
                    if self.model.findData(key) >= 0 and catalog.installed(key)
                ),
                name,
            )
        self.model.setCurrentIndex(self.model.findData(name))
        self.update_model()

    def choose(self):
        if choose_directory(self, self.path):
            self.pick()

    def update_model(self):
        name = self.model.currentData()
        spec = catalog.INDEX[name]
        installed = catalog.installed(name)
        desc = "Рекомендуем · " if name == self.recommended else ""
        size = (
            "Уже на компьютере" if installed else f"Загрузка · {catalog.MODELS[name]}{extra_vad(name)}"
        )
        info = f"{desc}{name}\n{catalog.DETAILS[name][0]}\n{size}"
        if self.details_button.isChecked():
            info += f"\nHugging Face · {spec['repo']} · {spec['license']}"
        self.detail.setText(info if self.recommended else "Подбираем модель…")
        self.action.setText("Проверить и открыть" if installed else "Скачать и открыть")
        self.action.setEnabled(self.recommended is not None and not self.job)

    def start(self):
        if self.job:
            return
        self.job = Transfer(self, self.model.currentData(), "setup" if self.ready else "download")
        self.job.update.connect(self.progress)
        self.job.phase.connect(self.status.setText)
        self.job.finished.connect(self.completed)
        for widget in (self.browse, self.model, self.action):
            widget.setEnabled(False)
        self.bar.setValue(0)
        self.bar.show()
        self.status.setText("Проверяем локальные файлы…")
        self.later.setText("Отменить")
        self.job.start()

    def progress(self, value, text):
        self.bar.setValue(value)
        self.status.setText(text)

    def completed(self):
        job, self.job = self.job, None
        job.deleteLater()
        if self.pending_close:
            super().reject()
            return
        if not job.cancel.is_set() and not job.error:
            self.selected_model = job.name
            self.accept()
            return
        self.bar.hide()
        for widget in (self.browse, self.model, self.later):
            widget.setEnabled(True)
        self.update_model()
        self.status.setText("Загрузка отменена." if job.cancel.is_set() else job.error[:220])
        self.status.setToolTip(job.error)
        self.later.setText("Настроить позже")

    def reject(self):
        if self.job:
            self.job.cancel.set()
            self.later.setEnabled(False)
            self.status.setText("Отмена…")
        elif self.probe.isRunning():
            self.pending_close = True
        else:
            super().reject()

    def closeEvent(self, event):
        if self.job or self.probe.isRunning():
            self.pending_close = True
            self.reject()
            event.ignore()
        else:
            super().closeEvent(event)
