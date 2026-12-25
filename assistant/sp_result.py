"""標題下面的「最近結果」：點一下到那個功能，按 ✕ 收起。看過就不再出現，日誌裡還找得到。"""
from PySide6.QtCore import QPointF, QSize, Qt, Signal
from PySide6.QtGui import QPen
from PySide6.QtWidgets import QAbstractButton, QHBoxLayout, QSizePolicy, QWidget

import sp_motion
import theme
from sp_menu import Tip
from theme import KeyFocus, px

HIGH = 28


class Line(KeyFocus, QAbstractButton):
    """一行字，右邊有箭頭。太長用…省略，這時滑鼠停住才會跳出全文。"""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(px(HIGH))
        self.setMinimumWidth(px(60))
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set(self, text):
        self.setText(text)
        self.setAccessibleName(f"{text}　點一下到這個功能")
        self.updateGeometry()
        self.check()

    def type(self):
        f = self.font()
        f.setPixelSize(max(1, px(12)))
        return f

    def words(self):
        from PySide6.QtGui import QFontMetrics
        return QFontMetrics(self.type())

    def sizeHint(self):
        return QSize(self.words().horizontalAdvance(self.text()) + px(36), px(HIGH))

    def check(self):
        self.setToolTip(self.text() if self.words().horizontalAdvance(self.text()) > self.width() - px(34) else "")

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.check()

    def event(self, e):
        return Tip.handle(self, e) or super().event(e)

    def paintEvent(self, _):
        p, r, hot = theme.painter(self), theme.area(self), self.underMouse() or self.ring
        if hot:
            theme.well(p, r, 9)
        tone = theme.q(theme.T["title" if hot else "muted"])
        x, y = r.right() - 14, r.center().y()
        p.setPen(QPen(tone, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPolyline([QPointF(x, y - 4), QPointF(x + 4, y), QPointF(x, y + 4)])
        p.resetTransform()
        p.setFont(self.type())
        box = self.rect().adjusted(px(9), 0, -px(22), 0)
        p.drawText(box, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   self.words().elidedText(self.text(), Qt.TextElideMode.ElideRight, box.width()))


class Cross(KeyFocus, QAbstractButton):
    """✕"""

    def __init__(self, name, size=HIGH):
        super().__init__()
        self.setAccessibleName(name)
        self.setFixedSize(px(size), px(size))
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, _):
        p, r, hot = theme.painter(self), theme.area(self), self.underMouse() or self.ring
        if hot:
            theme.well(p, r, 9)
        c = r.center()
        p.setPen(QPen(theme.q(theme.T["title" if hot else "muted"]), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(c.x() - 4, c.y() - 4), QPointF(c.x() + 4, c.y() + 4))
        p.drawLine(QPointF(c.x() - 4, c.y() + 4), QPointF(c.x() + 4, c.y() - 4))


class LastResult(QWidget):
    """高度固定，收起來時下面的畫面不會跳。"""
    picked = Signal()
    closed = Signal()

    def __init__(self):
        super().__init__()
        self.setFixedHeight(px(HIGH))
        self.line, self.cross = Line(), Cross("收起最近結果")
        self.line.clicked.connect(self.picked)
        self.cross.clicked.connect(self.closed)
        box = QHBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(px(2))
        box.addWidget(self.line)
        box.addWidget(self.cross)
        box.addStretch(1)

    def fill(self, last):
        """last 是 [功能, 時間, 一句話]；空的就收起。"""
        def change():
            self.line.set(f"最近結果　{last[1]}　{last[2]}".replace("\n", "　") if last else "")
            for w in (self.line, self.cross):
                sp_motion.shown(w, bool(last))
        sp_motion.crossfade(self, change)