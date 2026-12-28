"""導覽裡的小動畫：用工具自己的按鈕、開關、清單演一次怎麼操作。只是示範，不會真的執行，也不會改到設定。

每一幕是一個 Stage：start 擺好開頭的樣子，script 一步一步演（yield 毫秒 = 等多久）。
只演一次就停在結尾，可以按「再看一次」；動畫關掉時直接顯示結尾的樣子。
"""
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QPen, QPolygonF
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

import sp_motion
import theme
from features import READY
from gui import row
from sp_groups import Head, Item, Row
from sp_menu import R_MENU
from theme import Button, Dot, Fold, Number, Switch, label, px

MOVE = 620                                      # 示範用的滑鼠移動一次多久（毫秒）


class Pointer(QWidget):
    """示範用的滑鼠箭頭。不是真的滑鼠，也不會動到真的滑鼠。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.ripple = 0.0
        self.setFixedSize(px(56), px(56))

    def tip(self):
        """箭頭尖端的位置。"""
        return self.pos() + QPoint(px(20), px(20))

    def put(self, point):
        self.move(point - QPoint(px(20), px(20)))

    def spread(self, v):
        self.ripple = v
        self.update()

    def paintEvent(self, _):
        p = theme.painter(self)
        if 0 < self.ripple < 1:
            ring = theme.q(theme.T["title"])
            ring.setAlphaF(.7 * (1 - self.ripple))
            p.setPen(QPen(ring, 2))
            p.drawEllipse(QPointF(20, 20), 4 + 14 * self.ripple, 4 + 14 * self.ripple)
        p.setPen(QPen(theme.q(theme.T["page"][1]), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(theme.q(theme.T["title"]))
        p.drawPolygon(QPolygonF([QPointF(20 + x, 20 + y) for x, y in ((0, 0), (0, 17), (4.2, 13.2), (7, 19.5), (10, 18.2), (7.3, 12), (13, 12))]))


class Key(QWidget):
    """鍵盤上的一個鍵。"""

    def __init__(self, text):
        super().__init__()
        self.text, self.down = text, False
        self.setFixedSize(px(72), px(60))

    def press(self, down):
        self.down = down
        self.update()

    def paintEvent(self, _):
        p = theme.painter(self)
        r = theme.area(self).adjusted(4, 3, -4, -9).translated(0, 3 if self.down else 0)
        theme.raised(p, r, theme.R_WELL, theme.T["raised"], theme.T["shine"], () if self.down else (1, 3, 5))
        p.setPen(theme.q(theme.T["title"]))
        theme.draw_text(p, r, self.text)


class Stage(QFrame):
    """一幕示範。元件都是真的，但不接受滑鼠和鍵盤。"""
    high, says, mouse = 290, "", True           # 高度；給螢幕閱讀器的說明；要不要出現滑鼠箭頭

    def __init__(self):
        super().__init__()
        self.setFixedHeight(px(self.high))
        self.setAccessibleName(self.says)
        self.room = QWidget(self)
        self.room.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.steps, self.motions = None, []
        self.build()
        for w in self.room.findChildren(QWidget):
            w.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.pointer = Pointer(self)
        self.pointer.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.again = Button("再看一次", width=96)
        self.again.setParent(self)                  # 放在右下角，演完才出現
        self.again.hide()
        self.again.clicked.connect(self.play)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.next)
        self.start()

    # ---- 每一幕自己寫 ----
    def build(self):
        """把元件放進 self.room。"""

    def start(self):
        """開頭的樣子。"""

    def script(self):
        yield 0

    # ---- 播放 ----
    def play(self):
        self.halt()
        self.again.hide()
        self.start()
        live = sp_motion.enabled()
        self.pointer.setVisible(live and self.mouse)
        self.steps = self.script()
        if live:
            self.pointer.put(QPoint(self.width() * 3 // 5, self.height() - px(34)))
            self.pointer.raise_()
            self.timer.start(600)
        else:                                   # 不要動畫：直接到結尾
            for _ in self.steps:
                pass
            self.steps = None

    def next(self):
        wait = next(self.steps, None)
        if wait is None:
            self.steps = None
            self.again.show()
        else:
            self.timer.start(wait)

    def halt(self):
        self.timer.stop()
        for m in self.motions:
            m.stop()
        self.motions, self.steps = [], None

    def run(self, ms, a, b, step):
        """播放中才有動畫；不播就直接到最後。"""
        if self.pointer.isHidden():
            step(b)
        else:
            self.motions.append(sp_motion.Motion(self, ms, a, b, step, lambda: None))

    def go(self, w, at=None):
        """箭頭移到元件上（at 是元件裡的位置，預設正中間）。"""
        a, b = self.pointer.tip(), w.mapTo(self, at or w.rect().center())
        self.run(MOVE, 0.0, 1.0, lambda t: self.pointer.put(a + (b - a) * t))
        yield MOVE + 160

    def click(self, w, do):
        """按下、放開，然後 do()。"""
        self.run(420, 0.01, 1.0, self.pointer.spread)
        if isinstance(w, Button):
            w.setDown(True)
        yield 130
        if isinstance(w, Button):
            w.setDown(False)
        do()
        yield 300

    def showEvent(self, e):
        super().showEvent(e)
        if not e.spontaneous():
            self.play()

    def hideEvent(self, e):
        super().hideEvent(e)
        if not e.spontaneous():
            self.halt()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.room.setGeometry(self.rect())
        self.again.adjustSize()
        self.again.move(self.width() - self.again.width() - px(8), self.height() - self.again.height() - px(4))

    def paintEvent(self, _):
        theme.well(theme.painter(self), theme.area(self), theme.R_WELL)


def features():
    """示範用哪兩個功能：清單上的前兩個。一鍵自動化有自己的一幕，不算在內。"""
    return [f for _, f in READY if f.key != "auto"][:2]


class Pick(Stage):
    says = "示範：在左邊點一個功能，右邊就換成它的設定"

    def build(self):
        a, b = features()
        self.items = [Item(f.icon, f.title, f.short) for f in (a, b)]
        left, right, line = QVBoxLayout(), QVBoxLayout(), QHBoxLayout(self.room)
        left.addStretch(1)
        for i in self.items:
            i.setFixedWidth(px(204))
            left.addWidget(i)
        left.addStretch(1)
        self.name, self.note = label("", "state"), label("", "muted", True)
        right.addStretch(1)
        right.setSpacing(px(6))
        right.addWidget(self.name)
        right.addWidget(self.note)
        right.addSpacing(px(8))
        right.addWidget(Button("開始", True, 110), 0, Qt.AlignmentFlag.AlignLeft)
        right.addStretch(1)
        line.setContentsMargins(px(18), px(12), px(18), px(12))
        line.setSpacing(px(26))
        line.addLayout(left)
        line.addLayout(right, 1)

    def pick(self, n):
        for i, w in enumerate(self.items):
            w.setChecked(i == n)
        self.name.setText(features()[n].title)
        self.note.setText(features()[n].note)

    def start(self):
        self.pick(0)

    def script(self):
        w = self.items[1]
        yield from self.go(w, QPoint(w.width() * 2 // 3, w.height() // 2))
        yield from self.click(w, lambda: self.pick(1))
        yield 700


class Chain(Stage):
    says = "示範：打開每日領獎，關掉其中一個小項，按開始後依序跑完咖啡工坊、紅藤秘弈、每日領獎"
    names = ("咖啡工坊", "紅藤秘弈", "每日領獎")

    def build(self):
        self.folds, self.states = [Fold(f"{n}　{t}", False) for n, t in enumerate(self.names, 1)], [label("", "muted") for _ in self.names]
        self.mail, self.inside, self.go_btn = Switch(True, "郵件"), QWidget(), Button("開始", True, 110)
        box = QVBoxLayout(self.room)
        box.setContentsMargins(px(28), px(10), px(28), px(10))
        box.setSpacing(px(2))
        box.addStretch(1)
        for f, s in zip(self.folds, self.states):
            line = QHBoxLayout()
            line.addWidget(f, 1)
            line.addWidget(s)
            box.addLayout(line)
        inner = QHBoxLayout(self.inside)
        inner.setContentsMargins(px(22), 0, 0, 0)
        inner.addLayout(row("郵件", "這次不想做的，單獨關掉", self.mail))
        box.addWidget(self.inside)
        box.addSpacing(px(8))
        box.addWidget(self.go_btn, 0, Qt.AlignmentFlag.AlignLeft)
        box.addStretch(1)

    def opened(self, on):
        self.folds[2].setChecked(on)
        self.inside.setVisible(on)

    def at(self, n):
        """跑到第幾項；-1 是還沒開始。"""
        for i, s in enumerate(self.states):
            s.setText("" if n < 0 else "跑完" if i < n else "進行中" if i == n else "等待中")
        self.go_btn.setText("開始" if n < 0 or n > 2 else "執行中")
        self.go_btn.setEnabled(n < 0 or n > 2)

    def start(self):
        self.opened(False)
        self.mail.setChecked(True)
        self.at(-1)

    def script(self):
        f = self.folds[2]
        yield from self.go(f, QPoint(px(60), f.height() // 2))
        yield from self.click(f, lambda: self.opened(True))
        yield 300
        yield from self.go(self.mail)
        yield from self.click(self.mail, lambda: self.mail.setChecked(False))
        yield 200
        yield from self.go(self.go_btn)
        yield from self.click(self.go_btn, lambda: self.at(0))
        for n in (1, 2, 3):
            yield 800
            self.at(n)
        yield 700


class Begin(Stage):
    says = "示範：改好局數，按開始，狀態變成執行中"

    def build(self):
        self.less, self.more = Button("−", width=50), Button("+", width=50)
        self.count = Number(1, 1, 99, 1, 0, 70)
        self.dot, self.state, self.go_btn = Dot(), label("", "label"), Button("開始", True, 120)
        below = QHBoxLayout()
        below.setSpacing(px(10))
        for w in (self.dot, self.state):
            below.addWidget(w)
        below.addStretch(1)
        below.addWidget(self.go_btn)
        box = QVBoxLayout(self.room)
        box.setContentsMargins(px(28), px(18), px(28), px(18))
        box.addStretch(1)
        box.addLayout(row("要做幾局", "", self.less, self.count, self.more))
        box.addSpacing(px(20))
        box.addLayout(below)
        box.addStretch(1)

    def running(self, on):
        self.dot.set("green" if on else "muted")
        self.state.setText("執行中" if on else "待命")
        self.go_btn.setText("執行中" if on else "開始")
        self.go_btn.setEnabled(not on)

    def more_rounds(self):
        self.count.stepUp()
        self.count.lineEdit().deselect()

    def start(self):
        self.count.setValue(1)
        self.running(False)

    def script(self):
        yield from self.go(self.more)
        for _ in range(2):
            yield from self.click(self.more, self.more_rounds)
        yield 200
        yield from self.go(self.go_btn)
        yield from self.click(self.go_btn, lambda: self.running(True))
        yield 700


class Try(Stage):
    says = "示範：模擬模式打開時不會操作遊戲，關掉才會真的點擊"

    def build(self):
        self.dry, self.dot, self.state, self.word = Switch(True, "模擬模式"), Dot(), label("", "label"), label("", "muted", True)
        below = QHBoxLayout()
        below.setSpacing(px(10))
        below.addWidget(self.dot)
        below.addWidget(self.state, 1)
        box = QVBoxLayout(self.room)
        box.setContentsMargins(px(28), px(18), px(28), px(18))
        box.addStretch(1)
        box.addLayout(row("模擬模式", "", self.dry))
        box.addSpacing(px(20))
        box.addLayout(below)
        box.addWidget(self.word)
        box.addStretch(1)

    def turn(self, on):
        self.dry.setChecked(on)
        self.dot.set("amber" if on else "green")
        self.state.setText("模擬中，不會操作遊戲" if on else "執行中")
        self.word.setText("在紀錄裡寫下會點哪裡、為什麼" if on else "真的點擊遊戲，按 F12 隨時停")

    def start(self):
        self.turn(True)

    def script(self):
        yield 900
        yield from self.go(self.dry)
        yield from self.click(self.dry, lambda: self.turn(False))
        yield 900


class Stop(Stage):
    says, mouse = "示範：按鍵盤的 F12，執行中的功能就停下來", False

    def build(self):
        self.dot, self.state, self.btn, self.key = Dot(), label("", "label"), Button("停止（F12）", width=130), Key("F12")
        top = QHBoxLayout()
        top.setSpacing(px(10))
        top.addWidget(self.dot)
        top.addWidget(self.state)
        top.addStretch(1)
        top.addWidget(self.btn)
        box = QVBoxLayout(self.room)
        box.setContentsMargins(px(28), px(18), px(28), px(18))
        box.addStretch(1)
        box.addLayout(top)
        box.addSpacing(px(20))
        box.addWidget(self.key, 0, Qt.AlignmentFlag.AlignHCenter)
        box.addStretch(1)

    def running(self, on):
        self.dot.set("green" if on else "muted")
        self.state.setText(f"{features()[0].title}　執行中" if on else "待命")
        self.btn.setEnabled(on)

    def start(self):
        self.key.press(False)
        self.running(True)

    def script(self):
        yield 500
        self.key.press(True)
        yield 180
        self.key.press(False)
        self.running(False)
        yield 900


class Yield(Stage):
    says = "示範：執行中動了滑鼠，程式先暫停並倒數，停手之後自己接著做"

    def build(self):
        self.dot, self.state, self.word, self.card = Dot(), label("", "label"), label("", "label"), QWidget()
        top = QHBoxLayout()
        top.setSpacing(px(10))
        top.addWidget(self.dot)
        top.addWidget(self.state, 1)
        self.stop_btn, self.go_btn = Button("停止", width=80), Button("現在繼續", True, 110)
        line = QHBoxLayout()
        line.addStretch(1)
        line.addWidget(self.stop_btn)
        line.addWidget(self.go_btn)
        inside = QVBoxLayout(self.card)
        inside.setContentsMargins(0, 0, 0, 0)
        inside.addWidget(sp_motion.Card(label("先讓給你操作", "section"), self.word, line, spacing=6))
        self.card.setFixedWidth(px(320))
        box = QVBoxLayout(self.room)
        box.setContentsMargins(px(28), px(18), px(28), px(18))
        box.addLayout(top)
        box.addStretch(1)
        keep = self.card.sizePolicy()
        keep.setRetainSizeWhenHidden(True)              # 卡片出現、收起時，上面的字不會跳
        self.card.setSizePolicy(keep)
        box.addWidget(self.card, 0, Qt.AlignmentFlag.AlignRight)

    def held(self, left):
        """left：還要倒數幾秒；0 = 沒有暫停。"""
        self.dot.set("amber" if left else "green")
        self.state.setText(f"{features()[0].title}　" + ("先讓給你操作" if left else "執行中"))
        self.word.setText(f"停手 10 秒就會接著做，還有 {left} 秒")
        self.card.setVisible(bool(left))

    def start(self):
        self.held(0)

    def script(self):
        yield 700
        yield from self.go(self.state, QPoint(px(150), px(30)))
        self.held(10)
        yield from self.go(self.dot, QPoint(px(90), px(70)))
        for n in (9, 8, 7):
            yield 700
            self.held(n)
        yield 500
        for n in (3, 2, 1):
            self.held(n)
            yield 420
        self.held(0)
        yield 900


class Pop(QWidget):
    """示範用的小選單，只有一項。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.text = ""
        self.setFixedSize(px(164), px(62))

    def say(self, text):
        self.text = text
        self.setVisible(bool(text))
        self.raise_()
        self.update()

    def paintEvent(self, _):
        p, r = theme.painter(self), theme.area(self).adjusted(6, 4, -6, -10)
        theme.raised(p, r, R_MENU, theme.T["card"], theme.T["shine"], (1, 3, 6))
        p.setPen(theme.q(theme.T["title"]))
        theme.draw_text(p, r, self.text)


