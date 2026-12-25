"""介面外觀：所有顏色、圓角、陰影都集中在這個檔。

材質參考 Master UI（https://github.com/master-co/ui，MIT，Copyright (c) Aoyue Design LLC.，
授權全文見 THIRD_PARTY.md）的 Obsidian（深色）與 Moonstone（淺色）主題：由上往下打光的漸層、
頂部高光、半像素細邊線、多層陰影、內凹的輸入框。這裡用 Qt 重新畫出來，沒有使用它的程式碼。
"""
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QAbstractSpinBox, QButtonGroup, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel,
                               QPushButton, QVBoxLayout, QWidget)

FONTS = ["Microsoft JhengHei UI", "Segoe UI"]
R_CARD, R_BTN, R_WELL = 22, 14, 12
PAD = 14                                    # 卡片四周留給陰影的空間

# 顏色寫成 (r, g, b, 透明度 0~1) 或 "#rrggbb"
THEMES = {
    "dark": dict(
        page=("#1f2020", "#141515"), card=("#1f2020", "#1c1c1d"), well="#0e0e0f", raised=("#343536", "#2a2b2c"),
        primary=("#fbfbfb", "#e4e5e7"), on_primary="#141515", title="#eeeef0", text="#bdbec0", muted="#999a9c",
        edge=(255, 255, 255, .14), shine=(255, 255, 255, .07), primary_shine=(255, 255, 255, 1.0),
        shadow=(0, 0, 0, .34), on="#eeeef0", knob_on="#141515", knob_off="#bdbec0",
        green="#8fd19b", amber="#e6bd72", red="#ee8f8a"),
    "light": dict(
        page=("#ffffff", "#f4f4f5"), card=("#ffffff", "#fcfdfd"), well="#f3f4f4", raised=("#ffffff", "#f7f7f8"),
        primary=("#303032", "#161719"), on_primary="#fafafb", title="#181819", text="#464749", muted="#5e5f61",
        edge=(24, 24, 25, .14), shine=(255, 255, 255, .95), primary_shine=(255, 255, 255, .25),
        shadow=(24, 24, 25, .07), on="#1a1b1c", knob_on="#ffffff", knob_off="#ffffff",
        green="#28683b", amber="#85590c", red="#a8322c"),
}
T = dict(THEMES["dark"])
S = 1.0                                     # 介面大小倍率；其他尺寸都照 100% 寫，用 px() 換算


def set_scale(v):
    global S
    S = v


def px(n):
    return round(n * S)


def use(name):
    T.clear()
    T.update(THEMES.get(name, THEMES["dark"]))


def q(c):
    return QColor(c) if isinstance(c, str) else QColor.fromRgbF(c[0] / 255, c[1] / 255, c[2] / 255, c[3])


def css(c):
    c = q(c)
    return f"rgba({c.red()},{c.green()},{c.blue()},{c.alphaF():.3f})"


