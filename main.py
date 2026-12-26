"""Windowed entry point shared by the development and packaged versions."""

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from src.core import DATA, VERSION


def start():
    if sys.argv[1:2] == ["--diarize-pcm"]:
        from src.diarization.__main__ import main

        main()
        return 0
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox

    from src.ui import MainWindow
    from src.ui.wizard import Wizard

    app = QApplication(sys.argv)
    app.setApplicationName("LocalWhisper")
    app.setApplicationVersion(VERSION)
    app.setQuitOnLastWindowClosed(False)

    def report(kind, exc, tb):
        logging.error("Ошибка интерфейса", exc_info=(kind, exc, tb))
        if "--diagnose" in sys.argv:
            app.exit(1)
        else:
            QMessageBox.critical(None, "LocalWhisper", str(exc)[:600] + "\n" + str(DATA / "logs"))

    sys.excepthook = report
    if sys.argv[1:2] == ["--install-models"]:
        from src.ui.models import install_selected

        return install_selected(sys.argv[2:])
    window = MainWindow()
    window.setWindowIcon(QIcon(str(Path(__file__).parent / "assets/icon.svg")))
    if "--diagnose" in sys.argv:
        from scripts.verify_app import verify

        return verify(window)
    if not window.prefs.value("setup/done", False, type=bool):
        wizard = Wizard(window)
        if wizard.exec() and wizard.selected_model:
            window.select_model(wizard.selected_model)
        window.models_page.refresh()
        window.prefs.setValue("setup/done", True)
    app.setQuitOnLastWindowClosed(True)
    window.show()
    return app.exec()


if __name__ == "__main__":
    logging.basicConfig(
        handlers=[
            RotatingFileHandler(
                DATA / "logs" / "desktop.log", maxBytes=1000000, backupCount=3, encoding="utf8"
            )
        ],
        level=logging.WARNING,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    try:
        sys.exit(start())
    except Exception as error:
        logging.exception("Запуск не удался")
        if sys.platform == "win32" and "--diagnose" not in sys.argv:
            import ctypes

            ctypes.windll.user32.MessageBoxW(
                None, str(error) + "\n" + str(DATA / "logs"), "LocalWhisper", 16
            )
        sys.exit(1)
