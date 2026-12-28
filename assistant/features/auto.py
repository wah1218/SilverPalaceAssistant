"""一鍵自動化：照順序跑咖啡工坊、紅藤秘弈、每日領獎。流程在 sp_chain，這裡只管開關和顯示。

開關存在總介面設定的 auto_*，只影響一鍵自動化。沒改過的小項跟著各自頁面的設定；局數、難度、領獎下限一律用各自頁面的。
"""
import copy

import daily_settings
from gui import row
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout

import daily_flow
import sp_motion
import sp_scarlet
import sp_settings
from sp_chain import FAILED, OK, SKIPPED
from sp_motion import Card
from theme import Button, Switch, label, px

from .base import CannotStart, Feature, values_row
from .daily import CARD, CARD_TITLE, NOTES

ORDER = ("coffee", "scarlet", "daily")                  # 每日一定最後
AGAIN = "assist_again"
SUBS = {                                                # 小項：(代號, 名稱, 說明)
    "coffee": (),
    "scarlet": (("claim", "自動領獎", "會用掉空閒行程；關掉的話，贏了會按「跳過」"), ("roam", "順便領紅藤漫遊", "有紅點才領，免費"),
                ("endless", "過關後打盡頭", "過關後接著打，會花更多時間")),
    "daily": tuple(x for k in daily_settings.ITEM_KEYS for x in
                   ((k, daily_flow.TITLES[k], NOTES.get(k, "")),
                    *(((AGAIN, "再按一次「一鍵協助」", "領完協助獎勵之後接著按"),) if k == "assist" else ()))),
}
TELL = (("done", "全部跑完", "右下角跳出提示，列出每一項的結果", True), ("stuck", "停住，需要你處理", "右下角跳出提示，說明停在哪裡", True),
        ("failed", "有一項沒做成", "只響一聲，接著跑下一項", True), ("each", "每做完一項", "只響一聲，不跳視窗", False))
SKIP_NOTE = {"coffee": "做完這一局就離開，接著跑下一項", "scarlet": "牌局中途不能安全離開，打完這一局才會換下一項", "daily": "做完目前的獎勵就停"}