def qss():
    return f"""
    QWidget {{ color: {T['text']}; font-size: {px(14)}px; }}
    QLabel {{ background: transparent; }}
    QLabel[role="title"] {{ color: {T['title']}; font-size: {px(24)}px; font-weight: 600; }}
    QLabel[role="state"] {{ color: {T['title']}; font-size: {px(22)}px; font-weight: 600; }}
    QLabel[role="section"] {{ color: {T['title']}; font-size: {px(15)}px; font-weight: 600; }}
    QLabel[role="label"] {{ color: {T['title']}; }}
    QLabel[role="value"] {{ color: {T['title']}; font-size: {px(17)}px; font-weight: 600; }}
    QLabel[role="muted"] {{ color: {T['muted']}; font-size: {px(12)}px; }}
    QAbstractSpinBox, QPlainTextEdit {{ background: {T['well']}; color: {T['title']}; border: 1px solid {css(T['edge'])};
        border-radius: {px(R_WELL)}px; padding: {px(6)}px {px(10)}px; selection-background-color: {T['title']}; selection-color: {T['page'][1]}; }}
    QPlainTextEdit {{ color: {T['text']}; font-size: {px(13)}px; padding: {px(8)}px; }}
    QAbstractSpinBox:focus, QPlainTextEdit:focus {{ border-color: {T['muted']}; }}
    QAbstractSpinBox:disabled {{ color: {T['muted']}; }}
    QScrollArea, QScrollArea > QWidget > QWidget, QStackedWidget {{ background: transparent; border: none; }}
    QScrollBar:vertical {{ background: transparent; width: {px(10)}px; margin: {px(2)}px; }}
    QScrollBar::handle:vertical {{ background: {css(T['edge'])}; border-radius: {px(3)}px; min-height: {px(36)}px; }}
    QScrollBar:horizontal {{ background: transparent; height: {px(10)}px; margin: {px(2)}px; }}
    QScrollBar::handle:horizontal {{ background: {css(T['edge'])}; border-radius: {px(3)}px; min-width: {px(36)}px; }}
    QScrollBar::handle:horizontal:hover, QScrollBar::handle:vertical:hover {{ background: {T['muted']}; }}
    QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; width: 0; height: 0; }}
    QAbstractScrollArea::corner {{ background: transparent; border: none; }}
    QToolTip {{ background: {T['card'][0]}; color: {T['title']}; border: 1px solid {css(T['edge'])}; padding: {px(4)}px; }}
    """


# ---- 材質 ----
def _gradient(rect, pair):
    g = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    g.setColorAt(0, q(pair[0]))
    g.setColorAt(1, q(pair[1]))
    return g


def raised(p, rect, r, fill, shine, shadow=(1, 3, 6, 12), edge=None):
    """浮起的表面：多層陰影、漸層、頂部高光、細邊線。"""
    p.setPen(Qt.PenStyle.NoPen)
    base = q(T["shadow"])
    for d in shadow:                                     # 每層往下偏移，越遠越淡
        c = QColor(base)
        c.setAlphaF(base.alphaF() / (1 + d / 4))
        p.setBrush(c)
        p.drawRoundedRect(rect.adjusted(-d / 4, d / 6, d / 4, d), r + d / 4, r + d / 4)
    p.setBrush(_gradient(rect, fill))
    p.drawRoundedRect(rect, r, r)
    p.setBrush(Qt.BrushStyle.NoBrush)
    g = QLinearGradient(rect.topLeft(), rect.topLeft() + QPointF(0, r))
    g.setColorAt(0, q(shine))
    g.setColorAt(1, QColor(255, 255, 255, 0))
    p.setPen(QPen(g, 1))
    p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), r - 1, r - 1)
    p.setPen(QPen(q(edge or T["edge"]), 1))
    p.drawRoundedRect(rect.adjusted(.5, .5, -.5, -.5), r, r)


def well(p, rect, r, fill=None):
    """凹下去的槽。"""
    p.setBrush(q(fill or T["well"]))
    p.setPen(QPen(q(T["edge"]), 1))
    p.drawRoundedRect(rect.adjusted(.5, .5, -.5, -.5), r, r)


def painter(w):
    p = QPainter(w)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(S, S)                                        # 之後都用 100% 的座標畫，線條照實際像素重畫所以不會糊
    return p


def area(w):
    """元件的範圍，換算成 100% 的座標。"""
    return QRectF(0, 0, w.width() / S, w.height() / S)


def draw_text(p, r, text):
    """文字用元件本身（已放大）的字型畫，不能再乘一次倍率。"""
    p.save()
    p.resetTransform()
    p.drawText(QRectF(r.x() * S, r.y() * S, r.width() * S, r.height() * S), Qt.AlignmentFlag.AlignCenter, text)
    p.restore()


# ---- 元件 ----
class KeyFocus:
    """只有用鍵盤切換過來時才畫焦點框。"""
    ring = False

    def focusInEvent(self, e):
        self.ring = e.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason)
        super().focusInEvent(e)

    def focusOutEvent(self, e):
        self.ring = False
        super().focusOutEvent(e)


