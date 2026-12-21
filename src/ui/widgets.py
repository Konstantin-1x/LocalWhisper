"""Shared visual language for LocalWhisper."""

from PySide6.QtCore import QLineF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

SPACE, INSET, NAV, RAIL, INSPECTOR, BAR, FOOTER = 8, 16, 186, 52, 440, 48, 30
PANEL_PAD, PANEL_GAP, PANEL_RADIUS = 20, 12, 16
BLUE, GREEN, AMBER, RED = "#3B82F6", "#22C55E", "#F59E0B", "#EF4444"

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
    layout.setSpacing(SPACE)
    for item in items:
        if item is None:
            layout.addStretch()
        elif isinstance(item, QWidget):
            layout.addWidget(item)
        else:
            layout.addLayout(item)
    return layout


def column(parent=None, margins=0, spacing=SPACE):
    layout = QVBoxLayout(parent)
    layout.setContentsMargins(*([margins] * 4))
    layout.setSpacing(spacing)
    return layout


def field(name, control):
    layout = column(spacing=4)
    layout.addWidget(label(name, "muted"))
    control.setAccessibleName(name)
    layout.addWidget(control)
    return layout


def chevron(widget, painter, x, y, direction=1):
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QPen(widget.palette().text().color(), 1.4, Qt.SolidLine, Qt.RoundCap))
    painter.drawLine(x - 4, y - 2 * direction, x, y + 2 * direction)
    painter.drawLine(x, y + 2 * direction, x + 4, y - 2 * direction)


class Select(QComboBox):
    def wheelEvent(self, event):
        # Scroll the inspector without silently changing a recognition setting.
        if self.view().isVisible():
            super().wheelEvent(event)
        else:
            event.ignore()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        chevron(self, painter, self.width() - 15, self.height() // 2)
        painter.end()


class Number(QSpinBox):
    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        for direction in (-1, 1):
            chevron(self, painter, self.width() - 12, self.height() // 2 + direction * 6, direction)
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
    w.verticalHeader().setDefaultSectionSize(36)
    h = w.horizontalHeader()
    h.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    h.setSectionResizeMode(QHeaderView.ResizeToContents)
    h.setSectionResizeMode(stretch, QHeaderView.Stretch)
    h.setMinimumSectionSize(80)
    return w


class DropArea(QFrame):
    files = Signal(list)
    browse = Signal()
    folder = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("drop")
        self.setAcceptDrops(True)
        layout = column(self, INSET, SPACE)
        layout.addStretch()
        self.symbol = label("")
        self.symbol.setPixmap(nav_icon(0, True).pixmap(42, 42, QIcon.Normal, QIcon.On))
        layout.addWidget(self.symbol, 0, Qt.AlignCenter)
        title = label("Перетащите записи или папку", "dropTitle")
        title.setAlignment(Qt.AlignCenter)
        layout.addWidget(title)
        self.types = label("", "small")
        self.types.setAlignment(Qt.AlignCenter)
        self.types.setMinimumWidth(0)
        layout.addWidget(self.types)
        self.pick = button("Выбрать файлы", lambda: self.browse.emit(), "pick")
        self.directory = button("Добавить папку", lambda: self.folder.emit())
        layout.addSpacing(4)
        layout.addLayout(
            row(
                None,
                self.pick,
                self.directory,
                None,
            )
        )
        layout.addStretch()

    def set_theme(self, dark):
        self.pick.setIcon(nav_icon(8, dark))
        self.directory.setIcon(nav_icon(9, dark))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        audio, video = "MP3, WAV, FLAC, M4A, OGG, AAC", "MP4, MKV, AVI, MOV, WEBM"
        line = f"{audio}  ·  {video}"
        fits = self.types.fontMetrics().horizontalAdvance(line) <= self.width() - INSET * 2
        self.types.setText(line if fits else f"{audio}\n{video}")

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
    p.setBrush(QColor(BLUE))
    p.drawRoundedRect(QRectF(0, 0, 80, 80), 15, 15)
    p.setPen(QPen(Qt.white, 6, Qt.SolidLine, Qt.RoundCap))
    for i, h in enumerate([7, 16, 24, 12, 6]):
        p.drawLine(16 + 12 * i, 40 - h, 16 + 12 * i, 40 + h)
    p.end()
    return QIcon(image)


def nav_icon(index, dark=False):
    """Draw at 2x resolution to keep the thin outlines crisp at high DPI."""
    icon = QIcon()
    for state, color in (
        (QIcon.Off, "#afbdd1" if dark else "#526077"),
        (QIcon.On, "#81b5ff" if dark else "#205eb8"),
    ):
        pix = QPixmap(64, 64)
        pix.fill(Qt.transparent)
        p = QPainter(pix)
        p.scale(64 / 24, 64 / 24)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(color), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))

        def line(*coords):
            p.drawLine(QLineF(*coords))

        if index == 8:
            line(12, 4, 12, 20)
            line(4, 12, 20, 12)
        elif index == 9:
            line(3, 5, 9, 5)
            line(9, 5, 12, 8)
            line(12, 8, 21, 8)
            line(21, 8, 21, 19)
            line(21, 19, 3, 19)
            line(3, 19, 3, 5)
        elif index == 10:
            line(5, 12, 19, 12)
            line(13, 6, 19, 12)
            line(13, 18, 19, 12)
        elif index in (11, 12):
            dy = 3 if index == 11 else -3
            line(6, 12 - dy, 12, 12 + dy)
            line(12, 12 + dy, 18, 12 - dy)
        elif index == 7:
            p.drawRoundedRect(QRectF(2, 4, 20, 16), 2, 2)
            line(9, 4, 9, 20)
            line(5, 8, 6, 8)
            line(5, 11, 6, 11)
        elif index == 0:
            for i, h in enumerate((3, 7, 10, 5, 2)):
                line(3 + i * 4.5, 12 - h, 3 + i * 4.5, 12 + h)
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
                p.drawRoundedRect(QRectF(3 + i * 7, 21 - h, 4, h), 1, 1)
        elif index == 5:
            for x, y in ((9, 5), (15, 12), (7, 19)):
                line(3, y, x - 2, y)
                p.drawEllipse(QRectF(x - 2, y - 2, 4, 4))
                line(x + 2, y, 21, y)
        else:
            for y in (5, 10, 15, 20):
                line(3, y, 20 if y != 20 else 12, y)
        p.end()
        icon.addPixmap(pix, QIcon.Normal, state)
    return icon


