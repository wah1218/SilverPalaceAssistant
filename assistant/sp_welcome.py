"""DeepSeek 金鑰輸入框（好幾頁共用），以及第一次開啟時的導覽。"""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLineEdit, QScrollArea, QStackedWidget, QVBoxLayout, QWidget

import sp_guide
import sp_menu
import sp_motion
import sp_settings
import sp_shortcut
import sp_theme
from gui import row
from sp_motion import Card
from theme import Button, Segmented, Switch, label, px


class KeyEditor(QWidget):
    """金鑰輸入框＋顯示／隱藏＋儲存。save_button=False 時由外面決定何時儲存。"""

    def __init__(self, app, save_button=True):
        super().__init__()
        self.app = app
        self.key_box = QLineEdit(sp_settings.saved_key())
        self.key_box.setPlaceholderText("貼上你的 API Key")
        self.key_box.setAccessibleName("DeepSeek API Key")
        self.key_box.setFixedHeight(px(38))
        self.key_note = label("", "muted", True)
        self.show_key, self.save_key = Button("顯示", width=80), Button("儲存", width=80)
        self.show_key.clicked.connect(app.toggle_key)
        line = QHBoxLayout()
        line.setSpacing(px(8))
        line.addWidget(self.key_box, 1)
        line.addWidget(self.show_key)
        self.instant = save_button
        if save_button:
            line.addWidget(self.save_key)
            self.save_key.clicked.connect(self.store_key)
            self.key_box.returnPressed.connect(self.store_key)
        self.key_box.textChanged.connect(self.refresh)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(px(6))
        box.addWidget(label("DeepSeek API Key", "label"))
        box.addLayout(line)
        box.addWidget(self.key_note)
        self.refresh()

    def changed(self):
        text = self.key_box.text().strip()
        return bool(text) and text != sp_settings.saved_key()

    def refresh(self, *_):
        shown = self.app.cfg["key_shown"]
        self.key_box.setEchoMode(QLineEdit.EchoMode.Normal if shown else QLineEdit.EchoMode.Password)
        self.show_key.setText("隱藏" if shown else "顯示")
        self.save_key.setEnabled(self.changed())
        if sp_settings.env_key():
            note = "目前使用電腦環境變數裡的金鑰，這裡存的暫時用不到"
        elif not self.instant:
            note = "本機認不出畫面時的備援，可以先不填"
        elif self.changed():
            note = "還沒儲存，按「儲存」才會生效"
        else:
            note = "已設定，各功能共用這一把" if sp_settings.saved_key() else "還沒設定，沒有金鑰時不會使用 DeepSeek"
        self.key_note.setText(note)

    def store_key(self):
        """存金鑰。失敗時說明原因並回傳 False；說明裡不會有金鑰內容。"""
        try:
            sp_settings.save_key(self.key_box.text())
        except (ValueError, OSError) as e:
            self.key_note.setText(str(e) if isinstance(e, ValueError) else "金鑰存不進去，請確認檔案沒有被鎖住")
            return False
        self.app.key_saved()
        return True


GROUPS = (("建立分類", "按清單下方的「新增分類」，打好名稱按 Enter"), ("移動功能", "按功能右邊的「⋯」；要一次搬好幾個，就選「選取多個」"),
          ("改名或刪除", "按分類標題右邊的「⋯」；刪除時功能會留著"), ("折疊", "點一下分類標題就能收起或展開"))


