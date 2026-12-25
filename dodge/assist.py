"""輔助閃避：看到「化解」提示按滑鼠右鍵，看到「閃避」提示按 Shift。其他什麼都不做。

  python dodge\\assist.py           只偵測、不按鍵（預設）
  python dodge\\assist.py --press   會按鍵

寫死的限制（不能用設定關掉）：
- 只會送出滑鼠右鍵和左 Shift，不移動滑鼠、不攻擊、不移動角色。
- 遊戲不在最前面就不截圖、不按鍵。
- 每次提示按一下；遊戲沒收到（提示一直留著）才補按，最多補一次。玩家自己先按了就不按。
- 反應時間最短 0.03 秒；一定要先看到提示才按。
F12 停止。
"""
import argparse
import ctypes
import random
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from detect import H, OFF, PROMPTS, W, Detector, capture, write_image  # noqa: E402

TICK = 0.01                 # 每秒最多看約 100 次（實際看截圖要多久）
CONFIRM = 2                 # 連續認到幾次才算
CONFIRM_TIME = 0.018        # 兩次是不同格畫面時，至少持續這麼久
CONFIRM_SAME = 0.045        # 兩次截到同一格（遊戲卡頓）時，要持續更久才算
RELEASE_GAP = 0.15          # 玩家放開同一個鍵後，至少隔這麼久程式才按（玩家可能正要重按）
CLEAR_WAIT = 0.12           # 還沒按時，看不到多久算提示消失（秒）
CLEAR_DONE = 0.30           # 按過之後要看不到更久才算，避免特效蓋住一下就再按一次
EARLY = 0.15                # 認到提示前這段時間內玩家就按了，也算玩家已按（提示淡入時人可能先看到）
FORGET = 2.0                # 暫停超過這麼久，就不再記得上一個提示
# 看到提示後多久按（秒）：(出現機率, 最短, 最常見, 最長)。三種節奏混著出現，每次都不一樣
REACT = {
    "化解": ((0.15, 0.033, 0.035, 0.043),    # 很快，像預判（化解有聲音，人本來就按得很快）
             (0.70, 0.040, 0.053, 0.073),    # 平常
             (0.15, 0.073, 0.083, 0.117)),   # 稍微慢一點
    "閃避": ((0.15, 0.120, 0.135, 0.155),
             (0.70, 0.155, 0.200, 0.245),
             (0.15, 0.245, 0.265, 0.320)),
}
REACT_MIN = 0.03            # 下限
RETRY = (0.55, 0.70)        # 按下後過這麼久提示還在，就補按一次（正常按下後 0.35 秒內就消失）
RETRY_SEEN = 0.30           # 補按前，提示要一直完整顯示至少這麼久
HOLD = (0.05, 0.12)         # 按住多久
MAX_EVIDENCE = 300          # 每次執行最多存幾張小圖

VK = {"化解": 0x02, "閃避": 0x10}   # 滑鼠右鍵、Shift
VK_F12 = 0x7B


def reaction(kind, rng=random):
    _, low, usual, high = rng.choices(REACT[kind], [r[0] for r in REACT[kind]])[0]
    return max(REACT_MIN, rng.triangular(low, high, usual))


