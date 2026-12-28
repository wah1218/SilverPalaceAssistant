"""電腦通知：自己的提示視窗加一聲提示音。

不用 Windows 的系統通知：全螢幕遊戲或請勿打擾時會被 Windows 收起來，人不在時幾秒就消失。
提示視窗在最上層，不會搶走遊戲的焦點。跑完的過幾秒自己收起，需要處理的停到使用者點掉為止。
位置在螢幕右邊、離底部一段距離：遊戲右下角是「領取獎勵」這類按鈕，不能蓋住。它還是會擋到畫面，所以只能在程式沒有操作遊戲時顯示。
點提示的任何地方都會回到輔助工具，右上角的 ✕ 只收起來。
"""
import ctypes
import math
import time
import winsound

from ctypes import wintypes

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

import sp_motion
import theme
from sp_motion import Card
from sp_result import Cross
from theme import Button, label, px

_user32 = ctypes.WinDLL("user32", use_last_error=True)
for _f, _args, _back in (("SetWindowPos", [wintypes.HWND, wintypes.HWND, *[ctypes.c_int] * 4, wintypes.UINT], wintypes.BOOL), ("SetForegroundWindow", [wintypes.HWND], wintypes.BOOL),
                         ("GetForegroundWindow", [], wintypes.HWND), ("SwitchToThisWindow", [wintypes.HWND, wintypes.BOOL], None), ("GetWindowRect", [wintypes.HWND, ctypes.POINTER(wintypes.RECT)], wintypes.BOOL),
                         ("WindowFromPoint", [wintypes.POINT], wintypes.HWND), ("GetAncestor", [wintypes.HWND, wintypes.UINT], wintypes.HWND),
                         ("SetWindowDisplayAffinity", [wintypes.HWND, wintypes.DWORD], wintypes.BOOL)):
    getattr(_user32, _f).argtypes, getattr(_user32, _f).restype = _args, _back
TICK = 250                                      # 提示的倒數多久算一次（毫秒）
SPOTS = ((.5, .5), (.3, .3), (.7, .3), (.3, .7), (.7, .7), (.5, .15))      # 看視窗的這幾個點有沒有被蓋住


def real():
    """真的 Windows 畫面（測試時沒有）。"""
    return QGuiApplication.platformName() == "windows"


def to_front(w):
    """把視窗叫到最前面：縮小的還原，被遊戲或別的視窗蓋住的拿上來。"""
    if w.isMinimized():
        w.setWindowState(w.windowState() & ~Qt.WindowState.WindowMinimized)
    w.show()
    w.raise_()
    w.activateWindow()
    if not real():
        return
    hwnd, keep = int(w.winId()), 0x0001 | 0x0002 | 0x0040      # 不改大小、不改位置、要顯示
    for place in (-1, -2):                              # 先放到最上層再放回一般層：就算 Windows 不給焦點，也一定會露出來
        _user32.SetWindowPos(hwnd, place, 0, 0, 0, 0, keep)
    _user32.SetForegroundWindow(hwnd)
    if _user32.GetForegroundWindow() != hwnd:
        _user32.SwitchToThisWindow(hwnd, True)


def visible(w):
    """使用者現在看得到這個視窗嗎：沒有縮小，而且大半沒被別的視窗蓋住。"""
    if not w.isVisible() or w.isMinimized():
        return False
    if not real():
        return True
    hwnd, r = int(w.winId()), wintypes.RECT()
    if not _user32.GetWindowRect(hwnd, r):
        return False
    at = lambda x, y: _user32.WindowFromPoint(wintypes.POINT(round(r.left + (r.right - r.left) * x), round(r.top + (r.bottom - r.top) * y)))
    return sum(_user32.GetAncestor(at(x, y), 2) == hwnd for x, y in SPOTS) * 2 > len(SPOTS)


def beep(urgent):
    """Windows 內建的提示音，不等它播完。"""
    try:
        winsound.PlaySound("SystemExclamation" if urgent else "SystemAsterisk", winsound.SND_ALIAS | winsound.SND_ASYNC)
    except RuntimeError:                                # 沒有喇叭之類的，不影響提示視窗
        pass


