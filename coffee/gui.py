"""咖啡工坊圖形介面（PySide6）。由 啟動咖啡.bat 開啟。外觀都在 theme.py。"""
import copy
import os
import sys
import threading
import traceback

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QPlainTextEdit, QScrollArea, QStackedWidget, QVBoxLayout, QWidget)

import settings
import theme
from theme import Button, Card, Chip, Dot, Fold, Meter, Number, Segmented, Switch, label, px

VK_F12 = 0x7B
SCALES = (1.0, 1.15, 1.3, 1.5, 1.75)       # 介面大小的常用值
SCALE_MIN, SCALE_MAX = 0.1, 5.0             # 自己輸入時的範圍

# 設定頁：(代號, 分組, [(路徑, 標題, 說明, 最小, 最大, 每格, 小數位)])；值是 [最小, 最大] 的會自動變成兩格
GROUPS = [
    ("delay", "隨機延遲（秒，在兩個數字之間隨機）", [
        ("delay.before_click", "點擊前", "滑鼠到位後停多久才按下", 0, 5, 0.01, 2),
        ("delay.click_hold", "按住滑鼠", "", 0.01, 1, 0.01, 2),
        ("delay.after_click", "點擊後", "", 0, 5, 0.01, 2),
        ("delay.before_key", "按空白鍵前", "只用在換頁，打發時不等", 0, 5, 0.01, 2),
        ("delay.key_hold", "按住空白鍵", "", 0.01, 1, 0.01, 2),
        ("delay.mouse_move", "滑鼠移動", "從原位置移到目標花的時間", 0.05, 3, 0.01, 2),
        ("delay.between_rounds", "兩局之間", "", 0, 60, 0.5, 1),
        ("delay.min_gap", "人類下限", "兩次點擊或按鍵至少隔多久；上面的延遲調得再小也不會比這更快", 0.1, 0.5, 0.01, 2),
    ]),
    ("click", "點擊", [("click_radius", "隨機半徑", "每次離按鈕中心多遠：0 = 正中央，1 = 邊緣", 0, 0.9, 0.05, 2)]),
    ("match", "圖片比對", [
        ("match.icon_score", "訂單圖示最低分數", "低於這個分數就算認不出", 0, 1, 0.01, 2),
        ("match.icon_margin", "訂單圖示最小差距", "第一名和第二名至少要差多少", 0, 1, 0.01, 2),
        ("match.cell_score", "材料格子最低分數", "", 0, 1, 0.01, 2),
        ("match.screen_score", "畫面判斷最低分數", "", 0, 1, 0.01, 2),
        ("match.mark_brightness", "已勾選的亮度", "選取標記比這個亮就算已選；低於 75 時，游標停著的格子可能被誤認成已選", 0, 255, 1, 0),
    ]),
    ("gauge", "打發", [
        ("gauge.latency_ms", "延遲補償（毫秒）", "按得太晚就調高，太早就調低", 0, 300, 5, 0),
        ("gauge.margin_px", "黃色區內縮（像素）", "離黃色區邊緣多遠才按", 0, 40, 1, 0),
        ("gauge.cooldown", "兩次按鍵間隔（秒）", "", 0, 3, 0.01, 2),
    ]),
    ("timeout", "逾時（秒）", [
        ("timeout.step_change", "等待換頁", "", 0.5, 20, 0.5, 1),
        ("timeout.unknown_screen", "不認得的畫面", "超過就停止並存截圖", 2, 120, 1, 0),
        ("timeout.start_game", "等待小遊戲開始", "", 5, 120, 1, 0),
    ]),
]


def get_path(d, path):
    for k in path.split("."):
        d = d[k]
    return d


def set_path(d, path, value):
    *head, last = path.split(".")
    for k in head:
        d = d[k]
    d[last] = value


class Bridge(QObject):
    """把背景執行緒的訊息轉到介面執行緒。"""
    message = Signal(str, object)


def page():
    """可捲動的一頁，回傳 (頁面, 直排版面)。"""
    area, body = QScrollArea(), QWidget()
    box = QVBoxLayout(body)
    box.setContentsMargins(px(14), 0, px(14), px(14))
    box.setSpacing(0)
    area.setWidget(body)
    area.setWidgetResizable(True)
    return area, box


