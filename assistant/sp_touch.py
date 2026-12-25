"""使用者一動滑鼠或鍵盤，就先把控制權還給他；停手幾秒後再接著做。咖啡、紅藤、每日、一鍵自動化共用。

怎麼分「人」和「程式」：Windows 的原始輸入會附上是哪個裝置送的，程式送出的沒有裝置。
有些觸控板也沒有裝置，所以沒有裝置的只在「程式剛送過輸入」的瞬間才當成程式自己的。

規則：
- 被碰到之後，任何輸入都送不出去（丟 Touched），直到重新看過畫面；所以不會補按打斷前的那一下。
- 要看畫面時才等：等到使用者停手夠久，而且遊戲在最前面。遊戲不在最前面時不倒數，也不會搶視窗。
- 等的時間不算進各功能的逾時（Clock）。
"""
import ctypes
import threading
import time
from collections import deque
from ctypes import wintypes

import sp_settings  # noqa: F401  先設定好各功能的資料夾位置，下一行才找得到
from game import Game, NotReady, Stopped

QUIET = 1.0                     # 按下開始後，手離開滑鼠幾秒才開始操作
QUIET_MAX = 8.0                 # 上面最多等幾秒
SHAKE = 24                      # 0.4 秒內移動不到這麼多格，當成輕輕碰到
SHAKE_TIME = 0.4
OURS = 0.35                     # 程式送出輸入之後，這幾秒內沒有裝置的輸入算自己的
AFTER_GO = 0.8                  # 按「現在繼續」之後，這幾秒內手還在滑鼠上不算
CLEAR = 0.4                     # 提示收掉之後等一下再截圖，畫面上才不會有它
VK_F12 = 0x7B


class Touched(NotReady):
    """使用者動了滑鼠或鍵盤，這次輸入沒有送出。"""


class Gate:
    """seconds：停手幾秒後繼續；0 = 不用這個功能。emit("hold", {...} 或 None) 讓介面顯示或收掉提示。"""

    def __init__(self, seconds, emit, stop, clock=time.monotonic, sleep=time.sleep):
        self.seconds, self.emit, self.stop, self.clock, self.sleep = float(seconds or 0), emit, stop, clock, sleep
        self.count = 0                                  # 被打斷幾次；各功能用它判斷「這次失敗是不是因為被打斷」
        self.held = self.dirty = self.armed = False     # 正在等使用者停手／還沒重新看過畫面／開始注意了沒
        self.busy, self.signal, self.freed = False, lambda on: None, -1e9      # 別的程式正在替我們送輸入／通知它停手／上次放行的時間
        self.last, self.sent, self.deaf, self.paused = -1e9, -1e9, -1e9, 0.0
        self.told, self.told_at, self.front = None, -1e9, None
        self.moves, self.lock = deque(), threading.RLock()

    # ---- 收到輸入 ----
    def feed(self, moved=0, pressed=False, device=True):
        """moved：這次移動幾格；pressed：按了滑鼠鍵、滾輪或鍵盤；device：有沒有裝置。"""
        now = self.clock()
        if not device and (self.busy or now - self.sent < OURS):
            return
        with self.lock:
            while self.moves and now - self.moves[0][0] > SHAKE_TIME:
                self.moves.popleft()
            self.moves.append((now, moved))
            if pressed or sum(m for _, m in self.moves) >= SHAKE:
                self.touch(now)

    def touch(self, now=None):
        """確定是人在動。"""
        now = self.clock() if now is None else now
        with self.lock:
            if now < self.deaf:
                return
            self.last = now
            if self.armed and self.seconds and not self.stop.is_set():
                if not self.held:
                    self.held = self.dirty = True
                    self.count += 1
                    self.signal(True)
                    self.told = None
                self.show(now)

    def show(self, now):
        """告訴介面要顯示什麼。倒數由介面自己數，重新起算時才再說一次。"""
        away = self.front is not None and not self.front()
        if away != self.told or not away and now - self.told_at > 0.25 and self.last > self.told_at:
            self.told, self.told_at = away, now
            self.emit("hold", {"away": away, "left": round(max(0.0, self.seconds - (now - self.last)), 1)})

    def tick(self):
        """背景每隔一小段時間叫一次：夠久沒動、遊戲也在最前面，就放行。"""
        with self.lock:
            if not self.held:
                return
            now = self.clock()
            if self.front is not None and not self.front():
                self.last = now                         # 回到遊戲之後才開始倒數
                self.show(now)
            elif now - self.last >= self.seconds:
                self.release()
            else:
                self.show(now)

    def release(self):
        self.held = False
        self.freed = self.clock()
        self.told = None
        self.emit("hold", None)

    def go(self):
        """使用者按了「現在繼續」。"""
        with self.lock:
            if self.held:
                self.deaf = self.clock() + AFTER_GO
                self.release()

    # ---- 給各功能用 ----
    def arm(self):
        """第一次要看畫面或操作之前：等手離開滑鼠一下子，不跳提示。之後才開始注意。"""
        end = self.clock() + QUIET_MAX
        while self.seconds and self.clock() - self.last < QUIET and self.clock() < end:
            self.nap()
        self.armed = True

    def nap(self):
        if self.stop.is_set():
            raise Stopped
        self.sleep(0.05)

    def fresh(self, seconds=30):
        """剛被打斷過：這時候出的狀況多半是打斷造成的。"""
        return self.dirty or self.clock() - self.freed < seconds

    def check(self):
        """要送輸入之前叫：被碰過而且還沒重新看過畫面，就不送。"""
        if self.dirty:
            raise Touched("你動了滑鼠或鍵盤，先停手")
        self.sent = self.clock()

    def wait(self):
        """要看畫面之前叫：等使用者停手。之後一定要重新截圖。"""
        if not self.armed:
            self.arm()
        if not self.dirty:
            return
        start = self.clock()
        while True:
            while self.held:
                self.nap()
            end = self.clock() + CLEAR
            while not self.held and self.clock() < end:
                self.nap()
            if not self.held:
                break
        with self.lock:
            if not self.held:
                self.dirty = False
                self.signal(False)
        self.paused += self.clock() - start


