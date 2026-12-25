"""執行中看遊戲有沒有被擋住：縮到最小、被別的視窗蓋住、不在最前面。只看，不搶焦點、不動任何視窗。

擋住滿 WAIT 秒才提示一次，中途恢復就當沒發生；恢復後提示自己消失。
提示只在畫面上說是哪個程式，不寫進紀錄，視窗標題（可能有私人內容）只取最後面的程式名稱。
"""
import ctypes
import os
import re
import time
from collections import Counter
from ctypes import wintypes

from PySide6.QtCore import QObject, QTimer

import sp_notify
import sp_proc

WAIT = 2.5                      # 擋住幾秒才提示
FIRST = 10.0                    # 剛按開始時還在切到遊戲，這段時間先不算
COVER = .25                     # 遊戲在最前面時，被蓋住這麼多才算擋住（小小的懸浮工具不算）
GRID = [(x / 10, y / 10) for x in (1, 3, 5, 7, 9) for y in (1, 3, 5, 7, 9)]
DESKTOP = ("Progman", "WorkerW", "Shell_TrayWnd")

_u = ctypes.WinDLL("user32", use_last_error=True)
for _f, _args, _back in (("GetForegroundWindow", [], wintypes.HWND), ("GetAncestor", [wintypes.HWND, wintypes.UINT], wintypes.HWND), ("WindowFromPoint", [wintypes.POINT], wintypes.HWND),
                         ("IsWindow", [wintypes.HWND], wintypes.BOOL), ("IsIconic", [wintypes.HWND], wintypes.BOOL), ("GetClientRect", [wintypes.HWND, ctypes.POINTER(wintypes.RECT)], wintypes.BOOL),
                         ("ClientToScreen", [wintypes.HWND, ctypes.POINTER(wintypes.POINT)], wintypes.BOOL), ("InternalGetWindowText", [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int),
                         ("GetClassNameW", [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int), ("GetWindowThreadProcessId", [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)], wintypes.DWORD)):
    getattr(_u, _f).argtypes, getattr(_u, _f).restype = _args, _back


def app_name(title, kind=""):
    """視窗標題 -> 給人看的程式名稱；看不出來就是空字串。"""
    if kind in DESKTOP:
        return "桌面"
    name = re.split(r"\s[-–—|]\s", title.strip())[-1].strip()
    return name if len(name) <= 24 else name[:23] + "…"


def _name(hwnd):
    title, kind = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(64)
    _u.InternalGetWindowText(hwnd, title, 256)          # 不送訊息給對方，對方當掉也不會卡住
    _u.GetClassNameW(hwnd, kind, 64)
    return app_name(title.value, kind.value)


def _over(game):
    """蓋在遊戲上面的視窗：{視窗: 蓋住幾成}。這個程式自己的小提示不算。"""
    r, p = wintypes.RECT(), wintypes.POINT(0, 0)
    if not _u.GetClientRect(game, r) or not _u.ClientToScreen(game, p):
        return Counter()
    tops = [_u.GetAncestor(_u.WindowFromPoint(wintypes.POINT(round(p.x + r.right * x), round(p.y + r.bottom * y))), 2) for x, y in GRID]
    return Counter({h: n / len(GRID) for h, n in Counter(t for t in tops if t and t != game).items()})


def look(game):
    """(狀態, 被誰)。狀態：空字串 = 沒被擋住、gone 視窗不見了、min 縮到最小、cover 被蓋住、over 在最前面但被蓋住、away 不在最前面。"""
    if not _u.IsWindow(game):
        return "gone", ""
    if _u.IsIconic(game):
        return "min", ""
    front, over = _u.GetAncestor(_u.GetForegroundWindow(), 2), _over(game)
    most = max(over, key=over.get) if over else None
    if front == game:
        return ("over", _name(most)) if sum(over.values()) >= COVER else ("", "")
    if sum(over.values()) >= COVER:
        return "cover", _name(most)
    return "away", _name(front) if front else ""


def words(kind, who):
    """(發生什麼, 怎麼辦)"""
    return {"gone": ("看不到遊戲視窗", "先按 F12 停止，打開遊戲後再開始。"),
            "min": ("遊戲縮到最小了", "把遊戲叫回來，就會接著做。"),
            "cover": (f"遊戲被「{who}」擋住了" if who else "遊戲被別的視窗擋住了", "點一下遊戲，就會接著做。"),
            "over": (f"遊戲被「{who}」蓋住了" if who else "遊戲被別的視窗蓋住了", "請把它移開，不然會看不清楚遊戲畫面。"),
            "away": (f"現在用的是「{who}」，遊戲在等你" if who else "遊戲不在最前面", "點一下遊戲，就會接著做。")}[kind]


class Watch(QObject):
    """執行中每半秒看一次。tell(文字或 None, 是不是第一次)；wanted() 是現在需不需要看。"""

    def __init__(self, parent, wanted, tell, clock=time.monotonic):
        super().__init__(parent)
        self.wanted, self.tell, self.clock, self.game = wanted, tell, clock, None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.reset()

    def reset(self):
        self.since, self.told, self.seen, self.began = None, None, False, self.clock()

    def start(self):
        self.reset()
        if sp_notify.real():
            self.timer.start(500)

    def stop(self):
        self.timer.stop()
        self.clear()

    def clear(self):
        self.since = None
        if self.told:
            self.told = None
            self.tell(None, False)

    def see(self):
        if not self.game or not _u.IsWindow(self.game):
            try:
                self.game = sp_proc._game()
            except Exception:                           # 沒開，或看不出是哪一個
                return ("gone", "") if self.game else ("", "")
        return look(self.game)

    def tick(self):
        if not self.wanted():
            return self.clear()
        kind, who = self.see()
        now = self.clock()
        if not kind:
            self.seen = True
            return self.clear()
        if not self.seen and now - self.began < FIRST:
            return
        self.since = now if self.since is None else self.since
        if now - self.since >= WAIT and (say := words(kind, who)) != self.told:
            first, self.told = self.told is None, say
            self.tell(say, first)
