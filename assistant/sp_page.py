"""每一頁共用的骨架：上面固定的標題卡（開始鈕在裡面），下面可以捲動。

開始鈕永遠在同一個位置：標題卡不跟著捲動，而且不管有沒有捲軸，右邊都留一樣的寬度。
"""
from PySide6.QtCore import QEvent, QRectF, Qt, QTimer
from PySide6.QtGui import QPen
from PySide6.QtWidgets import QApplication, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

import sp_motion
import theme
from sp_motion import Card
from theme import label, px

SIDE = 14                       # 內容離左右邊多遠
MOST = .45                      # 標題卡最多佔這一頁多高；超過（視窗很矮、字很大）就跟著捲動
GLOW = 1600                     # 標亮多久（毫秒）


def head(title, note, button=None, *more):
    """標題卡。按鈕和標題同一排，下面的字有幾行都不會動到它。"""
    line, words = QHBoxLayout(), QVBoxLayout()
    line.setSpacing(px(12))
    name = label(title, "state")
    name.setFixedHeight(px(44))
    line.addWidget(name, 1)
    if button:
        button.setFixedWidth(px(120))
        line.addWidget(button)
    words.setSpacing(px(4))
    for w in (label(note, "muted", True), *more):
        words.addWidget(w)
    return Card(line, words, spacing=2)


class Page(QScrollArea):
    top, pinned = None, True                    # 標題卡；它是不是固定在上面

    def __init__(self, top=None):
        super().__init__()
        body = QWidget()
        self.box = QVBoxLayout(body)
        self.box.setSpacing(0)
        self.setWidget(body)
        self.setWidgetResizable(True)
        self.bar, self.top = self.verticalScrollBar(), top
        self.bar.rangeChanged.connect(self.fit)
        self.bar.valueChanged.connect(self.follow)
        if top:
            top.setParent(self)
            top.installEventFilter(self)
        self.fit()

    def fit(self, *_):
        """標題卡放好，並把捲動的部分讓出位置。"""
        side, gutter = px(SIDE), self.bar.sizeHint().width()
        width, high = max(1, self.width() - gutter - 2 * side), 0
        if self.top:
            high = self.top.heightForWidth(width) if self.top.hasHeightForWidth() else self.top.sizeHint().height()
            self.pinned = high <= self.height() * MOST
            self.top.resize(width, high)
        self.box.setContentsMargins(side, 0 if self.pinned else high, side + (0 if self.bar.maximum() else gutter), side)
        self.setViewportMargins(0, high if self.pinned else 0, 0, 0)
        self.follow()

    def follow(self, *_):
        if self.top:
            self.top.move(px(SIDE), 0 if self.pinned else -self.bar.value())
            self.top.raise_()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.fit()

    def eventFilter(self, w, e):
        if w is self.top and e.type() == QEvent.Type.LayoutRequest:      # 說明多一行、少一行
            self.fit()
        return super().eventFilter(w, e)

    def show_card(self, card):
        """捲到這張卡片，並短暫標亮。"""
        QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest.value)       # 剛展開的內容先排好，位置才準
        self.bar.setValue(card.mapTo(self.widget(), card.rect().topLeft()).y())
        Glow(card)


class Glow(QWidget):
    """卡片外框亮一下再淡掉。不擋滑鼠。關掉動畫時就亮著，時間到直接收起。"""

    def __init__(self, card):
        super().__init__(card)
        for old in card.findChildren(Glow, options=Qt.FindChildOption.FindDirectChildrenOnly):
            if old is not self:
                old.end()
        self.power = 1.0
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setGeometry(card.rect())
        self.show()
        self.raise_()
        if sp_motion.enabled():
            sp_motion.Motion(self, GLOW, 0.0, 1.0, self.fade, self.end)
        else:
            QTimer.singleShot(GLOW, self, self.end)

    def fade(self, t):
        self.power = min(1.0, 2.2 * (1 - t))
        self.update()

    def end(self):
        self.hide()
        self.deleteLater()

    def paintEvent(self, _):
        p, tone = theme.painter(self), theme.q(theme.T["title"])
        r = theme.area(self).adjusted(theme.PAD, theme.PAD / 2, -theme.PAD, -theme.PAD)
        p.setOpacity(self.power)
        p.setPen(QPen(tone, 2))
        fill = theme.q(theme.T["title"])
        fill.setAlphaF(.06)
        p.setBrush(fill)
        p.drawRoundedRect(QRectF(r).adjusted(1, 1, -1, -1), theme.R_CARD, theme.R_CARD)