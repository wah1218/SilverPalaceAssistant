"""總介面進入點。平常由 Silver Palace Assistant.exe 開啟。"""
import ctypes
import sys
from ctypes import wintypes

import sp_update

if __name__ == "__main__" and "--check" not in sys.argv:
    if "--after" in sys.argv:
        sp_update.wait_for(sys.argv[sys.argv.index("--after") + 1])      # 剛更新完：等舊的那個關掉
    try:
        sp_update.recover()                            # 上次更新到一半斷掉：先還原，再載入其他檔案
    except Exception as e:
        ctypes.windll.user32.MessageBoxW(None, f"上次更新沒有完成，還原時出了問題：\n{e}", "Silver Palace Assistant", 0x10)

import sp_proc  # noqa: E402
import sp_settings  # noqa: E402

ERROR_ALREADY_EXISTS = 183


def already_open(title):
    """已經開著就把它叫到最前面，不開第二個。"""
    k, u = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("user32")
    k.CreateMutexW(None, False, "SilverPalaceAssistant")
    if ctypes.get_last_error() != ERROR_ALREADY_EXISTS:
        return False
    u.FindWindowW.argtypes, u.FindWindowW.restype = [wintypes.LPCWSTR, wintypes.LPCWSTR], wintypes.HWND
    u.IsIconic.argtypes = u.SetForegroundWindow.argtypes = [wintypes.HWND]
    u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    if h := u.FindWindowW(None, title):
        if u.IsIconic(h):
            u.ShowWindow(h, 9)
        u.SetForegroundWindow(h)
    return True


def main():
    sp_proc.setup_env()
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SilverPalace.Assistant")      # 工作列顯示自己的圖示
    import game
    game.enable_dpi_awareness()
    from gui import make_app
    app = make_app()
    from PySide6.QtGui import QIcon
    app.setWindowIcon(QIcon(str(sp_settings.HERE / "icon.ico")))
    import sp_report
    sys.excepthook = sp_report.trace
    from sp_window import TITLE, Window
    if already_open(TITLE):
        return 0
    w = Window(sp_settings.load())
    w.showMaximized() if w.cfg["maximized"] else w.show()
    w.raise_()
    w.activateWindow()
    return app.exec()


def check():
    """更新後的試開：把整個畫面建一次就結束。不存設定、不檢查捷徑以外的東西、不執行功能。"""
    sp_proc.setup_env()
    from gui import make_app
    app = make_app()
    from sp_window import Window
    w = Window(sp_settings.load(), hotkey=False)
    app.processEvents()
    return 0 if w.pages and w.body else 1


def crash(text):
    """開不起來時跳出原因，不會按了沒反應。"""
    log = sp_settings.ROOT / ".cache" / "assistant_error.txt"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(text, encoding="utf-8")
    ctypes.windll.user32.MessageBoxW(None, text[-1200:], "Silver Palace Assistant 發生錯誤", 0x10)


if __name__ == "__main__":
    if "--check" in sys.argv:
        import os
        import traceback
        try:
            code = check()
        except Exception:
            traceback.print_exc()
            code = 1
        sys.stderr and sys.stderr.flush()
        os._exit(code)                                  # 不走關視窗的流程，才不會存設定
    try:
        code = main()
    except Exception:
        import traceback
        crash(traceback.format_exc())
        code = 1
    sys.exit(code)