class Root(QWidget):
    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), _gradient(QRectF(self.rect()), T["page"]))


class Card(QFrame):
    def __init__(self, *rows, spacing=14):
        super().__init__()
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(px(PAD + 20), px(PAD + 12), px(PAD + 20), px(PAD + 22))
        self.box.setSpacing(px(spacing))
        for r in rows:
            self.box.addWidget(r) if isinstance(r, QWidget) else self.box.addLayout(r)

    def paintEvent(self, _):
        raised(painter(self), area(self).adjusted(PAD, PAD / 2, -PAD, -PAD), R_CARD, T["card"], T["shine"])


class Button(KeyFocus, QPushButton):
    def sizeHint(self):
        return QSize(max(px(80), self.minimumWidth()), px(44))      # 系統預設的最小寬度不會跟著倍率變，自己算

    def __init__(self, text, primary=False, width=0):
        super().__init__(text)
        self.primary = primary
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(px(44))
        self.setMinimumWidth(px(width or self.fontMetrics().horizontalAdvance(text) + 44))

    def paintEvent(self, _):
        p = painter(self)
        on = self.isEnabled()
        p.setOpacity(1 if on else .4)
        down = on and self.isDown()
        rect = area(self).adjusted(3, 2, -3, -6).translated(0, 1 if down else 0)
        fill = T["primary"] if self.primary else T["raised"]
        if down or (on and self.underMouse()):
            fill = tuple(q(c).darker(112 if down else 104).name() for c in fill)
        raised(p, rect, R_BTN, fill, T["primary_shine"] if self.primary else T["shine"], () if down or not on else (1, 2, 4))
        if self.ring:
            p.setPen(QPen(q(T["muted"]), 1.5))
            p.drawRoundedRect(rect.adjusted(-2, -2, 2, 2), R_BTN + 2, R_BTN + 2)
        p.setPen(q(T["on_primary"] if self.primary else T["title"]))
        f = QFont(self.font())
        f.setWeight(QFont.Weight.DemiBold)
        p.setFont(f)
        draw_text(p, rect, self.text())


class Switch(KeyFocus, QAbstractButton):
    def __init__(self, checked, name):
        super().__init__()
        self.setCheckable(True)
        self.setChecked(checked)
        self.setAccessibleName(name)
        self.setFixedSize(px(48), px(30))
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, _):
        p = painter(self)
        p.setOpacity(1 if self.isEnabled() else .45)
        r = QRectF(2, 2, 44, 26)
        well(p, r, 13, T["on"] if self.isChecked() else None)
        raised(p, QRectF(r.right() - 23 if self.isChecked() else r.left() + 3, 5, 20, 20), 10,
               (T["knob_on" if self.isChecked() else "knob_off"],) * 2, T["shine"], (1, 2))
        if self.ring:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(q(T["muted"]), 1.5))
            p.drawRoundedRect(area(self).adjusted(1, 1, -1, -1), 14, 14)


class _Segment(KeyFocus, QAbstractButton):
    def __init__(self, text):
        super().__init__()
        self.setText(text)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(px(32))
        self.setMinimumWidth(px(self.fontMetrics().horizontalAdvance(text) + 34))

    def paintEvent(self, _):
        p = painter(self)
        r = area(self).adjusted(1, 1, -1, -2)
        if self.isChecked():
            raised(p, r, R_WELL - 3, T["raised"], T["shine"], (1, 2))
        if self.ring:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(q(T["muted"]), 1))
            p.drawRoundedRect(r, R_WELL - 3, R_WELL - 3)
        p.setPen(q(T["title" if self.isChecked() or self.underMouse() else "muted"]))
        draw_text(p, r, self.text())


