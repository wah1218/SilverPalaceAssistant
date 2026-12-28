"""每個功能頁共用的部分：標題與開始、執行狀況、可摺疊的詳細設定、DeepSeek。

畫面隨時可能重建（改大小、換外觀），所以要留著的資料都放在功能物件上，不放在元件裡。
"""
import copy
from collections import deque

from gui import get_path, row, set_path
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices, QTextCursor
from PySide6.QtWidgets import QHBoxLayout, QPlainTextEdit, QVBoxLayout, QWidget

import sp_help
import sp_motion
import sp_report
import sp_settings
from sp_motion import Card
from sp_page import Page, head
from theme import Button, Fold, Number, Switch, label, px

LOG_LINES = 1000


class CannotStart(Exception):
    pass


class Section(QWidget):
    """「詳細設定」裡的一段，用法和 Card 一樣，只是沒有底色。"""

    def __init__(self, *rows):
        super().__init__()
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(px(22), 0, 0, px(4))
        self.box.setSpacing(px(8))
        for r in rows:
            self.box.addWidget(r) if isinstance(r, QWidget) else self.box.addLayout(r)


class Feature:
    key = title = note = short = icon = ""          # short 是左邊清單的短說明
    store = None                                    # 該功能自己的設定模組（要有 load / DEFAULTS）
    groups = ()                                     # 詳細設定，格式同咖啡的 GROUPS
    logs = None                                     # 紀錄資料夾
    hold = ""                                       # 有字就先鎖住「開始」，按鈕上顯示這個原因
    one_details = False                             # 所有詳細設定外面再包一個大摺疊
    warm = None                                     # 按開始到第一次操作，平常大約幾秒；None = 不用等，或還沒量過。實際跑過後改用量到的
    dry_name, dry_off = "模擬模式", "關掉模擬，直接開始"      # 開著模擬按開始時，提醒裡的叫法
    dry_keep, dry_note = "照樣模擬", "只會說明會做什麼，不會動到滑鼠鍵盤。"
    fresh, faded = 0.0, False                       # 結果字還要留幾秒；已經消失了沒
    warming, heard = False, ""                      # 按了開始、還沒真的操作；執行的程序最近說了什麼

    def __init__(self, app):
        self.app, self.cfg, self.error, self.message = app, None, "", ""
        self.log, self.widgets, self.locked = deque(maxlen=LOG_LINES), {}, []
        self.reset_live()
        self.reload()

    # ---- 各功能要自己寫的 ----
    def reset_live(self):
        """開始執行前，把執行狀況清成還沒有資料。"""

    def options(self):
        """常用設定的卡片。"""
        return []

    def more_options(self):
        """「詳細設定」最前面的項目，每一個用 self.part() 包起來。"""
        return []

    def status_rows(self):
        """執行狀況裡，紀錄上面的內容。"""
        return []

    def show_live(self):
        """把目前的執行狀況填到畫面上。"""

    def receive(self, kind, data):
        """收到執行中的消息。"""

    def idle_hint(self):
        return ""

    def running_hint(self):
        return ""

    def running_text(self):
        return "執行中"

    def simulated(self):
        """現在是不是模擬模式；沒有模擬模式的功能（或設定檔壞掉）回傳 None。"""
        return self.cfg.get("dry_run") if self.cfg else None

    def simulate(self, on):
        """切換模擬模式，畫面上的開關一起變。"""
        self.widgets["dry"].setChecked(on)

    def result_text(self):
        """順利跑完時，通知裡要寫的結果。"""
        return self.message or "全部做完了"

    def entries(self):
        """每一項的結果 [(名稱, 結果, 原因), …]，寫進日誌。"""
        return []

    def begins(self, kind, data):
        """這個消息是不是代表已經開始真的操作。"""
        return True

    def waiting(self):
        """比平常久的時候，白話說在等什麼。"""
        w = self.heard
        return ("程式啟動" if not w else "遊戲回到最前面" if "前景" in w or "最前面" in w else
                "操作滑鼠鍵盤的程式啟動" if "要啟動操作" in w else "遊戲畫面變成認得的樣子")

    def seconds(self):
        """按開始到第一次操作，平常大約幾秒。"""
        return self.app.cfg["warm"].get(self.key, self.warm)

    def about_seconds(self):
        """「大約 10 秒」；沒有量過就是空的。"""
        return f"大約 {max(5, 5 * round(s / 5))} 秒" if (s := self.seconds()) else ""

    def warm_text(self):
        if self.seconds() and self.app.waited() > max(15, 2.5 * self.seconds()):
            return f"比平常久，正在等：{self.waiting()}"
        return f"準備中，{self.about_seconds()}後開始" if self.seconds() else "準備中，正在看遊戲現在的畫面"

    def finish(self):
        """跑完了：結果字從現在開始計時。"""
        self.fresh, self.faded = float(self.app.cfg["fade_after"]), False
        self.show_live()

    def hide_results(self):
        self.fresh, self.faded = 0.0, True
        self.show_live()

    def result_labels(self):
        return [w for k, w in self.widgets.items() if k.startswith("result.")]

    def wants(self, kind):
        """這種提示要不要跳出來（done 跑完、stuck 停住或需要處理）。預設都要。"""
        return True

    def request(self):
        return {"cfg": copy.deepcopy(self.cfg)}

    def write(self, cfg, top):
        """存檔；top 是改到的最上層項目。"""
        self.store.save(cfg)

    # ---- 設定 ----
    def reload(self):
        """重新讀設定檔（可能被別的地方改過）。回傳內容有沒有變。"""
        if self.store is None:
            return False
        old = self.cfg
        try:
            self.cfg, self.error = self.store.load(), ""
        except (self.store.ConfigError, OSError, UnicodeDecodeError) as e:
            self.error = f"設定檔有問題：{e}"
        return self.cfg != old

    def change(self, path, value):
        self.change_many({path: value})

    def change_many(self, values):
        """改設定並立刻存檔。存之前重讀檔案，只換改到的項目，不蓋掉別處的修改。"""
        for p, v in values.items():
            set_path(self.cfg, p, copy.deepcopy(v))
        try:
            disk = self.store.load()
            for p, v in values.items():
                set_path(disk, p, copy.deepcopy(v))
            for top in {p.split(".")[0] for p in values}:
                self.write(disk, top)
            self.unsaved = False
        except (OSError, UnicodeDecodeError, self.store.ConfigError) as e:
            self.unsaved = True
            self.say(f"設定沒有存成功：{e}")
        self.after_change(values)
        self.refresh()

    unsaved = False

    def after_change(self, values):
        """設定改好之後；values 是改到的 {路徑: 值}。"""

    # ---- 這一頁恢復預設 ----
    keep = ("dry_run", "theme", "ui_scale", "unfolded", "window")      # 不算這一頁的設定，不會動
    before = None                                   # 剛才恢復預設之前的設定，可以復原

    def values(self):
        """這一頁所有可以恢復的設定，和它們的預設值。沒有就回傳空的。"""
        if self.store is None or self.cfg is None:
            return {}, {}
        keys = [k for k in self.store.DEFAULTS if k not in self.keep]
        return {k: copy.deepcopy(self.cfg[k]) for k in keys}, {k: copy.deepcopy(self.store.DEFAULTS[k]) for k in keys}

    def put_values(self, values):
        self.change_many(values)

    def reset_page(self):
        now, default = self.values()
        sync = self.app.cfg["floor_sync"]
        self.app.remember("floor_sync", False)        # 只恢復這一頁：不能連帶改到另一頁的領獎下限
        self.put_values(default)
        self.before = (now, sync)
        self.app.rebuild()

    def undo_reset(self):
        (now, sync), self.before = self.before, None
        self.put_values(now)
        self.app.remember("floor_sync", sync)
        self.app.rebuild()

    def reset_row(self):
        self.reset_btn, self.reset_note = Button("恢復預設", width=104), label("", "muted", True)
        self.reset_btn.clicked.connect(lambda: self.undo_reset() if self.before else self.app.ask_reset(self))
        line = row("這一頁恢復預設", "", self.reset_btn)
        line.itemAt(0).layout().addWidget(self.reset_note)
        return line

    def show_reset(self):
        if not hasattr(self, "reset_btn"):
            return
        now, default = self.values()
        if self.before and now != default:            # 又改過別的了：復原會蓋掉新的，所以不給復原
            self.before = None
        self.reset_btn.setText("復原" if self.before else "恢復預設")
        self.reset_btn.setEnabled(self.app.current is None and (now != default or self.before is not None))
        self.reset_note.setText("已經恢復，按「復原」可以回到剛才的設定" if self.before else "現在都是預設值" if now == default else
                                "只恢復這一頁。模擬模式、API Key、分類和紀錄都不會動")

    def where(self):
        """停下來時停在哪一步；不知道就是空的。"""
        step = str(getattr(self, "step", "") or getattr(self, "live", {}).get("step", ""))
        return "" if step in ("—", "") else step

    def hands_off(self, text):
        """執行中的說明：動滑鼠會怎麼樣。"""
        return f"{text}。你動滑鼠就會先暫停" if self.app.cfg["hold_on"] else f"{text}，請不要動滑鼠"

    # ---- 畫面 ----
    def build(self):
        self.widgets, self.locked, self.resets = {}, [], {}
        self.start_btn = Button("開始", True, 120)
        self.start_btn.clicked.connect(lambda: self.app.start(self))
        self.hint = label("", "muted", True)
        self.hint.setMinimumHeight(px(18))            # 沒有字時也留一行，下面不會跳
        self.area = area = Page(head(self.title, self.note, self.start_btn, self.hint))
        box = area.box
        if first := sp_help.first_card(self.app, self.key):
            box.addWidget(first)
        if self.cfg is None:                          # 設定檔壞掉：說明原因，其他功能照常能用
            again = Button("重新讀取")
            again.clicked.connect(self.app.rebuild_after_reload)
            box.addWidget(Card(row("設定檔讀不進來", self.error, again)))
        else:
            for card in self.options():
                box.addWidget(card)
        box.addWidget(self._status_card())
        if self.cfg is not None:
            parts = self.more_options() + [self.group_card(*g) for g in self.groups] + self.extra_cards()
            if self.one_details:
                f, inside, v = self.fold("details", "詳細設定")
                v.setSpacing(px(4))
                for part in parts:
                    v.addWidget(part)
                parts = [Card(f, inside, spacing=8)]
            for part in parts:
                box.addWidget(part)
            if self.values()[1]:
                box.addWidget(Card(self.reset_row()))
        box.addStretch(1)
        self.show_live()
        self.refresh()
        return area

    def extra_cards(self):
        return []

    def fold(self, name, title, opened=False):
        """會記住開合的標題。"""
        key = f"{self.key}.{name}"
        f = Fold(title, self.app.cfg["unfolded"].get(key, opened))
        inside = QWidget()
        v = QVBoxLayout(inside)
        v.setContentsMargins(0, px(4), 0, 0)
        v.setSpacing(px(14))
        sp_motion.shown(inside, f.isChecked())
        f.toggled.connect(lambda on: sp_motion.reveal(inside, on, inside.parentWidget().box.contentsRect().width()))
        f.toggled.connect(lambda on: self.app.remember_fold(key, on))
        self.widgets[f"fold.{name}"] = f
        return f, inside, v

    def part(self, *rows):
        """一個小摺疊：平常是一張卡片；包在「詳細設定」裡時是縮排的一段，不再疊一層卡片。"""
        return Section(*rows) if self.one_details else Card(*rows, spacing=8)

    def _status_card(self):
        f, inside, v = self.fold("status", "執行狀況", True)
        for r in self.status_rows():
            v.addLayout(r)
        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumBlockCount(LOG_LINES)
        self.log_box.setFixedHeight(px(220))
        self.log_box.setPlainText("\n".join(self.log))
        self.log_box.moveCursor(QTextCursor.MoveOperation.End)
        btn = Button("打開紀錄資料夾")
        btn.clicked.connect(self.open_logs)
        trouble = Button("打開問題紀錄")
        trouble.clicked.connect(open_reports)
        v.addLayout(row("紀錄", "異常停住時會自動存一包問題紀錄", trouble, btn))
        v.addWidget(self.log_box)
        self.status_inside, self.status_card = inside, Card(f, inside, spacing=8)
        return self.status_card

    def show_result(self):
        """展開「執行狀況」、捲過去並標亮：從最近結果、提示、日誌點過來時用。"""
        f = self.widgets["fold.status"]
        if not f.isChecked():
            f.blockSignals(True)
            f.setChecked(True)
            f.blockSignals(False)
            self.status_inside.setVisible(True)
            self.app.remember_fold(f"{self.key}.status", True)
        self.area.show_card(self.status_card)

    def group_card(self, key, title, fields):
        """一組可以摺疊的詳細設定。fields：(路徑, 標題, 說明, 最小, 最大, 每格, 小數位)；最小、最大可以各給兩個（左格, 右格）。"""
        f, inside, v = self.fold(key, title)
        for path, name, note, lo, hi, step, digits in fields:
            value = get_path(self.cfg, path)
            vals = value if isinstance(value, list) else [value]
            los, his = (x if isinstance(x, tuple) else (x, x) for x in (lo, hi))
            spins = [Number(n, a, b, step, digits) for n, a, b in zip(vals, los, his)]
            for s in spins:
                s.setAccessibleName(name)
                s.valueChanged.connect(lambda _, p=path, w=spins: self.change_spin(p, w))
            self.widgets[path] = spins
            v.addLayout(row(name, note, *(spins if len(spins) == 1 else (spins[0], label("到", "muted"), spins[1]))))
        paths = [x[0] for x in fields] + self.group_extra(key, v)
        reset = Button("還原預設", width=104)
        reset.setAccessibleName(f"{title} 還原預設")
        reset.clicked.connect(lambda: self.restore(paths))
        self.resets[key] = (reset, paths)
        head = QHBoxLayout()
        head.addWidget(f, 1)
        head.addWidget(reset)
        return self.part(head, inside)

    def group_extra(self, key, box):
        """某組詳細設定裡，數字以外的選項。回傳它們的路徑，還原預設時一起還原。"""
        return []

    def restore(self, paths):
        self.change_many({p: get_path(self.store.DEFAULTS, p) for p in paths})
        self.app.rebuild()

    def change_spin(self, path, spins):
        vals = [round(s.value(), 3) for s in spins]
        default = get_path(self.store.DEFAULTS, path)
        self.change(path, sorted(vals) if len(vals) == 2 else type(default)(vals[0]))      # 兩格打反了也能用

    def deepseek_card(self, note):
        """這個功能要不要用 DeepSeek。金鑰是共用的，放在介面設定。"""
        f, inside, v = self.fold("deepseek", "DeepSeek 備援")
        sw = self.widgets["deepseek"] = Switch(self.cfg["deepseek"]["enabled"], "DeepSeek 備援")
        sw.toggled.connect(lambda on: self.change("deepseek.enabled", on))
        v.addLayout(row("使用 DeepSeek", f"{note}；API Key 在「介面設定」", sw))
        return self.part(f, inside)

    # ---- 執行 ----
    def refresh(self):
        """依照是否在執行，更新按鈕、說明與可以改的項目。"""
        if not hasattr(self, "start_btn"):
            return
        running, busy = self.app.current is self, self.app.current is not None
        self.start_btn.setEnabled(not busy and self.cfg is not None and not self.hold)
        self.start_btn.setText(("準備中" if self.warming else "模擬中" if self.simulated() else "執行中") if running else self.hold or "開始")
        if running and self.warming:
            hint = self.hands_off(self.warm_text())
        elif running:
            hint = self.message or self.running_hint()
        elif busy:
            hint = f"「{self.app.current.title}」正在執行，先停止才能開始這個"
        else:
            hint = self.message or (self.idle_hint() if self.cfg is not None else "")
            if not self.message and hint and not self.simulated() and not self.hold and self.start_btn.isEnabled() and self.about_seconds():
                hint += f"。按下後{self.about_seconds()}開始動"
        self.hint.setText(hint)
        for w in self.locked:
            w.setEnabled(not running)
        for button, paths in getattr(self, "resets", {}).values():
            button.setEnabled(any(get_path(self.cfg, p) != get_path(self.store.DEFAULTS, p) for p in paths))
        self.show_reset()

    def say(self, text):
        text = sp_settings.mask(text)
        self.log.extend(text.splitlines() or [""])
        if hasattr(self, "log_box"):
            self.log_box.appendPlainText(text)

    def on_message(self, kind, data):
        if kind == "log":
            self.say(str(data))
        elif kind == "notice":
            self.message = sp_settings.mask(str(data))
            self.refresh()
        else:
            self.receive(kind, data)
            self.show_live()

    def prepare(self):
        """按下開始：重讀設定並清空上次的狀況。設定被別處改過時，畫面會跟著更新。"""
        if self.hold:
            raise CannotStart(f"還不能開始：{self.hold}")
        if self.unsaved:                              # 畫面和檔案不一樣時不能猜要用哪個
            self.change_many({k: v for k, v in self.cfg.items()})
            if self.unsaved:
                raise CannotStart("設定沒有存成功，先不開始。請看紀錄裡的原因")
        changed = self.reload()
        if self.error:
            raise CannotStart(self.error)
        self.message, self.fresh, self.faded, self.heard = "", 0.0, False, ""
        self.reset_live()
        return changed

    def open_logs(self):
        self.logs.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.logs)))


def open_reports():
    sp_report.FOLDER.mkdir(parents=True, exist_ok=True)
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(sp_report.FOLDER)))


def values_row(widgets, items, wide=()):
    """一排「小標題＋數值」。數值元件會存進 widgets。"""
    line = QHBoxLayout()
    for key, title in items:
        v = QVBoxLayout()
        v.setSpacing(px(2))
        widgets[f"live.{key}"] = value = label("—", "value")
        v.addWidget(label(title, "muted"))
        v.addWidget(value)
        line.addLayout(v, 2 if key in wide else 1)
    return line
