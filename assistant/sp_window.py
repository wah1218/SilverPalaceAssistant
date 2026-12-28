"""總介面視窗：左邊選功能，右邊是那個功能的設定、開關與執行狀況。"""
import copy
import math
import re
import threading
import time
from datetime import datetime

from gui import SCALES, row
from PySide6.QtCore import QRect, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QHBoxLayout, QStackedWidget, QVBoxLayout, QWidget

import sp_chain
import sp_help
import sp_motion
import sp_block
import sp_card
import sp_notify
import sp_proc
import sp_report
import sp_settings
import sp_shortcut
import sp_theme
import sp_update
import theme
from features import COMING, READY
from features.base import CannotStart, open_reports
from sp_diary import Diary, add as add_diary
from sp_groups import Sidebar
from sp_menu import text_menus
from sp_page import Page, head
from sp_result import LastResult
from sp_updater import Updater
from sp_welcome import KeyEditor, Welcome
from sp_motion import Card
from theme import Button, Dot, Number, Segmented, Switch, label, px

TITLE = "Silver Palace Assistant"
VK_F12 = 0x7B
SCALE_MIN, SCALE_MAX = sp_settings.SCALE_MIN, sp_settings.SCALE_MAX
BASE = (1080, 860)                              # 100% 時的視窗大小
TICK = 500                                      # 結果字多久算一次時間（毫秒）
LOW = "遊戲視窗縮到最小了，開始時會先叫回來。"
COOLDOWN = 5                                    # 桌面捷徑開關每次改完要等幾秒


