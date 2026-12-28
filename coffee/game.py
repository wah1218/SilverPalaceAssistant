"""遊戲視窗：尋找、截圖、送出滑鼠鍵盤（SendInput）。

安全限制寫死在這裡，不能用設定關掉：
- 只有遊戲在前景時才截圖和送輸入。
- 鍵盤只會按空白鍵，和看到「F｜咖啡工坊」提示時的 F。
- 滑鼠只能點 ALLOWED 裡的區域。左上角離開門、體力加號、「空閒行程補充」的確定都不在裡面。
"""
import contextlib
import ctypes
import math
import os
import random
import time
from ctypes import wintypes

import numpy as np

import vision

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_H, _D = wintypes.HWND, wintypes.DWORD
_ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, _H, wintypes.LPARAM)
user32.EnumWindows.argtypes = [_ENUM, wintypes.LPARAM]
for _f in ("IsWindowVisible", "IsWindow", "IsIconic", "SetForegroundWindow"):
    getattr(user32, _f).argtypes = [_H]
user32.GetWindowTextW.argtypes = [_H, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [_H, ctypes.POINTER(_D)]
user32.GetClientRect.argtypes = [_H, ctypes.POINTER(wintypes.RECT)]
user32.ClientToScreen.argtypes = [_H, ctypes.POINTER(wintypes.POINT)]
user32.GetForegroundWindow.restype = _H
user32.GetAncestor.argtypes = [_H, wintypes.UINT]
user32.GetAncestor.restype = _H
kernel32.OpenProcess.argtypes = [_D, wintypes.BOOL, _D]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, _D, wintypes.LPWSTR, ctypes.POINTER(_D)]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

# 允許點擊的區域（1920x1080 座標）：名稱 -> x0, y0, x1, y1
ALLOWED = {
    "tab": (310, 95, 535, 152),        # 「繁忙時段營業」分頁
    "start": (1430, 905, 1862, 975),   # 「開始製作」
    "panel": (1430, 195, 1870, 820),   # 右側材料格子
    "blank": (700, 780, 1220, 960),    # 「營業完成」畫面中間偏下的空白處
    "claim": (1140, 958, 1460, 1020),  # 「領取獎勵」
    "skip_exit": (462, 958, 782, 1020),    # 不領獎時左邊的「跳過並退出」
    "skip_retry": (800, 958, 1120, 1020),  # 不領獎時中間的「重新挑戰」
    "retry": (1050, 958, 1375, 1020),  # 領完獎後右邊的「重新挑戰」
    "exit": (548, 958, 865, 1020),     # 領完獎後左邊的「退出」
    "close": (1805, 25, 1890, 100),    # 咖啡工坊大廳右上角的叉叉
    "quit": (975, 610, 1290, 672),     # 「結束經營」視窗的「退出」
    # 從大世界走到咖啡工坊（nav.py）
    "nav_menu_city": (250, 500, 540, 650),      # Esc 選單的「城中動向」
    "nav_city_affairs": (840, 340, 1080, 470),  # 城中動向頁的「萬能事務」
    "nav_go_coffee": (40, 745, 340, 830),       # 萬能事務頁最左邊的「咖啡工坊」卡片名稱；不含「空閒行程補充」確定鍵的位置
    "nav_fast_travel": (1400, 940, 1840, 1040), # 地圖右下的「快速移動」
}
BLANK = (780, 810, 360, 120)           # 點空白處時用的範圍 (x, y, w, h)，在 blank 區裡面


ABOVE_NORMAL = 0x8000
AHEAD = (ABOVE_NORMAL, 0x80, 0x100)              # 已經是高於一般、高、即時：不用動


def _priority(value=None):
    """讀（或改）自己這個程式的優先權。不碰別的程式。"""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.GetCurrentProcess.restype = ctypes.c_void_p
    k.GetPriorityClass.argtypes, k.SetPriorityClass.argtypes = [ctypes.c_void_p], [ctypes.c_void_p, wintypes.DWORD]
    got = k.GetPriorityClass(k.GetCurrentProcess()) if value is None else k.SetPriorityClass(k.GetCurrentProcess(), value)
    if not got:
        raise OSError(f"錯誤碼 {ctypes.get_last_error()}")
    return got


