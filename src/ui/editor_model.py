"""Virtual transcript with undoable, copy-on-write segment edits."""

import re
from bisect import bisect_right
from html import escape

from PySide6.QtCore import QAbstractTableModel, Qt, Signal
from PySide6.QtGui import QUndoCommand, QUndoStack

from .widgets import clock


def stamp(seconds):
    ms = round(seconds * 1000)
    return f"{clock(ms // 1000)}.{ms % 1000:03}"


def seconds(value):
    match = re.fullmatch(r"(\d+):([0-5]\d):([0-5]\d)(?:[.,](\d{1,3}))?", value.strip())
    if not match:
        raise ValueError("Укажите время в формате ЧЧ:ММ:СС.мс")
    hours, minutes, secs, ms = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + int(secs) + int((ms or "").ljust(3, "0")) / 1000


class Edit(QUndoCommand):
    """Keep affected rows only. All nested word records are immutable."""

    def __init__(self, model, name, changes):
        super().__init__(name)
        self.model = model
        self.changes = changes

    def undo(self):
        self.model.apply(self.changes, False)

    def redo(self):
        self.model.apply(self.changes, True)


class Transcript(QAbstractTableModel):
    modified = Signal()

    def __init__(self, segments):
        super().__init__()
        self.segments = segments
        self.active = -1
        self.undo = QUndoStack(self)
        self.undo.setUndoLimit(100)
        self._index_times()

    def _index_times(self):
        # A few recognizers emit overlapping or out-of-order boundaries.
        self.times = sorted((s["start"], i) for i, s in enumerate(self.segments))

    def at(self, time):
        pos = bisect_right(self.times, (time, len(self.segments))) - 1
        if pos < 0:
            return -1
        row = self.times[pos][1]
        return row if self.segments[row]["end"] > time else -1

    def nearest(self, time):
        """Keep pauses unhighlighted but reveal the nearest phrase on seek."""
        if not self.times:
            return -1
        pos = bisect_right(self.times, (time, len(self.segments)))
        if pos == 0:
            return self.times[0][1]
        previous = self.times[pos - 1][1]
        if pos < len(self.times) and self.times[pos][0] - time < time - self.segments[previous]["end"]:
            return self.times[pos][1]
        return previous

    def highlight(self, row):
        if row == self.active:
            return
        before, self.active = self.active, row
        for n in (before, row):
            if 0 <= n < len(self.segments):
                self.dataChanged.emit(self.index(n, 0), self.index(n, 2), [Qt.BackgroundRole])

    def rowCount(self, parent=None):
        return 0 if parent and parent.isValid() else len(self.segments)

    def columnCount(self, parent=None):
        return 0 if parent and parent.isValid() else 3

    def headerData(self, section, orientation, role):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return ("Начало / конец", "Спикер", "Текст")[section]

    def data(self, index, role):
        if not index.isValid():
            return
        seg = self.segments[index.row()]
        if role in (Qt.DisplayRole, Qt.EditRole):
            if index.column() == 0:
                return stamp(seg["start"]) + "\n" + stamp(seg["end"])
            if role == Qt.DisplayRole and index.column() == 1 and seg.get("overlaps"):
                return "⇄ " + seg.get("speaker", "")
            return seg.get("speaker" if index.column() == 1 else "text", "")
        if role == Qt.ToolTipRole:
            if index.column() == 2:
                return "<qt>" + escape(seg["text"]) + "</qt>"
            if index.column() == 0:
                lines = ["Двойной щелчок для правки времени"]
                if seg.get("words"):
                    lines.append("Исходные метки слов")
                    lines.extend(f"{stamp(w['start'])}   {w['word'].strip()}" for w in seg["words"])
                return "\n".join(lines)
            if seg.get("overlaps"):
                return "Одновременная речь. Проверьте спикера.\n" + "\n".join(
                    f"{stamp(a)} – {stamp(b)}" for a, b in seg["overlaps"]
                )
            return seg.get("speaker", "")

    def flags(self, index):
        flags = super().flags(index)
        return flags | Qt.ItemIsEditable if index.column() == 2 else flags

    def setData(self, index, value, role=Qt.EditRole):
        if not index.isValid() or role != Qt.EditRole or index.column() != 2:
            return False
        self.patch("Правка текста", {index.row(): {"text": value}})
        return True

    def apply(self, changes, forward):
        first, last = changes[0][0], changes[-1][0]
        structure = len(changes[0][1]) != len(changes[0][2])
        if structure:
            self.beginResetModel()
            self.active = -1
        retime = False
        for i, previous, current in changes:
            old, new = (previous, current) if forward else (current, previous)
            retime |= old[0]["start"] != new[0]["start"]
            self.segments[i : i + len(old)] = new
        if structure or retime:
            self._index_times()
        if structure:
            self.endResetModel()
        else:
            self.dataChanged.emit(self.index(first, 0), self.index(last, 2))
        self.modified.emit()

    def patch(self, name, updates):
        changes = []
        for i, values in sorted(updates.items()):
            old = self.segments[i]
            new = {**old, **values}
            if old != new:
                changes.append((i, [old], [new]))
        if changes:
            self.undo.push(Edit(self, name, changes))

    def retime(self, i, start, end, duration):
        if not 0 <= start < end <= duration + 0.0005:
            raise ValueError("Начало должно быть раньше конца, обе метки — в пределах записи.")
        if i and start < self.segments[i - 1]["start"]:
            raise ValueError("Начало должно быть не раньше начала предыдущей фразы.")
        if i + 1 < len(self.segments) and start > self.segments[i + 1]["start"]:
            raise ValueError("Начало не должно выходить за начало следующей фразы.")
        changes = {"start": start, "end": end}
        if "overlaps" in self.segments[i]:
            changes["overlaps"] = [
                [max(a, start), min(b, end)]
                for a, b in self.segments[i]["overlaps"]
                if a < end and b > start
            ]
        self.patch("Изменение времени", {i: changes})

    def merge(self, i):
        if not 0 <= i < len(self.segments) - 1:
            return
        a, b = self.segments[i : i + 2]
        combined = {
            **a,
            "end": max(a["end"], b["end"]),
            "text": f"{a['text'].rstrip()} {b['text'].lstrip()}".strip(),
            "words": (a.get("words") or []) + (b.get("words") or []),
        }
        if a.get("overlaps") or b.get("overlaps"):
            combined["overlaps"] = a.get("overlaps", []) + b.get("overlaps", [])
        self.undo.push(Edit(self, "Объединение", [(i, [a, b], [combined])]))

    def split(self, i, cut, time):
        seg = self.segments[i]
        left, right = seg["text"][:cut].strip(), seg["text"][cut:].strip()
        if not left or not right:
            raise ValueError("Поместите курсор между двумя частями текста.")
        if not seg["start"] < time < seg["end"]:
            raise ValueError("Метка разделения должна находиться внутри фразы.")
        words = seg.get("words") or []
        split_at = sum((w["start"] + w["end"]) / 2 < time for w in words)
        parts = [
            {**seg, "text": left, "end": time, "words": words[:split_at]},
            {**seg, "text": right, "start": time, "words": words[split_at:]},
        ]
        for part in parts:
            if "overlaps" in part:
                part["overlaps"] = [
                    [max(a, part["start"]), min(b, part["end"])]
                    for a, b in seg["overlaps"]
                    if a < part["end"] and b > part["start"]
                ]
        self.undo.push(Edit(self, "Разделение", [(i, [seg], parts)]))