class Clock:
    """給各功能當 time 用：等使用者停手的時間不算，才不會一繼續就說逾時。"""

    def __init__(self, gate):
        self.gate = gate

    def __getattr__(self, name):
        return getattr(time, name)

    def monotonic(self):
        return time.monotonic() - self.gate.paused


def shift(gate, *modules):
    clock = Clock(gate)
    for m in modules:
        m.time = clock
        for c in vars(m).values():                      # clock=time.monotonic 這種預設值在載入時就固定了
            f = getattr(c, "__init__", None) if isinstance(c, type) and c.__module__ == m.__name__ else None
            if d := getattr(f, "__defaults__", None):
                f.__defaults__ = tuple(clock.monotonic if x is time.monotonic else x for x in d)


def guard(gate, *classes):
    """接到「操作遊戲」的類別上：看畫面前先等、送輸入前先檢查。不用改它們的檔案。"""
    for cls in classes:
        own = vars(cls)
        if "grab" in own:
            cls.grab = _grab(gate, own["grab"])
        for name in ("_guard", "_move"):
            if name in own:
                setattr(cls, name, _checked(gate, own[name]))
        if "idle" in own:
            cls.idle = _idle(gate, own["idle"])
        if "hold_w" in own:
            cls.hold_w = _hold_w(own["hold_w"])


def _grab(gate, real):
    def grab(self, roi=None):
        if gate.front is None:
            gate.front = lambda: Game.ready(self)
        if gate.dirty and (roi is not None or getattr(self, "_holding", False)):
            raise Touched("你動了滑鼠或鍵盤，先停手")      # 正在按住 W 或打發：先放開，不能在這裡等
        gate.wait()
        return real(self, roi) if roi is not None else real(self)
    return grab


def _checked(gate, real):
    def send(self, *a, **k):
        gate.check()
        return real(self, *a, **k)
    return send


def _idle(gate, real):
    def idle(self, seconds):
        end = time.monotonic() + seconds
        if gate.dirty:
            self._calm_off()
        try:
            return real(self, seconds)
        except Touched:                                 # 只是閒著時的小移動被打斷：不動了，等完剩下的時間
            self._calm_off()
            self.sleep(max(0.0, end - time.monotonic()))
    return idle


def _hold_w(real):
    def hold_w(self, seconds, until):
        self._holding = True
        try:
            return real(self, seconds, until)
        finally:
            self._holding = False
    return hold_w


# ---- 原始輸入 ----
_user32, _kernel32 = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
_PROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
WM_INPUT, RID_INPUT, RIDEV_INPUTSINK, HWND_MESSAGE = 0x00FF, 0x10000003, 0x00000100, -3


class _Class(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("proc", _PROC), ("a", ctypes.c_int), ("b", ctypes.c_int), ("instance", wintypes.HINSTANCE),
                ("icon", wintypes.HANDLE), ("cursor", wintypes.HANDLE), ("brush", wintypes.HANDLE), ("menu", wintypes.LPCWSTR), ("name", wintypes.LPCWSTR)]


class _Device(ctypes.Structure):
    _fields_ = [("page", wintypes.USHORT), ("usage", wintypes.USHORT), ("flags", wintypes.DWORD), ("target", wintypes.HWND)]


class _Header(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("size", wintypes.DWORD), ("device", wintypes.HANDLE), ("wparam", wintypes.WPARAM)]