@contextlib.contextmanager
def ahead(on, log):
    """on 時，這段期間讓自己比一般程式先用到 CPU，離開時（做完、停止、出錯）一定改回來。回報有沒有成功；調不了就照常執行。"""
    old = None
    if on:
        try:
            old = _priority()
            if old not in AHEAD:
                _priority(ABOVE_NORMAL)
            log("電腦很忙時優先執行：已打開，做完會改回來")
        except Exception as e:
            old = None
            log(f"電腦很忙時優先執行：調整不了（{e}），照一般方式執行")
    try:
        yield old is not None
    finally:
        if old is not None and old not in AHEAD:
            try:
                _priority(old)
            except Exception as e:
                log(f"優先權沒有改回來（{e}），關掉工具就會恢復")


class GameError(Exception):
    pass


class NotReady(GameError):
    """遊戲不在前景：這次輸入沒送出，等切回來再繼續。"""


class Stopped(Exception):
    pass


class _Mouse(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("mouseData", _D), ("dwFlags", _D), ("time", _D),
                ("dwExtraInfo", ctypes.c_size_t)]


class _Key(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", _D), ("time", _D),
                ("dwExtraInfo", ctypes.c_size_t)]


class _Union(ctypes.Union):
    _fields_ = [("mi", _Mouse), ("ki", _Key)]


class _Input(ctypes.Structure):
    _fields_ = [("type", _D), ("u", _Union)]


user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_Input), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT


def _send(inp):
    if user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_Input)) != 1:
        raise GameError("送出輸入失敗。遊戲以系統管理員執行，請用 啟動咖啡.bat 開啟本程式")


def _send_mouse(flags, dx=0, dy=0):
    _send(_Input(0, _Union(mi=_Mouse(dx, dy, 0, flags, 0, 0))))


KEYS = {"space": 0x39, "f": 0x21}      # 掃描碼；咖啡工坊裡只允許這兩個鍵
NAV_KEYS = {"esc": 0x01, "w": 0x11}    # 只有走到咖啡工坊（nav.py）時用：開 Esc 選單、按住 W 往前走


def _send_key(name, up):
    scan = KEYS[name] if name in KEYS else NAV_KEYS[name]
    _send(_Input(1, _Union(ki=_Key(0, scan, 0x0008 | (0x0002 if up else 0), 0, 0))))


def is_admin():
    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def key_down(vk):
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def enable_dpi_awareness():
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))


def _exe(pid):
    h = kernel32.OpenProcess(0x1000, False, pid)
    if not h:
        return ""
    try:
        buf, size = ctypes.create_unicode_buffer(1024), _D(1024)
        return os.path.basename(buf.value) if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) else ""
    finally:
        kernel32.CloseHandle(h)


def _wobble(d, rng):
    """像筆跡的細碎彎曲：沿途每隔一小段隨機偏一點，中間平滑接起來，頭尾歸零。回傳 f(走了幾成) -> 偏移像素。"""
    amp, side = rng.uniform(3.0, 6.0) * min(1.0, d / 100), rng.choice((-1, 1))
    at, off = [0.0], [0.0]
    while at[-1] < 1:
        at.append(at[-1] + rng.uniform(25, 65) / max(d, 1))
        off.append(side * rng.uniform(0.5, 1.0) * amp)           # 每一段都一定會偏，不會剛好走成直線
        side = -side if rng.random() < 0.75 else side            # 大多左右交替，偶爾連續同一邊
    at[-1], off[-1] = 1.0, 0.0

    def f(t):
        i = next((k for k in range(1, len(at)) if t <= at[k]), len(at) - 1)
        u = min(1.0, max(0.0, (t - at[i - 1]) / ((at[i] - at[i - 1]) or 1)))
        return off[i - 1] + (off[i] - off[i - 1]) * u * u * (3 - 2 * u)
    return f