class Overlay(QWidget):
    """蓋住整個視窗的深色底，中間放一張卡片。內容太高可以捲動。"""

    def __init__(self, app):
        super().__init__(app)
        self.app = app

    def put(self, card):
        card.setMaximumWidth(px(600))
        inside, area = QWidget(), QScrollArea()
        middle = QVBoxLayout(inside)
        middle.addStretch(1)
        line = QHBoxLayout()
        line.addStretch(1)
        line.addWidget(card, 20)
        line.addStretch(1)
        middle.addLayout(line)
        middle.addStretch(1)
        area.setWidget(inside)
        area.setWidgetResizable(True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(area)
        self.setGeometry(self.app.rect())
        sp_motion.soften(self)
        sp_menu.text_menus(self)
        sp_motion.Glide(area)

    def paintEvent(self, _):
        QPainter(self).fillRect(self.rect(), QColor(0, 0, 0, 110))


class Page(QWidget):
    """導覽的一頁：標題、說明、示範動畫，下面可以再放別的。"""

    def __init__(self, title, words, stage=None, *more):
        super().__init__()
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(px(14))
        box.addWidget(label(title, "state"))
        box.addWidget(label(words, wrap=True))
        for w in ((stage,) if stage else ()) + more:
            box.addWidget(w) if isinstance(w, QWidget) else box.addLayout(w)
        box.addStretch(1)


class Welcome(Overlay):
    """第一次開啟時的導覽：幾頁示範動畫，最後設定幾件事。「完成」才照選的去做；「跳過」不動桌面和金鑰。

    看過的記在總介面設定：welcomed（整套導覽）、groups_seen（自由分類）、hold_seen（動滑鼠先暫停）。看過 welcomed 的人只會看到還沒看過的那幾頁。
    whole=True：從「介面設定」重看，全部都有。以後要介紹新功能就再加一頁和一個旗標。
    """

    def __init__(self, app, whole=False):
        super().__init__(app)
        self.first = whole or not app.cfg["welcomed"]        # False = 只補看新的，不碰桌面和金鑰
        self.theme = app.cfg["theme"]
        pages = []
        if self.first:
            pages += [Page("歡迎，先看怎麼用", "左邊選功能，右邊就是它的設定。一次只會執行一個。", sp_guide.Pick()),
                      Page("設定好，按「開始」", "先把遊戲開著再按。按下後大約等 10 秒才會開始動，這段時間先不要碰滑鼠。", sp_guide.Begin()),
                      Page("想一次跑完，用「一鍵自動化」", "照順序跑咖啡工坊、紅藤秘弈、每日領獎，不想做的可以單獨關掉。會通知你的時候，第一次開始前會列出來，每一種都能關。",
                           sp_guide.Chain()),
                      Page("不放心，就先模擬", "模擬時只說明會做什麼。關掉模擬，才會真的操作遊戲。", sp_guide.Try()),
                      Page("想停就按 F12", "也可以按右上角的「停止」。跑完或卡住時，螢幕右下角會提醒你，點一下就回到這裡。提示過一會會自己收起，每次的結果都在左下角的「日誌」。", sp_guide.Stop())]
        if self.first or not app.cfg["hold_seen"]:
            pages.append(Page("要用滑鼠，直接動就好", "執行中你動了滑鼠或鍵盤，它會先停手讓給你。停手 10 秒後，重新看一次畫面再接著做。秒數和開關都在「介面設定」。", sp_guide.Yield()))
        tips = QGridLayout()
        tips.setHorizontalSpacing(px(24))
        tips.setVerticalSpacing(px(8))
        for i, (title, how) in enumerate(GROUPS):
            tips.addLayout(row(title, how), i // 2, i % 2, Qt.AlignmentFlag.AlignTop)
            tips.setColumnStretch(i % 2, 1)
        if self.first or not app.cfg["groups_seen"]:
            pages.append(Page("左邊的功能可以自己分類", "常用的放一起，用不到的收起來。", sp_guide.Sort(), tips))
        if self.first:
            pages.append(self.setup())
        self.pages, self.at = QStackedWidget(), 0
        for p in pages:
            self.pages.addWidget(p)
        self.note = label("", "muted", True)
        self.note.hide()
        self.skip, self.back, self.ok = Button("跳過", width=90), Button("上一步", width=100), Button("", True, 110)
        self.steps = sp_guide.Steps(len(pages))
        sp_motion.shown(self.steps, len(pages) > 1)
        sp_motion.shown(self.skip, self.first)
        self.skip.clicked.connect(app.end_welcome)
        self.back.clicked.connect(lambda: self.turn(self.at - 1))
        self.ok.clicked.connect(self.next)
        QShortcut(QKeySequence("Escape"), self, app.end_welcome)
        buttons = QHBoxLayout()
        buttons.setSpacing(px(10))
        buttons.addWidget(self.skip)
        buttons.addStretch(1)
        buttons.addWidget(self.steps)
        buttons.addStretch(1)
        buttons.addWidget(self.back)
        buttons.addWidget(self.ok)
        self.show_page(0)
        self.put(Card(self.pages, self.note, buttons, spacing=16))

    def setup(self):
        """最後一頁：只放一開始用得到的，全部可以不改。"""
        self.shortcut = Switch(sp_shortcut.exists(), "新增桌面圖示")
        self.look = Segmented(sp_theme.NAMES, sp_theme.index(self.app.cfg["theme"]))
        self.look.changed.connect(self.app.change_theme)
        self.key = KeyEditor(self.app, save_button=False)
        rows = QVBoxLayout()
        rows.setSpacing(px(18))
        rows.addLayout(row("新增桌面圖示", "下次在桌面雙擊就能開啟", self.shortcut))
        rows.addLayout(row("外觀", "選了馬上會變", self.look))
        rows.addWidget(self.key)
        return Page("最後，設定幾件事", "都可以先不改，之後在左下角的「介面設定」隨時能調。", None, rows)

    def last(self):
        return self.at == self.pages.count() - 1

    def show_page(self, n):
        self.at = n
        self.pages.setCurrentIndex(n)
        self.steps.go(n)
        sp_motion.shown(self.back, n > 0)
        self.ok.setText("下一步" if not self.last() else "完成" if self.first else "知道了")
        self.note.hide()

    def turn(self, n):
        sp_motion.crossfade(self.pages, lambda: self.show_page(n))
        self.ok.setFocus()

    def next(self):
        self.finish() if self.last() else self.turn(self.at + 1)

    def showEvent(self, e):
        super().showEvent(e)
        self.ok.setFocus()

    def finish(self):
        """都成功才關掉導覽；有問題就留著說明原因，可以改或跳過。"""
        if not self.first:
            return self.app.end_welcome()
        if self.key.changed() and not self.key.store_key():
            return
        try:
            sp_shortcut.create() if self.shortcut.isChecked() else sp_shortcut.remove() if sp_shortcut.exists() else None
        except sp_shortcut.ShortcutError as e:
            self.note.setText(f"{e}。可以關掉這個選項再按完成")
            sp_motion.crossfade(self.app, self.note.show)
            return
        self.app.end_welcome()
