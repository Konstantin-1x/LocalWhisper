"""Shared visual language for LocalWhisper."""
from PySide6.QtCore import Qt, Signal, QRectF, QLineF
from PySide6.QtGui import QColor, QPainter, QPixmap, QIcon, QPen, QPalette
from PySide6.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QHeaderView, QLabel, QPushButton,
    QTableWidget, QVBoxLayout, QWidget, QAbstractItemView, QApplication, QSpinBox,
)

EXTENSIONS = "mp4 mkv avi mov webm mp3 wav flac m4a ogg aac".split()
MEDIA = "Аудио и видео (" + " ".join("*." + x for x in EXTENSIONS) + ")"


def clock(seconds):
    minutes, s = divmod(int(max(0, seconds)), 60)
    h, m = divmod(minutes, 60)
    return f"{h:02}:{m:02}:{s:02}"


def label(text, role=""):
    w = QLabel(text)
    w.setTextFormat(Qt.PlainText)
    w.setObjectName(role)
    return w


def button(text, slot, role=""):
    w = QPushButton(text)
    w.setObjectName(role)
    w.setCursor(Qt.PointingHandCursor)
    w.clicked.connect(slot)
    return w


def row(*items):
    layout = QHBoxLayout()
    layout.setSpacing(10)
    for item in items:
        if item is None:
            layout.addStretch()
        elif isinstance(item, QWidget):
            layout.addWidget(item)
        else:
            layout.addLayout(item)
    return layout


def column(parent=None, margins=0, spacing=10):
    layout = QVBoxLayout(parent)
    layout.setContentsMargins(*([margins] * 4))
    layout.setSpacing(spacing)
    return layout


def field(name, control):
    layout = column(spacing=5)
    layout.addWidget(label(name, "muted"))
    control.setAccessibleName(name)
    layout.addWidget(control)
    return layout


def chevron(widget, painter, x, y, direction=1):
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QPen(widget.palette().text().color(), 1.4, Qt.SolidLine, Qt.RoundCap))
    painter.drawLine(x-4, y-2*direction, x, y+2*direction)
    painter.drawLine(x, y+2*direction, x+4, y-2*direction)


