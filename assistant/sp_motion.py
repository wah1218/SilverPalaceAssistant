"""轉場動畫。都很短，動畫中照樣可以操作。

crossfade：整塊畫面換掉（換頁、換外觀、改大小、還原預設、提示出現）
reveal：摺疊區塊展開收合
soften：每個元件自己的變化（滑過、按下、開關、變灰、文字與數字、燈號、進度條、紀錄）
glide：滑鼠滾輪平滑捲動

使用者在介面設定關掉動畫，或 Windows 設定裡關掉動畫效果時，全部直接切換。
"""
import ctypes
import math
import sys
import threading
import time

from PySide6.QtCore import QEvent, QObject, QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPixmap, QPixmapCache, QRegion
from PySide6.QtWidgets import QAbstractButton, QApplication, QGraphicsEffect, QLabel, QLineEdit, QPlainTextEdit, QScrollArea, QWidget
from shiboken6 import isValid

import sp_settings  # noqa: F401  （先載入，才找得到咖啡的 theme）
import theme
import sp_theme  # noqa: E402,F401  （登記灰色）

FADE, SLIDE, SOFT, GLIDE = 200, 260, 160, 450          # 毫秒（GLIDE：滾一下大約多久完全停下）
PULL = 17                       # 捲動被拉向目標的力道，越小越慢停
NO_LIMIT = 16777215             # Qt 的「高度不限」
wanted = True                   # 介面設定裡的開關


def system_allows():
    on = ctypes.c_int(1)
    ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0)      # SPI_GETCLIENTAREAANIMATION
    return bool(on.value)


def enabled():
    return wanted and system_allows()


class Clock(QObject):
    """所有動畫共用的時鐘（Qt 內建的動畫固定約 60 格）。沒有動畫時不會跑。

    平常等 Windows 桌面合成的節拍（DwmFlush，等同跟著螢幕垂直同步），螢幕現在幾 Hz 就幾格。
    視窗在更新率不同的另一個螢幕，或等不到節拍時，改用計時器照該螢幕目前的更新率跑。
    """
    beat = Signal()

    def __init__(self):
        super().__init__()
        self.window, self.active, self.due, self.last, self.slot = None, [], 0.0, 0.0, 0.0
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.tick)
        self.beat.connect(self.on_beat, Qt.ConnectionType.QueuedConnection)
        self.go, self.synced = threading.Event(), True
        threading.Thread(target=self.follow, name="vsync", daemon=True).start()

    def follow(self):
        """背景執行緒：需要下一格時，等到螢幕更新的那一刻再通知介面。"""
        while True:
            self.go.wait()
            self.go.clear()
            began = time.perf_counter()
            ok = ctypes.windll.dwmapi.DwmFlush() == 0
            if not ok or time.perf_counter() - began > .1:
                continue                                # 等不到節拍：由計時器接手
            try:
                self.beat.emit()
            except RuntimeError:                        # 程式正在關閉
                return

    def on_beat(self):
        if not self.active:
            return
        now, period = time.perf_counter(), 1 / self.rate()
        if now > self.slot - period / 2:                # 照時間表放行：上一格晚了一點，這一拍照樣用，不會空一格
            self.slot = max(self.slot + period, now - period)
            self.tick()
        else:                                           # 節拍比這個螢幕快：這一拍不算，等下一拍
            self.go.set()

    def can_sync(self):
        """節拍跟的是主螢幕；視窗在更新率不同的螢幕上就不能用。"""
        first = QGuiApplication.primaryScreen()
        return self.synced and first is not None and abs(first.refreshRate() - self.rate()) < 2

    def rate(self):
        w = self.window
        screen = w.screen() if w is not None and isValid(w) else QGuiApplication.primaryScreen()
        return min(500.0, max(30.0, screen.refreshRate() if screen else 60.0))

    def add(self, motion):
        self.active.append(motion)
        if not self.timer.isActive():
            self.due = time.perf_counter()
            self.plan()

    def plan(self):
        """計時器只能用整數毫秒，所以每次都對準下一格該出現的時間，平均起來才會等於螢幕更新率。"""
        now, period = time.perf_counter(), 1 / self.rate()
        self.due = max(self.due + period, now)
        if self.can_sync():
            self.go.set()
            self.timer.start(max(10, round(period * 2500)))      # 節拍晚了兩格半還沒來才用得到
        else:
            self.timer.start(max(1, round((self.due - now) * 1000)))

    def tick(self):
        now = self.last = time.perf_counter()
        for m in list(self.active):
            if not isValid(m.owner):                    # 畫面重建，元件已經不在了
                m.stop()
            elif m in self.active:
                try:
                    m.advance(now)
                except Exception:                       # 一個動畫出錯：直接到結尾，其他的照跑，畫面才不會卡在舊的樣子
                    m.stop()
                    sys.excepthook(*sys.exc_info())
                    m.done()
        if self.active:
            self.plan()


