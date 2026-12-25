"""啟動、停止執行功能的程序，並檢查有沒有別的舊視窗開著。"""
import ctypes
import json
import os
import sys
import time
from ctypes import wintypes
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal

import sp_settings

KILL_AFTER = 12000              # 按停止後最多等多久（毫秒）；平常不到一秒就會停
OLD_WINDOWS = {"白銀之城 咖啡工坊": "咖啡工坊", "白銀之城 每日領獎": "每日領獎"}

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_user32.FindWindowW.argtypes, _user32.FindWindowW.restype = [wintypes.LPCWSTR, wintypes.LPCWSTR], wintypes.HWND
_kernel32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.OpenMutexW.restype = wintypes.HANDLE
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]


def conflict():
    """舊的獨立視窗開著時，兩邊會搶滑鼠鍵盤。回傳要給使用者看的話，沒有就是空字串。"""
    for title, name in OLD_WINDOWS.items():
        if _user32.FindWindowW(None, title):
            return f"舊的「{name}」視窗還開著，請先把它關掉"
    h = _kernel32.OpenMutexW(0x00100000, False, "SilverPalaceDodgeAssist")
    if h or ctypes.get_last_error() == 5:
        if h:
            _kernel32.CloseHandle(h)
        return "舊的輔助閃避（黑色視窗）還開著，請先把它關掉"
    return ""


def _game():
    import threading
    import game
    import settings
    g = game.Game(settings.load(), threading.Event())
    g.locate()
    return g.hwnd


def game_state():
    """按開始之前先看遊戲：none 還沒開、min 縮到最小、空字串 = 沒有問題（或看不出來，交給各功能自己說）。"""
    try:
        return "min" if _user32.IsIconic(wintypes.HWND(_game())) else ""
    except Exception as e:                              # 看不出來不能擋住開始
        return "none" if "找不到遊戲視窗" in str(e) else ""


def wake_game():
    """把縮到最小的遊戲叫回來。"""
    try:
        _user32.ShowWindowAsync(wintypes.HWND(_game()), 9)
    except Exception:
        pass


def hand_alive():
    """紅藤那個有系統管理員權限的操作程式還在不在（每半秒寫一次時間）。"""
    try:
        alive = json.loads((sp_settings.ROOT / "scarlet" / "run" / "hand.json").read_text(encoding="utf-8"))["alive"]
        return "紅藤秘弈的操作程式還開著，請按 F12 關掉它" if 0 <= time.time() - alive < 15 else ""
    except (OSError, ValueError, KeyError, TypeError):
        return ""


def python():
    """沒有主控台的 Python，才不會跳出黑色視窗。"""
    exe = Path(sys.executable).with_name("pythonw.exe")
    return str(exe if exe.exists() else sys.executable)


class Job(QObject):
    """正在跑的那一個功能。message(種類, 內容)；結束時一定會送一次 done。"""
    message = Signal(str, object)

    def __init__(self, parent=None, command=None):
        super().__init__(parent)
        self.command = command or (lambda name: [python(), str(sp_settings.HERE / "sp_runner.py"), name])
        self.proc, self.name = None, None
        self.killer = QTimer(self)
        self.killer.setSingleShot(True)
        self.killer.timeout.connect(self.kill)

    def running(self):
        return self.proc is not None

    def start(self, name, request):
        if self.proc:
            raise RuntimeError("已經有功能在執行")
        self.name, self.finished_ok, self.errors = name, False, ""
        p = self.proc = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        for k, v in (("PYTHONUTF8", "1"), ("PYTHONDONTWRITEBYTECODE", "1")):
            env.insert(k, v)
        p.setProcessEnvironment(env)
        p.setWorkingDirectory(str(sp_settings.HERE))
        p.readyReadStandardOutput.connect(self._read)
        p.readyReadStandardError.connect(self._read_error)
        p.finished.connect(self._finished)
        p.errorOccurred.connect(self._failed)
        program, *args = self.command(name)
        p.start(program, args)
        p.write((json.dumps(request, ensure_ascii=False) + "\n").encode("utf-8"))
        _user32.AllowSetForegroundWindow(wintypes.DWORD(0xFFFFFFFF))      # 讓它能把遊戲切到最前面

    def stop(self):
        if self.proc and not self.killer.isActive():
            self.proc.write(b"stop\n")
            self.killer.start(KILL_AFTER)

    def skip(self):
        """請它做到能安全離開的地方就結束（一鍵自動化的「跳過這項」）。"""
        if self.proc:
            self.proc.write(b"skip\n")

    def go(self):
        """使用者按了「現在繼續」：不用等他停手滿幾秒。"""
        if self.proc:
            self.proc.write(b"go\n")

    def kill(self):
        if self.proc:
            self.finished_ok = True                       # 是我們自己結束的，不用再說意外
            self.message.emit("log", "停止等太久，已強制結束")
            self.message.emit("notice", "停止等太久，已強制結束。如果滑鼠或按鍵像是按住，再按一下就會放開")
            self.message.emit("end", {"how": "tell", "why": "停止等太久，已強制結束。如果滑鼠或按鍵像是按住，再按一下就會放開"})
            self.proc.kill()

    def shutdown(self, ms=5000):
        """關介面時：先好好停，等不到才強制結束。"""
        if (p := self.proc) is None:
            return
        self.stop()
        if not p.waitForFinished(ms):
            p.kill()
            p.waitForFinished(2000)

    def _read(self):
        while self.proc and self.proc.canReadLine():
            line = bytes(self.proc.readLine()).decode("utf-8", "replace").strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
                kind, data = msg["k"], msg.get("d")
            except (ValueError, KeyError, TypeError):
                kind, data = "log", line
            if kind == "done":
                self.finished_ok = True                   # 等程序真的結束才通知，才不會馬上又開一個
            else:
                self.message.emit(kind, data)

    def _read_error(self):
        if self.proc:
            text = bytes(self.proc.readAllStandardError()).decode("utf-8", "replace")
            self.errors = (self.errors + text)[-4000:]

    def _failed(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.errors = f"開不起來：{self.proc.errorString()}"
            self._end()

    def _finished(self, *_):
        self._read()
        self._read_error()
        self._end()

    def _end(self):
        p, self.proc = self.proc, None
        if p is None:
            return
        self.killer.stop()
        if not self.finished_ok:
            if self.errors.strip():
                self.message.emit("log", self.errors.strip())
            self.message.emit("notice", "執行到一半意外結束了，內容在下面的紀錄")
            self.message.emit("end", {"how": "trouble", "why": "執行到一半意外結束了"})
        p.deleteLater()
        self.message.emit("done", None)


def setup_env():
    """暫存放在專案資料夾裡，不寫到外面。"""
    tmp = sp_settings.ROOT / ".cache" / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    os.environ.update(TMP=str(tmp), TEMP=str(tmp), PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", QT_DISABLE_SHADER_DISK_CACHE="1")
    sys.dont_write_bytecode = True