class Segmented(QFrame):
    """幾選一。changed 送出選到第幾個。"""
    changed = Signal(int)

    def __init__(self, options, index=0):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(px(4), px(4), px(4), px(4))
        lay.setSpacing(px(2))
        self.group = QButtonGroup(self)
        for i, text in enumerate(options):
            b = _Segment(text)
            b.setChecked(i == index)
            self.group.addButton(b, i)
            lay.addWidget(b)
        self.group.idClicked.connect(self.changed)

    def paintEvent(self, _):
        well(painter(self), area(self), R_WELL)


class Fold(KeyFocus, QAbstractButton):
    """可以摺疊的標題，點一下展開或收起。"""

    def __init__(self, text, opened):
        super().__init__()
        self.setText(text)
        self.setCheckable(True)
        self.setChecked(opened)
        self.setFixedHeight(px(44))
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def sizeHint(self):
        return QSize(px(200), px(44))

    def paintEvent(self, _):
        p = painter(self)
        r = area(self)
        y = r.height() / 2
        p.setPen(QPen(q(T["title" if self.underMouse() else "muted"]), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                      Qt.PenJoinStyle.RoundJoin))
        p.drawPolyline([QPointF(2, y - 2.5), QPointF(7, y + 2.5), QPointF(12, y - 2.5)] if self.isChecked() else
                       [QPointF(4.5, y - 5), QPointF(9.5, y), QPointF(4.5, y + 5)])
        if self.ring:
            p.setPen(QPen(q(T["muted"]), 1))
            p.drawRoundedRect(r.adjusted(-1, 4, -1, -4), R_WELL - 3, R_WELL - 3)
        f = QFont(self.font())
        f.setPixelSize(px(15))
        f.setWeight(QFont.Weight.DemiBold)
        p.setFont(f)
        p.setPen(q(T["title"]))
        p.resetTransform()
        p.drawText(self.rect().adjusted(px(22), 0, 0, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.text())


class Number(QDoubleSpinBox):
    """數字框。要先點進去滾輪才有作用，避免捲動頁面時不小心改到數值。"""

    def __init__(self, value, lo, hi, step, digits, width=84):
        super().__init__()
        self.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setDecimals(digits)
        self.setRange(lo, hi)
        self.setSingleStep(step)
        self.setValue(value)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFixedSize(px(width), px(38))

    def wheelEvent(self, e):
        super().wheelEvent(e) if self.hasFocus() else e.ignore()


class Meter(QWidget):
    """剩餘時間條，value 是 0~1。"""

    def __init__(self):
        super().__init__()
        self.value = 0.0
        self.setFixedHeight(px(10))

    def set(self, v):
        self.value = max(0.0, min(1.0, v))
        self.update()

    def paintEvent(self, _):
        p = painter(self)
        r = area(self)
        well(p, r, 5)
        if self.value > 0.01:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(q(T["green" if self.value > .5 else "amber" if self.value > .2 else "red"]))
            p.drawRoundedRect(QRectF(2, 2, max(6, (r.width() - 4) * self.value), 6), 3, 3)


class Chip(QFrame):
    """訂單上的一樣材料：圖示＋名稱。"""

    def __init__(self, text, pixmap=None):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(px(10), px(5), px(14), px(5))
        lay.setSpacing(px(8))
        if pixmap:
            pic = QLabel()
            pic.setPixmap(pixmap)
            lay.addWidget(pic)
        lay.addWidget(label(text, "label"))

    def paintEvent(self, _):
        well(painter(self), area(self), R_WELL)


class Dot(QWidget):
    """狀態燈。"""

    def __init__(self):
        super().__init__()
        self.color = "muted"
        self.setFixedSize(px(12), px(12))

    def set(self, color):
        self.color = color
        self.update()

    def paintEvent(self, _):
        p = painter(self)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(q(T[self.color]))
        p.drawEllipse(1, 1, 10, 10)


def label(text, role=None, wrap=False):
    w = QLabel(text)
    if role:
        w.setProperty("role", role)
    w.setWordWrap(wrap)
    return w