class Settings:
    """最下面的「介面設定」頁：外觀與大小。"""
    key, title, icon = "settings", "介面設定", "\uE713"

    def __init__(self, app):
        self.app, self.ready_at, self.failed = app, 0.0, ""
        self.timer = QTimer(app)
        self.timer.timeout.connect(self.tick)

    def build(self):
        area = Page(head(self.title, "所有設定都會自動存檔，下次打開和關閉前一樣"))
        a, cfg, box = self.app, self.app.cfg, area.box
        look = self.look = Segmented(sp_theme.NAMES, sp_theme.index(cfg["theme"]))
        look.changed.connect(a.change_theme)
        a.size_box = Number(round(theme.S * 100), SCALE_MIN * 100, SCALE_MAX * 100, 5, 0)
        a.size_box.setSuffix("%")
        a.size_box.setAccessibleName("介面大小")
        a.size_box.valueChanged.connect(lambda v: a.typing.start(1500 if v < 50 else 500))      # 10～49 可能是 100～499 才打到一半
        a.size_box.lineEdit().returnPressed.connect(a.apply_typed)
        a.size_pick = Segmented([f"{round(s * 100)}%" for s in SCALES], SCALES.index(theme.S) if theme.S in SCALES else -1)
        a.size_pick.changed.connect(lambda i: a.change_scale(SCALES[i]))
        size = row("介面大小", "可以打 10～500；按 Ctrl+0 回到 100%", a.size_box)
        quick = QHBoxLayout()
        quick.addStretch(1)
        quick.addWidget(a.size_pick)
        move = Switch(cfg["animate"], "動畫")
        move.toggled.connect(a.change_animate)
        box.addWidget(Card(row("外觀", "", look), size, quick, row("動畫", "換頁和展開時的轉場效果", move)))
        self.guide = Button("再看一次")
        self.guide.setAccessibleName("使用教學 再看一次")
        self.guide.clicked.connect(a.open_guide)
        box.addWidget(Card(row("使用教學", "第一次打開時的介紹", self.guide)))
        tell = self.notify = Switch(cfg["notify"], "電腦通知")
        tell.toggled.connect(lambda on: a.remember("notify", on))
        sound = self.sound = Switch(cfg["sound"], "提示音")
        sound.setEnabled(cfg["notify"])
        sound.toggled.connect(lambda on: a.remember("sound", on))
        tell.toggled.connect(sound.setEnabled)
        trouble = Button("打開資料夾")
        trouble.clicked.connect(open_reports)
        box.addWidget(Card(row("電腦通知", "跑完、停住、需要你處理，或遊戲被擋住時，在螢幕右下角提醒", tell),
                           row("提示音", "提醒出現時響一聲", sound),
                           row("問題紀錄", f"異常停住時自動存截圖和紀錄，最多留 {sp_report.KEEP} 包；已拿掉 UID、暱稱、API Key", trouble)))
        fade, after = self.fade, self.after = Switch(cfg["fade"], "結果字自己消失"), Number(cfg["fade_after"], sp_settings.FADE_MIN, sp_settings.FADE_MAX, 5, 0)
        fade.toggled.connect(lambda on: a.remember("fade", on))
        after.setSuffix(" 秒")
        after.setAccessibleName("幾秒後消失")
        after.setEnabled(cfg["fade"])
        fade.toggled.connect(after.setEnabled)
        after.valueChanged.connect(lambda v: a.remember("fade_after", int(v)))
        box.addWidget(Card(row("結果字自己消失", "跑完後，開關旁的「成功」「沒東西可領」和上方的最近結果，過一會自己收起；日誌裡都還找得到", after, fade),
                           row("跑完的提示自己收起", "右下角那張提示過幾秒就收起；停住、需要你處理的會留著", *self.timed("card", "跑完的提示自己收起", "card_after", sp_settings.CARD_MIN, sp_settings.CARD_MAX, 5))))
        month = self.month = Switch(cfg["month_card"], "自動領取月卡")
        month.toggled.connect(lambda on: a.remember("month_card", on))
        box.addWidget(Card(row("你動滑鼠時先暫停", "執行中你動了滑鼠或鍵盤，就先讓給你；停手幾秒後，重新看畫面再接著做", *self.timed("hold_on", "你動滑鼠時先暫停", "hold_secs", sp_settings.HOLD_MIN, sp_settings.HOLD_MAX, 1)),
                           row("自動領取月卡", "有買月卡時，先幫你領今天的，再開始後面的功能；沒買就不會出現。和「每日領獎」的月卡是同一個開關", month),
                           label("這兩項改了，下次開始才生效。輔助閃避不會用到。", "muted", True)))
        self.shortcut = Switch(sp_shortcut.exists(), "桌面捷徑")
        self.shortcut.toggled.connect(self.change_shortcut)
        self.shortcut_note = label("", "muted", True)
        words = QVBoxLayout()
        words.setSpacing(px(2))
        words.addWidget(label("桌面捷徑", "label"))
        words.addWidget(self.shortcut_note)
        line = QHBoxLayout()
        line.addLayout(words, 1)
        line.addWidget(self.shortcut, 0, Qt.AlignmentFlag.AlignVCenter)
        box.addWidget(Card(line))
        self.key_editor = KeyEditor(a)                 # 不能叫 key：那是這一頁的代號
        box.addWidget(Card(self.key_editor))
        box.addWidget(a.updater.card())
        self.reset_btn, self.reset_note = Button("恢復預設", width=104), label("", "muted", True)
        self.reset_btn.clicked.connect(lambda: self.undo_reset() if self.before else a.ask_reset(self))
        line = row("這一頁恢復預設", "", self.reset_btn)
        line.itemAt(0).layout().addWidget(self.reset_note)
        box.addWidget(Card(line))
        self.show_reset()
        self.tick()
        box.addStretch(1)
        return area

    def timed(self, key, name, secs, lo, hi, step):
        """「開關＋幾秒」這種設定。"""
        a = self.app
        s, n = Switch(a.cfg[key], name), Number(a.cfg[secs], lo, hi, step, 0)
        n.setSuffix(" 秒")
        n.setAccessibleName(f"{name}：幾秒")
        n.setEnabled(a.cfg[key])
        s.toggled.connect(lambda on: a.remember(key, on))
        s.toggled.connect(n.setEnabled)
        n.valueChanged.connect(lambda v: a.remember(secs, int(v)))
        return n, s

    RESET = ("theme", "ui_scale", "animate", "notify", "sound", "fade", "fade_after", "card", "card_after", "hold_on", "hold_secs", "month_card")
    before = None

    def values(self):
        return {k: self.app.cfg[k] for k in self.RESET}, {k: sp_settings.DEFAULTS[k] for k in self.RESET}

    def reset_page(self):
        now, default = self.values()
        self.put_values(default)
        self.before = now
        self.show_reset()

    def undo_reset(self):
        now, self.before = self.before, None
        self.put_values(now)

    def put_values(self, values):
        a = self.app
        for k, v in values.items():
            if k != "ui_scale":
                a.cfg[k] = v
        a.save()
        sp_motion.wanted = a.cfg["animate"]
        a.rebuild() if values["ui_scale"] == theme.S else a.change_scale(values["ui_scale"])

    def show_reset(self):
        if not hasattr(self, "reset_btn"):
            return
        now, default = self.values()
        if self.before and now != default:
            self.before = None
        self.reset_btn.setText("復原" if self.before else "恢復預設")
        self.reset_btn.setEnabled(self.app.current is None and (now != default or self.before is not None))
        self.reset_note.setText("已經恢復，按「復原」可以回到剛才的設定" if self.before else "現在都是預設值" if now == default else
                                "只恢復這一頁。API Key、更新來源、桌面捷徑、分類和紀錄都不會動")

    def change_shortcut(self, on):
        """打開＝在桌面建立捷徑，關掉＝刪除。每次之後要等幾秒才能再改。"""
        self.failed = ""
        try:
            sp_shortcut.create() if on else sp_shortcut.remove()
        except sp_shortcut.ShortcutError as e:
            self.failed = str(e)
        self.ready_at = time.monotonic() + COOLDOWN
        self.timer.start(200)
        self.sync_shortcut()

    def sync_shortcut(self):
        """開關跟著桌面上實際有沒有捷徑走（可能被手動刪掉，或剛才沒有成功）。"""
        self.shortcut.blockSignals(True)
        self.shortcut.setChecked(sp_shortcut.exists())
        self.shortcut.blockSignals(False)
        self.tick()

    def tick(self):
        left = math.ceil(self.ready_at - time.monotonic())
        if left <= 0:
            self.timer.stop()
        self.shortcut.setEnabled(left <= 0)
        text = self.failed or ("桌面上已經有圖示，關掉就會刪除" if self.shortcut.isChecked() else "打開後會在桌面放一個圖示，下次雙擊就能開啟")
        self.shortcut_note.setText(text + (f"（{left} 秒後可以再改）" if left > 0 else ""))


