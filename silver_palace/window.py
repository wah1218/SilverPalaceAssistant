"""視窗尋找與客戶區截圖（ctypes + mss）。只截遊戲視窗在前景且未最小化時的畫面。"""
import ctypes
import os
import threading
from ctypes import wintypes

import numpy as np

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

_H, _B, _D = wintypes.HWND, wintypes.BOOL, wintypes.DWORD
WNDENUMPROC = ctypes.WINFUNCTYPE(_B, _H, wintypes.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.IsWindowVisible.argtypes = [_H]
user32.IsWindow.argtypes = [_H]
user32.IsIconic.argtypes = [_H]
user32.GetWindowTextLengthW.argtypes = [_H]
user32.GetWindowTextW.argtypes = [_H, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [_H, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [_H, ctypes.POINTER(_D)]
user32.GetClientRect.argtypes = [_H, ctypes.POINTER(wintypes.RECT)]
user32.ClientToScreen.argtypes = [_H, ctypes.POINTER(wintypes.POINT)]
user32.GetForegroundWindow.restype = _H
user32.GetAncestor.argtypes = [_H, wintypes.UINT]
user32.GetAncestor.restype = _H
kernel32.GetConsoleWindow.restype = _H
kernel32.OpenProcess.argtypes = [_D, _B, _D]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, _D, wintypes.LPWSTR, ctypes.POINTER(_D)]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

EXCLUDED_CLASSES = {"CabinetWClass"}  # 檔案總管（資料夾名稱同遊戲名會誤認）


class WindowError(Exception):
    pass


def enable_dpi_awareness():
    """設為 per-monitor-v2 DPI aware，座標才會是實體像素。"""
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass


def _exe_name(pid):
    h = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = _D(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value)
        return ""
    finally:
        kernel32.CloseHandle(h)


def list_windows():
    """列出所有可見、有標題的頂層視窗。"""
    out = []

    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            if n > 0:
                t = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, t, n + 1)
                c = ctypes.create_unicode_buffer(256)
                user32.GetClassNameW(hwnd, c, 256)
                pid = _D()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                out.append({"hwnd": hwnd, "title": t.value, "cls": c.value,
                            "pid": pid.value, "exe": _exe_name(pid.value)})
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return out


def match_windows(windows, title, match="exact", process="", own_console=None, own_pid=None):
    """從視窗清單篩出符合條件者（純函式，方便測試）。"""
    res = []
    for w in windows:
        if w["cls"] in EXCLUDED_CLASSES or w["hwnd"] == own_console or w["pid"] == own_pid:
            continue
        ok = w["title"] == title if match == "exact" else title.lower() in w["title"].lower()
        if ok and (not process or w["exe"].lower() == process.lower()):
            res.append(w)
    return res


def find_window(title, match="exact", process=""):
    found = match_windows(list_windows(), title, match, process, kernel32.GetConsoleWindow(), os.getpid())
    if not found:
        raise WindowError(f"找不到視窗（標題 {title!r}，比對 {match}，程序 {process or '不限'}）。可用 --list-windows 查看。")
    if len(found) > 1:
        lines = "\n".join(f"  {w['title']!r} | {w['exe']} | {w['cls']}" for w in found)
        raise WindowError(f"符合的視窗不只一個，請在 config.yaml 加上 window_process 或改用更精確的標題：\n{lines}")
    return found[0]


def _primary_size():
    return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


class GameWindow:
    def __init__(self, title, match="exact", process=""):
        self.title, self.match, self.process = title, match, process
        self.hwnd = None
        self._tl = threading.local()   # mss 實例每個執行緒各一個（主迴圈與反射層各自重用自己的，不跨執行緒共用）

    def locate(self):
        self.hwnd = find_window(self.title, self.match, self.process)["hwnd"]
        return self

    def ready(self):
        """(可截圖/可操作, 訊息)。視窗必須存在、未最小化、在前景。"""
        if not self.hwnd or not user32.IsWindow(self.hwnd):
            try:
                self.locate()
            except WindowError as e:
                return False, f"等待遊戲視窗：{str(e).splitlines()[0]}"
        if user32.IsIconic(self.hwnd):
            return False, "遊戲視窗已最小化，請還原並切到前景（不截圖、不送出輸入）"
        if user32.GetAncestor(user32.GetForegroundWindow(), 2) != self.hwnd:
            return False, "遊戲視窗不在前景，請切回遊戲（不截圖、不送出輸入）"
        if self.client_rect()[2] <= 0:
            return False, "遊戲視窗客戶區大小為 0"
        return True, ""

    def client_rect(self):
        """每次重新取得客戶區：(left, top, width, height)，螢幕實體像素。"""
        r = wintypes.RECT()
        user32.GetClientRect(self.hwnd, ctypes.byref(r))
        p = wintypes.POINT(0, 0)
        user32.ClientToScreen(self.hwnd, ctypes.byref(p))
        return p.x, p.y, r.right - r.left, r.bottom - r.top

    def point_on_primary(self, x, y):
        w, h = _primary_size()
        return 0 <= x < w and 0 <= y < h

    def grab(self):
        import mss
        left, top, w, h = self.client_rect()
        sct = getattr(self._tl, "sct", None)
        if sct is None:
            sct = self._tl.sct = mss.MSS()   # mss.mss 自 10.2.0 起已棄用；這個執行緒內重用同一實例
        try:
            shot = sct.grab({"left": left, "top": top, "width": w, "height": h})
        except Exception:   # 實例可能壞了（顯示設定改變等）：丟掉，下次重建
            self._tl.sct = None
            try:
                sct.close()
            except Exception:
                pass
            raise
        return np.array(shot, dtype=np.uint8)[:, :, :3].copy()  # BGRA -> BGR