class Tracker:
    """決定什麼時候按。純邏輯，不碰畫面和鍵盤，方便測試。

    idle（沒提示）-> wait（認到了，等反應時間）-> done（按過或玩家按了，等提示消失）-> idle
    """

    def __init__(self, react=reaction):
        self.react = react
        self.reset()

    def reset(self):
        self.state, self.kind = "idle", None
        self._cand, self._n, self._first, self._off = None, 0, 0.0, None
        self.first = self.fire_at = 0.0
        self._held_at, self._fresh = {}, 0
        self._retry_at = None

    def interrupt(self):
        """短暫看不到畫面（切出視窗、截圖失敗）：已處理過的提示要記得，不能再按一次。"""
        self._cand, self._n, self._off = None, 0, None
        if self.state == "wait":
            self.state, self.kind = "idle", None

    def _visible(self, scores):
        best = max(scores, key=scores.get)
        return best if scores[best] >= PROMPTS[best]["on"] else None

    def step(self, now, scores, presses=None, held=(), fresh=True):
        """回傳事件清單。presses：{種類: 玩家最後一次按下的時間}；held：正按住的；fresh：和上一張不是同一格畫面。"""
        ev, presses = [], presses or {}
        seen = self._visible(scores)
        # 連續認到同一種提示的次數
        if seen and seen == self._cand:
            self._n += 1
            self._fresh += fresh
        else:
            self._cand, self._n, self._first = seen, 1 if seen else 0, now
            self._fresh = self._n

        lasted = now - self._first
        sure = seen and (self._fresh >= CONFIRM and lasted >= CONFIRM_TIME
                         or self._n >= CONFIRM and lasted >= CONFIRM_SAME)
        self._held_at.update({k: now for k in held})

        if self.state != "idle":
            if scores[self.kind] >= OFF:
                self._off = None
            elif self._off is None:
                self._off = now
            gone = self._off is not None and now - self._off >= (CLEAR_DONE if self.state == "done" else CLEAR_WAIT)
            switched = sure and seen != self.kind
            if gone or switched:
                ev.append(("消失", self.kind, (now if self._off is None else self._off) - self.first, self.state))
                self.state, self.kind = "idle", None

        if self.state == "idle" and sure:
            self.state, self.kind, self.first, self._off = "wait", seen, self._first, None
            self._retry_at = None
            self.fire_at = self.first + self.react(seen)
            ev.append(("看到", seen, scores[seen], self.fire_at - self.first))

        if self.state == "wait":
            t = presses.get(self.kind)
            used = max(self._held_at.get(self.kind, -9.0), -9.0 if t is None else t)   # 玩家最後用這個鍵的時間
            if t is not None and t >= self.first - EARLY:    # 按錯鍵不算
                self.state = "done"
                ev.append(("玩家已按", self.kind, t - self.first))
            elif now >= self.fire_at and seen == self.kind and now - used >= RELEASE_GAP:
                # 正按住同一個鍵時先不按，等放開一下子；提示正在消失時也不按
                self.state = "done"
                self._pressed_at, self._retry_at = now, now + random.uniform(*RETRY)
                ev.append(("按", self.kind, now - self.first, scores[self.kind]))
        elif self.state == "done" and self._retry_at is not None:
            t = presses.get(self.kind)
            if t is not None and t >= self.first - EARLY:    # 玩家自己補按了
                self._retry_at = None
            elif (now >= self._retry_at and seen == self.kind and now - self._first >= RETRY_SEEN
                  and now - self._held_at.get(self.kind, -9.0) >= RELEASE_GAP):
                self._retry_at = None
                ev.append(("補按", self.kind, now - self._pressed_at, scores[self.kind]))
        return ev


# ---- 送出輸入：只有這兩種 ----
class _Mouse(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("mouseData", ctypes.c_ulong),
                ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.c_size_t)]


class _Key(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort), ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.c_size_t)]


class _Union(ctypes.Union):
    _fields_ = [("mi", _Mouse), ("ki", _Key)]


class _Input(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("u", _Union)]


def build_input(kind, up):
    if kind == "化解":
        return _Input(0, _Union(mi=_Mouse(0, 0, 0, 0x0010 if up else 0x0008, 0, 0)))     # 右鍵
    if kind == "閃避":
        return _Input(1, _Union(ki=_Key(0, 0x2A, 0x0008 | (0x0002 if up else 0), 0, 0)))  # 左 Shift 掃描碼
    raise ValueError(f"不允許的按鍵：{kind}")


def send(inp):
    if ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_Input)) != 1:
        raise OSError("送出輸入失敗（遊戲用系統管理員執行，請用 .bat 開啟）")


_down = None      # 程式正按住的鍵，關視窗時要補放開


def release(kind, send=send):
    """放開失敗時重試，避免按鍵卡住。"""
    for i in range(5):
        try:
            return send(build_input(kind, True))
        except OSError:
            if i == 4:
                raise
            time.sleep(0.02)


def press(kind, send=send, sleep=time.sleep):
    global _down
    down = build_input(kind, False)
    _down = kind
    try:
        send(down)
        sleep(random.uniform(*HOLD))
    finally:
        release(kind, send)
        _down = None


@ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_ulong)
def _on_console(event):
    """黑色視窗被關掉、登出、關機時，把還按著的鍵放開。"""
    if event in (2, 5, 6) and _down:
        try:
            release(_down)
        except OSError:
            pass
    return 0          # 其餘照系統原本的方式處理


def setup_console():
    k = ctypes.WinDLL("kernel32")
    k.SetConsoleCtrlHandler(_on_console, 1)
    # 關掉「快速編輯」：不然點到黑色視窗的文字，整個程式會停住，連 F12 都沒反應
    k.GetStdHandle.restype = ctypes.c_void_p
    h, mode = ctypes.c_void_p(k.GetStdHandle(-10)), ctypes.c_ulong()
    if k.GetConsoleMode(h, ctypes.byref(mode)):
        k.SetConsoleMode(h, (mode.value & ~0x0040) | 0x0080)


