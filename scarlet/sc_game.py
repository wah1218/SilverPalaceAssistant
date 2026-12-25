"""腦這一邊的遊戲介面：自己截圖、認畫面，要動滑鼠鍵盤時請「手」（sc_hand.py）做。"""
import copy
import ctypes
import itertools
import json
import threading
import time
from ctypes import wintypes

import sc_eyes  # 先設好 import 路徑
import daily_settings
import game as cgame
from daily_vision import ClickRefused
from game import Game, GameError, Stopped
from sc_hand import RUN, write

CLICKABLE = frozenset({"menu_city", "city_affairs", "go_scarlet", "fast_travel", "challenge", "stage_start", *(f"row_{n}" for n in range(1, 9))})
KEYS = ("esc", "w", "f", "e")


AWAY = 180                      # 遊戲不在最前面時，最多等幾秒


class ScarletGame(Game):
    fit_bars = True
    patient = True              # 遊戲不在最前面時先等；停下來存最後一張圖時就不等
    waited = staticmethod(lambda seconds: None)      # 等了幾秒，讓別人不要把它算進逾時
    _ids = itertools.count(1)

    def __init__(self, eyes):
        super().__init__(copy.deepcopy(daily_settings.DEFAULTS), threading.Event())
        self.eyes = eyes

    def front(self):
        """遊戲不在最前面就等它回來：不點、不按，也不會搶視窗。等太久才停。"""
        if not self.patient or self.ready():
            return
        gone = 0.0                                           # 只算睡著的時間：ready() 裡讓給使用者操作的時間別人已經算過
        print("遊戲不在最前面，先暫停，回到遊戲就會接著做")
        try:
            while not self.ready():
                if not cgame.user32.IsWindow(self.hwnd):
                    raise GameError("找不到遊戲視窗，請先開啟遊戲")
                if gone > AWAY:
                    raise GameError("遊戲一直不在最前面，沒有接著做")
                start = time.monotonic()
                self.sleep(0.3)
                gone += time.monotonic() - start
            self.sleep(0.5)                                  # 剛切回來，等畫面穩定
        finally:
            self.waited(gone)

    def grab(self, roi=None):
        self.front()
        return super().grab(roi)

    def hand_log(self):
        """手還活著就回傳它的紀錄資料夾，否則丟 Stopped。"""
        for _ in range(5):
            try:
                d = json.loads((RUN / "hand.json").read_text(encoding="utf-8"))
                break
            except (OSError, ValueError):
                time.sleep(0.05)
        else:
            raise Stopped("手還沒啟動")
        if time.time() - d["alive"] > 15:                # 手做一個動作時最多幾秒不更新
            raise Stopped(f"手已經停止（{d.get('why', 'F12 或被關閉')}）")
        return d["log"]

    def sleep(self, seconds):
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            if cgame.key_down(0x7B):
                raise Stopped("F12")
            time.sleep(min(0.05, left))
        self.hand_log()

    def order(self, do, **kw):
        self.hand_log()
        name = f"{time.time_ns()}_{next(self._ids)}.json"
        write(RUN / f"cmd_{name}", {"do": do, **kw})
        res, end = RUN / f"res_{name}", time.monotonic() + 15
        while time.monotonic() < end:
            if res.exists():
                try:
                    d = json.loads(res.read_text(encoding="utf-8"))
                    res.unlink()
                except (OSError, ValueError):
                    time.sleep(0.01)
                    continue
                if not d["ok"]:
                    raise ClickRefused(d["why"])
                return
            time.sleep(0.02)
        raise Stopped("手沒有回應（可能按了 F12）")

    def click(self, name):
        if name not in CLICKABLE:
            raise ClickRefused(f"{name} 不在可以點的名單內")
        spot = self.eyes.button(self.grab(), name)
        if spot is None:
            raise ClickRefused(f"{name} 不在畫面上，沒有點")
        self.order("move", rect=[int(v) for v in spot])      # 先移過去，等按鈕放大完再認一次
        self.sleep(0.45)
        rect = self.eyes.near(self.grab(), name, spot)
        if rect is None:
            raise ClickRefused(f"{name} 滑鼠移過去後認不出來，沒有點")
        self.order("click", rect=[int(v) for v in rect])

    def can_flow(self):
        """手會不會點花紋一直在流動的混沌牌（2026-12-22 15:00 之後啟動的才會）。"""
        try:
            return bool(json.loads((RUN / "hand.json").read_text(encoding="utf-8")).get("flow"))
        except (OSError, ValueError):
            return False

    def cursor(self):
        """滑鼠現在在畫面上的位置（1920x1080 的座標）；讀不到就 None。"""
        try:
            p, (left, top, w, h) = wintypes.POINT(), self.view()
            if not ctypes.windll.user32.GetCursorPos(ctypes.byref(p)):
                return None
            return (p.x - left) * 1920 / w, (p.y - top) * 1080 / h
        except Exception:
            return None

    def tap(self, rect, dialog=False, flow=False):
        """點牌桌上的一塊地方，移過去就點。呼叫的人要先確認那裡是什麼。
        滑過的效果讓畫面變太多時，手不會點；這時等效果跑完，再認一次才點。"""
        rect, more = [int(v) for v in rect], {"flow": True} if flow else {}
        try:
            return self.order("click", rect=rect, dialog=dialog, **more)
        except ClickRefused as e:
            if "途中變了" not in str(e):
                raise
        self.order("move", rect=rect, dialog=dialog)
        self.sleep(0.3)
        self.order("click", rect=rect, dialog=dialog, **more)

    def press(self, key, hold=None):
        if key not in KEYS:
            raise ClickRefused(f"不能按 {key}")
        self.order("key", key=key, **({"hold": list(hold)} if hold else {}))

    def walk(self, seconds):
        self.order("walk", seconds=seconds)

    def press_esc(self):
        self.press("esc")