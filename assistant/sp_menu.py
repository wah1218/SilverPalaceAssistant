"""所有跳出來的小視窗共用的樣子：選單、輸入框的右鍵選單、滑鼠停住的說明。圓角、陰影、顏色和卡片同一套。

視窗本身是透明的，四周留一圈給陰影，所以四個角不會露出方形底色。
"""
from PySide6.QtCore import QEvent, QMargins, QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QFont, QPen
from PySide6.QtWidgets import QAbstractSpinBox, QLabel, QLineEdit, QMenu, QPlainTextEdit

import sp_motion
import theme
from theme import px

EDGE = 12                                       # 四周留給陰影的空間
R_MENU, R_ITEM = 14, 9


def beside(row, size, room):
    """選單放在這一列的右邊；右邊放不下就放左邊，兩邊都不夠就貼齊螢幕邊。"""
    x = row.right() + 1
    if x + size.width() > room.right() + 1:
        x = row.left() - size.width() if row.left() - size.width() >= room.left() else room.right()
    return QPoint(max(room.left(), min(x, room.right() + 1 - size.width())),
                  max(room.top(), min(row.top(), room.bottom() + 1 - size.height())))


def _float(w):
    """沒有系統邊框和方形陰影的透明小視窗。"""
    w.setWindowFlags(w.windowFlags() | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint)
    w.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)


