"""更新的畫面：介面設定裡的「版本與更新」，以及蓋在視窗上的詢問、進度、結果。實際換檔在 sp_update。"""
import threading

from gui import row
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QLineEdit

import sp_motion
import sp_proc
import sp_update
from sp_motion import Card
from sp_welcome import Overlay
from theme import Button, label, px


def size_text(n):
    return f"{n / 1048576:.1f} MB" if n >= 104858 else f"{max(1, round(n / 1024))} KB"


def names(items):
    return "、".join(f"{sp_update.PARTS[i['part']]} {i['version']}" for i in items)


class Updater(QObject):
    """一個視窗一個。這四個訊號都從背景送回來。"""
    found = Signal(object, bool)
    finished = Signal(str)
    progress = Signal(object, int)
    fetched = Signal(object, object)

    def __init__(self, app):
        super().__init__(app)
        self.app, self.sheet, self.items, self.note, self.busy, self.waiting, self.checking = app, None, [], "", False, None, False
        self.fetching = None                                # 正在下載的那一次；取消後換掉，晚到的結果就不理
        self.found.connect(self.on_found)
        self.finished.connect(self.on_finished)
        self.progress.connect(self.on_progress)
        self.fetched.connect(self.on_fetched)
        app.done.connect(self.on_feature_done)

    # ---- 介面設定裡的卡片 ----
    def card(self):
        now, old = sp_update.installed(), sp_update.previous()
        self.look = Button("檢查更新")
        self.look.clicked.connect(lambda: self.check(True))
        self.look_note = label("", "muted", True)
        self.source = QLineEdit(self.app.cfg["update_from"])
        self.source.setPlaceholderText("GitHub 倉庫（帳號/名稱）或資料夾")
        self.source.setAccessibleName("更新來源")
        self.source.setFixedHeight(px(38))
        self.source.editingFinished.connect(self.save_source)
        self.back = Button("退回", width=80)
        self.back.setAccessibleName("退回上一版")
        self.back.setEnabled(bool(old))
        self.back.clicked.connect(self.ask_back)
        text = "　".join(f"{sp_update.PARTS[p]} {d['version']}" for p, d in now.items()) or "沒有版本資料"
        why = f"把{sp_update.PARTS[old['part']]}換回 {old['to']}，設定和紀錄不受影響" if old else "更新過之後才能退回"
        self.show_note()
        return Card(label("版本與更新", "section"), row("目前版本", text, self.look), self.look_note, label("更新來源", "label"), self.source, row("退回上一版", why, self.back))

    def show_note(self):
        self.look.setEnabled(not self.checking)
        self.look_note.setText("正在檢查…" if self.checking else self.note)
        sp_motion.shown(self.look_note, bool(self.look_note.text()))

    def save_source(self):
        text = self.source.text().strip().strip('"')
        if text != self.app.cfg["update_from"]:
            self.note = ""
            self.app.cfg["update_skip"] = {}
            self.app.remember("update_from", text)
            self.show_note()

    # ---- 檢查 ----
    def opened(self):
        """視窗打開後：先說這一版新增了什麼，沒有要說的才檢查更新。"""
        if self.app.closing or self.app.welcome or self.sheet:
            return
        if not self.show_news() and self.app.cfg["update_from"]:
            self.check(False)

    def check(self, asked):
        """asked：使用者自己按的，才要說沒有更新或為什麼失敗。"""
        if self.checking or self.sheet:
            return
        if asked:
            self.save_source()
        self.checking, source = True, self.app.cfg["update_from"]
        self.show_note()

        def work():
            try:
                got = sp_update.check(source)
            except Exception as e:
                got = e if isinstance(e, sp_update.UpdateError) else sp_update.UpdateError("檢查更新時出錯，請稍後再試")
            try:
                self.found.emit(got, asked)
            except RuntimeError:                            # 視窗已經關了
                pass
        threading.Thread(target=work, name="update-check", daemon=True).start()

    def on_found(self, got, asked):
        self.checking = False
        if self.app.closing:
            return
        failed = isinstance(got, Exception)
        self.note = str(got) if failed else "" if got else "已經是最新版"
        self.show_note()
        if failed or not got or self.sheet or self.app.welcome:
            return
        if not asked and (self.app.current or all(self.app.cfg["update_skip"].get(i["part"]) == i["version"] for i in got)):
            self.note = f"有新版本：{names(got)}"            # 正在執行，或剛退回這一版：不跳出來打擾
            return self.show_note()
        self.items = got
        self.ask()

    # ---- 蓋在視窗上的提示 ----
    def show(self, *parts, buttons=(), esc=0):
        line = QHBoxLayout()
        line.addStretch(1)
        for b in buttons:
            line.addWidget(b)
        old, new = self.sheet, Overlay(self.app)
        if buttons:                                         # Esc 等於第一顆（或 esc 那一顆）：之後再說、取消、不退回、知道了
            QShortcut(QKeySequence("Escape"), new, buttons[esc].click)
        new.put(Card(*parts, *([line] if buttons else []), spacing=16))
        new.hide()
        self.sheet = new
        self.app.body.setEnabled(False)

        def change():
            if old:
                old.hide()
                old.deleteLater()
            new.show()
            new.raise_()
            if buttons:
                buttons[-1].setFocus()
        sp_motion.crossfade(self.app, change)

    def close(self):
        self.waiting = None
        old, self.sheet = self.sheet, None

        def change():
            old.hide()
            old.deleteLater()
            self.app.body.setEnabled(True)
            self.app.arrive()
        if old:
            sp_motion.crossfade(self.app, change)

    def button(self, text, do, primary=False):
        b = Button(text, primary, 120 if len(text) < 6 else 0)
        b.clicked.connect(do)
        return b

    def ask(self):
        news = []
        for i in self.items:
            news.append(label(f"{sp_update.PARTS[i['part']]}　{i['now']} → {i['version']}（{size_text(i['size'])}）", "section"))
            news.append(label("\n".join(f"・{x}" for x in i["new"]) or "・沒有寫說明", "label", True))
        run = self.app.current
        why = f"「{run.title}」正在執行，要先停止才能更新。" if run else ""
        self.show(label("有新版本", "state"), *news, label(why + "更新後會自動重開，設定、金鑰和紀錄都會留著。", "muted", True),
                  buttons=(self.button("之後再說", self.close), self.button("停止並更新" if run else "更新", self.begin, True)))

    def begin(self):
        """按下更新：有功能在跑就先請它停，停好才開始。"""
        self.when_idle(self.install)

    def when_idle(self, go):
        if self.app.current:
            self.waiting = go
            self.app.request_stop()
            self.show(label("正在停止", "state"), label(f"等「{self.app.current.title}」停好就會繼續。", "muted", True),
                      buttons=(self.button("取消", self.close),))
            return
        if why := self.app.conflict() or sp_proc.hand_alive():
            self.show(label("還不能更新", "state"), label(why, "label", True),
                      buttons=(self.button("之後再說", self.close), self.button("再試一次", lambda: self.when_idle(go), True)))
            return
        go()

    def on_feature_done(self, _):
        if go := self.waiting:
            self.waiting = None
            QTimer.singleShot(0, self, lambda: self.when_idle(go))

    def run(self, title, do):
        """在背景做，期間不能操作、不能關視窗。"""
        self.busy = True
        self.show(label(title, "state"), label("請不要關掉電腦，好了會自動重開。", "muted", True))

        def work():
            try:
                do()
                why = ""
            except sp_update.UpdateError as e:
                why = str(e)
            except Exception as e:
                why = f"更新時出錯（{type(e).__name__}）。請關掉輔助工具再打開一次"
            self.finished.emit(why)
        threading.Thread(target=work, name="update").start()

    def install(self):
        """網路上的先全部下載好，才開始換檔。"""
        items = list(self.items)
        if any(isinstance(i["zip"], str) for i in items):
            self.download(items)
        else:
            self.replace(items)

    def download(self, items):
        """這一步還沒動到任何程式，可以取消，也可以直接關視窗。"""
        mine = self.fetching = threading.Event()
        self.percent = label("已下載 0%", "label")
        self.show(label("正在下載", "state"), self.percent, buttons=(self.button("取消", self.cancel),))
        last = [0]

        def tick(done, total):
            if mine.is_set() or self.app.closing:
                raise sp_update.UpdateError("已取消")
            if (n := done * 100 // total) > last[0]:
                last[0] = n
                self.progress.emit(mine, n)

        def work():
            try:
                got = sp_update.fetch(items, tick)
            except Exception as e:
                got = e if isinstance(e, sp_update.UpdateError) else sp_update.UpdateError(f"下載時出錯（{type(e).__name__}），沒有安裝")
            try:
                self.fetched.emit(mine, got)
            except RuntimeError:                            # 視窗已經關了
                pass
        threading.Thread(target=work, name="update-download", daemon=True).start()

    def cancel(self):
        self.fetching.set()
        self.fetching = None
        self.close()

    def on_progress(self, which, n):
        if which is self.fetching:
            self.percent.setText(f"已下載 {n}%")

    def on_fetched(self, which, got):
        if which is not self.fetching or self.app.closing:
            return
        self.fetching = None
        if isinstance(got, Exception):
            self.on_finished(str(got))
        else:
            self.when_idle(lambda: self.replace(got))       # 下載時可能又開了別的視窗，再確認一次

    def replace(self, items):
        def do():
            for i in items:
                sp_update.install(i, sp_update.try_open)
        self.run("正在更新", do)

    def ask_back(self):
        old = sp_update.previous()
        if not old or self.sheet:
            return
        part = sp_update.PARTS[old["part"]]
        run = self.app.current
        why = f"「{run.title}」正在執行，要先停止。" if run else ""
        self.show(label(f"退回{part} {old['to']}？", "state"),
                  label(f"{why}現在是 {old['from']}。退回後會自動重開，設定、金鑰和紀錄都會留著。", "muted", True),
                  buttons=(self.button("不退回", self.close), self.button("停止並退回" if run else "退回", lambda: self.when_idle(self.go_back), True)))

    def go_back(self):
        old = sp_update.previous()

        def do():
            sp_update.go_back()
            self.app.cfg["update_skip"][old["part"]] = old["from"]          # 剛退回的版本，打開時不要又一直問
            self.app.cfg["seen_version"][old["part"]] = old["to"]
        self.run("正在退回", do)

    def on_finished(self, why):
        self.busy = False
        if why:
            self.show(label("沒有完成", "state"), label(why, "label", True), buttons=(self.button("知道了", self.after_failure, True),))
            return
        self.restart()

    def after_failure(self):
        self.close()
        if self.app.cfg["page"] == "settings":
            QTimer.singleShot(0, self.app, self.app.rebuild)

    def restart(self):
        try:
            sp_update.reopen()
        except OSError:
            self.show(label("已經換好了", "state"), label("沒辦法自動重開，請關掉再打開一次。", "muted", True),
                      buttons=(self.button("關掉", self.app.close, True),))
            return
        self.app.close()

    # ---- 更新後說明新增了什麼（只顯示一次） ----
    def show_news(self):
        now, seen = sp_update.installed(), self.app.cfg["seen_version"]
        fresh = {p: d for p, d in now.items() if seen.get(p) != d["version"]}
        if not fresh:
            return False
        self.app.remember("seen_version", {p: d["version"] for p, d in now.items()})
        parts = []
        for p, d in fresh.items():
            if d["new"]:
                parts += [label(f"{sp_update.PARTS[p]} {d['version']}", "section"), label("\n".join(f"・{x}" for x in d["new"]), "label", True)]
        if parts:
            self.show(label("這一版新增了", "state"), *parts, buttons=(self.button("知道了", self.close, True),))
        return bool(parts)
