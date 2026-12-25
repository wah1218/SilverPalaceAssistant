"""桌面捷徑。有沒有捷徑一律以桌面上實際的檔案為準，不另外記；只會刪除指向這個程式的那一個。"""
import os
from pathlib import Path

from PySide6.QtCore import QFile, QStandardPaths

import sp_settings

NAME = "Silver Palace Assistant.lnk"
EXE = sp_settings.HERE / "Silver Palace Assistant.exe"


class ShortcutError(Exception):
    pass


def link():
    folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DesktopLocation)
    if not folder:
        raise ShortcutError("找不到桌面的位置")
    return Path(folder) / NAME


def _ours(path):
    target = QFile.symLinkTarget(str(path))
    return bool(target) and os.path.normcase(os.path.abspath(target)) == os.path.normcase(os.path.abspath(EXE))


def exists():
    try:
        path = link()
    except ShortcutError:
        return False
    return path.is_file() and _ours(path)


def create():
    path = link()
    if path.exists():
        if _ours(path):
            return
        raise ShortcutError("桌面上已經有同名但指向別處的捷徑，沒有更動它")
    if not EXE.exists():
        raise ShortcutError("找不到 Silver Palace Assistant.exe，沒有建立捷徑")
    if not QFile.link(str(EXE), str(path)) or not exists():
        raise ShortcutError("捷徑建立失敗")


def remove():
    path = link()
    if not path.exists():
        return
    if not _ours(path):
        raise ShortcutError("桌面上的同名捷徑不是這個程式建的，沒有刪除")
    try:
        path.unlink()
    except OSError as e:
        raise ShortcutError("捷徑刪除失敗，請確認檔案沒有被鎖住") from e
