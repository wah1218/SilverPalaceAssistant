"""左邊的功能清單與自由分類：建立、命名、摺疊、移動、調順序。

排列存在總介面設定的 groups；沒改過就照 features 裡的預設。功能用名稱記住，所以還沒做好的功能做好之後，位置不會變。
這裡只管清單的樣子，不碰執行中的功能。
"""
import copy

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QFont, QKeySequence, QPen, QShortcut
from PySide6.QtWidgets import QAbstractButton, QApplication, QFrame, QHBoxLayout, QLineEdit, QScrollArea, QVBoxLayout, QWidget

import sp_motion
import theme
from sp_menu import Menu, text_menus
from theme import Button, KeyFocus, label, px

REST, NEW = "未分類", "新分類"
PREP = "開發中"                                 # 還沒做好的功能放這裡，預設收起來
NAME_MAX = 20
SIDE = 236
UNDO = 10000                                    # 搬完之後「復原」留多久（毫秒）


# ---- 排列（純資料） ----
def arrange(saved, default, names):
    """回傳 {"list": [{"name", "open", "items"}], "rest": [...], "rest_open"}。

    saved 看不懂就用預設；不存在或重複的功能略過；沒排到的（新功能）放未分類。"""
    use = saved if isinstance(saved, dict) and isinstance(saved.get("list"), list) else default
    seen, out = set(), {"list": [], "rest": [], "rest_open": use.get("rest_open") is not False}

    def pick(items):
        good = []
        for n in items if isinstance(items, list) else []:
            if isinstance(n, str) and n in names and n not in seen:
                seen.add(n)
                good.append(n)
        return good
    for g in use["list"]:
        if isinstance(g, dict) and isinstance(g.get("name"), str) and g["name"].strip():
            out["list"].append({"name": unique(g["name"], out["list"]), "open": g.get("open") is not False, "items": pick(g.get("items"))})
    out["rest"] = pick(use.get("rest"))
    out["rest"] += [n for n in names if n not in seen]
    return out


def fold_prep(data, coming):
    """把舊設定裡的「開發中」收起來。使用者改過名、刪掉，或放了能用的功能進去，就保留他的安排。"""
    for g in data["list"]:
        if g["name"] == PREP and g["items"] and set(g["items"]) <= set(coming):
            g["open"] = False


def bring_out(data, title, near):
    """功能做好了：還在「開發中」就移到 near 所在的那一類（沒有就未分類）。使用者自己搬過的不動。"""
    for g in data["list"]:
        if g["name"] == PREP and title in g["items"]:
            g["items"].remove(title)
            home = next((x["items"] for x in data["list"] if x is not g and near in x["items"]), data["rest"])
            home.append(title)


def put_first(data, title, near):
    """新功能還沒排過（在未分類）：放到 near 那一類的最前面並展開，才看得到。"""
    home = next((g for g in data["list"] if near in g["items"]), None)
    if home and title in data["rest"]:
        data["rest"].remove(title)
        home["items"].insert(0, title)
        home["open"] = True


def unique(name, groups):
    """整理名稱；和別的分類同名時後面加數字，選單才分得出來。"""
    base = " ".join(name.split())[:NAME_MAX]
    taken, new, n = {g["name"] for g in groups} | {REST}, base, 2
    while new in taken:
        new, n = f"{base} {n}", n + 1
    return new


# ---- 元件 ----
def _dot(p, x, y, color):
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(theme.q(theme.T[color]))
    p.drawEllipse(QRectF(x, y - 4, 9, 9))


