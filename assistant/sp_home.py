"""一鍵自動化的兩項之間：確認遊戲回到大世界。由 sp_runner 在另一個程序裡執行。

怎麼認、怎麼退都用每日領獎原本的程式：只在認得的頁面按 Esc，危險畫面和認不得的畫面都不按。
離開咖啡工坊之後是載入畫面（實機看過），會等它跑完。
"""
import ctypes
import time
from ctypes import wintypes

import daily_flow
from game import GameError

AWAY = 180                      # 遊戲不在最前面時，最多等幾秒
STILL = 3                       # 連續幾張都是大世界才算（載入完、選單關閉的瞬間會閃過）
SW_RESTORE = 9

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.IsIconic.argtypes = _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
_user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]


class Home(daily_flow.Runner):
    def look(self):
        """和每日一樣等遊戲在前景，但不會無限等下去：人不在的時候要停下來通知。"""
        end, told = time.monotonic() + AWAY, False
        while not self.game.ready():
            if not told:
                told = True
                self.status("等遊戲回到最前面")
            if time.monotonic() > end:
                raise daily_flow.FlowStop("遊戲一直不在最前面，沒有接著做")
            self.game.sleep(0.3)
        return super().look()

    def still(self):
        """連續幾張都是大世界。"""
        for _ in range(STILL):
            if not self.normal(self.look(), "world"):
                return False
            self.game.sleep(0.4)
        return True

    def arrive(self, esc):
        """回到大世界才返回。esc=False 只看不按。"""
        end = time.monotonic() + self.T["unknown_screen"]
        while True:
            if esc:
                try:
                    self.go_home()
                except daily_flow.ItemFailed as e:
                    raise daily_flow.FlowStop(str(e)) from e
            if self.still():
                return
            if time.monotonic() > end:
                raise daily_flow.FlowStop("沒有回到大世界，沒有按任何鍵" if not esc else "一直沒有穩定停在大世界")
            self.nap()


def bring(game, restore):
    """把遊戲切到最前面；縮到最小時，使用者准許才叫回來。"""
    game.locate()
    if _user32.IsIconic(game.hwnd):
        if not restore:
            raise GameError("遊戲視窗縮到最小了，請先打開它")
        _user32.ShowWindow(game.hwnd, SW_RESTORE)
    _user32.SetForegroundWindow(game.hwnd)


def run(req, stop, emit, gate=None):
    """req：esc 能不能按 Esc 退回；restore 能不能叫回縮小的視窗；wait 認不得的畫面（載入中）最多等幾秒。"""
    import daily_game
    import daily_settings
    from daily_vision import Eyes
    cfg = daily_settings.load()
    cfg["timeout"]["unknown_screen"] = req["wait"]
    eyes = Eyes(cfg["match"])
    game = daily_game.DailyGame(cfg, stop, eyes)
    bring(game, req["restore"])
    emit("status", "確認回到大世界")
    h = Home(cfg, game, eyes, None, lambda m: emit("log", m), emit)
    if gate and gate.seconds:
        import sp_resume
        sp_resume.home(gate, lambda: h.arrive(req["esc"]))
    else:
        h.arrive(req["esc"])
    emit("log", "已在大世界")