class Select(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        chevron(self, painter, self.width()-15, self.height()//2)
        painter.end()


class Number(QSpinBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        for direction in (-1, 1):
            chevron(self, painter, self.width()-12, self.height()//2+direction*6, direction)
        painter.end()


def combo(entries):
    w = Select()
    for item in entries:
        if isinstance(item, tuple):
            w.addItem(*item)
        else:
            w.addItem(str(item), item)
    return w


def table(titles, stretch=0):
    w = QTableWidget(0, len(titles))
    w.setHorizontalHeaderLabels(titles)
    w.setShowGrid(False)
    w.setSelectionBehavior(QAbstractItemView.SelectRows)
    w.setSelectionMode(QAbstractItemView.SingleSelection)
    w.setEditTriggers(QAbstractItemView.NoEditTriggers)
    w.verticalHeader().hide()
    w.verticalHeader().setDefaultSectionSize(42)
    h = w.horizontalHeader()
    h.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    h.setSectionResizeMode(QHeaderView.ResizeToContents)
    h.setSectionResizeMode(stretch, QHeaderView.Stretch)
    h.setMinimumSectionSize(80)
    return w


class DropArea(QFrame):
    files = Signal(list)
    browse = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("drop")
        self.setAcceptDrops(True)
        self.setMinimumHeight(175)
        layout = column(self, 12, 7)
        layout.addStretch()
        symbol = label("")
        symbol.setPixmap(nav_icon(0).pixmap(38, 38, QIcon.Normal, QIcon.On))
        layout.addWidget(symbol, 0, Qt.AlignCenter)
        layout.addWidget(label("Перетащите сюда аудио или видео", "section"), 0, Qt.AlignCenter)
        layout.addWidget(label("MP3, WAV, FLAC, M4A, OGG, AAC  ·  MP4, MKV, AVI, MOV, WEBM", "muted"), 0, Qt.AlignCenter)
        layout.addWidget(button("Выбрать файлы", lambda: self.browse.emit()), 0, Qt.AlignCenter)
        layout.addStretch()

    def dragEnterEvent(self, event):
        if any(u.isLocalFile() for u in event.mimeData().urls()):
            event.acceptProposedAction()
            self.setProperty("over", True)
            self.style().polish(self)

    def dragLeaveEvent(self, event):
        self.setProperty("over", False)
        self.style().polish(self)

    def dropEvent(self, event):
        self.dragLeaveEvent(event)
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        self.files.emit(paths)
        event.acceptProposedAction()


def mark():
    image = QPixmap(80, 80)
    image.fill(Qt.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#087d70"))
    p.drawRoundedRect(QRectF(0, 0, 80, 80), 21, 21)
    p.setPen(QPen(Qt.white, 6, Qt.SolidLine, Qt.RoundCap))
    for i, h in enumerate([7, 16, 24, 12, 6]):
        p.drawLine(16 + 12*i, 40-h, 16 + 12*i, 40+h)
    p.end()
    return QIcon(image)


def nav_icon(index, dark=False):
    """Draw at 2x resolution to keep the thin outlines crisp at high DPI."""
    icon = QIcon()
    for state, color in ((QIcon.Off, "#afbdd1" if dark else "#526077"),
                         (QIcon.On, "#6edbc4" if dark else "#087d70")):
        pix = QPixmap(64, 64)
        pix.fill(Qt.transparent)
        p = QPainter(pix)
        p.scale(64/24, 64/24)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(color), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        def line(*coords):
            p.drawLine(QLineF(*coords))
        if index == 0:
            for i, h in enumerate((3, 7, 10, 5, 2)):
                line(3+i*4.5, 12-h, 3+i*4.5, 12+h)
        elif index == 1:
            for y in (5, 12, 19):
                line(3, y, 4, y)
                line(9, y, 21, y)
        elif index == 2:
            p.drawEllipse(QRectF(3, 3, 18, 18))
            line(12, 7, 12, 12)
            line(12, 12, 16, 14)
        elif index == 3:
            p.drawRoundedRect(QRectF(5, 5, 14, 14), 2, 2)
            p.drawRect(QRectF(9, 9, 6, 6))
            for i in (8, 12, 16):
                for start, end in ((2, 5), (19, 22)):
                    line(i, start, i, end)
                    line(start, i, end, i)
        elif index == 4:
            for i, h in enumerate((10, 17, 13)):
                p.drawRoundedRect(QRectF(3+i*7, 21-h, 4, h), 1, 1)
        elif index == 5:
            for x, y in ((9, 5), (15, 12), (7, 19)):
                line(3, y, x-2, y)
                p.drawEllipse(QRectF(x-2, y-2, 4, 4))
                line(x+2, y, 21, y)
        else:
            for y in (5, 10, 15, 20):
                line(3, y, 20 if y != 20 else 12, y)
        p.end()
        icon.addPixmap(pix, QIcon.Normal, state)
    return icon


def theme(dark):
    if dark:
        bg, panel, text, muted, line = "#15181e", "#1e232b", "#edf2fb", "#abb6c7", "#38414e"
        tint, accent, hot = "#183c3b", "#6edbc4", "#2b343f"
    else:
        bg, panel, text, muted, line = "#f6f8fa", "#ffffff", "#182235", "#58667a", "#d8dfe7"
        tint, accent, hot = "#dcf3ed", "#066a60", "#edf1f5"
    app = QApplication.instance()
    pal = app.palette()
    for role, color in {
        QPalette.Window: bg, QPalette.Base: panel, QPalette.Button: panel,
        QPalette.Text: text, QPalette.WindowText: text, QPalette.ButtonText: text,
        QPalette.Highlight: "#087d70", QPalette.HighlightedText: "#ffffff",
        QPalette.ToolTipBase: panel, QPalette.ToolTipText: text, QPalette.PlaceholderText: muted,
    }.items():
        pal.setColor(role, QColor(color))
    app.setPalette(pal)
    app.setStyleSheet(f"""
    QWidget {{font: 14px 'Segoe UI'; color:{text};}}
    QMainWindow, QWidget#canvas {{background:{bg};}}
    QFrame#sidebar {{background:{panel}; border-right:1px solid {line};}}
    QLabel#title {{font-size:26px; font-weight:700;}}
    QLabel#brand {{font-size:19px; font-weight:700;}}
    QLabel#section {{font-size:16px; font-weight:600;}}
    QLabel#muted, QLabel#small {{color:{muted}; font-size:13px;}}
    QLabel#small {{font-size:12px;}}
    QLabel#accent {{color:{accent}; font-weight:600;}}
    QFrame#drop {{border:1px dashed {muted}; border-radius:10px; background:{panel};}}
    QFrame#drop[over="true"] {{border:2px dashed {accent}; background:{tint};}}
    QPushButton,QComboBox,QLineEdit,QSpinBox {{min-height:22px; background:{panel};
        border:1px solid {line};border-radius:6px;padding:6px 11px;}}
    QPushButton {{font-weight:600;}}
    QPushButton:hover,QComboBox:hover {{background:{hot};}}
    QComboBox::drop-down {{width:24px;border:none;}}
    QSpinBox::up-button, QSpinBox::down-button {{width:18px; border:none;}}
    QPushButton:pressed {{background:{tint};}}
    QPushButton#primary {{background:#087d70; color:white; border-color:#087d70; padding:7px 20px;}}
    QPushButton#primary:hover {{background:#05685e;}}
    QPushButton#nav,QPushButton#link {{border:none;text-align:left;background:transparent; padding:9px 12px;}}
    QPushButton#link {{color:{accent};padding:5px 0;}}
    QPushButton#nav:hover {{background:{hot};}}
    QPushButton#nav:checked {{color:{accent};background:{tint};}}
    QPushButton:disabled,QPushButton#primary:disabled {{color:{muted};background:{hot};border-color:{line};}}
    QLineEdit:focus,QSpinBox:focus,QComboBox:focus {{border-color:{accent};}}
    QCheckBox {{spacing:8px;}}
    QTableView,QPlainTextEdit,QListWidget {{background:{panel}; border:1px solid {line}; border-radius:7px;
        selection-background-color:{tint};selection-color:{accent};}}
    QTableView::item {{border-bottom:1px solid {line};padding:4px 9px;}}
    QListWidget::item {{padding:6px 9px;}}
    QHeaderView::section {{background:{hot};color:{muted};border:0; padding:9px; font-weight:600;}}
    QProgressBar {{border:none; background:{line};max-height:6px;border-radius:3px;}}
    QProgressBar::chunk {{background:#0b9b86;border-radius:3px;}}
    QScrollArea {{border:none; background:transparent;}}
    QToolTip {{background:{panel};border:1px solid {line};padding:5px;}}
    """)