class _RawMouse(ctypes.Structure):
    _fields_ = [("flags", wintypes.USHORT), ("buttons", wintypes.ULONG), ("raw", wintypes.ULONG), ("x", wintypes.LONG), ("y", wintypes.LONG), ("extra", wintypes.ULONG)]


class _RawKey(ctypes.Structure):
    _fields_ = [("code", wintypes.USHORT), ("flags", wintypes.USHORT), ("reserved", wintypes.USHORT), ("vk", wintypes.USHORT), ("message", wintypes.UINT), ("extra", wintypes.ULONG)]


class _Body(ctypes.Union):
    _fields_ = [("mouse", _RawMouse), ("key", _RawKey)]


class _Raw(ctypes.Structure):
    _fields_ = [("head", _Header), ("body", _Body)]


_user32.DefWindowProcW.argtypes, _user32.DefWindowProcW.restype = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM], ctypes.c_ssize_t
_user32.RegisterClassW.argtypes = [ctypes.POINTER(_Class)]
_user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, *[ctypes.c_int] * 4, wintypes.HWND, wintypes.HANDLE, wintypes.HINSTANCE, ctypes.c_void_p]
_user32.CreateWindowExW.restype = wintypes.HWND
_user32.RegisterRawInputDevices.argtypes = [ctypes.POINTER(_Device), wintypes.UINT, wintypes.UINT]
_user32.GetRawInputData.argtypes = [wintypes.HANDLE, wintypes.UINT, ctypes.c_void_p, ctypes.POINTER(wintypes.UINT), wintypes.UINT]
_user32.GetRawInputData.restype = wintypes.UINT
_kernel32.GetModuleHandleW.argtypes, _kernel32.GetModuleHandleW.restype = [wintypes.LPCWSTR], wintypes.HMODULE


def read_raw(raw, feed):
    """把一筆原始輸入轉成 feed(移動幾格, 有沒有按, 有沒有裝置)。"""
    device = bool(raw.head.device)
    if raw.head.type == 0:
        m = raw.body.mouse
        moved = 0 if m.flags & 1 else abs(m.x) + abs(m.y)              # flags & 1：絕對座標（遠端桌面、數位板）
        feed(SHAKE if m.flags & 1 and device else moved, bool(m.buttons & 0xFFFF), device)
    elif raw.head.type == 1:
        k = raw.body.key
        if not k.flags & 1 and k.vk not in (VK_F12, 0xFF):             # 放開不算；F12 是停止，不是要接手
            feed(0, True, device)


def listen(gate, ready=None):
    """在自己的執行緒裡收原始輸入，直到程式結束。只聽，不攔截、不改任何輸入。"""
    def proc(hwnd, msg, w, l):
        if msg == WM_INPUT:
            raw, size = _Raw(), wintypes.UINT(ctypes.sizeof(_Raw))
            if _user32.GetRawInputData(l, RID_INPUT, ctypes.byref(raw), ctypes.byref(size), ctypes.sizeof(_Header)) not in (0, 0xFFFFFFFF):
                try:
                    read_raw(raw, gate.feed)
                except Exception:                       # 這裡丟例外也沒人接
                    pass
        return _user32.DefWindowProcW(hwnd, msg, w, l)

    keep = _PROC(proc)
    inst = _kernel32.GetModuleHandleW(None)
    c = _Class(proc=keep, instance=inst, name="SilverPalaceAssistantTouch")
    _user32.RegisterClassW(ctypes.byref(c))
    hwnd = _user32.CreateWindowExW(0, c.name, None, 0, 0, 0, 0, 0, wintypes.HWND(HWND_MESSAGE), None, inst, None)
    both = (_Device * 2)(_Device(1, 2, RIDEV_INPUTSINK, hwnd), _Device(1, 6, RIDEV_INPUTSINK, hwnd))
    ok = bool(hwnd and _user32.RegisterRawInputDevices(both, 2, ctypes.sizeof(_Device)))
    if ready:
        ready(ok)
    msg = wintypes.MSG()
    while ok and _user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        _user32.DispatchMessageW(ctypes.byref(msg))


def begin(seconds, emit, stop):
    """開始注意使用者有沒有動滑鼠鍵盤，回傳 Gate。聽不到輸入時照樣能用，只剩各功能自己的「滑鼠被移動」檢查。"""
    gate = Gate(seconds, emit, stop)
    if not gate.seconds:
        return gate

    def watch():
        while not stop.is_set():
            gate.tick()
            time.sleep(0.05)
    threading.Thread(target=listen, args=(gate, lambda ok: ok or emit("log", "聽不到滑鼠鍵盤的動作，動滑鼠時不一定會先停手")), daemon=True).start()
    threading.Thread(target=watch, daemon=True).start()
    return gate
