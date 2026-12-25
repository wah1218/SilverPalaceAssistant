"""一鍵自動化的流程：照順序一項一項跑，每一項仍然用它自己原本的執行方式。

每一項之前都先確認「前一個程式真的結束了」和「遊戲在大世界」。前一項沒做成時只看畫面、不按鍵，
不在大世界就整串停住。停止鈕和 F12 一律停掉整串。
"""
import time
from datetime import datetime

from PySide6.QtCore import QObject, QTimer

import sp_notify
import sp_proc
import sp_report
import sp_settings

LOADING = 90                    # 認不得的畫面最多等幾秒：離開咖啡工坊後的載入畫面要等它跑完
LOOK_ONLY = 30                  # 前一項沒做成時，只看畫面最多看幾秒
HAND_WAIT = 45                  # 等紅藤的操作程式結束，最多幾秒（它的紀錄要 15 秒才會過期）
OK, SKIPPED, FAILED, STOPPED, NOW, NEXT = "跑完", "跳過", "沒做成", "停住", "進行中", "等待中"


class Chain(QObject):
    """一次執行。jobs 是 [(功能, 要送出的設定), …]，開始後改設定不影響這一次。"""

    def __init__(self, app, auto, jobs):
        super().__init__(app)
        self.app, self.auto, self.jobs = app, auto, jobs
        self.at, self.phase, self.esc = 0, "", True
        self.stopping = self.skipping = False
        self.end = {}
        self.poll = QTimer(self)
        self.poll.setInterval(500)
        self.poll.timeout.connect(self.wait_hand)
        self.file = None
        try:
            folder = auto.logs / f"{datetime.now():%Y%m%d-%H%M%S}"
            folder.mkdir(parents=True, exist_ok=True)
            self.file = folder / "log.txt"
        except OSError:                                 # 紀錄存不了不影響執行
            pass

    @property
    def feature(self):
        return self.jobs[self.at][0]

    def say(self, text):
        text = sp_settings.mask(f"{datetime.now():%H:%M:%S} {text}")
        self.auto.say(text)
        if self.file:
            try:
                with open(self.file, "a", encoding="utf-8") as f:
                    f.write(text + "\n")
            except OSError:
                self.file = None

    # ---- 一步一步 ----
    def begin(self):
        self.auto.results = {f.key: (NEXT, "") for f, _ in self.jobs}
        self.say("這次會跑：" + " → ".join(f.title for f, _ in self.jobs))
        self.prepare()

    def prepare(self):
        """這一項開始之前：先等前一個程式收好，再確認在大世界。"""
        self.app.remember("auto_left", [self.feature.key, f"{datetime.now():%m/%d %H:%M}"])
        self.auto.results[self.feature.key] = (NOW, "")
        self.phase, self.end, self.since, self.app.shot = "wait", {}, time.monotonic(), None
        self.step("準備中")
        self.wait_hand()

    def wait_hand(self):
        if why := sp_proc.hand_alive():
            if time.monotonic() - self.since > HAND_WAIT:
                self.poll.stop()
                return self.halt("tell", why)
            self.step("等紅藤的操作程式結束")
            if not self.poll.isActive():
                self.poll.start()
            return
        self.poll.stop()
        self.phase = "home"
        self.step("確認回到大世界")
        self.app.launch("home", {"esc": self.esc, "restore": self.app.cfg["auto_restore"], "wait": LOADING if self.esc else LOOK_ONLY})

    def run_item(self):
        f, request = self.jobs[self.at]
        self.phase, self.end, self.began = "item", {}, time.time()
        self.say(f"開始 {f.title}")
        self.step("開始")
        self.app.launch(f.key, request)

    def step(self, text):
        self.auto.step = text
        self.show()

    def show(self):
        self.auto.show_live()
        self.app.refresh()

    # ---- 收到消息 ----
    def on_message(self, kind, data):
        if kind == "end":
            self.end = data
            if data["how"] == "trouble":
                self.app.shot = sp_report.capture()
        elif kind == "done":
            (self.home_done if self.phase == "home" else self.item_done)()
        elif self.phase == "home":
            if kind == "status":
                self.step(str(data))
            elif kind in ("log", "notice"):
                self.say(str(data))
        elif kind == "need":
            if data is None:
                self.app.notifier.clear()
            else:
                self.feature.on_message("notice", data)
                self.app.tell(self.auto, "需要你處理", f"{self.feature.title}：{data}", True)
        else:
            self.feature.on_message(kind, data)          # 各功能自己的頁面照樣看得到細節
            if kind in ("log", "notice"):
                self.say(f"{self.feature.title}｜{data}")
            elif kind == "status":
                self.auto.step = str(data["step"] if isinstance(data, dict) else data)
                self.auto.show_live()

    def home_done(self):
        how, why = self.end.get("how", "ok"), self.end.get("why", "")
        if self.stopping or how == "user":
            return self.halt("user")
        if how != "ok":
            return self.halt(how, why)
        if self.skipping:
            return self.record(SKIPPED, "還沒開始就跳過")
        self.run_item()

    def item_done(self):
        f, how, why = self.feature, self.end.get("how", "ok"), self.end.get("why", "")
        if self.stopping or how == "user":
            return self.halt("user")
        if how == "ok":
            return self.record(SKIPPED if self.skipping else OK, f.result_text())
        if how == "trouble":
            self.app.pack(f, why, self.began, self.jobs[self.at][1], quiet=True)
        self.record(FAILED, why)

    def record(self, state, text):
        """記下這一項的結果，接著做下一項。"""
        f, self.skipping, self.esc = self.feature, False, state != FAILED
        text = sp_settings.mask(text)
        self.auto.results[f.key] = (state, text)
        self.say(f"{f.title}：{state}" + (f"（{text}）" if text else ""))
        self.at += 1
        if self.at == len(self.jobs):
            return self.close("ok")
        self.chime("failed" if state == FAILED else "each")
        self.prepare()

    def chime(self, kind):
        """途中只出聲，不跳提示視窗，才不會擋到遊戲畫面。"""
        if self.auto.wants(kind) and self.app.cfg["notify"] and self.app.cfg["sound"]:
            sp_notify.beep(kind == "failed")

    # ---- 使用者的操作 ----
    def stop(self):
        """停掉整串。回傳 True 表示現在沒有程式在跑，已經直接停好了。"""
        self.stopping = True
        if self.phase != "wait":
            return False
        self.poll.stop()
        self.halt("user")
        return True

    def skip(self):
        """跳過目前這一項：做到能安全離開的地方，回大世界後接下一項。"""
        if self.skipping or self.stopping:
            return
        self.skipping = True
        self.say(f"跳過 {self.feature.title}")
        if self.phase == "item":
            self.app.job.skip()
        self.show()

    # ---- 結束 ----
    def halt(self, how, why=""):
        """整串停住；下次可以從這一項接著跑。"""
        f = self.feature
        self.auto.results[f.key] = (STOPPED, sp_settings.mask(why) or "你按了停止")
        self.say(f"停在 {f.title}" + (f"：{why}" if why else ""))
        self.close(how, f"停在「{f.title}」：{why}" if why else "")

    def close(self, how, why=""):
        app, self.phase = self.app, ""
        self.auto.step = "跑完了" if how == "ok" else "停住了"
        if how == "ok":
            app.remember("auto_left", [])
        for f, _ in self.jobs:                          # 各自頁面上的結果字也從現在開始計時
            f.finish()
        app.chain, app.current = None, None
        app.ending = {"how": how, "why": why}
        self.auto.show_live()
        app.refresh()
        app.wrap_up(self.auto)
        app.done.emit(self.auto.key)
        self.deleteLater()

    def drop(self):
        """視窗要關了：不再接下一項。"""
        self.poll.stop()
        self.app.chain = None
