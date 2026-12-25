"""紅藤秘弈。執行的是 scarlet 的 sc_loop.py（一鍵連續打），這裡只管設定和顯示。"""
from gui import row
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout

import sp_floor
import sp_motion
import sp_scarlet
from sp_help import Help, asked
from sp_motion import Card
from theme import Button, Number, Segmented, Switch, label, px

from .base import CannotStart, Feature, values_row


class Scarlet(Feature):
    key, title, icon = "scarlet", "紅藤秘弈", "\uE8F1"
    note, short = "自動進場、出牌、買牌、領獎", "自動打牌與領獎"
    store = sp_scarlet
    logs = sp_scarlet.SCARLET / "logs"
    one_details = True
    warm = 10

    def reset_live(self):
        self.step, self.games = "—", []

    def number(self, key, name):
        lo, hi = sp_scarlet.LIMITS[key]
        n = self.widgets[key] = Number(self.cfg[key], lo, hi, 1, 0)
        n.setAccessibleName(name)
        n.valueChanged.connect(lambda v: self.change(key, int(v)))
        self.locked.append(n)
        return n

    def switch(self, key, name):
        s = self.widgets[key] = Switch(self.cfg[key], name)
        s.toggled.connect(lambda on: self.change(key, on))
        self.locked.append(s)
        return s

    def options(self):
        c, names = self.cfg, ["", *sp_scarlet.rivals()]
        who = self.widgets["rival"] = Segmented([n or "照遊戲" for n in names], names.index(c["rival"]))
        who.changed.connect(lambda i: self.pick_rival(names[i]))
        level = self.level_box()
        self.locked.append(who)
        first, second = QVBoxLayout(), QVBoxLayout()                 # 標題要靠近自己的選項，兩組之間再拉開
        name = QHBoxLayout()
        name.setSpacing(px(4))
        name.addWidget(label("對手", "section"))
        name.addWidget(Help("照遊戲", "選「照遊戲」就不用自己挑：進到對手頁時，遊戲停在哪一位、哪一關，就打那一個。"))
        name.addStretch(1)
        first.addLayout(name)
        for box, parts in ((first, (who, label("「照遊戲」會打遊戲停在的那一位", "muted", True))),
                           (second, (label("難度", "section"), level, label("「照遊戲」會打遊戲停在的那一關；對手和難度都選它，就全部自己偵測", "muted", True)))):
            box.setSpacing(px(8))
            for w in parts:
                box.addWidget(w)
        self.level_line = second
        return [Card(first, second, spacing=22),
                Card(row("要打幾局", "輸的也算一局", self.number("games", "要打幾局")),
                     row("打到領不了獎為止", "打開後不看局數，領不了獎才停", self.switch("until_low", "打到領不了獎為止")),
                     sp_floor.with_help(row("領獎下限", "領獎會用掉空閒行程（體力）；不超過這個數字就不領，局數照樣打完", self.number("floor", "領獎下限"))),
                     sp_floor.parts(self),
                     asked(row("過關後打盡頭", "過關後接著打，會花更多時間", self.switch("endless", "過關後打盡頭")),
                           "「紅藤盡頭」是過關後可以繼續往下打的關卡，打到輸為止。中途輸了，這一局仍然算贏。"))]

    def after_change(self, values):
        if "floor" in values:
            sp_floor.push(self)
        sp_floor.show(self)

    def extra_cards(self):
        paths = ["claim", "shares", "roam", "lose_stop"]
        reset = Button("還原預設", width=104)
        reset.setAccessibleName("領獎與停止 還原預設")
        reset.clicked.connect(lambda: self.restore(paths))
        self.resets["more"] = (reset, paths)
        head = QHBoxLayout()
        head.addWidget(label("領獎與停止", "section"), 1)
        head.addWidget(reset)
        return [self.part(head, row("自動領獎", "會用掉空閒行程；關掉的話，贏了會按「跳過」", self.switch("claim", "自動領獎")),
                          row("每局最多領幾份", "0 是付得起的最高份數", self.number("shares", "每局最多領幾份")),
                          row("順便領紅藤漫遊", "有紅點才領，免費", self.switch("roam", "順便領紅藤漫遊")),
                          row("連輸幾局就停", "", self.number("lose_stop", "連輸幾局就停")))]

    def level_box(self):
        """這位對手有的難度。"""
        c = self.cfg
        level = self.widgets["difficulty"] = Segmented(["照遊戲"] + [sp_scarlet.ROMAN[n] for n in range(1, sp_scarlet.tiers(c["rival"]) + 1)], c["difficulty"])
        level.changed.connect(lambda i: self.change("difficulty", i))
        self.locked.append(level)
        return level

    def pick_rival(self, name):
        """換對手：難度數不同，超過的改回「照遊戲」。只換掉難度那一排，其他不動。"""
        over = self.cfg["difficulty"] > sp_scarlet.tiers(name)
        self.change_many({"rival": name, **({"difficulty": 0} if over else {})})
        old = self.widgets["difficulty"]
        self.locked.remove(old)

        def change():
            new = self.level_box()
            self.level_line.replaceWidget(old, new)
            old.hide()
            old.deleteLater()
            sp_motion.soften(new.parentWidget())
        sp_motion.crossfade(old.parentWidget(), change)

    def refresh(self):
        super().refresh()
        sp_floor.show(self)
        if self.cfg is not None and "games" in self.widgets and self.app.current is not self:
            self.widgets["games"].setEnabled(not self.cfg["until_low"])

    def request(self):
        return {"args": sp_scarlet.args(self.cfg)}

    def prepare(self):
        changed = super().prepare()
        if why := sp_scarlet.problem(self.cfg):
            raise CannotStart(why)
        return changed

    def status_rows(self):
        self.widgets["live.games"] = label("—", "label", True)
        return [values_row(self.widgets, (("step", "目前狀態"), ("count", "已完成"), ("won", "贏"), ("shares", "領獎")), ("step",)),
                label_block("各局結果", self.widgets["live.games"])]

    def show_live(self):
        g = self.games
        self.widgets["live.step"].setText(self.step)
        self.widgets["live.count"].setText(f"{len(g)} 局" if g else "—")
        self.widgets["live.won"].setText(f"{sum(x['won'] for x in g)} 局" if g else "—")
        self.widgets["live.shares"].setText(f"{sum(x['shares'] for x in g)} 份" if g else "—")
        self.widgets["live.games"].setText("\n".join(
            f"第 {i} 局　{x['title']}　{'贏' if x['won'] else '輸'}　領 {x['shares']} 份　{x['minutes']} 分鐘" for i, x in enumerate(g, 1)) or "—")

    def receive(self, kind, data):
        if kind == "status":
            self.step = str(data)
        elif kind == "game":
            self.games.append(data)

    def begins(self, kind, data):
        return kind == "game" or kind == "log" and not any(x in str(data) for x in ("要啟動操作", "請舊版的手", "目前在：大世界", "打法設定", "先等一下", "等打完", "等它", "等遊戲", "現在在大世界"))

    def entries(self):
        return [(f"第 {i} 局　{x['title']}", "贏" if x["won"] else "輸", f"領 {x['shares']} 份，{x['minutes']} 分鐘") for i, x in enumerate(self.games, 1)]

    def result_text(self):
        g = self.games
        done = f"打了 {len(g)} 局，贏 {sum(x['won'] for x in g)} 局，領 {sum(x['shares'] for x in g)} 份" if g else "沒有打完任何一局"
        return "。".join(x for x in (self.message, done) if x)

    def idle_hint(self):
        return sp_scarlet.problem(self.cfg) or "按開始後會切到遊戲，不在牌局裡會自己走過去"

    def running_hint(self):
        return self.hands_off("正在打牌")


def label_block(title, body):
    v = QVBoxLayout()
    v.setSpacing(px(2))
    v.addWidget(label(title, "muted"))
    v.addWidget(body)
    return v