KEEP = 15                                       # 遮擋提示最多留幾秒
CLEAR = .13                                     # 螢幕底部留多少不蓋住（遊戲的「領取獎勵」在 89%～95%）


class Note(QWidget):
    """最上層、不搶焦點的小卡片。"""

    def __init__(self, width):
        flags = Qt.WindowType
        super().__init__(None, flags.Tool | flags.FramelessWindowHint | flags.WindowStaysOnTopHint | flags.WindowDoesNotAcceptFocus)
        for a in (Qt.WidgetAttribute.WA_ShowWithoutActivating, Qt.WidgetAttribute.WA_TranslucentBackground):
            self.setAttribute(a)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)      # 不能因為它還在，整個程式就關不掉
        self.setStyleSheet(theme.qss())
        self.wide = width

    def put(self, card, above=None):
        """放好內容和位置。above：已經有一張提示時，放在它上面。"""
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(card)
        screen = QGuiApplication.primaryScreen()
        r, full = screen.availableGeometry(), screen.geometry()
        low = above.y() if above else min(r.bottom() + 1, full.bottom() + 1 - round(full.height() * CLEAR))
        self.setFixedWidth(min(px(self.wide), r.width() // 2))
        self.setFixedHeight(min(box.heightForWidth(self.width()), r.height()))
        self.move(r.right() + 1 - self.width(), max(r.top(), low - self.height()))

    def appear(self):
        if sp_motion.enabled():
            self.setWindowOpacity(0)
            sp_motion.Motion(self, sp_motion.FADE, 0, 1, self.setWindowOpacity, lambda: None)
        self.show()


class Hold(Note):
    """使用者動了滑鼠：先讓給他，倒數完再接著做。繼續的那一刻就收掉，不會被截進畫面。"""
    go = Signal()
    stop = Signal()

    def __init__(self, seconds, note, above=None):
        super().__init__(320)
        self.seconds, self.until, self.why = seconds, None, ""      # why：遊戲被什麼擋住
        self.words = label("", "label", True)
        stop, go = Button("停止", width=80), Button("現在繼續", True, 110)
        stop.clicked.connect(self.stop)
        go.clicked.connect(self.go)
        line = QHBoxLayout()
        line.addStretch(1)
        line.addWidget(stop)
        line.addWidget(go)
        self.set({"away": False, "left": seconds})
        self.put(Card(label("先讓給你操作", "section"), self.words, *([label(note, "muted", True)] if note else []), line, spacing=6), above)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(200)

    def set(self, data):
        self.until = None if data["away"] else time.monotonic() + data["left"]
        self.tick()

    def tick(self):
        if self.until is None:
            self.words.setText((f"{self.why}。" if self.why else "") + f"回到遊戲後，停手 {self.seconds} 秒就會接著做")
        else:
            left = max(1, math.ceil(self.until - time.monotonic()))
            self.words.setText(f"停手 {self.seconds} 秒就會接著做，還有 {left} 秒")


class Blocked(Note):
    """遊戲被擋住了：小小一張，滑鼠點得穿、截圖截不到，不會擋到操作和辨識。"""

    def __init__(self, title, text, above=None):
        super().__init__(320)
        self.setWindowFlag(Qt.WindowType.WindowTransparentForInput)
        self.title, self.text = label(title, "section", True), label(text, "label", True)
        self.put(Card(self.title, self.text, spacing=6), above)
        if real():
            _user32.SetWindowDisplayAffinity(int(self.winId()), 0x11)

    def set(self, title, text):
        low = self.y() + self.height()
        self.title.setText(title)
        self.text.setText(text)
        self.setFixedHeight(self.layout().heightForWidth(self.width()))
        self.move(self.x(), low - self.height())


class Popup(Note):
    """主螢幕右下角的提示。點任何地方都回到那個功能，按 ✕ 只收起來。"""
    clicked = Signal()
    dismissed = Signal()
    folder = Signal()                                   # 打開問題紀錄的資料夾
    faded = Signal()                                    # 時間到，自己收起

    def __init__(self, title, text, keep=0, saved=False):
        """keep：幾秒後自己收起，0 = 一直留著。滑鼠停在上面就先不算。saved：有存問題紀錄，多一個打開它的按鈕。"""
        super().__init__(420)
        self.left = float(keep)
        self.open = Button("打開輔助工具")
        self.open.clicked.connect(self.pick)
        self.saved = Button("打開問題紀錄") if saved else None
        self.cross = Cross("收起這個提示", 32)
        self.cross.clicked.connect(self.dismissed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        top, last = QHBoxLayout(), QHBoxLayout()
        top.addWidget(label(title, "section", True), 1)
        top.addWidget(self.cross, 0, Qt.AlignmentFlag.AlignTop)
        last.addWidget(label("過一會自己收起" if keep else "", "muted"), 1)
        if self.saved:
            self.saved.clicked.connect(self.folder)
            last.addWidget(self.saved)
        last.addWidget(self.open)
        self.put(Card(top, label(text, "label", True), last, spacing=6))
        if keep:
            self.timer = QTimer(self)
            self.timer.timeout.connect(self.tick)
            self.timer.start(TICK)

    def tick(self):
        if self.isVisible() and not self.underMouse():
            self.left -= TICK / 1000
            if self.left <= 0:
                self.timer.stop()
                self.faded.emit()

    def pick(self):
        """先收起來再通知，不會點了還掛在畫面上，也不會連點兩次。"""
        if self.isVisible():
            self.hide()
            self.clicked.emit()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.pick()


class Notifier(QObject):
    clicked = Signal()                                  # 要回到輔助工具
    dismissed = Signal()                                # 按了 ✕：看過了，只收起來
    folder = Signal()                                   # 要打開問題紀錄的資料夾
    go = Signal()                                       # 「現在繼續」
    stop = Signal()                                     # 「停止」

    def __init__(self, parent):
        super().__init__(parent)
        self.popup = self.tip = self.cover = None
        self.why = ""
        self.covering = QTimer(self)                        # 遮擋提示看過就好，不一直佔著畫面
        self.covering.setSingleShot(True)
        self.covering.timeout.connect(self.uncover)

    def block(self, words, first=True, sound=False):
        """遊戲被擋住：(發生什麼, 怎麼辦)；None = 恢復了。正在讓給使用者操作時，寫在那一張裡，不會跳兩張。"""
        self.why = words[0] if words else ""
        if self.tip:
            self.tip.why = self.why
            self.tip.tick()
        elif not words:
            self.uncover()
        elif self.cover:
            self.cover.set(*words)
        elif first:
            self.cover = Blocked(*words, self.popup)
            self.cover.appear()
            self.covering.start(KEEP * 1000)
            if sound:
                beep(False)

    def uncover(self):
        self.covering.stop()
        if self.cover:
            self.cover.hide()
            self.cover.deleteLater()
            self.cover = None

    def hold(self, data, seconds=10, note=""):
        """使用者正在用滑鼠：顯示或更新倒數；data 是 None 就馬上收掉。"""
        if data is None:
            if self.tip:
                self.tip.hide()
                self.tip.deleteLater()
                self.tip = None
        elif self.tip:
            self.tip.set(data)
        else:
            self.uncover()
            self.tip = Hold(seconds, note, self.popup)
            self.tip.why = self.why
            self.tip.go.connect(self.go)
            self.tip.stop.connect(self.stop)
            self.tip.set(data)
            self.tip.show()

    def send(self, title, text, urgent=False, sound=True, keep=0, saved=False):
        self.clear()
        self.uncover()
        self.popup = Popup(title, text, keep, saved)
        self.popup.faded.connect(self.clear)
        for signal, then in ((self.popup.clicked, self.clicked), (self.popup.dismissed, self.dismissed), (self.popup.folder, self.folder)):
            signal.connect(lambda then=then: self.after(then))
        self.popup.appear()
        if sound:
            beep(urgent)

    def after(self, then):
        """等這一下點擊處理完再做：接下來會刪掉提示視窗，不能在它自己的點擊裡刪。"""
        if self.popup:
            self.popup.hide()
        QTimer.singleShot(0, self, then.emit)

    def clear(self):
        """收掉還在畫面上的提示：開始執行前一定要叫，才不會擋到辨識和點擊。"""
        if self.popup:
            self.popup.close()
            self.popup.deleteLater()
            self.popup = None
