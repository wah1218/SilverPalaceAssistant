"""紅藤秘弈。執行的是 scarlet 的 sc_loop.py（一鍵連續打），這裡只管設定和顯示。"""
from gui import row
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

import sp_floor
import sp_motion
import sp_scarlet
from sp_help import Help, asked
from sp_motion import Card
from theme import Button, Number, Segmented, Switch, label, px

from .base import CannotStart, Feature, values_row


MODES = (("照遊戲", "遊戲停在哪一位，就打哪一位。不用自己選，第一次用建議選這個。"),
         ("自己挑", "打開想打的對手，各自設難度和局數。打開的順序就是打的順序（左邊的數字）；沒解鎖的難度會自動跳過，最後告訴你是哪一個。"),
         ("沒打過的先打", "自己看遊戲裡的進度，找還沒過關的對手和難度去打。過關了就接著找下一個，全部都過了會自己停。"))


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
        self.last = {}                                               # 關掉的對手原本的難度和局數，再打開時還在
        mode = self.widgets["mode"] = Segmented([n for n, _ in MODES], sp_scarlet.MODES.index(self.cfg["mode"]))
        mode.changed.connect(self.pick_mode)
        self.locked.append(mode)
        first = QVBoxLayout()
        first.setSpacing(px(8))
        name = QHBoxLayout()
        name.setSpacing(px(4))
        name.addWidget(label("要打誰", "section"))
        name.addWidget(Help("要打誰", "不確定就選「照遊戲」。想一次打好幾位選「自己挑」；想把還沒過的關卡補完選「沒打過的先打」。"))
        name.addStretch(1)
        first.addLayout(name)
        first.addWidget(mode, 0, Qt.AlignmentFlag.AlignLeft)
        self.mode_note = label("", "muted", True)
        first.addWidget(self.mode_note)
        self.game_box, box = plain(8)
        level = self.widgets["difficulty"] = self.level_box("", self.cfg["difficulty"])
        level.changed.connect(lambda i: self.change("difficulty", i))
        for w in (label("難度", "section"), level, label("「照遊戲」會打遊戲停在的那一關", "muted", True)):
            box.addWidget(w, 0, Qt.AlignmentFlag.AlignLeft if w is level else Qt.AlignmentFlag(0))
        self.pick_box, box = plain(6)
        for who in sp_scarlet.rivals():
            self.rival_row(who, box)
        self.order_note = label("", "muted", True)
        box.addWidget(self.order_note)
        self.games_box, box = plain(0)
        box.addLayout(row("要打幾局", "輸的也算一局", self.number("games", "要打幾局")))
        until = row("打到領不了獎為止", " ", self.switch("until_low", "打到領不了獎為止"))
        self.until_note = until.itemAt(0).layout().itemAt(1).widget()
        self.show_mode()
        return [Card(first, self.game_box, self.pick_box, spacing=18),
                Card(self.games_box, until,
                     sp_floor.with_help(row("領獎下限", "領獎會用掉空閒行程（體力）；不超過這個數字就不領，局數照樣打完", self.number("floor", "領獎下限"))),
                     sp_floor.parts(self),
                     asked(row("過關後打盡頭", "過關後接著打，會花更多時間", self.switch("endless", "過關後打盡頭")),
                           "「紅藤盡頭」是過關後可以繼續往下打的關卡，打到輸為止。中途輸了，這一局仍然算贏。"))]

    def rival_row(self, who, box):
        """一位對手：順序、名字、開關；打開後才出現難度和局數。"""
        on = next((p for p in self.cfg["picks"] if p["rival"] == who), None)
        now = on or {"rival": who, "difficulty": 0, "games": 1}
        self.last[who] = dict(now)
        num = self.widgets[f"num.{who}"] = label("", "section")
        num.setFixedWidth(px(18))
        sw = self.widgets[f"on.{who}"] = Switch(bool(on), f"打 {who}")
        sw.toggled.connect(lambda v: self.pick_rival(who, v))
        head = QHBoxLayout()
        head.setSpacing(px(8))
        head.addWidget(num)
        head.addWidget(label(who, "label"), 1)
        head.addWidget(sw)
        inside, v = plain(6)
        v.setContentsMargins(px(26), 0, 0, px(10))
        level = self.widgets[f"tier.{who}"] = self.level_box(who, now["difficulty"])
        level.changed.connect(lambda i: self.set_pick(who, "difficulty", i))
        games = self.widgets[f"games.{who}"] = Number(now["games"], *sp_scarlet.LIMITS["games"], 1, 0)
        games.setAccessibleName(f"{who} 要打幾局")
        games.valueChanged.connect(lambda n: self.set_pick(who, "games", int(n)))
        v.addWidget(level, 0, Qt.AlignmentFlag.AlignLeft)
        v.addLayout(row("打幾局", "輸的也算一局", games))
        self.locked += [sw, games]
        self.widgets[f"box.{who}"] = inside
        sp_motion.shown(inside, bool(on))
        box.addLayout(head)
        box.addWidget(inside)

    def pick_rival(self, who, on):
        """打開就排到最後面，關掉就拿掉。"""
        picks = [p for p in self.cfg["picks"] if p["rival"] != who]
        self.change("picks", picks + [dict(self.last[who])] if on else picks)
        inside = self.widgets[f"box.{who}"]
        sp_motion.reveal(inside, on, inside.parentWidget().width())

    def set_pick(self, who, key, value):
        self.last[who][key] = value
        self.change("picks", [{**p, key: value} if p["rival"] == who else p for p in self.cfg["picks"]])

    def pick_mode(self, i):
        self.change("mode", sp_scarlet.MODES[i])
        sp_motion.crossfade(self.area, self.show_mode)

    def show_mode(self):
        mode = self.cfg["mode"]
        self.mode_note.setText(MODES[sp_scarlet.MODES.index(mode)][1])
        for w, on in ((self.game_box, mode == "game"), (self.pick_box, mode == "pick"), (self.games_box, mode != "pick")):
            sp_motion.shown(w, on)
        self.until_note.setText("打開後，清單打完會從頭再來，領不了獎才停" if mode == "pick" else "打開後不看局數，領不了獎才停")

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

    def level_box(self, who, now):
        """這位對手有的難度。"""
        level = Segmented(["照遊戲"] + [sp_scarlet.ROMAN[n] for n in range(1, sp_scarlet.tiers(who) + 1)], now)
        self.locked.append(level)
        return level

    def refresh(self):
        super().refresh()
        sp_floor.show(self)
        if self.cfg is None or "games" not in self.widgets or not hasattr(self, "order_note"):
            return
        if self.app.current is not self:
            self.widgets["games"].setEnabled(not self.cfg["until_low"])
        at = {p["rival"]: str(n) for n, p in enumerate(self.cfg["picks"], 1)}
        for who in sp_scarlet.rivals():
            self.widgets[f"num.{who}"].setText(at.get(who, ""))
        self.order_note.setText(f"會照這個順序打：{sp_scarlet.order(self.cfg)}" if at else "還沒挑對手：打開想打的那幾位")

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
        done = f"打了 {len(g)} 局，贏 {sum(x['won'] for x in g)} 局，領 {sum(x['shares'] for x in g)} 份" if g else "" if "都打過了" in (self.message or "") else "沒有打完任何一局"
        return "。".join(x for x in (self.message, done) if x)

    def idle_hint(self):
        return sp_scarlet.problem(self.cfg) or "按開始後會切到遊戲，不在牌局裡會自己走過去"

    def running_hint(self):
        return self.hands_off("正在打牌")


def plain(spacing):
    """放一段選項的透明盒子，可以整段藏起來。"""
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(0, 0, 0, 0)
    v.setSpacing(px(spacing))
    return w, v


def label_block(title, body):
    v = QVBoxLayout()
    v.setSpacing(px(2))
    v.addWidget(label(title, "muted"))
    v.addWidget(body)
    return v