def row(title, note, *widgets):
    h, v = QHBoxLayout(), QVBoxLayout()
    v.setSpacing(px(2))
    v.addWidget(label(title, "label"))
    if note:
        v.addWidget(label(note, "muted", True))
    h.addLayout(v, 1)
    h.setSpacing(px(8))
    for w in widgets:
        h.addWidget(w, 0, Qt.AlignmentFlag.AlignVCenter)
    return h


class Window(theme.Root):
    def __init__(self, cfg, hotkey=True):
        super().__init__()
        self.cfg, self.thread, self.stop, self.notice = cfg, None, threading.Event(), None
        self.bridge = Bridge()
        self.bridge.message.connect(self.on_message)
        self.setWindowTitle("白銀之城 咖啡工坊")
        theme.set_scale(min(SCALE_MAX, max(SCALE_MIN, cfg["ui_scale"])))
        self.typing = QTimer(self)                     # 打完數字停一下才套用，才不會打到一半就變
        self.typing.setSingleShot(True)
        self.typing.timeout.connect(self.apply_typed)
        QShortcut(QKeySequence("Ctrl+0"), self, self.reset_scale)      # 太小或太大點不到時的退路
        self.outer = QVBoxLayout(self)
        self.outer.setContentsMargins(0, 0, 0, 0)
        self.body = None
        self.build()
        self.base = (880, 850)                         # 視窗在 100% 時的大小
        self.fit()
        if hotkey:
            self.was_down = False
            self.timer = QTimer(self)
            self.timer.timeout.connect(self.poll_hotkey)
            self.timer.start(40)

    def fit(self):
        """照倍率設定視窗大小；放大後不能比螢幕還大，也不能跑出螢幕。"""
        room = self.screen().availableGeometry()
        most_w, most_h = room.width() - 40, room.height() - 80
        self.setMinimumSize(min(px(720), most_w), min(px(560), most_h))
        if self.isMaximized() or self.isFullScreen():
            return
        self.resize(min(px(self.base[0]), most_w), min(px(self.base[1]), most_h))
        self.fitted = self.size()
        if self.isVisible():
            f = self.frameGeometry()
            self.move(max(room.left(), min(f.left(), room.right() + 1 - f.width())),
                      max(room.top(), min(f.top(), room.bottom() + 1 - f.height())))

    def build(self, tab=0):
        """照目前的介面大小建立整個畫面；改大小時會再叫一次，舊的換掉。"""
        old, self.body = self.body, QWidget()
        nav = Segmented(["自動做咖啡", "設定"], tab)
        head = QHBoxLayout()
        head.setContentsMargins(px(30), px(20), px(30), px(8))
        head.addWidget(label("咖啡工坊", "title"), 1)
        head.addWidget(nav)
        self.pages = QStackedWidget()
        for p in (self._build_home(), self._build_settings()):
            self.pages.addWidget(p)
        self.pages.setCurrentIndex(tab)
        nav.changed.connect(self.pages.setCurrentIndex)
        box = QVBoxLayout(self.body)
        box.setContentsMargins(0, 0, 0, 0)
        box.addLayout(head)
        box.addWidget(self.pages, 1)
        if old:
            old.hide()
            self.outer.removeWidget(old)
            old.deleteLater()                          # 按鈕的點擊還在處理，等處理完才刪
        self.outer.addWidget(self.body)
        self.apply_theme()
        self.set_running(False)
        self.body.show()

    def apply_theme(self):
        theme.use(self.cfg["theme"])
        light = self.cfg["theme"] == "light"
        QApplication.styleHints().setColorScheme(Qt.ColorScheme.Light if light else Qt.ColorScheme.Dark)   # 標題列跟著變
        self.setStyleSheet(theme.qss())

    # ---- 主頁 ----
    def _build_home(self):
        area, box = page()
        self.dot, self.state = Dot(), label("待命", "state")
        self.hint = label("", "muted", True)
        self.start_btn, self.stop_btn = Button("開始", True, 120), Button("停止（F12）", width=130)
        self.start_btn.clicked.connect(self.start)
        self.stop_btn.clicked.connect(self.request_stop)
        words = QVBoxLayout()
        words.setSpacing(px(2))
        words.addWidget(self.state)
        words.addWidget(self.hint)
        top = QHBoxLayout()
        top.setSpacing(px(12))
        top.addWidget(self.dot)
        top.addLayout(words, 1)
        top.addWidget(self.start_btn)
        top.addWidget(self.stop_btn)
        box.addWidget(Card(top))

        self.rounds = Number(int(self.cfg["rounds"]), 1, 150, 1, 0, 70)
        self.rounds.setAccessibleName("要做幾局")
        self.rounds.valueChanged.connect(lambda v: self.change("rounds", int(v)))
        self.less, self.more = Button("−", width=50), Button("+", width=50)
        self.less.clicked.connect(self.rounds.stepDown)
        self.more.clicked.connect(self.rounds.stepUp)
        self.dry = Switch(self.cfg["dry_run"], "模擬模式")
        self.dry.toggled.connect(self.change_dry)
        self.until = Switch(self.cfg["until_low"], "打到領不了獎為止")
        self.until.toggled.connect(self.change_until)
        self.until_note = label("", "muted", True)
        until = QHBoxLayout()
        words2 = QVBoxLayout()
        words2.setSpacing(px(2))
        words2.addWidget(label("打到領不了獎為止", "label"))
        words2.addWidget(self.until_note)
        until.addLayout(words2, 1)
        until.addWidget(self.until, 0, Qt.AlignmentFlag.AlignVCenter)
        options = QHBoxLayout()
        options.setSpacing(px(40))
        options.addLayout(row("要做幾局", "", self.less, self.rounds, self.more), 1)
        options.addLayout(row("模擬模式", "只說明會做什麼，不操作", self.dry), 1)
        box.addWidget(Card(options, until))

        self.info, line = {}, QHBoxLayout()
        for key, title in (("step", "目前步驟"), ("round", "局數"), ("stamina", "體力"), ("served", "已完成")):
            v = QVBoxLayout()
            v.setSpacing(px(2))
            self.info[key] = label("—", "value")
            v.addWidget(label(title, "muted"))
            v.addWidget(self.info[key])
            line.addLayout(v, 2 if key == "step" else 1)
        self.order = QHBoxLayout()
        self.order.setSpacing(px(8))
        order = QVBoxLayout()
        order.setSpacing(px(6))
        order.addWidget(label("目前訂單", "muted"))
        order.addLayout(self.order)
        self.meter = Meter()
        time_box = QVBoxLayout()
        time_box.setSpacing(px(6))
        time_box.addWidget(label("剩餘時間", "muted"))
        time_box.addWidget(self.meter)
        self.show_order([])

        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumBlockCount(1000)
        self.log_box.setMinimumHeight(px(150))
        open_btn = Button("打開紀錄資料夾")
        open_btn.clicked.connect(self.open_logs)
        inside = QWidget()
        v = QVBoxLayout(inside)
        v.setContentsMargins(0, px(6), 0, 0)
        v.setSpacing(px(18))
        for part in (line, order, time_box, row("紀錄", "", open_btn)):
            v.addLayout(part)
        v.addWidget(self.log_box, 1)
        self.status = Fold("執行狀況", self.cfg["unfolded"]["status"])
        card = Card(self.status, inside, spacing=8)
        box.addWidget(card)
        box.addStretch(0)

        def show(on):
            inside.setVisible(on)
            box.setStretchFactor(card, int(on))            # 展開時紀錄填滿剩下的高度，收起來就只留標題

        show(self.status.isChecked())
        self.status.toggled.connect(show)
        self.status.toggled.connect(lambda on: self.change("unfolded.status", on))
        return area

    def show_order(self, items):
        self.items = list(items)
        dpr = self.devicePixelRatioF()
        while (it := self.order.takeAt(0)) is not None:
            if it.widget():
                it.widget().hide()                     # 刪除會晚一點才發生，先藏起來免得疊在畫面上
                it.widget().deleteLater()
        for k in items:
            pic = QPixmap(str(settings.HERE / "templates" / f"icon_{k}.png")) if k else None
            if pic:
                size = round(px(26) * dpr)                 # 照螢幕實際像素縮，圖示才清楚
                pic = pic.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                pic.setDevicePixelRatio(dpr)
            self.order.addWidget(Chip(self.names(k), pic))
        if not items:
            self.order.addWidget(Chip("還沒有訂單"))
        self.order.addStretch(1)

    @staticmethod
    def names(key):
        from vision import NAMES
        return NAMES[key] if key else "認不出"

    # ---- 設定頁 ----
    def _build_settings(self):
        area, box = page()
        look = Segmented(["深色", "淺色"], int(self.cfg["theme"] == "light"))
        look.changed.connect(self.change_theme)
        self.size_box = Number(round(theme.S * 100), SCALE_MIN * 100, SCALE_MAX * 100, 5, 0)
        self.size_box.setSuffix("%")
        self.size_box.setAccessibleName("介面大小")
        self.size_box.valueChanged.connect(lambda v: self.typing.start(1500 if v < 50 else 500))      # 10～49 可能是 100～499 才打到一半
        self.size_box.lineEdit().returnPressed.connect(self.apply_typed)
        self.size_pick = Segmented([f"{round(s * 100)}%" for s in SCALES], SCALES.index(theme.S) if theme.S in SCALES else -1)
        self.size_pick.changed.connect(lambda i: self.change_scale(SCALES[i]))
        self.ds = Switch(self.cfg["deepseek"]["enabled"], "DeepSeek 備援")
        self.ds.toggled.connect(lambda v: self.change("deepseek.enabled", v))
        self.keep = Number(self.cfg["rechallenge_min"], 0, 999, 1, 0)
        self.keep.setAccessibleName("領獎下限")
        self.keep.valueChanged.connect(self.change_keep)
        box.addWidget(Card(label("一般", "section"),
                           row("領獎下限", "空閒行程（體力）不到這個數字就不領獎；局數照樣打完", self.keep), row("外觀", "改了會立刻存檔；其他設定在下次按「開始」時生效", look),
                           row("介面大小", f"可以打 {SCALE_MIN * 100:.0f}～{SCALE_MAX * 100:.0f}；按 Ctrl+0 回到 100%", self.size_box, self.size_pick),
                           row("DeepSeek 備援", "平常用不到，只在本機認不出圖示，或看不出空閒行程夠不夠領獎時才問", self.ds)))
        self.folds, self.resets = {}, {}
        for key, title, fields in GROUPS:
            rows, paths, spin_of = [], [f[0] for f in fields], {}
            for path, name, note, lo, hi, step, digits in fields:
                value = get_path(self.cfg, path)
                spins = spin_of[path] = [Number(v, lo, hi, step, digits) for v in (value if isinstance(value, list) else [value])]
                for s in spins:
                    s.setAccessibleName(name)
                    s.valueChanged.connect(lambda _, p=path, w=spins: self.change_spin(p, w))
                rows.append(row(name, note, *(spins if len(spins) == 1 else (spins[0], label("到", "muted"), spins[1]))))
            aim = None
            if key == "gauge":
                aim = Segmented(["只按亮黃色", "深黃色也按"], int(self.cfg["gauge"]["aim"] == "outer"))
                aim.changed.connect(lambda i: self.change("gauge.aim", ("inner", "outer")[i]))
                rows.append(row("瞄準範圍", "亮黃色較準，深黃色較快", aim))
                paths.append("gauge.aim")
            box.addWidget(self.fold_card(key, title, rows, paths, spin_of, aim))
        self.refresh_resets()
        box.addStretch(1)
        return area

    def fold_card(self, key, title, rows, paths, spin_of, aim):
        """一組可以摺疊的詳細設定，標題右邊是還原預設。"""
        fold, reset, inside = Fold(title, self.cfg["unfolded"][key]), Button("還原預設", width=104), QWidget()
        reset.setAccessibleName(f"{title} 還原預設")
        v = QVBoxLayout(inside)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(px(14))
        for r in rows:
            v.addLayout(r)
        inside.setVisible(fold.isChecked())
        fold.toggled.connect(inside.setVisible)
        fold.toggled.connect(lambda on: self.change(f"unfolded.{key}", on))

        def restore():
            for p in paths:
                value = copy.deepcopy(get_path(settings.DEFAULTS, p))
                set_path(self.cfg, p, value)
                for s, n in zip(spin_of.get(p, ()), value if isinstance(value, list) else [value]):
                    s.blockSignals(True)                   # 全部換好再一次存檔
                    s.setValue(n)
                    s.blockSignals(False)
            if aim:
                aim.group.button(int(self.cfg["gauge"]["aim"] == "outer")).setChecked(True)
            self.save()

        reset.clicked.connect(restore)
        self.folds[key], self.resets[key] = fold, (reset, paths)
        head = QHBoxLayout()
        head.addWidget(fold, 1)
        head.addWidget(reset)
        return Card(head, inside, spacing=8)

    def refresh_resets(self):
        """已經是預設值的那組，還原按鈕變灰。"""
        for button, paths in self.resets.values():
            button.setEnabled(any(get_path(self.cfg, p) != get_path(settings.DEFAULTS, p) for p in paths))

    def change(self, path, value):
        set_path(self.cfg, path, value)
        self.save()

    def save(self):
        self.refresh_resets()
        try:
            settings.save(self.cfg)
        except OSError as e:
            self.log_box.appendPlainText(f"設定沒有存成功：{e}")

    def change_spin(self, path, spins):
        vals = [round(s.value(), 3) for s in spins]
        if len(vals) == 2:
            self.change(path, sorted(vals))        # 兩格打反了也能用
        else:
            self.change(path, type(get_path(settings.DEFAULTS, path))(vals[0]))

    def change_keep(self, v):
        self.change("rechallenge_min", int(v))
        if not (self.thread and self.thread.is_alive()):
            self.set_running(False)                    # 首頁的說明跟著顯示新的數字

    def change_until(self, on):
        self.change("until_low", on)
        self.set_running(False)

    def reset_scale(self):
        if self.size_box.isEnabled():
            self.change_scale(1.0)

    def apply_typed(self):
        """套用框框裡輸入的大小。"""
        self.typing.stop()
        focus = self.size_box.hasFocus()
        self.change_scale(round(self.size_box.value()) / 100)
        if focus:
            self.size_box.setFocus()                   # 畫面重建過，讓使用者可以接著打
            self.size_box.lineEdit().end(False)

    def change_scale(self, scale):
        """立刻換成新的大小：重建畫面，把原本顯示的內容放回去，視窗照比例縮放。執行中這個選項是關著的。"""
        self.typing.stop()
        ratio = scale / theme.S
        self.change("ui_scale", scale)
        if ratio == 1:
            self.size_box.blockSignals(True)           # 打了別的數字又點回目前的大小
            self.size_box.setValue(scale * 100)
            self.size_box.blockSignals(False)
            return
        if self.size() != self.fitted and not (self.isMaximized() or self.isFullScreen()):
            self.base = (self.width() / theme.S, self.height() / theme.S)      # 使用者自己拉過視窗
        tab = self.pages.currentIndex()
        scroll = self.pages.currentWidget().verticalScrollBar().value()
        info, items = {k: v.text() for k, v in self.info.items()}, self.items
        log, hint, left = self.log_box.toPlainText(), self.hint.text(), self.meter.value
        self.setUpdatesEnabled(False)                  # 換好才一次畫出來，不會閃
        try:
            theme.set_scale(scale)
            self.build(tab)
            for k, text in info.items():
                self.info[k].setText(text)
            self.show_order(items)
            self.meter.set(left)
            self.hint.setText(hint)
            self.log_box.setPlainText(log)
            self.fit()
        finally:
            self.setUpdatesEnabled(True)
        QTimer.singleShot(0, self, lambda: self.restore_view(round(scroll * ratio)))

    def restore_view(self, scroll):
        """版面排好後，捲回原本看的位置；紀錄捲到最新一行。"""
        self.pages.currentWidget().verticalScrollBar().setValue(scroll)
        bar = self.log_box.verticalScrollBar()
        bar.setValue(bar.maximum())

    def change_theme(self, i):
        self.change("theme", ("dark", "light")[i])
        self.apply_theme()

    def change_dry(self, on):
        self.change("dry_run", on)
        self.set_running(False)

    # ---- 執行 ----
    def start(self):
        if self.thread and self.thread.is_alive():
            return
        if self.typing.isActive():
            self.apply_typed()
        self.stop.clear()
        self.notice = None
        for k in self.info.values():
            k.setText("—")
        self.show_order([])
        self.set_running(True)
        self.thread = threading.Thread(target=self.work, args=(copy.deepcopy(self.cfg),), daemon=True)
        self.thread.start()

    def work(self, cfg):
        emit = self.bridge.message.emit
        log = None
        try:
            import ask
            import bot
            import game
            import vision
            log = bot.RunLog(emit)
            if not cfg["dry_run"] and not game.is_admin():
                raise game.GameError("沒有系統管理員權限，遊戲收不到輸入。請用 啟動咖啡.bat 開啟")
            g, eyes = game.Game(cfg, self.stop), vision.Vision(cfg["match"])
            g.any_ratio, g.splits = True, bot.SPLITS           # 視窗不是 16:9 時，自動挑認得出畫面的版面
            g.judge = eyes.layout_score
            g.focus()
            bot.Bot(cfg, g, eyes, ask.Asker(cfg["deepseek"], log), log, emit).run()
        except Exception as e:
            say = log or (lambda m: emit("log", m))
            if type(e).__name__ == "Stopped":
                say("已停止")
            elif type(e).__name__ in ("GameError", "NotReady", "ValueError", "FileNotFoundError"):
                say(f"停止：{e}")
            else:
                say("程式發生錯誤：\n" + traceback.format_exc())
        finally:
            if log:
                log.close()
            emit("done", None)

    def request_stop(self):
        if self.thread and self.thread.is_alive():
            self.stop.set()
            self.state.setText("停止中…")
            self.dot.set("amber")

    def poll_hotkey(self):
        from game import key_down
        down = key_down(VK_F12)
        if down and not self.was_down:
            self.request_stop()
        self.was_down = down

    def set_running(self, on):
        dry = self.cfg["dry_run"]
        self.start_btn.setEnabled(not on)
        self.stop_btn.setEnabled(on)
        until = self.cfg["until_low"]
        for w in (self.rounds, self.less, self.more):
            w.setEnabled(not on and not until)            # 打到領不了獎為止時不看局數
        for w in (self.dry, self.until, self.size_box, self.size_pick):
            w.setEnabled(not on)
        self.until_note.setText(f"打開後不看局數，空閒行程不到 {self.cfg['rechallenge_min']} 點就停（領獎下限在設定頁改）")
        self.state.setText(("模擬中" if dry else "執行中") if on else "待命")
        self.dot.set("green" if on else "muted")
        need = self.cfg["rechallenge_min"]
        if on:
            hint = ("模擬模式：只看不按。請切到遊戲" if dry else
                    "請切到遊戲並站在咖啡機前，最多等 10 秒看到「F｜咖啡工坊」提示才會開始。F12 停止")
        else:
            hint = ("模擬模式：不會動到滑鼠鍵盤" if dry else
                    f"按下開始後最多等 10 秒才開始，請切到遊戲並站在咖啡機前。空閒行程不到 {need} 點"
                    + ("就停" if until else "不領獎，局數照樣打完"))
        self.hint.setText(hint)

    def on_message(self, kind, data):
        if kind == "log":
            self.log_box.appendPlainText(data)
        elif kind == "status":
            self.info["step"].setText(data["step"])
            self.meter.set(data["timer"] or 0)
        elif kind == "order":
            self.show_order(data)
        elif kind == "round":
            self.info[kind].setText(f"{data[0]}/{data[1]}")
        elif kind == "stamina":
            self.info[kind].setText(data)
        elif kind == "served":
            self.info[kind].setText(f"{data} 杯")
        elif kind == "notice":
            self.notice = data
            self.hint.setText(data)
        elif kind == "done":
            self.set_running(False)
            if self.notice:                            # 停止原因留在畫面上，下次按開始才清掉
                self.hint.setText(self.notice)

    def open_logs(self):
        from bot import LOGS
        LOGS.mkdir(exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(LOGS)))

    def closeEvent(self, e):
        if self.typing.isActive():                     # 剛打完大小就關掉，也要存到
            self.typing.stop()
            self.change("ui_scale", round(self.size_box.value()) / 100)
        self.stop.set()
        if self.thread:
            self.thread.join(3)
        super().closeEvent(e)


def make_app():
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyle("Fusion")
    font = QFont()
    font.setFamilies(theme.FONTS)
    app.setFont(font)
    return app


def main():
    import game
    os.chdir(settings.HERE)
    game.enable_dpi_awareness()
    try:
        cfg, err = settings.load(), None
    except settings.ConfigError as e:
        cfg, err = None, e
    app = make_app()
    if err:
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.critical(None, "設定檔有問題", str(err))
        return 1
    if not settings.CONFIG.exists():
        settings.save(cfg)
    w = Window(cfg)
    w.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