class Auto(Feature):
    key, title, icon = "auto", "一鍵自動化", "\uE768"
    note, short = "按一次，照順序跑完咖啡工坊、紅藤秘弈、每日領獎", "照順序全部跑完"
    logs = sp_settings.HERE / "logs"

    def reset_live(self):
        self.step, self.results = "—", {}

    def reload(self):
        self.cfg = {}                                   # 開關存在總介面的設定裡
        return False

    def values(self):
        keys = ("auto_on", "auto_sub", "auto_tell", "auto_ask", "auto_restore")
        return {k: copy.deepcopy(self.app.cfg[k]) for k in keys}, {k: copy.deepcopy(sp_settings.DEFAULTS[k]) for k in keys}

    def put_values(self, values):
        for k, v in values.items():
            self.app.remember(k, v)

    # ---- 開關 ----
    def on(self, key):
        return self.app.cfg["auto_on"].get(key, True)

    def page(self, key):
        return self.app.pages[key]

    def own(self, key, sub):
        """各自頁面上，這個小項現在的設定。"""
        cfg = self.page(key).cfg or self.page(key).store.DEFAULTS
        return cfg["items"][sub] if key == "daily" and sub != AGAIN else cfg[sub]

    def sub(self, key, sub):
        return self.app.cfg["auto_sub"].get(f"{key}.{sub}", self.own(key, sub))

    def wants(self, kind):
        return self.app.cfg["auto_tell"].get(kind, next(on for k, _, _, on in TELL if k == kind))

    def put(self, name, key, on):
        self.app.remember(name, {**self.app.cfg[name], key: on})
        self.refresh()

    def items(self):
        """每日領獎這次要領的項目。"""
        return [k for k in daily_settings.ITEM_KEYS if self.sub("daily", k)]

    def plan(self, first=None):
        """這次會跑哪些，照順序。first：從哪一項接著跑。"""
        keys = ORDER[ORDER.index(first):] if first in ORDER else ORDER
        return [k for k in keys if self.on(k) and (k != "daily" or self.items())]

    # ---- 要送出的設定：只改副本，各自頁面的設定不變 ----
    def scarlet_cfg(self):
        return {**self.page("scarlet").cfg, **{s: self.sub("scarlet", s) for s, *_ in SUBS["scarlet"]}}

    def request_for(self, key):
        f = self.page(key)
        if key == "scarlet":
            return {"args": sp_scarlet.args(self.scarlet_cfg())}
        req = f.request()
        req["cfg"]["dry_run"] = False                   # 模擬不會自己結束，也做不完整串
        if key == "coffee":
            req["cfg"]["auto_travel"] = True            # 每一項都從大世界開始，一定要自己走過去
        else:
            req["cfg"]["items"] = {**req["cfg"]["items"], **{k: self.sub("daily", k) for k in daily_settings.ITEM_KEYS}}
            req["cfg"][AGAIN] = self.sub("daily", AGAIN)
        return req

    def jobs(self, first=None, without=()):
        """按下開始：重讀各功能的設定並檢查，回傳 [(功能, 設定), …]。without：只有這一次不跑的。"""
        plan = [k for k in self.plan(first) if k not in without]
        if not plan:
            raise CannotStart("至少打開一項才能開始")
        self.changed = False
        for key in plan:
            f = self.page(key)
            try:
                self.changed |= Feature.prepare(f)
                if key == "scarlet" and (why := sp_scarlet.problem(self.scarlet_cfg())):
                    raise CannotStart(why)
            except CannotStart as e:
                raise CannotStart(f"{f.title}：{e}") from e
        return [(self.page(k), copy.deepcopy(self.request_for(k))) for k in plan]

    # ---- 說明文字 ----
    def about(self, key):
        """一句話說明這一項會做什麼。"""
        c = self.page(key).cfg
        if c is None:
            return "設定檔讀不進來"
        if key == "coffee":
            return "打到領不了獎為止" if c["until_low"] else f"{int(c['rounds'])} 局"
        if key == "scarlet":
            return sp_scarlet.summary(c)
        n = len(self.items())
        return f"{n} 項獎勵" if n else "小項全關了，這次不跑"

    def simulating(self, plan):
        """各自頁面設成模擬的：這裡會真的操作，每次都要先講。"""
        return [k for k in plan if (self.page(k).cfg or {}).get("dry_run")]

    def warnings(self, plan):
        """開始前要先知道的事。"""
        out = []
        if {"coffee", "scarlet"} <= set(plan) and self.sub("scarlet", "claim"):
            out.append("咖啡工坊先跑，會先用掉空閒行程（體力）；剩下不夠時，紅藤秘弈照樣打牌，但領不了獎。")
        return out

    # ---- 畫面 ----
    def options(self):
        w = self.widgets
        self.now, self.now_note = label("", "section"), label("", "muted", True)
        w["skip"], w["resume"] = Button("跳過這項", width=120), Button("接著跑", width=120)
        w["skip"].clicked.connect(lambda: self.app.chain and self.app.chain.skip())
        w["resume"].clicked.connect(lambda: self.app.start(self, self.left()))
        words, line = QVBoxLayout(), QHBoxLayout()
        words.addWidget(self.now)
        words.addWidget(self.now_note)
        line.addLayout(words, 1)
        line.addWidget(w["skip"])
        line.addWidget(w["resume"])
        self.now_card = Card(line)
        return [self.now_card] + [self.item_card(n, k) for n, k in enumerate(ORDER, 1)] + [self.tell_card()]

    def switch(self, name, title, value, do):
        s = self.widgets[name] = Switch(value, title)
        s.toggled.connect(do)
        self.locked.append(s)
        return s

    def item_card(self, n, key):
        f = self.page(key)
        head, inside, v = self.fold(key, f"{n}　{f.title}")
        line = QHBoxLayout()
        line.addWidget(head, 1)
        self.widgets[f"about.{key}"] = about = label("", "muted")
        line.addWidget(about)
        res = self.widgets[f"result.{key}"] = label("", "label")
        res.setFixedWidth(px(56))                       # 字出現、消失時，旁邊不會跳
        res.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        line.addWidget(res)
        line.addWidget(self.switch(f"on.{key}", f.title, self.on(key), lambda on: self.put("auto_on", key, on)))
        go = Button("去調整", width=104)
        go.setAccessibleName(f"{f.title} 去調整")
        go.clicked.connect(lambda: self.app.open_page(key))
        v.addLayout(row("其他設定" if key == "daily" else "局數和其他設定", {"coffee": "用咖啡工坊那一頁的設定；一定會自己從大世界走過去", "scarlet": "對手、難度、局數、領獎下限用紅藤秘弈那一頁的設定",
                                    "daily": "速度和辨識用每日領獎那一頁的設定"}[key], go))
        if key == "daily":                              # 月卡只有一個開關，這裡只說明，不另外放
            self.widgets["card"] = state = label("", "muted")
            v.addLayout(row(CARD_TITLE, "整串開始前就會先領；開關在每日領獎那一頁", state))
        if not SUBS[key]:
            return Card(line, inside, spacing=8)
        every, none = Button("全部打開", width=104), Button("全部關閉", width=104)
        for b, on in ((every, True), (none, False)):
            b.setAccessibleName(f"{f.title} {b.text()}")
            b.clicked.connect(lambda _, on=on: self.all_subs(key, on))
            self.widgets[f"{'all' if on else 'none'}.{key}"] = b
            self.locked.append(b)
        v.addLayout(row("要做的小項", "只影響一鍵自動化；沒改過的，跟著那一頁的設定", every, none))
        for sub, title, note in SUBS[key]:
            v.addLayout(row(title, note, self.switch(f"sub.{key}.{sub}", title, self.sub(key, sub),
                                                     lambda on, s=sub: self.put("auto_sub", f"{key}.{s}", on))))
        return Card(line, inside, spacing=8)

    def all_subs(self, key, on):
        for sub, *_ in SUBS[key]:
            self.widgets[f"sub.{key}.{sub}"].setChecked(on)

    def tell_rows(self):
        """每一種通知各一個開關。第一次開始前的說明也用這幾列。"""
        out = []
        for kind, title, note, _ in TELL:
            s = Switch(self.wants(kind), title)
            s.toggled.connect(lambda on, k=kind: self.set_tell(k, on))
            out.append((kind, s, row(title, note, s)))
        return out

    def set_tell(self, kind, on):
        self.put("auto_tell", kind, on)
        s = self.widgets.get(f"tell.{kind}")
        if s and s.isChecked() != on:
            s.setChecked(on)

    def tell_card(self):
        head, inside, v = self.fold("tell", "通知與自動動作")
        for kind, s, line in self.tell_rows():
            self.widgets[f"tell.{kind}"] = s
            v.addLayout(line)
        self.tell_note = label("", "muted", True)
        v.addWidget(self.tell_note)
        v.addLayout(row("遊戲縮到最小時叫回來", "每一項開始前檢查；關掉的話，遇到縮小會停住並通知你",
                        self.switch("restore", "遊戲縮到最小時叫回來", self.app.cfg["auto_restore"], lambda on: self.app.remember("auto_restore", on))))
        v.addLayout(row("開始前先列出這次會跑哪些", "確認後才會開始",
                        self.switch("ask", "開始前先列出這次會跑哪些", self.app.cfg["auto_ask"], lambda on: self.app.remember("auto_ask", on))))
        return Card(head, inside, spacing=8)

    def status_rows(self):
        self.widgets["live.results"] = label("—", "label", True)
        v = QVBoxLayout()
        v.addWidget(label("各項結果", "muted"))
        v.addWidget(self.widgets["live.results"])
        return [values_row(self.widgets, (("step", "目前步驟"), ("count", "進度")), ("step",)), v]

    def show_live(self):
        if "live.step" not in self.widgets:
            return
        done = sum(s in (OK, SKIPPED, FAILED) for s, _ in self.results.values())
        self.widgets["live.step"].setText(self.shorten(self.step))
        self.widgets["live.count"].setText(f"{done}／{len(self.results)} 項" if self.results else "—")
        self.widgets["live.results"].setText(self.lines() or "—")
        for key in ORDER:
            self.widgets[f"result.{key}"].setText("" if self.faded else self.results.get(key, ("",))[0])

    @staticmethod
    def shorten(text):
        return text if len(text) <= 24 else text[:23] + "…"

    def lines(self):
        return "\n".join(f"{self.page(k).title}：{s}" + (f"（{t}）" if t else "") for k, (s, t) in self.results.items())

    def entries(self):
        return [(self.page(k).title, s, t) for k, (s, t) in self.results.items()]

    def begins(self, kind, data):
        c = self.app.chain
        return c is not None and c.phase == "item" and c.feature.begins(kind, data)

    def left(self):
        """上次停在哪一項；沒有，或後面都關掉了，回傳 None。"""
        left = self.app.cfg["auto_left"]
        return left[0] if left and self.plan(left[0]) else None

    def refresh(self):
        super().refresh()
        if "skip" not in self.widgets:
            return
        chain, plan = self.app.chain, self.plan()
        for key in ORDER:
            self.widgets[f"about.{key}"].setText(self.about(key) if self.on(key) else "這次不跑")
        self.widgets["card"].setText("會先領" if self.app.cfg[CARD] else "不領")
        notify, sound = self.app.cfg["notify"], self.app.cfg["sound"]
        self.tell_note.setText("「介面設定」的電腦通知關著，現在都不會通知" if not notify else "「介面設定」的提示音關著，不會響" if not sound else "")
        sp_motion.shown(self.tell_note, bool(self.tell_note.text()))
        if self.app.current is None and not plan:
            self.start_btn.setEnabled(False)
        left = None if self.app.current else self.left()
        for w, on in ((self.now_card, bool(chain or left)), (self.widgets["skip"], chain is not None), (self.widgets["resume"], left is not None)):
            sp_motion.shown(w, on)
        if chain:
            f = chain.feature
            self.now.setText(f"第 {chain.at + 1}／{len(chain.jobs)} 項　{f.title}")
            self.now_note.setText("會跳過：" + SKIP_NOTE[f.key] if chain.skipping else SKIP_NOTE[f.key])
            self.widgets["skip"].setEnabled(not chain.skipping and not chain.stopping)
        elif left:
            self.now.setText(f"上次停在「{self.page(self.app.cfg['auto_left'][0]).title}」")
            self.now_note.setText(f"{self.app.cfg['auto_left'][1]}　先讓遊戲回到大世界，再按接著跑：" + " → ".join(self.page(k).title for k in self.plan(left)))

    # ---- 說明與結果 ----
    def simulated(self):
        return None

    def idle_hint(self):
        plan = self.plan()
        return "會真的操作遊戲：" + " → ".join(self.page(k).title for k in plan) if plan else "至少打開一項才能開始"

    def running_hint(self):
        return self.hands_off("正在操作遊戲") + "。按 F12 會停掉整串"

    def running_text(self):
        c = self.app.chain
        return f"第 {c.at + 1}／{len(c.jobs)} 項：{c.feature.title}" if c else "執行中"

    def warm_text(self):
        c = self.app.chain
        return (f"第 {c.at + 1}／{len(c.jobs)} 項：{c.feature.title}，" if c else "") + super().warm_text()

    def result_text(self):
        return self.lines()

    def ask(self, first):
        """開始前：列出這次會跑哪些。第一次還會說明會跳哪些通知，當場就能關。"""
        up, plan, new = self.app.updater, self.plan(first), not self.app.cfg["auto_seen"]
        parts = [label("這次會照順序跑", "state"),
                 label("\n".join(f"{n}　{self.page(k).title}　{self.about(k)}" for n, k in enumerate(plan, 1)), "label", True)]
        parts += [label(x, "muted", True) for x in self.warnings(plan)]
        dry = self.simulating(plan)
        others = [self.page(k).title for k in plan if k not in dry]
        if dry:
            parts.append(label("、".join(f"「{self.page(k).title}」" for k in dry) + "開著模擬模式", "section"))
            parts.append(label("一鍵自動化沒辦法模擬，這裡會真的操作遊戲。關掉模擬後，那一頁的開關也會一起關掉。" + (f"也可以這次只跑{'、'.join(others)}。" if others else ""), "label", True))
        parts.append(label("會真的操作遊戲。每一項之前會先回到大世界，按 F12 隨時停掉整串。", "muted", True))
        if new:
            parts.append(label("會通知你的時候", "section"))
            parts += [line for _, _, line in self.tell_rows()]
            back = Switch(self.app.cfg["auto_restore"], "遊戲縮到最小時叫回來")
            back.toggled.connect(lambda on: self.widgets["restore"].setChecked(on))
            parts.append(label("會自動做的事", "section"))
            parts.append(row("遊戲縮到最小時叫回來", "關掉的話，遇到縮小會停住並通知你", back))
            parts.append(label("這些之後都能在「通知與自動動作」裡改。", "muted", True))
        again = Switch(self.app.cfg["auto_ask"], "每次開始前都先列出來")
        again.toggled.connect(lambda on: self.widgets["ask"].setChecked(on))
        parts.append(row("每次開始前都先列出來", "", again))

        def go(without=()):
            up.close()
            self.app.remember("auto_seen", True)
            for k in dry:
                if k not in without:
                    self.page(k).simulate(False)
            self.app.start(self, first, True, without)
        buttons = [up.button("取消", up.close), up.button("關掉模擬，直接開始" if dry else "開始", lambda: go(), True)]
        if dry and others:
            buttons.insert(1, up.button("只跑其他的", lambda: go(dry)))
        up.show(*parts, buttons=buttons)