class Sort(Stage):
    says = "示範：把功能移到自己的分類"
    high = 208

    def build(self):
        a, b = features()
        self.heads = [Head("常用", True), Head("未分類", True)]
        self.rows = [Row(Item(f.icon, f.title, f.short), None, False) for f in (a, b)]
        for w in (*self.heads, *self.rows):
            w.setParent(self.room)
        self.menu = Pop(self.room)

    def lay(self, t):
        """t 從 0（第二個還在未分類）到 1（移到常用）。"""
        width, item, head = min(px(300), self.width() - px(40)), px(58), px(34)
        left, top = max(px(8), (self.width() - width - px(170)) // 2), px(12)       # 右邊留給選單
        spots = ((self.heads[0], top), (self.rows[0], top + head), (self.heads[1], top + head + item + round(item * t)),
                 (self.rows[1], top + 2 * head + item - round(head * t)))
        for w, y in spots:
            w.setGeometry(left, y, width, head if w in self.heads else item)
        self.menu.move(left + width + px(2), top + 2 * head + item)
        self.at = t

    def start(self):
        self.lay(0.0)
        self.menu.say("")
        self.rows[1].near(False)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.lay(self.at)

    def script(self):
        w = self.rows[1]
        yield from self.go(w, QPoint(w.width() - px(22), w.height() // 2))
        w.near(True)
        yield 260
        yield from self.click(w, lambda: self.menu.say("移到其他分類"))
        yield from self.go(self.menu)
        yield from self.click(self.menu, lambda: self.menu.say("常用"))
        yield 350
        yield from self.click(self.menu, lambda: self.menu.say(""))
        self.rows[1].raise_()
        self.run(420, 0.0, 1.0, self.lay)
        yield 520
        w.near(False)
        yield 500


class Queue(QWidget):
    """排隊用 CPU 的軟體，咖啡是其中一個。右邊那格是正在處理的。"""
    COFFEE = "咖啡"
    ALL = ("網頁", "影片", "聊天", "下載", COFFEE)

    def __init__(self):
        super().__init__()
        self.setFixedHeight(px(76))
        self.begin()

    def begin(self):
        self.now, self.line, self.first = self.ALL[0], list(self.ALL[1:]), False
        self.old = self.new = self.spots()
        self.step(1.0)

    def spots(self):
        """每一個排在第幾格；-1 是正在處理。"""
        return {self.now: -1, **{n: i for i, n in enumerate(self.line)}}

    def turn(self):
        """處理完一個，換下一個。回傳剛做完的是不是咖啡。"""
        self.old, done = self.new, self.now
        self.now = self.line.pop(0)
        self.line.insert(0, done) if self.first and done == self.COFFEE else self.line.append(done)
        self.new = self.spots()
        return done == self.COFFEE

    def jump(self):
        """咖啡排到最前面。"""
        self.old, self.first = self.new, True
        if self.COFFEE in self.line:
            self.line.remove(self.COFFEE)
            self.line.insert(0, self.COFFEE)
        self.new = self.spots()

    def step(self, t):
        self.t = t
        self.update()

    def paintEvent(self, _):
        p, r = theme.painter(self), theme.area(self)
        gap = 10
        w = (r.width() - 6 * gap - 4) / 5
        cpu = QRectF(r.right() - w - 2 * gap, 0, w + 2 * gap, 74)
        theme.well(p, cpu, theme.R_WELL, theme.T["page"][1])
        p.setPen(theme.q(theme.T["muted"]))
        theme.draw_text(p, QRectF(cpu.x(), 3, cpu.width(), 20), "CPU")
        for name in self.ALL:                             # 咖啡最後畫，插隊時在最上面
            a, b = self.old[name], self.new[name]
            back = a == -1 and b != -1                    # 做完的回去重新排隊：直接在新位置淡入
            at = b if back else a + (b - a) * self.t
            x = cpu.x() + gap - (at + 1) * (w + gap) - (gap if at > -1 else 0) * min(1.0, at + 1)
            p.setOpacity(self.t if back else 1.0)
            mine = name == self.COFFEE
            box = QRectF(x, 26, w, 38)
            theme.raised(p, box, theme.R_WELL, theme.T["primary" if mine else "raised"], theme.T["primary_shine" if mine else "shine"], (1, 2, 4))
            p.setPen(theme.q(theme.T["on_primary" if mine else "title"]))
            theme.draw_text(p, box, name)


class Screen(QWidget):
    """縮小的遊戲畫面：一個小點走過去，卡住時會停一下。"""

    def __init__(self):
        super().__init__()
        self.at, self.stuck = 0.0, False
        self.setFixedHeight(px(62))
        self.setMinimumWidth(px(90))
        self.setMaximumWidth(px(190))

    def step(self, v):
        self.at = v
        self.update()

    def stop(self, on):
        self.stuck = on
        self.update()

    def paintEvent(self, _):
        p, r = theme.painter(self), theme.area(self)
        theme.well(p, r, theme.R_WELL, theme.T["page"][1])
        p.setPen(theme.q(theme.T["amber" if self.stuck else "muted"]))
        theme.draw_text(p, QRectF(0, 6, r.width(), 24), "畫面卡一下" if self.stuck else "遊戲畫面")
        p.setPen(QPen(theme.q(theme.T["edge"]), 2))
        p.drawLine(QPointF(20, 44), QPointF(r.width() - 20, 44))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.q(theme.T["amber" if self.stuck else "title"]))
        p.drawEllipse(QPointF(20 + (r.width() - 40) * self.at, 44), 6, 6)


class Busy(Stage):
    says = "示範：很多軟體排隊用 CPU，咖啡在後面等；點開「詳細設定」，打開第一個開關後咖啡先處理，做得比較快，但遊戲和其他軟體可能偶爾卡一下"
    high = 316

    def build(self):
        self.fold, self.inside = Fold("詳細設定", False), QWidget()
        self.on, self.word = Switch(False, "電腦很忙時優先執行"), label("", "label", True)
        self.queue, self.screen, self.count = Queue(), Screen(), label("", "value")
        self.word.setMinimumHeight(px(22))
        below = QHBoxLayout()
        below.setSpacing(px(18))
        below.addWidget(self.screen, 3)
        below.addWidget(self.count, 2)
        box = QVBoxLayout(self.room)
        box.setContentsMargins(px(22), px(14), px(22), px(14))
        box.setSpacing(px(12))
        inner = QHBoxLayout(self.inside)
        inner.setContentsMargins(px(22), 0, 0, 0)          # 和真正的「詳細設定」一樣縮排
        inner.addLayout(row("電腦很忙時優先執行", "", self.on))
        box.addWidget(self.fold)
        box.addWidget(self.inside)
        box.addWidget(self.word)
        box.addWidget(self.queue)
        box.addLayout(below)
        box.addStretch(1)

    def opened(self, on):
        self.fold.setChecked(on)
        self.inside.setVisible(on)
        if on:
            self.word.setText("開關在咖啡工坊的「詳細設定」裡，第一個就是")

    def start(self):
        self.opened(False)
        self.on.setChecked(False)
        self.word.setText("很多軟體搶著用 CPU，咖啡排在後面等")
        self.queue.begin()
        self.screen.stop(False)
        self.screen.step(0.0)
        self.cups = 0
        self.count.setText("做好 0 杯")

    def serve(self, ms):
        if self.queue.turn():
            self.cups += 1
            self.count.setText(f"做好 {self.cups} 杯")
        self.run(ms, 0.0, 1.0, self.queue.step)
        yield ms + 90

    def turn_on(self):
        self.on.setChecked(True)
        self.word.setText("打開後，咖啡先處理，不用一直等")
        self.queue.jump()
        self.run(380, 0.0, 1.0, self.queue.step)

    def script(self):
        yield 300
        for _ in range(5):
            yield from self.serve(380)
        yield from self.go(self.fold, QPoint(px(60), self.fold.height() // 2))
        yield from self.click(self.fold, lambda: self.opened(True))
        yield 900                                         # 讓人看完這句，記得開關在哪
        yield from self.go(self.on)
        yield from self.click(self.on, self.turn_on)
        yield 300
        for _ in range(7):
            yield from self.serve(240)
        self.word.setText("代價是遊戲和其他軟體可能偶爾卡一下")
        self.run(700, 0.0, .45, self.screen.step)
        yield 700
        self.screen.stop(True)
        yield 650
        self.screen.stop(False)
        self.run(420, .45, .8, self.screen.step)
        yield 420
        self.screen.stop(True)                            # 停在這裡：不播動畫的人也看得到代價
        yield 700

    # 視窗縮到最小時停下來，叫回來再從頭播；已經演完的就不重播
    def hideEvent(self, e):
        super().hideEvent(e)
        if e.spontaneous() and self.steps is not None:
            self.halt()
            self.cut = True

    def showEvent(self, e):
        super().showEvent(e)
        if e.spontaneous() and getattr(self, "cut", False):
            self.cut = False
            self.play()


class Steps(QWidget):
    """走到第幾頁的小點。"""

    def __init__(self, total):
        super().__init__()
        self.total, self.at = total, 0.0
        self.setFixedSize(px(14 * total + 14), px(12))

    def go(self, n):
        self.setAccessibleName(f"第 {n + 1} 步，共 {self.total} 步")
        if sp_motion.enabled() and self.isVisible():
            sp_motion.Motion(self, sp_motion.SLIDE, self.at, float(n), self.step, lambda: None)
        else:
            self.step(float(n))

    def step(self, v):
        self.at = v
        self.update()

    def paintEvent(self, _):
        p, x = theme.painter(self), 1.0
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(self.total):
            near = max(0.0, 1 - abs(i - self.at))
            p.setOpacity(.45 + .55 * near)
            p.setBrush(theme.q(theme.T["title" if near > .5 else "muted"]))
            p.drawRoundedRect(QRectF(x, 3, 7 + 13 * near, 7), 3.5, 3.5)
            x += 14 + 13 * near