class Motion:
    """一段動畫：值從 start 到 end，先快後慢。"""

    def __init__(self, owner, ms, start, end, step, done):
        self.owner, self.length, self.start, self.end, self.step, self.done = owner, ms / 1000, start, end, step, done
        self.began = time.perf_counter()
        clock.add(self)

    def advance(self, now):
        t = min(1.0, (now - self.began) / self.length)
        self.step(self.start + (self.end - self.start) * (1 - (1 - t) ** 3))
        if t >= 1:
            self.stop()
            self.done()

    def stop(self):
        if self in clock.active:
            clock.active.remove(self)


clock = Clock()
_run = Motion


def snap(w):
    """拍下 w 現在的樣子，沒畫到的地方保持透明（內建的 grab 會在卡片外圍補上一圈灰底）。"""
    r = w.devicePixelRatioF()
    out = QPixmap(round(w.width() * r), round(w.height() * r))
    out.setDevicePixelRatio(r)
    out.fill(Qt.GlobalColor.transparent)
    w.render(out, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
    return out


def _arrive(w):
    """剛放進版面的元件，Qt 會晚一點才顯示；讓它們現在就出現，版面才不會先縮一下再彈回來。"""
    for x in w.findChildren(QWidget):
        if isValid(x) and x.isHidden() and not x.testAttribute(Qt.WidgetAttribute.WA_WState_ExplicitShowHide):
            QApplication.sendPostedEvents(x, QEvent.Type.MetaCall.value)


class Cover(QWidget):
    """蓋在上面演動畫的畫面，不透明、不擋滑鼠。動畫只搬事先拍好的圖，底下的元件不用每格重畫。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.taking = False
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setGeometry(parent.rect())

    def begin(self, ms, start, end):
        self.motion = _run(self, ms, start, end, self._step, self._end)
        self.show()
        self.raise_()

    def shoot(self):
        """拍下底下現在的樣子（不含自己）。版面先排好才拍。"""
        QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest.value)
        self.taking = True
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, False)
        picture = snap(self.parentWidget())
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.taking = False
        return picture

    def backdrop(self, p):
        """視窗的底色。元件本身是透明的，要自己補上。"""
        top = self.window()
        p.save()
        p.translate(-self.mapTo(top, QPoint()))
        p.fillRect(top.rect(), theme._gradient(QRectF(top.rect()), theme.T["page"]))
        p.restore()

    def _end(self):
        self.motion.stop()
        self.hide()
        self.deleteLater()

    def paintEvent(self, _):
        if not self.taking:
            self.draw(QPainter(self))


class Fader(Cover):
    """舊畫面慢慢變透明，露出已經換好的新畫面。"""

    def __init__(self, parent, picture):
        super().__init__(parent)
        self.picture, self.new, self.left = self.solid(picture), None, 1.0
        self.begin(FADE, 1, 0)

    def solid(self, picture):
        out = QPixmap(picture.size())
        out.setDevicePixelRatio(picture.devicePixelRatio())
        out.fill(Qt.GlobalColor.white)                   # 沒有透明的圖畫起來最快
        p = QPainter(out)
        self.backdrop(p)
        p.drawPixmap(0, 0, picture)
        p.end()
        return out

    def _step(self, v):
        if self.new is None:                             # 第一格才拍新畫面：這時版面和捲動位置都好了
            for w in self.parentWidget().findChildren(QWidget):          # 變到一半的按鈕先變完，才不會在結尾又跳一下
                if isinstance(e := w.graphicsEffect(), Soft) and e.motion:
                    e.motion.stop()
                    e._end()
            self.new = self.solid(self.shoot())
            self.motion.began = time.perf_counter()
            return
        self.left = v
        self.update()

    def draw(self, p):
        if self.new is not None:
            p.drawPixmap(self.rect(), self.new)
            p.setOpacity(self.left)
        p.drawPixmap(self.rect(), self.picture)          # 改大小時，舊畫面會跟著拉到新的視窗大小


class Slide(Cover):
    """摺疊區塊展開收合：上半段露出內容，下半段整塊滑過去。"""

    def __init__(self, area, inside, on):
        super().__init__(area.viewport())
        self.inside, self.on, self.shots, self.open = inside, on, {}, float(not on)
        self.take(not on)
        inside.setVisible(on)
        self.begin(SLIDE, self.open, float(on))

    def take(self, opened):
        """記下展開（或收合）時的畫面，和這一塊在畫面上的位置。"""
        box = self.inside.parentWidget()
        picture = self.shoot()
        if opened:
            self.cut = self.inside.y() - box.layout().spacing()          # 外層不一定是卡片
        self.shots[opened] = (picture, box.mapTo(self.parentWidget(), QPoint()).y(), box.height())

    def turn(self, on):
        """動畫中又點了一下：從現在的位置直接往回走。"""
        self.on = on
        self.inside.setVisible(on)
        self.motion.stop()
        self.begin(SLIDE, self.open, float(on))

    def _step(self, v):
        if len(self.shots) < 2:
            self.take(self.on)
            self.motion.began = time.perf_counter()
        else:
            self.open = v
        self.update()

    def draw(self, p):
        self.backdrop(p)
        if len(self.shots) < 2:
            return p.drawPixmap(0, 0, self.shots[not self.on][0])
        (full, top1, h1), (shut, top0, h0) = self.shots[True], self.shots[False]
        w, h, o = self.width(), self.height(), self.open
        top = round(top0 + (top1 - top0) * o)            # 捲到底時收起來，整頁會往下移一點
        line = top + self.cut + round((h1 - h0) * o)     # 上下兩段的交界
        gap = max(0, top - top1)                         # 往下移之後，上面空出來的部分
        if gap:
            p.setClipRect(0, 0, w, gap)
            p.drawPixmap(0, top - top0, shut)
        p.setClipRect(0, gap, w, max(0, line - gap))
        p.drawPixmap(0, top - top1, full)
        p.setClipRect(0, max(0, line), w, max(0, h - max(0, line)))
        p.drawPixmap(0, line - top0 - self.cut, shut)


def shown(w, on):
    """顯示或隱藏。還沒放進畫面的元件不能直接叫它顯示：Windows 會把它當成獨立視窗，閃出一個空白小視窗。"""
    if on and w.parentWidget() is None:
        w.setAttribute(Qt.WidgetAttribute.WA_WState_ExplicitShowHide, False)      # 放進畫面後會跟著出現
    else:
        w.setVisible(on)


def crossfade(widget, change):
    """執行 change()，並讓 widget 的畫面從舊的淡到新的。連續點時，從現在看到的樣子接著淡。"""
    if not (enabled() and widget.isVisible()):
        return change()
    picture = snap(widget)
    for old in widget.findChildren(Fader, options=Qt.FindChildOption.FindDirectChildrenOnly):
        old._end()
    change()
    _arrive(widget)
    Fader(widget, picture)


def reveal(inside, on, width, live=False):
    """展開或收起 inside（width 是它展開時的寬度）。live：每格真的重新排版，只給很簡單的清單用。"""
    if live:
        return _reveal_live(inside, on, width)
    area = inside.parentWidget()
    while area and not isinstance(area, QScrollArea):
        area = area.parentWidget()
    if not (enabled() and area and area.isVisible()):
        return inside.setVisible(on)
    for old in area.viewport().findChildren(Slide, options=Qt.FindChildOption.FindDirectChildrenOnly):
        if not old.isHidden():
            if old.inside is inside and len(old.shots) == 2:
                return old.turn(on)
            old._end()
    Slide(area, inside, on)


def _reveal_live(inside, on, width):
    """內容不會被壓扁，只是露出多少的差別。"""
    box, old = inside.layout(), getattr(inside, "motion", None)
    now = inside.height() if old else (0 if on else inside.height())
    if old:
        old.stop()
        inside.motion = None

    def finish():
        inside.motion = None
        box.setEnabled(True)
        inside.setMaximumHeight(NO_LIMIT)
        inside.setVisible(on)
        box.invalidate()

    if not (enabled() and inside.parentWidget() and inside.parentWidget().isVisible()):
        return finish()
    box.setEnabled(True)
    full = box.totalHeightForWidth(width) if box.hasHeightForWidth() else box.totalSizeHint().height()
    inside.setMaximumHeight(max(1, now))
    inside.setVisible(True)
    inside.resize(width, full)
    box.activate()                                      # 先照完整高度排好，再鎖住
    box.setEnabled(False)
    inside.motion = _run(inside, SLIDE, now, full if on else 0, lambda v: inside.setMaximumHeight(max(1, round(v))), finish)


def _covered(w):
    """上面正蓋著淡出的舊畫面：那個動畫就夠了，元件自己不用再動一次。"""
    while w:
        if w.findChild(Cover, options=Qt.FindChildOption.FindDirectChildrenOnly):
            return True
        w = w.parentWidget()
    return False


def _mix(a, b, t):
    """兩張圖精確混合，半透明的邊緣不會變暗。"""
    dpr = b.devicePixelRatio()
    out = QPixmap(max(a.width(), b.width()), max(a.height(), b.height()))
    out.setDevicePixelRatio(dpr)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setOpacity(1 - t)
    p.drawPixmap(0, 0, a)
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
    p.setOpacity(t)
    p.drawPixmap(0, 0, b)
    p.end()
    return out


class Soft(QGraphicsEffect):
    """元件的樣子一變，就從現在看到的樣子漸漸變成新的樣子。元件本身的程式完全不用改。"""

    def __init__(self, w):
        super().__init__(w)
        self.w, self.now, self.start, self.t, self.motion = w, None, None, 1.0, None
        self.text, self.on = self._text(), self._on()
        self.sliding = False

    def _text(self):
        return self.w.text() if isinstance(self.w, QLabel) else None

    def _on(self):
        return self.w.isChecked() if isinstance(self.w, theme.Switch) else None

    def _at_once(self, new):
        """不該有動畫的情況：關掉了、正在打字或選取、上面已有別的轉場、只是版面大小改變。"""
        typing = isinstance(self.w, (theme.Number, QLineEdit, QPlainTextEdit)) and (self.w.hasFocus() or isinstance(self.w, QPlainTextEdit) and self.w.underMouse())
        resized = new.size() != self.now.size() and self._text() == self.text
        return resized and not self.motion or typing or not enabled() or _covered(self.w)

    def _step(self, v):
        self.t = v
        self.update()

    def _end(self):
        self.t, self.start, self.motion, self.sliding = 1.0, None, None, False
        self.update()

    def draw(self, p):
        if self.now is not None and not self.motion and Glide.carries(self.w):       # 捲動中只搬已經畫好的圖，停下來才重新檢查
            return p.drawPixmap(0, 0, self.now)
        new = self.sourcePixmap(Qt.CoordinateSystem.LogicalCoordinates, QPoint(), QGraphicsEffect.PixmapPadMode.NoPad)
        if new.isNull():
            return self.drawSource(p)
        if self.now is None:
            self.now = new
        elif new.cacheKey() != self.now.cacheKey() and (new.size() != self.now.size() or new.toImage() != self.now.toImage()):
            if self._at_once(new):
                if self.motion:
                    self.motion.stop()
                self.t, self.start, self.motion, self.sliding = 1.0, None, None, False
            elif self.motion and (self.sliding and self._on() == self.on or new.size() != self.now.size() and self._text() == self.text):
                pass                                                    # 圓鈕滑到一半變灰、文字換了之後版面才跟上：繼續跑完就好
            else:
                self.start = _mix(self.start, self.now, self.t) if self.start else self.now
                self.sliding = self._on() != self.on
                if self.motion:
                    self.motion.stop()
                self.t = 0.0
                self.motion = _run(self, SOFT, 0, 1, self._step, self._end)
            self.now, self.text, self.on = new, self._text(), self._on()
        if not self.start:
            p.drawPixmap(0, 0, new)
        elif self.sliding:
            self._slide(p)
        else:
            p.drawPixmap(0, 0, _mix(self.start, new, self.t))

    def _slide(self, p):
        """開關：圓鈕滑過去，底色跟著變。尺寸和 theme.Switch 一致。"""
        k, tone = (self.t if self.on else 1 - self.t), theme.T
        off, on = theme.q(tone["knob_off"]), theme.q(tone["knob_on"])
        knob = QColor(*(round(x + (y - x) * k) for x, y in zip(off.getRgb(), on.getRgb()))).name()
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(theme.S, theme.S)
        full = 1 if self.w.isEnabled() else .45
        r = QRectF(2, 2, 44, 26)
        p.setOpacity(full)
        theme.well(p, r, 13)
        p.setOpacity(full * k)
        theme.well(p, r, 13, tone["on"])
        p.setOpacity(full)
        theme.raised(p, QRectF(5 + 18 * k, 5, 20, 20), 10, (knob, knob), tone["shine"], (1, 2))
        p.restore()


def soften(root):
    """讓 root 裡每個會變的元件都有過渡。"""
    QPixmapCache.setCacheLimit(96 * 1024)                # 每個元件畫好的圖都留得住（預設 10 MB 不夠放，會一直重畫）
    kinds = (QAbstractButton, QLabel, QLineEdit, QPlainTextEdit, theme.Number, theme.Dot, theme.Meter)
    for w in root.findChildren(QWidget):
        if isinstance(w, kinds) and not isinstance(w.parentWidget(), (theme.Number, theme.Chip)) and not w.graphicsEffect():
            w.setGraphicsEffect(Soft(w))


class Card(theme.Card):
    """外觀和 theme.Card 一樣，但陰影和漸層只畫一次留著用，捲動時不必每格重畫。"""
    face = seen = None

    def paintEvent(self, e):
        key = (self.width(), self.height(), self.devicePixelRatioF(), theme.S, str(theme.T["card"]))
        if self.face and self.face[0] == key:
            return QPainter(self).drawPixmap(0, 0, self.face[1])
        self.face = None
        if self.seen != key or key[0] * key[1] * key[2] ** 2 > 6e6:         # 正在展開收合（大小一直變）或太大張，不留
            self.seen = key
            return super().paintEvent(e)
        pic = QPixmap(round(key[0] * key[2]), round(key[1] * key[2]))
        pic.setDevicePixelRatio(key[2])
        pic.fill(Qt.GlobalColor.transparent)
        p = QPainter(pic)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(theme.S, theme.S)
        theme.raised(p, theme.area(self).adjusted(theme.PAD, theme.PAD / 2, -theme.PAD, -theme.PAD), theme.R_CARD, theme.T["card"], theme.T["shine"])
        p.end()
        self.face = (key, pic)
        QPainter(self).drawPixmap(0, 0, pic)


class Glide(QObject):
    """滑鼠滾輪平滑捲動，有慣性：慢慢加速、慢慢停下；連續滾時速度會接下去，不會一段一段。觸控板本來就平滑，不處理。"""
    moving = None                           # 正在捲動的頁面

    @staticmethod
    def carries(w):
        """w 在正在捲動的頁面裡。上方的狀態和停止鈕不在裡面，所以永遠是最新的。"""
        return Glide.moving is not None and isValid(Glide.moving) and Glide.moving.isAncestorOf(w)

    def __init__(self, area):
        super().__init__(area)
        self.owner, self.bar = self, area.verticalScrollBar()
        self.goal, self.at, self.speed, self.last = 0, 0.0, 0.0, 0.0
        area.viewport().installEventFilter(self)
        if top := getattr(area, "top", None):
            top.installEventFilter(self)                    # 滑鼠停在固定的標題卡上，也能捲動下面
        self.bar.sliderPressed.connect(self.stop)
        self.area, self.rest = area, QTimer(self)
        self.rest.setSingleShot(True)
        self.rest.setInterval(90)
        self.rest.timeout.connect(self.settle)
        self.bar.valueChanged.connect(self.flow)

    def flow(self, _):
        if self.area.isVisible():
            Glide.moving = self.area
            self.rest.start()

    def settle(self):
        """停下來了：重畫一次，補上捲動期間的變化。"""
        Glide.moving = None
        self.area.window().update()

    def stop(self):
        if self in clock.active:
            clock.active.remove(self)

    def advance(self, now):
        """像有阻尼的彈簧拉向目標：不會衝過頭，中途改目標時速度不會斷。"""
        if self.bar.value() != round(self.at):              # 被別的方式移動了（鍵盤、換頁還原位置）：不搶
            return self.stop()
        dt, self.last = min(.05, now - self.last), now
        gap, fade = self.at - self.goal, math.exp(-PULL * dt)
        push = (self.speed + PULL * gap) * dt
        self.at, self.speed = self.goal + (gap + push) * fade, (self.speed - PULL * push) * fade
        if abs(self.at - self.goal) < .5 and abs(self.speed) < 30:
            self.at = self.goal
            self.stop()
        self.at = max(self.bar.minimum(), min(self.bar.maximum(), self.at))
        self.bar.setValue(round(self.at))

    def eventFilter(self, _, e):
        if e.type() != QEvent.Type.Wheel or not e.angleDelta().y() or not e.pixelDelta().isNull() or e.modifiers() or not enabled():
            return False
        going = self in clock.active
        if not going:
            self.at, self.speed, self.last = float(self.bar.value()), 0.0, time.perf_counter() - 1 / clock.rate()     # 先走一格，滾了馬上看得到
        step = e.angleDelta().y() / 120 * QApplication.wheelScrollLines() * self.bar.singleStep()
        self.goal = max(self.bar.minimum(), min(self.bar.maximum(), round((self.goal if going else self.at) - step)))
        if not going and self.goal != self.at:
            clock.add(self)
        e.accept()
        return True


def appear(menu):
    """選單淡入。"""
    if enabled():
        menu.setWindowOpacity(0)
        _run(menu, SOFT, 0, 1, menu.setWindowOpacity, lambda: None)