# ---- 實機 ----
class Screen:
    """遊戲視窗，只截提示那一小塊。"""

    def __init__(self, say=lambda msg: None):
        import yaml
        from silver_palace.window import GameWindow, enable_dpi_awareness
        enable_dpi_awareness()
        cfg = yaml.safe_load((HERE.parent / "config.yaml").read_text(encoding="utf-8"))
        self.win = GameWindow(cfg["window_title"], cfg["title_match"], cfg["window_process"])
        self._sct, self._say, self._size = None, say, None

    def ready(self):
        ok, why = self.win.ready()
        if ok:
            _, _, w, h = self.win.client_rect()
            if not 1.2 <= w / h <= 3.7:
                return False, f"遊戲畫面是 {w}x{h}，形狀太特別，先不動作"
            if (w, h) != self._size:
                self._size = w, h
                self._say(f"遊戲畫面 {w}x{h}" + ("" if abs(w / h - W / H) <= 0.01 else "（不是 16:9，提示位置是推算的，請先用只偵測確認）"))
        return ok, why

    def grab(self):
        import mss
        if self._sct is None:
            self._sct = mss.MSS()
        left, top, w, h = self.win.client_rect()

        def shot(x, y, width, height):
            box = {"left": left + x, "top": top + y, "width": width, "height": height}
            return np.array(self._sct.grab(box), dtype=np.uint8)[:, :, :3].copy()
        try:
            return capture(w, h, shot)
        except Exception:
            self._sct = None        # 顯示設定改變時會壞掉，下次重建
            raise


def key_down(vk):
    return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)


class Keys(threading.Thread):
    """每 5 毫秒看一次玩家的右鍵、Shift、F12。只讀取，不送出。

    主迴圈每 50 毫秒才跑一次，按得快會看漏，所以另外用一個執行緒看。
    """

    def __init__(self, key_down=key_down, clock=time.perf_counter):
        super().__init__(daemon=True)
        self._down, self._clock = key_down, clock
        self._stop_flag, self._lock = threading.Event(), threading.Lock()
        self._was = {k: key_down(vk) for k, vk in VK.items()}
        self._presses, self._muted = {}, None

    def run(self):
        try:
            while not self._stop_flag.is_set():
                self.poll()
                time.sleep(0.005)
        finally:
            self._stop_flag.set()      # 萬一這裡出錯，整個程式要停，不能變成 F12 沒反應

    def poll(self):
        if self._down(VK_F12):
            self._stop_flag.set()
        with self._lock:
            now = {k: self._down(vk) for k, vk in VK.items()}
            for k in VK:
                if now[k] and not self._was[k] and k != self._muted:
                    self._presses[k] = self._clock()
            self._was = now

    def stopped(self):
        return self._stop_flag.is_set()

    def wait(self, seconds):
        end = time.perf_counter() + seconds       # Event.wait 只準到約 16 毫秒，所以分段睡
        while not self.stopped() and (left := end - time.perf_counter()) > 0:
            time.sleep(min(left, 0.005))

    def presses(self):
        with self._lock:
            return dict(self._presses)

    def held(self):
        with self._lock:
            return [k for k, v in self._was.items() if v]

    def own_press(self, kind, fn, known=None):
        """程式自己按的期間，這個鍵不算玩家按的。

        known：決定要按時，玩家最後按這個鍵的時間。送出前再看一次，玩家剛好先按了就不送，回傳 False。
        """
        self.poll()
        with self._lock:
            if self._was[kind] or self._presses.get(kind) != known:
                return False
            self._muted = kind
        try:
            fn()
            time.sleep(0.015)      # 等監看執行緒看到放開
        finally:
            with self._lock:
                self._was[kind] = self._down(VK[kind])
                self._muted = None
        return True


