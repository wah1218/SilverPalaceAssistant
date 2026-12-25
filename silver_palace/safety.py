"""緊急停止：F12 監看、Ctrl+C 處理、釋放按鍵回呼、看門狗強制結束。"""
import ctypes
import os
import threading
from ctypes import wintypes

from .config import say, start_writer

VK_F12 = 0x7B
CTRL_EVENTS = (0, 1, 2)  # CTRL_C / CTRL_BREAK / CTRL_CLOSE


def hard_exit(code):
    """立刻終止行程（os._exit 不做任何清理，stdout 管線卡住也能結束）。"""
    os._exit(code)


def default_key_reader():
    """回傳 GetAsyncKeyState(F12) 的原始值。"""
    return ctypes.windll.user32.GetAsyncKeyState(VK_F12)


class StopController:
    def __init__(self, key_reader=None, poll_sec=0.01, grace_sec=0.5, exit_fn=None):
        self._reader = key_reader or default_key_reader
        self._poll = poll_sec
        self._grace = grace_sec
        self._exit = exit_fn or hard_exit
        self._event = threading.Event()
        self._quit = threading.Event()  # 正常結束時讓監看執行緒退出（不算停止）
        self._gate = threading.Lock()
        self._triggered = False
        self._wd_started = False
        self._ctrl_cb = None  # 保留 ctypes callback 參照，否則會被回收而當機
        self.reason = ""

    # --- 對外介面 ---
    def start(self):
        start_writer()  # 所有執行緒都在啟動時就建好：觸發當下才建執行緒，可能卡在主執行緒載入 DLL 持有的 loader lock
        self._ensure_watchdog()
        threading.Thread(target=self._watch, daemon=True, name="f12-watch").start()

    def _ensure_watchdog(self):
        with self._gate:
            if self._wd_started:
                return
            self._wd_started = True
        threading.Thread(target=self._watchdog, daemon=True, name="stop-watchdog").start()

    def install_ctrl_handler(self):
        """用 SetConsoleCtrlHandler 接 Ctrl+C／Ctrl+Break／關閉視窗；主執行緒卡在 API 時也有效。"""
        try:
            proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)
            self._ctrl_cb = proto(self.handle_ctrl)
            return bool(ctypes.windll.kernel32.SetConsoleCtrlHandler(self._ctrl_cb, True))
        except Exception:
            return False

    def remove_ctrl_handler(self):
        if self._ctrl_cb is not None:
            try:
                ctypes.windll.kernel32.SetConsoleCtrlHandler(self._ctrl_cb, False)
            except Exception:
                pass

    def handle_ctrl(self, ctrl_type):
        if ctrl_type in CTRL_EVENTS:
            self.trigger("Ctrl+C" if ctrl_type == 0 else f"主控台事件 {ctrl_type}")
        return ctrl_type in (0, 1)  # True＝已處理，不再由系統預設行為終止；看門狗保證結束

    def register_release(self, callback):
        """登記停止時要呼叫的釋放回呼；每個回呼各有一條事先建好的執行緒，一個卡住不影響其他。"""
        def run():
            self._event.wait()
            try:
                callback()
            except Exception:
                pass
        threading.Thread(target=run, daemon=True, name="stop-release-cb").start()

    def is_set(self):
        return self._event.is_set()

    def wait(self, sec):
        """可被停止中斷的等待；回傳 True 表示已停止。全程式用它取代 time.sleep。"""
        return self._event.wait(sec)

    def close(self):
        self._quit.set()

    def trigger(self, reason):
        with self._gate:
            if self._triggered:
                return
            self._triggered = True
            self.reason = reason
        self._ensure_watchdog()  # 未呼叫 start() 時的後備
        self._event.set()
        say(f"[停止] {reason}")  # 非阻塞（背景寫出）

    # --- 內部 ---
    def _watch(self):
        try:
            if self._reader() & 0x8000:  # 啟動時先讀一次：最低位元只代表「曾按過」，丟棄；目前正按著才立即停
                self.trigger("F12")
                return
            while not self._event.is_set() and not self._quit.is_set():
                if self._reader() & 0x8001:
                    self.trigger("F12")
                    return
                self._quit.wait(self._poll)
        except BaseException as e:  # 監看失效就不能保證能停，視為停止
            self.trigger(f"F12 監看執行緒失敗：{e!r}")

    def _watchdog(self):
        self._event.wait()
        threading.Event().wait(self._grace)
        self._exit(130)  # 前面不放任何 print／log，避免被 stdout 卡住