class Menu(QMenu):
    """用法和 QMenu 一樣（方向鍵、Enter、Esc、子選單都照舊），只是自己畫。

    目前所在的那一項用 mark() 打勾；功能名稱可能有 &，一律用 put() 加項目。
    """

    def __init__(self, parent, title=""):
        super().__init__(title, parent)
        _float(self)
        self.setStyleSheet(f"""
            QMenu {{ background: transparent; border: none; padding: {px(EDGE + 6)}px; font-size: {px(14)}px; }}
            QMenu::item {{ padding: {px(9)}px {px(38)}px {px(9)}px {px(14)}px; min-width: {px(96)}px; }}
            QMenu::separator {{ height: 1px; margin: {px(6)}px {px(8)}px; }}""")

    def put(self, text, do, on=True):
        a = self.addAction(text.replace("&", "&&"), do)
        a.setEnabled(on)
        return a

    def mark(self, text):
        """目前就在這裡：打勾，不能點。"""
        a = self.addAction(text.replace("&", "&&"))
        a.setCheckable(True)
        a.setChecked(True)
        a.setEnabled(False)
        return a

    def sub(self, title):
        m = Menu(self, title)
        self.addMenu(m)
        return m

    def open_beside(self, w):
        """開在元件 w 的旁邊。對齊的是看得到的面板，不是外圈的陰影。"""
        self.ensurePolished()
        gap, size = px(EDGE), self.sizeHint()
        at = beside(QRect(w.mapToGlobal(QPoint(0, 0)), w.size()), size.shrunkBy(QMargins(gap, gap, gap, gap)), w.screen().availableGeometry())
        self.popup(at - QPoint(gap, gap))

    def open_at(self, point):
        self.popup(point - QPoint(px(EDGE), px(EDGE)))

    def showEvent(self, e):
        super().showEvent(e)
        up = self.parentWidget()
        if isinstance(up, Menu) and up.isVisible():      # 子選單：扣掉兩邊的陰影，貼近上一層
            near = 2 * px(EDGE) - px(4)
            self.move(self.x() + (-near if self.x() > up.x() else near), self.y())
        sp_motion.appear(self)

    def paintEvent(self, _):
        p = theme.painter(self)
        theme.raised(p, theme.area(self).adjusted(EDGE, EDGE, -EDGE, -EDGE), R_MENU, theme.T["card"], theme.T["shine"], (1, 3, 6))
        for a in self.actions():
            if a.isVisible():
                self.draw_row(p, a, self.actionGeometry(a))

    def draw_row(self, p, a, box):
        r = QRectF(box.x() / theme.S, box.y() / theme.S, box.width() / theme.S, box.height() / theme.S)
        y, right = r.center().y(), r.right() - 18
        if a.isSeparator():
            p.setPen(QPen(theme.q(theme.T["edge"]), 1))
            p.drawLine(QPointF(r.left() + 8, y), QPointF(r.right() - 8, y))
            return
        if a is self.activeAction() and a.isEnabled():
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.q(theme.T["raised"][0] if theme.T["raised"][0] != theme.T["card"][0] else theme.T["well"]))
            p.drawRoundedRect(r.adjusted(0, 1, 0, -1), R_ITEM, R_ITEM)
        tone = theme.q(theme.T["title" if a.isEnabled() else "muted"])
        p.setOpacity(1 if a.isEnabled() or a.isChecked() else .55)
        p.setPen(QPen(tone, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        if a.isChecked():
            p.drawPolyline([QPointF(right - 5, y), QPointF(right - 1.5, y + 3.5), QPointF(right + 5, y - 4)])
        elif a.menu():
            p.drawPolyline([QPointF(right, y - 4), QPointF(right + 4, y), QPointF(right, y + 4)])
        p.save()
        p.resetTransform()
        f = QFont(self.font())
        f.setPixelSize(max(1, px(14)))
        p.setFont(f)
        p.drawText(box.adjusted(px(14), 0, -px(30), 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, a.text().replace("&&", "&"))
        p.restore()
        p.setOpacity(1)


# ---- 輸入框的右鍵選單（系統預設的是直角英文選單） ----
def text_menu(w):
    """剪下、複製、貼上、全選。w 是輸入框、數字框或紀錄。"""
    edit = w.lineEdit() if isinstance(w, QAbstractSpinBox) else w
    line = isinstance(edit, QLineEdit)
    chosen = edit.hasSelectedText() if line else edit.textCursor().hasSelection()
    hidden = line and edit.echoMode() != QLineEdit.EchoMode.Normal            # 隱藏中的金鑰不能複製
    some = bool(edit.text()) if line else not edit.document().isEmpty()
    m = Menu(w)
    m.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    if not edit.isReadOnly():
        m.put("剪下", edit.cut, chosen and not hidden)
    m.put("複製", edit.copy, chosen and not hidden)
    if not edit.isReadOnly():
        m.put("貼上", edit.paste, w.isEnabled())
    m.addSeparator()
    m.put("全選", edit.selectAll, some)
    return m


def text_menus(root):
    """讓 root 裡所有可以打字或選字的地方都用同一種選單。"""
    for w in root.findChildren(QAbstractSpinBox) + root.findChildren(QLineEdit) + root.findChildren(QPlainTextEdit):
        if isinstance(w.parentWidget(), QAbstractSpinBox) or w.contextMenuPolicy() == Qt.ContextMenuPolicy.CustomContextMenu:
            continue
        w.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        w.customContextMenuRequested.connect(lambda at, w=w: text_menu(w).open_at(w.mapToGlobal(at)))


# ---- 滑鼠停住的說明 ----
class Tip(QLabel):
    """圓角的說明框。w 要設好 toolTip，並在自己的 event 裡呼叫 Tip.handle。"""
    now = None

    def __init__(self, w, at):
        super().__init__(w.toolTip(), w, Qt.WindowType.ToolTip)
        _float(self)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)
        self.setStyleSheet(f"color: {theme.T['title']}; font-size: {px(13)}px; background: transparent;")
        self.setContentsMargins(px(EDGE + 12), px(EDGE + 8), px(EDGE + 12), px(EDGE + 8))
        room = w.screen().availableGeometry()
        self.setFixedWidth(min(px(480), room.width(), self.fontMetrics().horizontalAdvance(self.text()) + 2 * px(EDGE + 14)))
        self.adjustSize()
        spot = at + QPoint(-px(EDGE), px(10))
        self.move(max(room.left(), min(spot.x(), room.right() - self.width())), max(room.top(), min(spot.y(), room.bottom() - self.height())))

    def paintEvent(self, e):
        theme.raised(theme.painter(self), theme.area(self).adjusted(EDGE, EDGE, -EDGE, -EDGE), theme.R_WELL, theme.T["card"], theme.T["shine"], (1, 3, 6))
        super().paintEvent(e)

    @classmethod
    def handle(cls, w, e):
        """處理說明的出現和收起。回傳 True 表示這個事件處理完了。"""
        if e.type() == QEvent.Type.ToolTip:
            if w.toolTip() and not cls.now:
                cls.now = cls(w, e.globalPos())
                sp_motion.appear(cls.now)
                cls.now.show()
            return True
        if e.type() in (QEvent.Type.Leave, QEvent.Type.MouseButtonPress, QEvent.Type.Hide) and cls.now:
            old, cls.now = cls.now, None
            old.hide()
            old.deleteLater()
        return False