class Item(KeyFocus, QAbstractButton):
    """左邊清單的一項：圖示、名稱、一行說明；執行中的右邊有綠點（模擬中是黃點）。running 是燈號顏色，沒在執行是 False。選取多個時，圖示換成勾選框。"""
    picking = False

    def __init__(self, icon, title, note=""):
        super().__init__()
        self.icon, self.note, self.running, self.near = icon, note, False, False
        self.setText(title)
        self.setAccessibleName(title)
        self.setCheckable(True)
        self.setFixedHeight(px(58 if note else 44))
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_running(self, on):
        self.running = on
        self.update()

    def set_near(self, on):
        """滑鼠在這一列：右邊讓位給「⋯」。"""
        self.near = on
        self.update()

    def paintEvent(self, _):
        p, r = theme.painter(self), theme.area(self).adjusted(3, 2, -3, -5)
        p.setOpacity(1 if self.isEnabled() else .5)
        if self.isChecked():
            theme.raised(p, r, theme.R_WELL, theme.T["raised"], theme.T["shine"], (1, 2, 4))
        elif self.isEnabled() and self.underMouse():
            theme.well(p, r, theme.R_WELL)
        if self.ring:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(theme.q(theme.T["muted"]), 1.5))
            p.drawRoundedRect(r, theme.R_WELL, theme.R_WELL)
        if self.running:
            _dot(p, r.right() - (42 if self.near else 20), r.center().y(), self.running)
        p.resetTransform()
        h, left = round(r.height() * theme.S), px(50)
        if self.picking:
            p.save()
            p.scale(theme.S, theme.S)
            box, on = QRectF(19, r.center().y() - 9, 18, 18), self.isChecked()
            theme.well(p, box, 6, theme.T["on"] if on else None)
            if not on:                                   # 沒勾的也要看得出是一個框
                p.setPen(QPen(theme.q(theme.T["muted"]), 1.3))
                p.drawRoundedRect(box.adjusted(.5, .5, -.5, -.5), 6, 6)
            else:
                y = box.center().y()
                p.setPen(QPen(theme.q(theme.T["knob_on"]), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                p.drawPolyline([QPointF(24, y), QPointF(27, y + 3), QPointF(32.5, y - 3.5)])
            p.restore()
        glyph = QFont("Segoe Fluent Icons")
        glyph.setFamilies(["Segoe Fluent Icons", "Segoe MDL2 Assets"])
        glyph.setPixelSize(max(1, px(18)))
        p.setFont(glyph)
        p.setPen(theme.q(theme.T["title"]))
        if not self.picking:
            p.drawText(QRect(px(12), px(2), px(32), h), Qt.AlignmentFlag.AlignCenter, self.icon)
        f = QFont(self.font())
        f.setPixelSize(max(1, px(15)))
        f.setWeight(QFont.Weight.DemiBold)
        p.setFont(f)
        width = self.width() - left - px(30)
        middle = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        p.drawText(QRect(left, px(2), width, h * 3 // 5 if self.note else h), middle, self.text())
        if self.note:
            f.setPixelSize(max(1, px(12)))
            f.setWeight(QFont.Weight.Normal)
            p.setFont(f)
            p.setPen(theme.q(theme.T["muted"]))
            text = p.fontMetrics().elidedText(self.note, Qt.TextElideMode.ElideRight, width)
            p.drawText(QRect(left, px(2) + h // 2, width, h * 2 // 5), middle, text)


class Hint(KeyFocus, QAbstractButton):
    """介面設定下面的一行小字，例如「有新版 1.3.0」：前面一顆小圓點，點了就過去。沒有字就不顯示。"""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(px(30))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hide()

    def say(self, text):
        self.setText(text)
        self.setAccessibleName(f"{text}，去看看" if text else "")
        self.setToolTip("到「版本與更新」" if text else "")
        self.setVisible(bool(text))

    def paintEvent(self, _):
        p, r = theme.painter(self), theme.area(self).adjusted(3, 0, -3, -2)
        if self.underMouse():
            theme.well(p, r, 10)
        if self.ring:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(theme.q(theme.T["muted"]), 1.5))
            p.drawRoundedRect(r, 10, 10)
        _dot(p, 23.5, r.center().y(), "amber")
        p.resetTransform()
        f = QFont(self.font())
        f.setPixelSize(max(1, px(12)))
        p.setFont(f)
        p.setPen(theme.q(theme.T["title"]))
        box = QRect(px(50), 0, self.width() - px(62), self.height() - px(2))
        p.drawText(box, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, p.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, box.width()))


class Head(KeyFocus, QAbstractButton):
    """分類標題，點一下收合或展開。收起來時，裡面有功能在執行就亮綠點。"""

    def __init__(self, name, opened):
        super().__init__()
        self.setText(name)
        self.setAccessibleName(f"分類：{name}")
        self.setCheckable(True)
        self.setChecked(opened)
        self.running = False
        self.setFixedHeight(px(34))
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_running(self, on):
        self.running = on
        self.update()

    def paintEvent(self, _):
        p, r = theme.painter(self), theme.area(self)
        y, tone = r.height() / 2 + 2, theme.q(theme.T["title" if self.underMouse() else "muted"])
        p.setPen(QPen(tone, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPolyline([QPointF(11, y - 2), QPointF(15, y + 2), QPointF(19, y - 2)] if self.isChecked() else
                       [QPointF(13, y - 4), QPointF(17, y), QPointF(13, y + 4)])
        if self.ring:
            p.drawRoundedRect(r.adjusted(4, 5, -4, -1), 8, 8)
        if self.running and not self.isChecked():
            _dot(p, r.right() - 45, y, self.running)
        p.resetTransform()
        f = QFont(self.font())
        f.setPixelSize(max(1, px(12)))
        p.setFont(f)
        p.setPen(tone)
        box = QRect(px(27), px(4), self.width() - px(27 + 50), self.height() - px(4))
        p.drawText(box, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                   p.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, box.width()))


class More(KeyFocus, QAbstractButton):
    """「⋯」：打開這一列的選單。"""

    def __init__(self, parent, name):
        super().__init__(parent)
        self.setAccessibleName(f"「{name}」的選項")
        self.setFixedSize(px(28), px(26))
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, _):
        p, r = theme.painter(self), theme.area(self)
        if self.underMouse() or self.ring:
            theme.well(p, r, 8)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.q(theme.T["title" if self.underMouse() else "muted"]))
        for i in (-1, 0, 1):
            p.drawEllipse(QPointF(r.center().x() + i * 5, r.center().y()), 1.5, 1.5)


class Row(QWidget):
    """一列（分類標題或功能）加上右邊的「⋯」。灰色的功能不能點，但一樣可以換分類。"""

    def __init__(self, main, open_menu, always):
        super().__init__()
        self.main, self.open_menu, self.always = main, open_menu, always
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(main)
        self.more = More(self, main.text())
        self.more.setVisible(always)
        self.more.clicked.connect(lambda: open_menu(self))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.more.move(self.width() - self.more.width() - px(8), (self.height() - self.more.height()) // 2 + (px(2) if self.always else -px(1)))
        self.more.raise_()

    def near(self, on):
        if not self.always:
            self.more.setVisible(on)
            self.main.set_near(on)

    def enterEvent(self, e):
        self.near(True)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self.near(False)
        super().leaveEvent(e)

    def contextMenuEvent(self, e):
        self.open_menu(self)
        e.accept()


class Bar(QFrame):
    """清單下方的一條，和清單同寬。"""

    def fill(self, words, *buttons):
        line = QHBoxLayout()
        line.setSpacing(px(6))
        for b in buttons:
            line.addWidget(b, 1)
        box = QVBoxLayout(self)
        box.setContentsMargins(px(20), px(14), px(20), px(10))
        box.setSpacing(px(8))
        box.addWidget(words)
        box.addLayout(line)

    def paintEvent(self, _):
        theme.raised(theme.painter(self), theme.area(self).adjusted(8, 4, -8, -6), theme.R_BTN, theme.T["card"], theme.T["shine"], (1, 2, 4))


class NameBox(QLineEdit):
    """打分類名稱。Enter 或點別的地方＝確定，Esc＝取消。"""

    def __init__(self, text, cancel):
        super().__init__(text)
        self.cancel = cancel
        self.setMaxLength(NAME_MAX)
        self.setAccessibleName("分類名稱")
        self.setPlaceholderText("分類名稱")
        self.setFixedHeight(px(36))

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.cancel()
        else:
            super().keyPressEvent(e)


class Sidebar(QScrollArea):
    """左邊整條清單。items 是可以點的項目（代號 -> Item），coming 是灰色的。"""

    def __init__(self, app, features, coming, *below):
        super().__init__()
        self.app, self.below = app, below               # below：固定在清單最下面的頁面（日誌、介面設定）
        self.known = {f.title: (f.key, f.icon, f.short) for _, f in features}
        self.known.update({name: (None, icon, "") for icon, name in coming if name not in self.known})
        default = {}
        for group, f in features:
            default.setdefault(group, []).append(f.title)
        soon = [name for _, name in coming if self.known[name][0] is None]
        default = {"list": [{"name": n, "items": i} for n, i in default.items()] + [{"name": PREP, "open": False, "items": soon}]}
        self.data = arrange(app.cfg["groups"], default, list(self.known))
        if not app.cfg["scarlet_moved"]:
            bring_out(self.data, "紅藤秘弈", "每日領獎")
            app.cfg["scarlet_moved"] = True
            if app.cfg["groups"]:
                app.cfg["groups"] = copy.deepcopy(self.data)
        if not app.cfg["auto_placed"]:
            app.cfg["auto_placed"] = True
            if app.cfg["groups"]:                          # 沒改過分類的人，預設就排在最前面
                put_first(self.data, "一鍵自動化", "每日領獎")
                app.cfg["groups"] = copy.deepcopy(self.data)
        if not app.cfg["groups_prep"]:
            fold_prep(self.data, soon)
            app.cfg["groups_prep"] = True                  # 和排列一起，下次存檔時寫進去；還沒存就關掉的話，下次再做一次也一樣
            if app.cfg["groups"]:
                app.cfg["groups"] = copy.deepcopy(self.data)
        self.items, self.coming, self.heads = {}, [], []
        self.editing = self.box = self.before = self.menu = self.bar = self.foot = None
        self.picked = self.anchor = self.undo = None       # picked：選取多個時選了哪些（None = 沒在選）；undo：(說明, 搬之前的排列)
        self.fade = QTimer(self)
        self.fade.setSingleShot(True)
        self.fade.timeout.connect(self.forget)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFixedWidth(px(SIDE))
        self.glide = sp_motion.Glide(self)
        self.fill()

    # ---- 畫面 ----
    def fill(self):
        old, at = self.takeWidget(), self.verticalScrollBar().value()
        inside = QWidget()
        box = QVBoxLayout(inside)
        box.setContentsMargins(px(6), px(4), px(6), px(10))
        box.setSpacing(px(3))
        self.items.clear()
        self.coming.clear()
        self.heads, self.box, self.rows = [], None, {}
        for g in self.data["list"]:
            self._section(box, g, g["items"], g["name"], g["open"])
        if self.data["rest"]:
            self._section(box, None, self.data["rest"], REST, self.data["rest_open"])
        self.add = Item("\uE710", "新增分類")
        self.add.setCheckable(False)
        self.add.clicked.connect(lambda: self.new_group())
        box.addWidget(self.add)
        box.addStretch(1)
        fixed, last, self.foot = {s.key for s in self.below}, self.foot, QWidget(self)
        foot = QVBoxLayout(self.foot)                      # 不跟著捲動：視窗再矮也看得到、點得到
        foot.setContentsMargins(px(6), px(4), px(6), px(10))
        foot.setSpacing(px(3))
        for s in self.below:
            self.items[s.key] = Item(s.icon, s.title)
            foot.addWidget(self.items[s.key])
        self.hint = Hint()
        self.hint.clicked.connect(lambda: self.app.updater.visit())
        foot.addWidget(self.hint)
        self.hint.say(self.app.updater.hint())
        if last:
            last.hide()
            last.deleteLater()
        for key, w in self.items.items():
            if key in fixed or self.picked is None:
                w.clicked.connect(lambda _, k=key: self.tap(k))
        self.setWidget(inside)
        self.show_bar()
        for part in (inside, self.foot):
            text_menus(part)
            sp_motion.soften(part)
        self.foot.show()
        self.mark()
        if old:
            old.hide()
            old.deleteLater()                          # 可能還在處理它的點擊，等處理完才刪
            inside.show()
            QTimer.singleShot(0, inside, lambda: self.settle(at))

    def settle(self, at):
        """換好之後回到原本的捲動位置；正在命名就捲到看得見。"""
        self.verticalScrollBar().setValue(at)
        if self.box:
            self.ensureWidgetVisible(self.box)

    def _section(self, box, group, names, title, opened):
        if group is not None and group is self.editing:
            self.box = NameBox(title, self.cancel_name)
            self.box.editingFinished.connect(self.finish_name)
            box.addWidget(self.box)
            hint = theme.label("按 Enter 確定，按 Esc 取消", "muted")
            hint.setContentsMargins(px(11), 0, 0, px(4))
            box.addWidget(hint)
            QTimer.singleShot(0, self.box, self.box.setFocus)       # 等選單關好，焦點才不會被搶走
            self.box.selectAll()
        else:
            head = Head(title, opened)
            row = Row(head, lambda row, g=group: self.popup(self.group_menu(g), row), True) if group is not None else head
            box.addWidget(row)
        inside = QWidget()
        rows = QVBoxLayout(inside)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(px(3))
        for name in names:
            key, icon, short = self.known[name]
            item = Item(icon, name, short)
            if self.picked is not None:
                item.picking = True
                item.setChecked(name in self.picked)
                item.setAccessibleName(f"選取 {name}")
                item.clicked.connect(lambda _, n=name: self.pick(n))
            elif key is None:
                item.setEnabled(False)
                item.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)      # 右鍵交給外層那一列
            if key is None:
                self.coming.append(item)
            else:
                self.items[key] = item
            self.rows[name] = item
            rows.addWidget(Row(item, lambda row, n=name: self.popup(self.item_menu(n), row), False) if self.picked is None else item)
        box.addWidget(inside)                          # 先放進去再顯示，才不會閃出獨立的小視窗
        inside.setVisible(bool(names) and (opened or group is not None and group is self.editing))
        if group is None or group is not self.editing:
            head.toggled.connect(lambda on: self.fold(group, inside, bool(names), on))
            self.heads.append((head, names))

    def fold(self, group, inside, some, on):
        if group is None:
            self.data["rest_open"] = on
        else:
            group["open"] = on
        self.save()
        if some:
            sp_motion.reveal(inside, on, inside.parentWidget().contentsRect().width() - px(12), live=True)

    def mark(self):
        """標出目前的頁面和執行中的功能。"""
        run = self.app.current
        color = "amber" if run and (run.simulated() or run.warming) else "green"
        for key, w in self.items.items():
            if not w.picking:
                w.setChecked(key == self.app.cfg["page"])
            w.set_running(run is not None and key == run.key and color)
        for head, names in self.heads:
            head.set_running(run is not None and run.title in names and color)

    # ---- 改排列 ----
    def save(self):
        self.app.remember("groups", copy.deepcopy(self.data))

    def change(self, do, undo=None):
        """undo：給了說明就可以復原這一次。"""
        before = copy.deepcopy(self.data)
        do()
        self.undo = (undo, before) if undo else None
        self.fade.start(UNDO) if undo else self.fade.stop()
        self.save()
        sp_motion.crossfade(self, self.fill)

    def place(self, name, target, at=None):
        """把功能放進 target（某一類的 items 或未分類）。"""
        for items in [g["items"] for g in self.data["list"]] + [self.data["rest"]]:
            if name in items:
                items.remove(name)
        target.insert(len(target) if at is None else at, name)

    def move(self, names, title, target):
        """把幾個功能一起搬到同一類，順序照清單上原本的。"""
        names = [n for n in self.order() if n in names]

        def do():
            for n in names:
                self.place(n, target)
            self.picked = None
        self.change(do, f"{names[0] if len(names) == 1 else f'{len(names)} 個功能'}已移到「{title}」")

    def order(self):
        """清單上由上到下的功能名稱。"""
        return [n for g in self.data["list"] for n in g["items"]] + self.data["rest"]

    def forget(self):
        self.undo = None
        sp_motion.crossfade(self, self.show_bar)

    def go_back(self):
        """復原上一次搬移。"""
        if self.undo:
            self.data = self.undo[1]
            self.change(lambda: None)

    # ---- 選取多個 ----
    def tap(self, key):
        """點一項：平常是換頁；按著 Ctrl 或 Shift 就開始選取多個。"""
        name = next((n for n, (k, *_) in self.known.items() if k == key), None)
        if name and QApplication.keyboardModifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
            here = next((n for n, (k, *_) in self.known.items() if k == self.app.cfg["page"]), name)
            self.anchor = here
            return self.start_pick(name)
        self.app.open_page(key)

    def start_pick(self, name):
        self.finish_name()
        both = QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier and self.anchor
        self.picked = set(self.between(self.anchor, name)) if both else {name}
        self.anchor, self.undo = name, None
        self.fade.stop()
        sp_motion.crossfade(self, self.fill)

    def between(self, a, b):
        """清單上從 a 到 b 的功能；收起來看不到的不算，免得不知不覺選到。"""
        shown = [n for n in self.order() if self.rows[n].isVisibleTo(self.widget())]
        if a not in shown or b not in shown:
            return [b]
        i, j = sorted((shown.index(a), shown.index(b)))
        return shown[i:j + 1]

    def pick(self, name):
        """選取中點了一項：勾起來或取消；按著 Shift 就連同中間的一起勾。"""
        if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier and self.anchor:
            self.picked |= set(self.between(self.anchor, name))
        else:
            self.picked ^= {name}
        self.anchor = name
        for n, w in self.rows.items():
            w.setChecked(n in self.picked)
        self.count.setText(f"已選 {len(self.picked)} 個")
        self.to.setEnabled(bool(self.picked))

    def stop_pick(self):
        if self.picked is not None:
            self.picked = None
            sp_motion.crossfade(self, self.fill)

    def show_bar(self):
        """清單下方固定的一條：選取中，或剛搬完可以復原。"""
        if self.bar:
            self.bar.hide()
            self.bar.deleteLater()
        self.bar, text = None, self.undo[0] if self.undo else ""
        if self.picked is not None or text:
            self.bar = Bar(self)
            self.count = label(text or f"已選 {len(self.picked)} 個", "label", True)
            if text:
                back = Button("復原", width=80)
                back.clicked.connect(self.go_back)
                self.bar.fill(self.count, back)
            else:
                self.to, stop = Button("移到…", True, 90), Button("取消", width=80)
                self.to.setEnabled(bool(self.picked))
                self.to.clicked.connect(lambda: self.popup(self.places(self._menu(), self.picked), self.to))
                stop.clicked.connect(self.stop_pick)
                QShortcut(QKeySequence("Escape"), self.bar, self.stop_pick)
                self.bar.fill(self.count, self.to, stop)
            sp_motion.soften(self.bar)
            self.bar.show()
        self.fit_bar()

    def show_hint(self):
        """有新版本時的小提示：出現或收起，清單的高度跟著調。"""
        self.hint.say(self.app.updater.hint())
        self.foot.layout().activate()
        self.fit_bar()

    def fit_bar(self):
        high = self.bar.heightForWidth(self.width()) if self.bar else 0
        foot = self.foot.sizeHint().height() if self.foot else 0
        self.setViewportMargins(0, 0, 0, high + foot)
        if self.foot:
            self.foot.setGeometry(0, self.height() - foot, self.width(), foot)
        if self.bar:
            self.bar.setGeometry(0, self.height() - foot - high, self.width(), high)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.fit_bar()

    # ---- 分類 ----
    def new_group(self, names=()):
        """新增一類並馬上命名；names 是要一起放進去的功能。"""
        self.finish_name()
        before = copy.deepcopy(self.data)
        group = {"name": unique(NEW, self.data["list"]), "open": True, "items": []}

        def do():
            self.data["list"].append(group)
            for n in [n for n in self.order() if n in names]:
                self.place(n, group["items"])
            self.editing, self.before, self.picked = group, before, None
        self.change(do)

    def rename(self, group):
        self.finish_name()
        self.picked = self.undo = None
        self.editing, self.before = group, copy.deepcopy(self.data)
        sp_motion.crossfade(self, self.fill)

    def finish_name(self):
        if self.editing is None:
            return
        group, text, self.editing = self.editing, self.box.text(), None

        def do():
            if text.strip():
                group["name"] = unique(text, [g for g in self.data["list"] if g is not group])
        self.change(do)

    def cancel_name(self):
        if self.editing is not None:
            self.editing, self.data = None, self.before
            self.change(lambda: None)

    def remove(self, group):
        """只刪分類，裡面的功能回到未分類。"""
        def do():
            self.data["list"] = [g for g in self.data["list"] if g is not group]
            self.data["rest"] += group["items"]
        self.change(do, f"已刪除「{group['name']}」")

    # ---- 選單：第一層只放動作，要搬去哪一類在下一層 ----
    def popup(self, menu, near):
        self.menu = menu
        menu.open_beside(near)

    def _menu(self):
        m = Menu(self)
        m.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        return m

    def _steps(self, m, items, x):
        """上移、下移。"""
        i = next(n for n, y in enumerate(items) if y is x)
        for text, to in (("上移", i - 1), ("下移", i + 1)):
            m.put(text, lambda to=to: self.change(lambda: items.insert(to, items.pop(i))), 0 <= to < len(items))

    def places(self, m, names):
        """可以搬去的分類。全部都已經在那一類的打勾，不能點。"""
        rest = self.data["rest"]
        for title, to in [(g["name"], g["items"]) for g in self.data["list"]] + ([(REST, rest)] if rest else []):
            if set(names) <= set(to):
                m.mark(title)
            else:
                m.put(title, lambda title=title, to=to: self.move(names, title, to))
        m.addSeparator()
        m.put("新增分類", lambda: self.new_group(names))
        return m

    def item_menu(self, name):
        self.finish_name()
        m = self._menu()
        self.places(m.sub("移到其他分類"), [name])
        items = next(x for x in [g["items"] for g in self.data["list"]] + [self.data["rest"]] if name in x)
        self._steps(m, items, items[items.index(name)])
        m.addSeparator()
        m.put("選取多個", lambda: self.start_pick(name))
        return m

    def group_menu(self, group):
        self.finish_name()
        m = self._menu()
        m.put("重新命名", lambda: self.rename(group))
        self._steps(m, self.data["list"], group)
        m.addSeparator()
        m.put("刪除分類（功能會留著）", lambda: self.remove(group))
        return m