class Window(theme.Root):
    done = Signal(str)                          # 某個功能執行結束（代號）
    packed = Signal(object, str, object)        # 問題紀錄存好了（功能、原因、檔案；沒存成功時檔案是 None）

    def __init__(self, cfg, hotkey=True, job=None, conflict=sp_proc.conflict):
        super().__init__()
        self.cfg, self.conflict, self.current, self.body, self.welcome, self.side = cfg, conflict, None, None, None, None
        sp_motion.wanted, sp_motion.clock.window = cfg["animate"], self
        self.setWindowTitle(TITLE)
        theme.set_scale(min(SCALE_MAX, max(SCALE_MIN, cfg["ui_scale"])))
        self.ending, self.shot, self.asked, self.began, self.told = {}, None, {}, 0.0, "settings"
        self.pending, self.pressed, self.last_left = "", 0.0, float(cfg["fade_after"])      # 蓋板收掉後要去的頁面；按下開始的時間；最近結果還要留幾秒
        self.holding, self.floor_from = False, ""      # 正在讓給使用者操作；領獎下限最後是在哪一頁改的
        self.chain, self.quiet = None, []              # chain：正在跑的一鍵自動化；quiet：存好問題紀錄時不用再通知的功能
        self.notifier = sp_notify.Notifier(self)
        self.notifier.clicked.connect(self.come_forward)
        self.notifier.dismissed.connect(self.dismiss)
        self.notifier.folder.connect(self.show_reports)
        self.notifier.go.connect(lambda: self.job.go())
        self.notifier.stop.connect(self.request_stop)
        self.blocked = ""                              # 遊戲被擋住的說明
        self.block = sp_block.Watch(self, self.needs_game, self.on_block)
        self.fading = QTimer(self)
        self.fading.timeout.connect(self.tick_fade)
        self.fading.start(TICK)
        self.warm_timer = QTimer(self)                 # 準備中：看有沒有比平常久
        self.warm_timer.timeout.connect(self.refresh)
        self.packed.connect(self.on_packed)
        self.typing = QTimer(self)                     # 打完數字停一下才套用
        self.typing.setSingleShot(True)
        self.typing.timeout.connect(self.apply_typed)
        self.job = job or sp_proc.Job(self)
        self.job.message.connect(self.on_message)
        QShortcut(QKeySequence("Ctrl+0"), self, self.reset_scale)
        self.outer = QVBoxLayout(self)
        self.outer.setContentsMargins(0, 0, 0, 0)
        self.features = [(group, cls(self)) for group, cls in READY]
        self.pages = {f.key: f for _, f in self.features}
        self.pages["diary"], self.pages["settings"] = Diary(self), Settings(self)
        if cfg["page"] not in self.pages:
            cfg["page"] = "coffee"
        self.updater = Updater(self)
        self.build()
        self.place()
        if not (cfg["welcomed"] and cfg["groups_seen"] and cfg["hold_seen"]):
            self.welcome = Welcome(self)
            self.welcome.hide()
            if not cfg["welcomed"]:                   # 全新的使用者：引導就夠了，不用再說這一版新增什麼
                cfg["seen_version"] = {p: d["version"] for p, d in sp_update.installed().items()}
            self.body.setEnabled(False)               # 先選完或略過，才能操作後面的畫面
            QTimer.singleShot(250 if sp_motion.enabled() else 0, self, self.show_welcome)      # 視窗打開後再淡入
        if hotkey:
            self.was_down = False
            self.timer = QTimer(self)
            self.timer.timeout.connect(self.poll_hotkey)
            self.timer.start(40)
            QTimer.singleShot(1200, self, self.updater.opened)      # 等畫面穩定再說新增了什麼、檢查更新

    # ---- 視窗大小與位置 ----
    def room(self):
        return self.screen().availableGeometry()

    def limit(self):
        r = self.room()
        self.setMinimumSize(min(px(880), r.width() - 40), min(px(520), r.height() - 80))

    def place(self):
        """放回上次的位置和大小；那個螢幕不在了就放到主螢幕中間。"""
        self.limit()
        w = [round(n) for n in self.cfg["window"]]
        middle = QRect(*w).center() if w else None
        screen = QGuiApplication.screenAt(middle) if w else None
        if screen:
            r = screen.availableGeometry()
            self.resize(min(w[2], r.width()), min(w[3], r.height()))
            self.move(max(r.left(), min(w[0], r.right() - 100)), max(r.top(), min(w[1], r.bottom() - 100)))
        else:
            r = self.room()
            self.resize(min(px(BASE[0]), r.width() - 40), min(px(BASE[1]), r.height() - 80))
            self.move(r.center().x() - self.width() // 2, r.top() + max(0, (r.height() - self.height()) // 2 - 15))

    def fit(self, ratio):
        """改大小後，視窗照比例縮放，不比螢幕大、也不跑出螢幕。"""
        self.limit()
        if self.isMaximized() or self.isFullScreen():
            return
        r = self.room()
        self.resize(min(round(self.width() * ratio), r.width() - 40), min(round(self.height() * ratio), r.height() - 80))
        if self.isVisible():
            f = self.frameGeometry()
            self.move(max(r.left(), min(f.left(), r.right() + 1 - f.width())), max(r.top(), min(f.top(), r.bottom() + 1 - f.height())))

    # ---- 畫面 ----
    def build(self):
        if self.side:
            self.side.finish_name()                    # 名稱打到一半就重建：先存起來
        old, self.body = self.body, QWidget()
        self.dot, self.state = Dot(), label("待命", "label")
        self.stop_btn = Button("停止（F12）", width=130)
        self.stop_btn.clicked.connect(self.request_stop)
        head = QHBoxLayout()
        head.setContentsMargins(px(17), px(16), px(28), px(6))
        head.setSpacing(px(12))
        words = QVBoxLayout()
        words.setSpacing(px(2))
        self.last = LastResult()
        self.last.picked.connect(self.open_last)
        self.last.closed.connect(self.seen)
        self.last.fill(self.cfg["last"])
        name = label(TITLE, "title")
        name.setContentsMargins(px(9), 0, 0, 0)        # 和下面「最近結果」的字對齊（它左右留了滑鼠移上去的底色）
        words.addWidget(name)
        words.addWidget(self.last)
        head.addLayout(words, 1)
        for w in (self.dot, self.state, self.stop_btn):
            head.addWidget(w)
        self.stack, self.areas = QStackedWidget(), {}
        middle = QHBoxLayout()
        middle.setContentsMargins(px(12), 0, 0, 0)
        middle.setSpacing(0)
        self.side = Sidebar(self, self.features, COMING, self.pages["diary"], self.pages["settings"])
        self.items, self.coming = self.side.items, self.side.coming
        middle.addWidget(self.side)
        middle.addWidget(self.stack, 1)
        for key, p in self.pages.items():
            self.areas[key] = p.build()
            self.stack.addWidget(self.areas[key])
        box = QVBoxLayout(self.body)
        box.setContentsMargins(0, 0, 0, 0)
        box.addLayout(head)
        box.addLayout(middle, 1)
        if self.updater.sheet:                         # 詢問開著時重建：底下仍然不能操作
            self.body.setEnabled(False)
        if old:
            old.hide()
            self.outer.removeWidget(old)
            old.setParent(None)                        # 先拿下來，換樣式時才不會連舊畫面一起重算
            old.deleteLater()                          # 按鈕的點擊還在處理，等處理完才刪
        self.apply_theme()
        self.outer.addWidget(self.body)
        sp_motion.soften(self.body)
        text_menus(self.body)
        for area in self.areas.values():
            sp_motion.Glide(area)
        self.show_page(self.cfg["page"])
        self.refresh()
        self.body.show()
        if self.updater.sheet:
            self.updater.sheet.raise_()

    def rebuild(self):
        """重建畫面（還原預設、設定被別處改過時），捲動位置維持不變。"""
        self.keep_scroll()
        sp_motion.crossfade(self, lambda: self.swap(self.build))

    def swap(self, change):
        """換好才一次畫出來，不會閃。"""
        self.setUpdatesEnabled(False)
        try:
            change()
        finally:
            self.setUpdatesEnabled(True)

    def rebuild_after_reload(self):
        for _, f in self.features:
            f.reload()
        self.rebuild()

    def apply_theme(self):
        theme.use(self.cfg["theme"])
        light = self.cfg["theme"] == "light"
        QApplication.styleHints().setColorScheme(Qt.ColorScheme.Light if light else Qt.ColorScheme.Dark)      # 標題列跟著變
        t = theme.T
        self.setStyleSheet(theme.qss() + f"""
    QLineEdit {{ background: {t['well']}; color: {t['title']}; border: 1px solid {theme.css(t['edge'])};
        border-radius: {px(theme.R_WELL)}px; padding: 0 {px(10)}px; selection-background-color: {t['title']}; selection-color: {t['page'][1]}; }}
    QLineEdit:focus {{ border-color: {t['muted']}; }}
    QAbstractSpinBox QLineEdit {{ background: transparent; border: none; padding: 0; }}""")

    def keep_scroll(self):
        for key, area in self.areas.items():
            if key == self.cfg["page"]:                # 沒顯示的頁面還沒排版，它的捲動位置不可靠
                self.cfg["scroll"][key] = round(area.verticalScrollBar().value() / theme.S, 1)

    def show_page(self, key):
        if key == "diary":
            self.pages[key].fill()
        self.stack.setCurrentWidget(self.areas[key])
        self.side.mark()
        QTimer.singleShot(0, self.areas[key], lambda: self.areas[key].verticalScrollBar().setValue(px(self.cfg["scroll"].get(key, 0))))

    def open_page(self, key):
        self.keep_scroll()
        self.remember("page", key)
        p = self.pages[key]
        if key == "settings":
            p.sync_shortcut()
        if key in self.items and key not in ("settings", "diary") and self.current is not p and p.reload():
            self.rebuild()                             # 設定檔在別的地方改過
        else:
            sp_motion.crossfade(self.stack, lambda: self.show_page(key))

    def go_to(self, key):
        """到那個功能的頁面，捲到這次的結果並標亮。已經在那一頁也看得到反應。"""
        if key not in [f.key for _, f in self.features]:
            return
        if self.cfg["page"] != key:
            self.open_page(key)
        QTimer.singleShot(0, self.areas[key], self.pages[key].show_result)      # 等頁面換好、捲動位置還原後

    def open_last(self):
        key = self.cfg["last"][0] if self.cfg["last"] else ""
        self.go_to(key)
        self.seen()

    def seen(self):
        """最近結果看過了：收起來，重開也不再出現。"""
        if self.cfg["last"]:
            self.remember("last", [])
            self.last.fill([])

    def tick_fade(self):
        """結果字的倒數。視窗看得到才算時間，滑鼠停在上面就先不算。"""
        f = self.pages[self.cfg["page"]]
        mine = self.current is None and getattr(f, "fresh", 0) > 0
        if not self.cfg["fade"] or not (self.cfg["last"] or mine) or self.welcome or self.updater.sheet or not sp_notify.visible(self):
            return
        if self.cfg["last"] and not any(w.underMouse() for w in (self.last.line, self.last.cross)):
            self.last_left -= TICK / 1000
            if self.last_left <= 0:
                self.seen()
        if mine and not any(w.underMouse() for w in f.result_labels()):
            f.fresh -= TICK / 1000
            if f.fresh <= 0:
                f.hide_results()

    # ---- 設定 ----
    def remember(self, key, value):
        self.cfg[key] = value
        self.save()
        if key == "month_card":
            self.sync_card(value)
        if key in Settings.RESET:
            self.pages["settings"].show_reset()

    def sync_card(self, on):
        """月卡在兩頁都有開關，是同一個設定：改一邊，另一邊跟著變。"""
        daily = self.pages["daily"]
        for s in (daily.widgets.get("card"), getattr(self.pages["settings"], "month", None)):
            if s is not None and s.isChecked() != on:
                s.setChecked(on)
        daily.show_reset()
        self.pages["auto"].refresh()

    def remember_fold(self, key, on):
        self.cfg["unfolded"][key] = on
        self.save()

    def save(self):
        try:
            sp_settings.save(self.cfg)
        except Exception as e:                         # 存不進去也不能讓點擊做到一半就停
            sp_report.trace()
            for _, f in self.features:
                f.say(f"介面設定沒有存成功：{e}")

    def change_theme(self, i):
        self.remember("theme", sp_theme.KEYS[i])
        sp_motion.crossfade(self, self.apply_theme)

    def change_animate(self, on):
        sp_motion.wanted = on
        self.remember("animate", on)

    def open_guide(self):
        """從介面設定重看導覽。執行中不開，免得蓋住停止鈕。"""
        if self.current or self.welcome or self.updater.sheet:
            return
        self.welcome = Welcome(self, whole=True)
        self.welcome.hide()
        self.body.setEnabled(False)
        self.show_welcome()

    def show_welcome(self):
        if self.welcome:
            sp_motion.crossfade(self, self.welcome.show)

    def end_welcome(self):
        """引導完成或略過：記住，以後不再出現。"""
        self.cfg["groups_seen"] = self.cfg["hold_seen"] = True
        self.remember("welcomed", True)
        done, self.welcome = self.welcome, None

        def close():
            done.hide()
            done.deleteLater()
            self.body.setEnabled(True)
            if done.theme != self.cfg["theme"] or done.first:      # 在導覽裡換了外觀：設定頁的選項要跟上；第一次的提醒也要出現
                self.keep_scroll()
                self.build()
            self.pages["settings"].sync_shortcut()
            self.arrive()
        sp_motion.crossfade(self, close)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        for cover in (self.welcome, self.updater.sheet):
            if cover:
                cover.setGeometry(self.rect())

    def toggle_key(self):
        self.remember("key_shown", not self.cfg["key_shown"])
        for k in self.findChildren(KeyEditor):
            k.refresh()

    def key_saved(self):
        """存了新的金鑰：每一頁的欄位都換成同一把。"""
        for k in self.findChildren(KeyEditor):
            k.key_box.setText(sp_settings.saved_key())
            k.refresh()

    def reset_scale(self):
        if self.current is None and not self.welcome and not self.updater.sheet:
            self.change_scale(1.0)

    def apply_typed(self):
        self.typing.stop()
        if self.current:
            return
        focus = self.size_box.hasFocus()
        self.change_scale(round(self.size_box.value()) / 100)
        if focus:
            self.size_box.setFocus()                   # 畫面重建過，讓使用者可以接著打
            self.size_box.lineEdit().end(False)

    def change_scale(self, scale):
        self.typing.stop()
        ratio = scale / theme.S
        if ratio == 1:
            self.size_box.blockSignals(True)
            self.size_box.setValue(scale * 100)
            self.size_box.blockSignals(False)
            return
        self.keep_scroll()
        self.remember("ui_scale", scale)

        def change():
            theme.set_scale(scale)
            self.build()
            self.fit(ratio)
        sp_motion.crossfade(self, lambda: self.swap(change))

    # ---- 執行 ----
    def start(self, feature, first=None, sure=False, without=()):
        """sure：已經提醒過了，直接開始。first、without 只有一鍵自動化會用：從哪一項接著跑；這次不跑哪幾項。"""
        if self.current or self.updater.sheet:        # 正在問要不要更新，或正在換檔：不能開始
            return
        if not sure and feature.key != "dodge" and self.game_state() == "none":
            return self.ask_game(feature, first)
        if feature.simulated() is not None and not self.cfg["start_asked"]:
            return self.ask_start(feature)
        if self.typing.isActive():
            self.apply_typed()
        try:
            why = self.conflict()
            if why:
                raise CannotStart(why)
            changed, jobs = feature.prepare(), feature.jobs(first, without) if feature.key == "auto" else None
            if jobs and not sure and (self.cfg["auto_ask"] or not self.cfg["auto_seen"] or feature.simulating([f.key for f, _ in jobs])):
                feature.refresh()
                return feature.ask(first)
            if feature.simulated() and not sure:       # 忘了關模擬：先提醒，不然會以為沒反應
                self.rebuild() if changed else feature.refresh()
                return self.ask_sim(feature)
            if not sure and self.lowered(feature):
                feature.refresh()
                return self.ask_wake(feature)
        except CannotStart as e:
            feature.message = str(e)
            feature.refresh()
            return
        self.current, self.pending, self.pressed = feature, "", time.monotonic()
        feature.warming = feature.simulated() is not True and (feature.key == "auto" or feature.seconds() is not None)
        if feature.warming:
            self.warm_timer.start(1000)
        if jobs:
            self.chain = sp_chain.Chain(self, feature, jobs)
        if changed or jobs and feature.changed:
            self.rebuild()                             # 設定被別處改過，讓畫面和實際執行的一致
        self.block.start()
        feature.show_live()
        self.refresh()
        self.notifier.clear()
        self.ending, self.shot, self.asked, self.began = {}, None, [r for _, r in jobs] if jobs else feature.request(), time.time()
        if jobs:
            return self.chain.begin()
        self.launch(feature.key, self.asked)

    def launch(self, name, request):
        """真的開始跑；每個功能共用的設定在這裡一起帶過去。"""
        self.job.start(name, {**copy.deepcopy(request), "hold": self.cfg["hold_secs"] if self.cfg["hold_on"] else 0,
                              "month_card": self.cfg["month_card"]})

    # ---- 開始前的檢查：有問題才出現 ----
    def game_state(self):
        return sp_proc.game_state() if sp_notify.real() else ""

    def lowered(self, f):
        """遊戲縮到最小了。一鍵自動化有自己的開關，輔助閃避本來就等使用者切回遊戲。"""
        return f.key not in ("dodge", "auto") and self.game_state() == "min"

    def ask_game(self, f, first=None):
        up = self.updater

        def again():
            up.close()
            self.start(f, first)
        up.show(label("還沒看到遊戲", "state"), label("先打開白銀之城，進到可以走動的畫面，再按一次。", "label", True),
                buttons=(up.button("取消", up.close), up.button("開好了，開始", again, True)))

    def ask_wake(self, f):
        up = self.updater

        def go():
            up.close()
            self.wake_then(f)
        up.show(label("遊戲視窗縮到最小了", "state"), label("要先把它叫回來，才看得到畫面。", "label", True),
                buttons=(up.button("取消", up.close), up.button("叫回來並開始", go, True)))

    def wake_then(self, f):
        """把遊戲叫回來，等它畫好再開始。"""
        sp_proc.wake_game()
        QTimer.singleShot(1500, self, lambda: self.start(f, sure=True))

    def ask_reset(self, f):
        up = self.updater

        def go():
            up.close()
            f.reset_page()
        up.show(label(f"「{f.title}」恢復預設？", "state"), label("這一頁的設定會全部改回一開始的樣子，其他頁不受影響。恢復後可以馬上復原。", "label", True),
                buttons=(up.button("取消", up.close), up.button("恢復預設", go, True)))

    def ask_start(self, feature):
        """第一次按開始：問要不要先模擬。很多人會跳過導覽，所以在這裡一定會看到一次。取消就下次再問。"""
        low = self.lowered(feature)

        def go(dry):
            self.updater.close()
            for _, f in self.features:
                if f.simulated() is not None:
                    f.simulate(dry)
            self.remember("start_asked", True)
            self.wake_then(feature) if low else self.start(feature, sure=True)      # 剛選過，不用再提醒一次
        b = self.updater.button
        self.updater.show(label("第一次開始，要怎麼跑？", "state"),
                          row("直接開始", "會真的操作遊戲。想停，隨時按 F12"),
                          row("先模擬看看", "只說明會做什麼，不會動到滑鼠鍵盤"),
                          *([label(LOW, "label", True)] if low else []),
                          label("所有功能都會照這個選，之後不再問。想改就到各功能的設定裡切換。", "muted", True),
                          buttons=(b("取消", self.updater.close), b("先模擬看看", lambda: go(True)), b("直接開始", lambda: go(False), True)))

    def ask_sim(self, f):
        """開著模擬就按開始：提醒一下，可以當場關掉。"""
        up, low = self.updater, self.lowered(f)

        def go(off):
            up.close()
            if off:
                f.simulate(False)
            self.wake_then(f) if low else self.start(f, sure=True)
        up.show(label(f"「{f.title}」開著{f.dry_name}", "state"), label(f"{f.dry_note}要真的開始，就先關掉它。", "label", True),
                *([label(LOW, "label", True)] if low else []),
                label("關掉之後會真的操作遊戲，想停隨時按 F12。", "muted", True),
                buttons=(up.button("取消", up.close), up.button(f.dry_keep, lambda: go(False)), up.button(f.dry_off, lambda: go(True), True)))

    def waited(self):
        """按下開始到現在幾秒。"""
        return time.monotonic() - self.pressed

    def warmed(self, kind, data):
        """準備中：看到第一個真的在操作的跡象，就改成「執行中」，並記下實際花了幾秒。"""
        f = self.current
        if not f or not f.warming:
            return
        if kind in ("end", "done", "need"):
            f.warming = False
        elif f.begins(kind, data):
            f.warming = False
            took, old = min(599.0, max(.1, self.waited())), self.cfg["warm"].get(f.key)
            if took < 120:                             # 太久的多半是遊戲沒開好，不拿來算平常要多久
                self.remember("warm", {**self.cfg["warm"], f.key: round((took + old) / 2 if old else took, 1)})
        elif kind in ("log", "status"):
            f.heard = str(data)
        if not f.warming:
            self.warm_timer.stop()
            self.refresh()

    def request_stop(self):
        if self.current:
            if self.chain and self.chain.stop():       # 兩項之間沒有程式在跑，已經停好了
                return
            self.job.stop()
            self.state.setText(f"{self.current.title}　停止中…")
            self.dot.set("amber")
            self.stop_btn.setEnabled(False)

    def poll_hotkey(self):
        from game import key_down
        down = key_down(VK_F12)
        if down and not self.was_down:
            self.request_stop()
        self.was_down = down

    def refresh(self):
        run = self.current
        self.dot.set("amber" if run and (run.simulated() or run.warming or self.holding or self.blocked) else "green" if run else "muted")
        self.state.setText(f"{run.title}　{'先讓給你操作' if self.holding else self.blocked if self.blocked else run.warm_text() if run.warming else run.running_text()}" if run else "待命")
        self.stop_btn.setEnabled(run is not None)
        for w in (self.size_box, self.size_pick):
            w.setEnabled(run is None)
        self.pages["settings"].guide.setEnabled(run is None)
        self.pages["settings"].show_reset()
        for _, f in self.features:
            f.refresh()
        self.side.mark()

    def on_message(self, kind, data):
        f = self.current
        if f is None:
            return
        if kind == "hold":
            return self.on_hold(data)
        if kind == "done":
            self.on_hold(None)
            if not self.chain:
                self.block.stop()
        self.warmed(kind, data)
        daily = self.pages["daily"]
        if kind == "log" and (f is daily or self.chain and any(x is daily for x, _ in self.chain.jobs)):
            daily.see_card(str(data))
        if self.chain:
            return self.chain.on_message(kind, data)
        if kind == "end":
            self.ending = data
            if data["how"] == "trouble":
                self.shot = sp_report.capture()        # 馬上截，畫面還停在出問題的地方
        elif kind == "need":
            if data is None:                           # 使用者處理好了，要繼續操作：先收掉提示
                self.notifier.clear()
            else:
                f.on_message("notice", data)
                self.tell(f, "需要你處理", str(data), True)
        elif kind == "done":
            self.current = None
            self.refresh()
            self.wrap_up(f)
            self.done.emit(f.key)
        else:
            f.on_message(kind, data)

    def needs_game(self):
        """現在要不要注意遊戲有沒有被擋住。輔助閃避是使用者自己在玩、模擬模式不會操作，都不用提醒。"""
        f = self.current
        return bool(f and f.key != "dodge" and f.simulated() is not True and not self.closing)

    def on_block(self, words, first):
        self.blocked = words[0] if words else ""
        if self.cfg["notify"] or not words:
            self.notifier.block(words, first, self.cfg["sound"])
        self.refresh()

    def on_hold(self, data):
        """使用者動了滑鼠：顯示倒數；None 是要接著做了，提示要馬上收掉。"""
        f = self.chain.feature if self.chain else self.current
        late = f and f.key == "coffee" and f.live.get("round")
        self.notifier.hold(data, round(self.cfg["hold_secs"]), "做咖啡有時間限制，停太久這一局可能來不及" if late else "")
        if self.holding != (data is not None):
            self.holding = data is not None
            self.refresh()

    # ---- 結束後的通知與打包（所有功能共用） ----
    def wrap_up(self, f):
        how, why = self.ending.get("how", "ok"), self.ending.get("why", "")
        f.warming = False
        self.warm_timer.stop()
        f.finish()
        step = sp_help.next_step(why, sp_help.UNSURE) if how in ("tell", "trouble") else ""
        if how == "tell" and step:
            why += f"\n{step}"
        if step and f.message:                         # 這一頁上面的說明，也要看得到下一步
            f.message = f"{f.message.rstrip('。')}。{step}"
            f.refresh()
        if how in ("tell", "trouble") and f.where() and not self.ending["why"].startswith("停在"):
            why = f"停在「{f.where()}」：{why}"
        if how == "user":
            self.note(f, "你按了停止")
        elif how == "ok":
            self.tell(f, "跑完了", f.result_text())
        elif how == "tell":
            self.tell(f, "停住了", why, True)
        elif how == "trouble":
            self.pack(f, why, self.began, self.asked)

    def pack(self, f, why, began, asked, quiet=False):
        """在背景把問題紀錄存成一包。quiet：存好後只寫進紀錄，不跳提示（一鍵自動化途中）。"""
        shot = self.shot or (None, True, "")
        step = re.match(r"停在「(.*?)」：", why)            # 前面加的「停在哪一步」裡可能也有月卡兩個字，不能算
        if "月卡" not in why[step.end() if step else 0:] and sp_card.looks_like(shot[0]):
            why = f"{why}\n{sp_card.LOOKS}"
        job = (f.title, why, f.logs, began, list(f.log), asked, shot, step[1] if step else f.where())
        if quiet:
            self.quiet.append(f.key)

        def work():                                     # 存圖要一點時間，不能卡住畫面
            try:
                path = sp_report.pack(*job)
            except Exception as e:
                path = e
            try:
                self.packed.emit(f, why, path)
            except RuntimeError:                        # 視窗已經關了，檔案照樣存好
                pass
        threading.Thread(target=work, name="pack").start()

    def on_packed(self, f, why, path):
        failed = isinstance(path, Exception)
        f.say(f"問題紀錄沒有存成功：{path}" if failed else f"問題紀錄已存好：{path}")
        if f.key in self.quiet:
            return self.quiet.remove(f.key)
        self.tell(f, "停住了", f"{why}\n{sp_help.next_step(why, sp_help.UNSURE)}" + ("" if failed else "畫面和紀錄已存好，要傳給別人幫忙看，按「打開問題紀錄」。"), True, not failed)

    def tell(self, f, what, text, urgent=False, saved=False):
        """記到「最近結果」，並跳出提示。saved：這次存了問題紀錄，提示上多一個打開它的按鈕。"""
        if self.closing:
            return
        text = sp_settings.mask(text)
        self.note(f, what, text, what != "需要你處理")
        if self.cfg["notify"] and f.wants("done" if what == "跑完了" else "stuck") and self.current in (None, f):          # 已經開始跑別的功能：不能蓋住遊戲畫面，只記下來
            self.told = f.key
            keep = 0 if urgent or not self.cfg["card"] else self.cfg["card_after"]
            self.notifier.send(f"{f.title}：{what}", text, urgent, self.cfg["sound"], keep, saved)

    def note(self, f, what, text="", keep=True):
        """記到「最近結果」；keep：也寫進日誌。"""
        self.remember("last", [f.key, f"{datetime.now():%m/%d %H:%M}", f"{f.title}：{what}" + (f"　{text}" if text else "")])
        self.last_left = float(self.cfg["fade_after"])
        self.last.fill(self.cfg["last"])
        if not keep:
            return
        try:
            add_diary(f, what, text, f.entries())
        except OSError:                                # 日誌存不了不影響執行
            sp_report.trace()
        if self.cfg["page"] == "diary":
            self.pages["diary"].fill()

    def dismiss(self):
        """按了提示的 ✕：看過了，只收起來。"""
        self.notifier.clear()
        self.seen()

    def show_reports(self):
        """按了提示的「打開問題紀錄」：開資料夾，提示就算看過了。"""
        self.dismiss()
        open_reports()

    def come_forward(self):
        """點了提示：把輔助工具叫到最前面，停在那個功能的頁面。導覽或詢問開著時，等它收掉再換頁。"""
        self.notifier.clear()
        sp_notify.to_front(self)
        self.pending = self.told
        if not self.welcome and not self.updater.sheet:
            self.arrive()

    def arrive(self):
        """蓋在上面的都收掉了：去剛才點提示要去的頁面。"""
        key, self.pending = self.pending, ""
        if key:
            self.go_to(key)
            self.seen()

    closing = False

    def closeEvent(self, e):
        if self.updater.busy:                          # 正在換檔，換完會自己重開
            e.ignore()
            return
        if self.chain:
            self.chain.drop()
        self.block.stop()
        self.closing, self.current = True, None        # 關掉時才停下來的，不用通知也不用打包
        self.notifier.hold(None)
        self.notifier.clear()
        if self.typing.isActive():                     # 剛打完大小就關掉，也要存到
            self.typing.stop()
            self.cfg["ui_scale"] = round(self.size_box.value()) / 100
        self.side.finish_name()
        self.keep_scroll()
        self.cfg["maximized"] = self.isMaximized()
        g = self.normalGeometry() if self.isMaximized() or self.isMinimized() else self.geometry()
        if g.width() > 0:
            self.cfg["window"] = [g.x(), g.y(), g.width(), g.height()]
        self.save()
        self.job.shutdown()
        super().closeEvent(e)