def theme(dark):
    if dark:
        bg, panel, text, muted, line = "#141619", "#1E2126", "#E5E7EB", "#9299A5", "#30343B"
        tint, accent, hot = "#203659", "#88B8FF", "#272C33"
        success, warning, error = GREEN, AMBER, RED
        inspector, control, edge, caption = "#070809", "#181B20", "#333841", "#B7BFCC"
        inactive, inactive_text = "#172B4B", "#99B9EC"
    else:
        bg, panel, text, muted, line = "#F6F7F9", "#FFFFFF", "#182235", "#536174", "#D3D9E1"
        tint, accent, hot = "#E1EDFF", "#1C58BA", "#EDF1F6"
        success, warning, error = "#13753D", "#995300", "#BC2828"
        inspector, control, edge, caption = "#FFFFFF", "#F5F7FA", "#D1D8E1", "#4A5669"
        inactive, inactive_text = "#E1EBFC", "#5676A6"
    app = QApplication.instance()
    pal = app.palette()
    for role, color in {
        QPalette.Window: bg,
        QPalette.Base: panel,
        QPalette.Button: panel,
        QPalette.Mid: line,
        QPalette.Text: text,
        QPalette.WindowText: text,
        QPalette.ButtonText: text,
        QPalette.Highlight: BLUE,
        QPalette.HighlightedText: "#ffffff",
        QPalette.ToolTipBase: panel,
        QPalette.ToolTipText: text,
        QPalette.PlaceholderText: muted,
    }.items():
        pal.setColor(role, QColor(color))
    app.setPalette(pal)
    app.setStyleSheet(f"""
    QWidget {{font: 13px 'Segoe UI'; color:{text};}}
    QMainWindow, QWidget#canvas {{background:{bg};}}
    QFrame#sidebar {{background:{panel}; border-right:1px solid {line};}}
    QFrame#header {{background:{panel}; border-bottom:1px solid {line};}}
    QFrame#footer {{background:{panel}; border-top:1px solid {line};}}
    QFrame#inspector {{background:{inspector};border:1px solid {line}; border-radius:{PANEL_RADIUS}px;}}
    QWidget#controls, QScrollArea#controlScroll > QWidget > QWidget {{background:{inspector};}}
    QFrame#inspector QLabel#muted {{font-size:13px; color:{caption};}}
    QFrame#inspector QLabel#section {{font-size:16px; font-weight:600;}}
    QFrame#inspector QComboBox,QFrame#inspector QSpinBox,QFrame#inspector QLineEdit {{
        background:{control};border:1px solid {edge};border-radius:7px;
        padding:7px 11px;font-size:14px;min-height:21px;}}
    QFrame#inspector QComboBox:hover, QFrame#inspector QSpinBox:hover, QFrame#inspector QLineEdit:hover
        {{border-color:{muted};}}
    QFrame#inspector QComboBox:focus, QFrame#inspector QSpinBox:focus, QFrame#inspector QLineEdit:focus
        {{border-color:{BLUE};}}
    QFrame#inspector QCheckBox {{min-height:21px;spacing:9px;}}
    QFrame#inspector QPushButton#primary {{min-height:28px; font-size:15px;border-radius:8px;}}
    QFrame#inspector QPushButton#primary:disabled {{background:{inactive};color:{inactive_text};border-color:{inactive};}}
    QFrame#inspector QPushButton#browse {{min-height:27px; border-radius:7px;}}
    QFrame#inspector QPushButton#link {{font-weight:600;}}
    QFrame#inspector QLineEdit:disabled {{color:{muted};background:{inspector};}}
    QScrollBar:vertical {{background:transparent;width:12px;margin:0;}}
    QScrollBar::handle:vertical {{background:{edge};border-radius:3px;min-height:26px;margin-left:5px;}}
    QScrollBar::handle:vertical:hover {{background:{muted};}}
    QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {{height:0;}}
    QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {{background:transparent;}}
    QFrame#divider {{background:{line};max-height:1px;min-height:1px;}}
    QLabel#title {{font-size:16px; font-weight:600;}}
    QLabel#brand {{font-size:16px; font-weight:700;}}
    QLabel#section {{font-size:14px; font-weight:600;}}
    QLabel#muted, QLabel#small {{color:{muted}; font-size:12px;}}
    QLabel#success {{color:{success};}}
    QLabel#error {{color:{error};}}
    QLabel#warning {{color:{warning};}}
    QLabel#accent {{color:{accent}; font-weight:600;}}
    QLabel#dropTitle {{font-size:16px;font-weight:600;}}
    QFrame#drop {{border:1px dashed {muted}; border-radius:12px; background:{panel};}}
    QFrame#drop QPushButton {{border-radius:6px;min-height:23px;padding:5px 10px;}}
    QFrame#drop QPushButton#pick {{background:{tint};color:{accent};border-color:{tint};}}
    QFrame#drop QPushButton#pick:hover {{border-color:{accent};}}
    QFrame#drop[over="true"] {{border:1px dashed {BLUE}; background:{tint};}}
    QPushButton,QComboBox,QLineEdit,QSpinBox,QDoubleSpinBox {{min-height:20px; background:{panel};
        border:1px solid {line};border-radius:6px;padding:4px 9px;}}
    QPushButton {{font-weight:600;}}
    QPushButton:hover,QComboBox:hover {{background:{hot};border-color:{muted};}}
    QComboBox::drop-down {{width:24px;border:none;}}
    QSpinBox::up-button, QSpinBox::down-button {{width:18px; border:none;}}
    QPushButton:pressed {{background:{tint};}}
    QPushButton#primary {{background:#2563D4;color:white;border-color:{BLUE};padding:6px 14px;}}
    QPushButton#primary:hover {{background:#1E54BD;}}
    QPushButton#nav,QPushButton#link {{border:none;text-align:left;background:transparent; padding:7px 10px;}}
    QPushButton#link {{color:{accent};padding:4px 0;}}
    QPushButton#nav:hover {{background:{hot};}}
    QPushButton#nav:checked {{color:{accent};background:{tint};}}
    QPushButton:disabled,QPushButton#primary:disabled {{color:{muted};background:{hot};border-color:{line};}}
    QLineEdit:focus,QSpinBox:focus,QComboBox:focus,QPushButton:focus {{border-color:{BLUE};}}
    QCheckBox {{spacing:7px;}}
    QCheckBox::indicator:unchecked {{border:1px solid {muted};border-radius:2px;width:12px;height:12px;}}
    QTableView,QPlainTextEdit,QListWidget {{background:{panel}; border:1px solid {line}; border-radius:7px;
        selection-background-color:{tint};selection-color:{accent};}}
    QTableView::item {{border-bottom:1px solid {line};padding:3px 8px;}}
    QListWidget::item {{padding:5px 8px;}}
    QHeaderView::section {{background:{hot};color:{muted};border:0; padding:7px; font-weight:600;}}
    QProgressBar {{border:none; background:{line};max-height:5px;border-radius:2px;}}
    QProgressBar::chunk {{background:{BLUE};border-radius:2px;}}
    QScrollArea {{border:none; background:transparent;}}
    QToolTip {{background:{panel};border:1px solid {line};padding:5px;}}
    """)