def run(screen, detector, do_press, say, keys, evidence=None, press=press, clock=time.perf_counter):
    """主迴圈。按 F12 結束，回傳統計。"""
    tr = Tracker()
    count = {"看到化解": 0, "看到閃避": 0, "按下": 0, "補按": 0, "玩家已按": 0, "沒按到就消失": 0}
    last_why, paused_at, saved, near, fails = None, None, 0, 0.0, 0

    last_img = None

    def save(img, tag):
        nonlocal saved
        if evidence and saved < MAX_EVIDENCE:
            write_image(evidence / f"{saved:03d}_{datetime.now():%H%M%S}_{tag}.png", img)
            saved += 1

    def pause():
        nonlocal paused_at
        if paused_at is None:
            paused_at = clock()
            tr.interrupt()
        elif clock() - paused_at > FORGET:
            tr.reset()

    while not keys.stopped():
        t0 = clock()
        ok, why = screen.ready()
        if not ok:
            if why != last_why:
                say(f"暫停：{why}")
            last_why = why
            pause()
            keys.wait(0.1)
            continue
        if last_why:
            say("遊戲在最前面，繼續")
            last_why = None
        try:
            img = screen.grab()
            fails = 0
        except Exception as e:
            fails += 1
            if fails >= 20:
                raise
            say(f"截圖失敗，重試：{e!r}")
            pause()
            keys.wait(0.1)
            continue
        paused_at = None
        scores = detector.scores(img)
        fresh, last_img, pending = not np.array_equal(img, last_img), img, []
        presses = keys.presses()
        for name, kind, a, *b in tr.step(clock(), scores, presses, keys.held(), fresh):
            if name == "看到":
                count[f"看到{kind}"] += 1
                say(f"看到「{kind}」（{a:.2f} 分），預計 {b[0]:.2f} 秒後按")
                pending.append(f"{kind}_{a:.2f}")      # 存圖要幾毫秒，等按完再存
            elif name == "玩家已按":
                count["玩家已按"] += 1
                say(f"  你先按了（{a:.2f} 秒），程式不按")
            elif name == "消失":
                if b[0] == "wait":
                    count["沒按到就消失"] += 1
                    say(f"  「{kind}」還沒按就消失了（{a:.2f} 秒）")
                else:
                    say(f"  「{kind}」消失（共 {a:.2f} 秒）")
            elif name in ("按", "補按"):
                again, key = name == "補按", "右鍵" if kind == "化解" else " Shift"
                if not do_press:
                    say(f"  提示還在，這時會補按（{a:.2f} 秒後）；現在是只偵測，沒有按" if again
                        else f"  這時會按（{a:.2f} 秒）；現在是只偵測，沒有按")
                elif keys.stopped():
                    return count
                elif not screen.ready()[0]:
                    say("  遊戲不在最前面，沒有按")
                elif not keys.own_press(kind, lambda: press(kind), presses.get(kind)):
                    count["玩家已按"] += 1
                    say("  你剛好先按了，程式不按")
                elif again:
                    count["補按"] += 1
                    say(f"  【補按】提示還在，再按一次{key}（第一次按下後 {a:.2f} 秒）")
                else:
                    count["按下"] += 1
                    say(f"  按了{key}（{a:.2f} 秒）")
        for tag in pending:
            save(img, tag)
        # 差一點就認到的也存圖，方便之後調門檻
        top = max(scores.values())
        if tr.state == "idle" and top >= 0.78 and clock() - near > 1:
            near = clock()
            save(img, f"接近_{top:.2f}")
        keys.wait(max(0.005, TICK - (clock() - t0)))
    return count


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--press", action="store_true", help="真的按鍵；不加就是只偵測")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    ctypes.windll.kernel32.CreateMutexW(None, False, "SilverPalaceDodgeAssist")
    if ctypes.windll.kernel32.GetLastError() == 183:
        print("輔助閃避已經開著了，不能同時開兩個。")
        return 1
    admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
    if a.press and not admin:
        print("沒有系統管理員權限，遊戲收不到按鍵。請用 啟動輔助閃避.bat 開啟。")
        return 1
    setup_console()
    out = HERE / "logs" / f"{datetime.now():%Y%m%d-%H%M%S}"
    out.mkdir(parents=True)
    with open(out / "log.txt", "w", encoding="utf-8") as log:
        def say(msg):
            line = f"{datetime.now():%H:%M:%S.%f}"[:-3] + f" {msg}"
            log.write(line + "\n")
            log.flush()
            print(line, flush=True)

        say("會按鍵（右鍵化解、Shift 閃避）" if a.press else "只偵測，不按鍵")
        if not admin:
            say("注意：沒有系統管理員權限，在遊戲裡可能讀不到 F12 和你按的鍵")
        say("切回遊戲就會開始看，按 F12 停止")
        try:
            screen, detector, keys = Screen(say), Detector(), Keys()
            keys.start()
            count = run(screen, detector, a.press, say, keys, out)
            say("停止。" + "、".join(f"{k} {v} 次" for k, v in count.items()))
        except KeyboardInterrupt:
            say("停止（Ctrl+C）")
        except Exception as e:
            say(f"發生錯誤，已停止：{e!r}")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
