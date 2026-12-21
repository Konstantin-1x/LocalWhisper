import sys
import src.core  # Configure offline mode and CUDA DLL paths before native imports.
if __name__ == '__main__' and sys.argv[1:] == ['--diarize-pcm']:
    from src.diarization.__main__ import main
    main()
    sys.exit(0)
from PySide6.QtWidgets import QApplication
from src.ui import MainWindow

if __name__ == '__main__':
    app = QApplication(sys.argv)
    app.setApplicationName('LocalWhisper')
    window = MainWindow()
    window.show()
    sys.exit(app.exec())
