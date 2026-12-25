"""日誌：每一次執行的結果，最新的在最上面。只存在這台電腦，不會放進更新包。"""
import json
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractButton, QHBoxLayout, QVBoxLayout, QWidget

import sp_help
import sp_motion
import sp_report
import sp_settings
import theme
from sp_motion import Card
from sp_page import Page, head
from theme import Button, KeyFocus, label, px

FILE = sp_settings.HERE / "diary.json"
KEEP = 200                      # 最多留幾筆
SHOW = 20                       # 一次列出幾筆


def load():
    """[{"time", "key", "title", "what", "text", "items": [[名稱, 結果, 原因], …]}, …]，最新的在前面。壞掉的跳過。"""
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    good = lambda e: isinstance(e, dict) and all(isinstance(e.get(k), str) for k in ("time", "key", "title", "what", "text")) and isinstance(e.get("items"), list)
    out = [e for e in data if good(e)] if isinstance(data, list) else []
    for e in out:
        e["items"] = [x for x in e["items"] if isinstance(x, list) and len(x) == 3 and all(isinstance(t, str) for t in x)]
    return out[:KEEP]


def save(entries):
    sp_settings.write(FILE, json.dumps(entries[:KEEP], ensure_ascii=False, indent=1))


def add(f, what, text, items=()):
    """記一筆。金鑰、UID、信箱、電腦名稱和個人路徑都會先拿掉。"""
    clean = sp_report.scrub
    save([{"time": f"{datetime.now():%Y-%m-%d %H:%M}", "key": f.key, "title": f.title, "what": what, "text": clean(text),
           "items": [[clean(str(x)) for x in i] for i in items]}] + load())


class Entry(KeyFocus, QAbstractButton):
    """一筆結果，點一下到那個功能。"""

    def __init__(self, e, go):
        super().__init__()
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(f"{e['time']} {e['title']} {e['what']}　點一下到這個功能")
        self.clicked.connect(lambda: go(e["key"]))
        top = QHBoxLayout()
        top.setSpacing(px(10))
        top.addWidget(label(e["title"], "section"))
        top.addWidget(label(e["what"], "label"))
        top.addStretch(1)
        top.addWidget(label(e["time"], "muted"))
        box = QVBoxLayout(self)
        box.setContentsMargins(px(12), px(10), px(12), px(10))
        box.setSpacing(px(4))
        box.addLayout(top)
        lines = [f"{n}：{s}" + (f"（{why}）" if why else "") for n, s, why in e["items"]]
        for text in ([e["text"]] if e["text"] and not lines else []) + lines:
            box.addWidget(label(text, "muted", True))
        for w in self.findChildren(QWidget):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            w.setTextFormat(Qt.TextFormat.PlainText)

    def sizeHint(self):
        return self.layout().sizeHint()

    def paintEvent(self, _):
        if self.underMouse() or self.ring:
            theme.well(theme.painter(self), theme.area(self), theme.R_WELL)


class Diary:
    """左邊清單下方的「日誌」頁。"""
    key, title, icon = "diary", "日誌", "\uE81C"

    def __init__(self, app):
        self.app, self.area, self.count = app, None, SHOW

    def reload(self):
        return False

    def build(self):
        self.clear = Button("清空")
        self.clear.setAccessibleName("清空日誌")
        self.clear.clicked.connect(self.ask_clear)
        self.area = Page(head(self.title, f"每次跑完的結果都記在這裡，點一筆就到那個功能。只存在這台電腦，最多留 {KEEP} 筆", self.clear))
        self.list = None
        self.first = sp_help.first_card(self.app, self.key)
        if self.first:
            self.area.box.addWidget(self.first)
        self.area.box.addStretch(1)
        return self.area

    def fill(self):
        """打開這一頁，或有新的一筆時才列出來，平常不佔時間。"""
        entries, old = load(), self.list
        rows = [Entry(e, self.app.go_to) for e in entries[:self.count]]
        if len(entries) > self.count:
            more = Button(f"再看 {min(SHOW, len(entries) - self.count)} 筆")
            more.clicked.connect(self.more)
            line = QHBoxLayout()
            line.addStretch(1)
            line.addWidget(more)
            line.addStretch(1)
            rows.append(line)
        self.clear.setEnabled(bool(entries))
        self.list = Card(*(rows or [label("還沒有紀錄。跑完任何一個功能，結果就會出現在這裡。", "muted", True)]), spacing=4)
        if old:
            old.hide()
            self.area.box.removeWidget(old)
            old.deleteLater()
        self.area.box.insertWidget(int(self.first is not None), self.list)
        sp_motion.soften(self.list)

    def more(self):
        self.count += SHOW
        sp_motion.crossfade(self.area, self.fill)

    def ask_clear(self):
        up = self.app.updater
        if up.sheet:
            return

        def go():
            up.close()
            save([])
            self.count = SHOW
            self.fill()
        up.show(label("清空日誌？", "state"), label("會刪掉這裡列出的所有結果，不能復原。各功能的紀錄資料夾不受影響。", "muted", True),
                buttons=(up.button("清空", go), up.button("取消", up.close, True)), esc=1)