def _leg(a, b, seconds, rng):
    """一段手部移動：遠看接近直線、近看細碎彎曲，每次加減速都不同。回傳 [(x, y, 停幾秒)]，最後一點就是 b。"""
    (x0, y0), (x1, y1) = a, b
    dx, dy = x1 - x0, y1 - y0
    d = math.hypot(dx, dy)
    nx, ny = (-dy / d, dx / d) if d else (0.0, 0.0)              # 垂直於行進方向
    bow, wob = rng.uniform(-0.008, 0.008) * d, _wobble(d, rng)   # bow：整條只帶一點點弧度
    steps = [rng.uniform(0.6, 1.4) for _ in range(max(6, int(seconds / 0.005)))]
    skew, total, done, out = rng.uniform(0.75, 1.15), sum(steps), 0.0, []      # skew < 1：前面快、後面慢慢靠近
    for s in steps:
        done += s
        t = min(1.0, done / total) ** skew
        t = t * t * (3 - 2 * t)
        off = bow * 4 * t * (1 - t) + wob(t)
        out.append((x0 + dx * t + nx * off, y0 + dy * t + ny * off, seconds * s / total))
    out[-1] = (x1, y1, out[-1][2])
    return out


def human_path(a, b, seconds, bounds, rng=random):
    """像人的滑鼠軌跡 [(x, y, 停幾秒)]：走接近最短的路，細碎彎曲、快慢、途中遲疑、偶爾衝過頭一點都隨機。純函式，方便測試。
    總時間不會比 seconds 短，越遠越久；最後一點一定是 b；不超出 bounds（左, 上, 右, 下），起點在外面時除外。"""
    d = math.dist(a, b)
    seconds *= 1 + 0.5 * min(1.0, d / 800)
    if d > 250 and rng.random() < 0.15:                          # 衝過頭幾個像素，再拉回來
        over, ang = rng.uniform(3, 9), math.atan2(b[1] - a[1], b[0] - a[0]) + rng.uniform(-0.6, 0.6)
        mid = (b[0] + over * math.cos(ang), b[1] + over * math.sin(ang))
        pts = _leg(a, mid, seconds, rng)
        x, y, dt = pts[-1]
        pts[-1] = (x, y, dt + rng.uniform(0.02, 0.05))
        pts += _leg(mid, b, rng.uniform(0.04, 0.08), rng)
    else:
        pts = _leg(a, b, seconds, rng)
    if d > 150 and rng.random() < 0.25:                          # 途中遲疑一下
        i = rng.randrange(len(pts) // 4, len(pts) * 3 // 4)
        x, y, dt = pts[i]
        pts[i] = (x, y, dt + rng.uniform(0.02, 0.05))
    x0, x1 = min(bounds[0], a[0], b[0]), max(bounds[2], a[0], b[0])
    y0, y1 = min(bounds[1], a[1], b[1]), max(bounds[3], a[1], b[1])
    return [(round(min(max(x, x0), x1)), round(min(max(y, y0), y1)), dt) for x, y, dt in pts]


def pick_point(rect, radius):
    """以中心為圓心，隨機方向、隨機半徑取一點。radius 是 [最小, 最大]，1 = 碰到按鈕邊緣；長方形按鈕用橢圓。"""
    x, y, w, h = rect
    angle, r = random.uniform(0, math.tau), min(random.uniform(*radius), 0.9)
    return x + w / 2 * (1 + r * math.cos(angle)), y + h / 2 * (1 + r * math.sin(angle))


class Game:
    """真正的遊戲。測試用的假遊戲只要有同樣的方法即可。"""

    def __init__(self, cfg, stop):
        self.cfg, self.stop, self.hwnd, self._sct = cfg, stop, None, None
        self._calm_spot, self._calm_path, self._calm_at = None, [], 0.0      # 滑鼠最後放在哪裡、正在走的小移動、下一次什麼時候動

    # ---- 視窗 ----
    def locate(self):
        found = []

        def cb(h, _):
            if user32.IsWindowVisible(h):
                t = ctypes.create_unicode_buffer(256)
                user32.GetWindowTextW(h, t, 256)
                if t.value.strip() == self.cfg["window"]["title"].strip():
                    pid = _D()
                    user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
                    if _exe(pid.value).lower() == self.cfg["window"]["process"].lower():
                        found.append(h)
            return True

        user32.EnumWindows(_ENUM(cb), 0)
        if len(found) != 1:
            raise GameError("找不到遊戲視窗，請先開啟遊戲" if not found else "找到不只一個遊戲視窗")
        self.hwnd = found[0]

    def focus(self):
        self.locate()
        if not user32.IsIconic(self.hwnd):
            user32.SetForegroundWindow(self.hwnd)

    def ready(self):
        return bool(self.hwnd and user32.IsWindow(self.hwnd) and not user32.IsIconic(self.hwnd)
                    and user32.GetAncestor(user32.GetForegroundWindow(), 2) == self.hwnd)

    def rect(self):
        r, p = wintypes.RECT(), wintypes.POINT(0, 0)
        user32.GetClientRect(self.hwnd, ctypes.byref(r))
        user32.ClientToScreen(self.hwnd, ctypes.byref(p))
        return p.x, p.y, r.right, r.bottom

    # 打開 fit_bars（紅藤在用）：視窗不是 16:9 時，從畫面找上下或左右的黑邊，只看中間的遊戲畫面。
    fit_bars = False

    def view(self):
        """遊戲畫面在螢幕上的範圍 (左, 上, 寬, 高)。截圖和點擊都用這個換算 1920x1080 座標。"""
        left, top, w, h = self.rect()
        if not self.fit_bars or w < 1 or h < 1 or vision.is_16_9(w, h):
            return left, top, w, h
        if getattr(self, "_bars", (None,))[0] != (left, top, w, h):
            self._bars = ((left, top, w, h), vision.content_box(self._raw(left, top, w, h)))
        box = self._bars[1]
        if box is None:
            self._bars = (None,)                 # 下次再找一次（可能剛好在換畫面）
            raise GameError(f"遊戲畫面是 {w}×{h}，不是 16:9，也沒有黑邊。請把遊戲解析度改成 16:9（例如 1920×1080、1600×900、1280×720）")
        x, y, cw, ch = box
        return left + x, top + y, cw, ch

    # 咖啡工坊打開 any_ratio：視窗不是 16:9 時也能用。16:9 一律照原本的方式，其他程式（每日、紅藤）沒打開就完全不變。
    any_ratio = False
    judge = None             # 函式：1920x1080 虛擬畫面 -> 分數（0 = 認不出來）；非 16:9 時用來挑版面
    splits = None            # 靠邊對齊版面的分界，見 vision.Layout
    ratio_unsure = None      # 非 16:9 又還沒認出版面時的說明

    def _raw(self, left, top, w, h):
        if self._sct is None:
            import mss
            self._sct = mss.MSS()
        return np.array(self._sct.grab({"left": left, "top": top, "width": w, "height": h}), dtype=np.uint8)[:, :, :3].copy()

    def layout(self, frame=None):
        """非 16:9 時目前用的 vision.Layout；16:9 或沒打開 any_ratio 回傳 None。
        黑邊只有一種可能；其他比例會把每種版面都換成虛擬畫面給 judge 看，第一個認得出來的就記住（視窗大小變了再挑）。"""
        left, top, w, h = self.rect()
        if not self.any_ratio or w < 640 or h < 360 or vision.is_16_9(w, h):
            return None
        key = (left, top, w, h)
        cached = getattr(self, "_layout", None)
        if cached and cached[0] == key:
            return cached[1]
        frame = self._raw(left, top, w, h) if frame is None else frame
        cands = vision.Layout.candidates(frame, self.splits)
        pick, guess = (cands[0] if len(cands) == 1 else None), cands[0]
        if pick is None and self.judge:          # 每種版面都打分數；越前面越常見，後面的要明顯高分才換
            scores = [float(self.judge(c.to_virtual(frame))) for c in cands]
            best = max(scores)
            if best > 0:
                pick = guess = next(c for c, s in zip(cands, scores) if s > 0 and s >= best - 0.1)
        if pick is None:                         # 還沒決定（可能在轉場）：先用分數最高的，不記住，也不點擊
            self.ratio_unsure = f"遊戲畫面是 {w}×{h}（不是 16:9），還認不出介面的排法"
            return guess
        self.ratio_unsure, self._layout = None, (key, pick)
        return pick

    # ---- 截圖 ----
    def grab(self, roi=None):
        """截圖並換成 1920x1080 座標。roi 是同座標系的 (x0, y0, x1, y1)。"""
        if self._sct is None:
            import mss
            self._sct = mss.MSS()
        left, top, w, h = self.rect() if self.any_ratio else self.view()
        if w < 640 or h < 360:
            raise GameError("遊戲視窗太小或已最小化")
        if self.any_ratio and not vision.is_16_9(w, h):
            frame = self._raw(left, top, w, h)
            img = self.layout(frame).to_virtual(frame)
            if roi is None:
                return img
            x0, y0, x1, y1 = roi
            return img[y0:y1, x0:x1].copy()
        sx, sy = w / vision.W, h / vision.H
        x0, y0, x1, y1 = roi or (0, 0, vision.W, vision.H)
        box = {"left": left + round(x0 * sx), "top": top + round(y0 * sy),
               "width": round((x1 - x0) * sx), "height": round((y1 - y0) * sy)}
        img = np.array(self._sct.grab(box), dtype=np.uint8)[:, :, :3].copy()
        if roi is None:
            return vision.normalize(img)
        if img.shape[:2] != (y1 - y0, x1 - x0):
            import cv2
            img = cv2.resize(img, (x1 - x0, y1 - y0), interpolation=cv2.INTER_LINEAR)
        return img

    # ---- 輸入 ----
    def sleep(self, seconds):
        if self.stop.wait(seconds):
            raise Stopped

    def pause(self, name):
        (self.idle if name == "between_rounds" else self.sleep)(random.uniform(*self.cfg["delay"][name]))

    def idle(self, seconds):
        """等畫面時用，和 sleep 一樣久。等久了會把滑鼠小幅移開一次，過幾秒可能再動一次；只移動，不點。
        滑鼠不在程式上次放的地方，就是有人在用：不再動它，直到下一次點擊。"""
        end = time.monotonic() + seconds
        if self._calm_spot and not self._calm_path and time.monotonic() >= self._calm_at:
            self._calm_path = self._calm_plan()
        if self._calm_path and not self.ready():
            self._calm_off()
        while self._calm_path and time.monotonic() + self._calm_path[0][2] < end:
            if self.stop.is_set():
                raise Stopped
            if math.dist(self._cursor(), self._calm_spot) > 4:
                self._calm_off()
                break
            x, y, dt = self._calm_path.pop(0)
            self._move(x, y)
            self._calm_spot = (x, y)
            time.sleep(dt)
            if not self._calm_path:
                self._calm_at = time.monotonic() + random.uniform(3.0, 9.0)
        self.sleep(max(0.0, end - time.monotonic()))

    def _calm_plan(self):
        """從目前位置往隨機方向移開一小段，留在遊戲畫面裡。"""
        left, top, w, h = self.rect() if self.any_ratio else self.view()
        angle, far = random.uniform(0, math.tau), random.uniform(12, 70) * h / vision.H
        x = min(max(self._calm_spot[0] + far * math.cos(angle), left + 8), left + w - 9)
        y = min(max(self._calm_spot[1] + far * math.sin(angle), top + 8), top + h - 9)
        return human_path(self._calm_spot, (x, y), random.uniform(0.15, 0.45), (left, top, left + w - 1, top + h - 1))

    def _calm_off(self):
        """不再自己移動滑鼠，直到下一次點擊。"""
        self._calm_spot, self._calm_path = None, []

    def _cursor(self):
        p = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(p))
        return p.x, p.y

    def _floor(self):
        """人類下限：距離上一次按下（點擊或按鍵）不到 min_gap 秒就先等，再小的延遲設定也不會更快。"""
        gap = self.cfg["delay"].get("min_gap", 0.14) - (time.monotonic() - getattr(self, "_last_input", 0.0))
        if gap > 0:
            self.sleep(gap)
        self._last_input = time.monotonic()

    def _guard(self):
        if self.stop.is_set():
            raise Stopped
        if not self.ready():
            raise NotReady("遊戲不在前景，沒有送出輸入")

    def _move(self, x, y):
        vx, vy, vw, vh = (user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))
        _send_mouse(0x0001 | 0x8000 | 0x4000, round((x - vx) * 65535 / (vw - 1)), round((y - vy) * 65535 / (vh - 1)))

    def click(self, rect, zone):
        """在 rect 中心附近隨機半徑點一下；zone 是 ALLOWED 的名稱，點擊點不在允許區就拒絕。"""
        px, py = pick_point(rect, self.cfg["click_radius"])
        x0, y0, x1, y1 = ALLOWED[zone]
        if not (x0 <= px <= x1 and y0 <= py <= y1):
            raise GameError(f"點擊位置 ({px:.0f}, {py:.0f}) 不在允許的區域，已拒絕")
        self._guard()
        left, top, w, h = self.rect() if self.any_ratio else self.view()
        lay = self.layout()
        if lay is None:
            dest = (left + px * w / vision.W, top + py * h / vision.H)
        else:
            if self.ratio_unsure:
                raise GameError(self.ratio_unsure + "，沒有點")
            lx, ly = lay.to_screen(px, py)
            dest = (left + lx, top + ly)
        self._calm_off()
        total = random.uniform(*self.cfg["delay"]["mouse_move"])
        for mx, my, dt in human_path(self._cursor(), dest, total, (left, top, left + w - 1, top + h - 1)):
            if self.stop.is_set():
                raise Stopped
            self._move(mx, my)
            time.sleep(dt)                 # stop.wait 在 Windows 最短約 16 毫秒，做不出細的軌跡；每一步都會先看有沒有要停
        self.pause("before_click")
        self._floor()
        self._guard()
        _send_mouse(0x0002)
        try:
            time.sleep(random.uniform(*self.cfg["delay"]["click_hold"]))
        finally:
            _send_mouse(0x0004)
        self._calm_spot, self._calm_at = (mx, my), time.monotonic() + random.uniform(1.2, 4.0)
        self.pause("after_click")

    def space(self, wait=True):
        self._key("space", wait)

    def press_f(self):
        """只在看到「F｜咖啡工坊」提示時呼叫。"""
        self._key("f", True)

    def press_esc(self):
        """只在大世界（開 Esc 選單）時呼叫。"""
        self._key("esc", True)

    def hold_w(self, seconds, until):
        """按住 W 一直往前走，until(截圖) 成立、時間到、F12、遊戲不在前景就放開。回傳是否等到 until。"""
        self._calm_off()                          # 大世界裡移動滑鼠會轉鏡頭
        self.pause("before_key")
        self._floor()
        self._guard()
        end = time.monotonic() + seconds
        _send_key("w", False)
        try:
            while time.monotonic() < end:
                self._guard()
                if until(self.grab()):
                    return True
            return False
        finally:
            _send_key("w", True)

    def _key(self, name, wait):
        if name != "space":                    # F 和 Esc 在大世界按：移動滑鼠會轉鏡頭
            self._calm_off()
        if wait:
            self.pause("before_key")
        self._floor()
        self._guard()
        _send_key(name, False)
        try:
            time.sleep(random.uniform(*self.cfg["delay"]["key_hold"]))
        finally:
            _send_key(name, True)
