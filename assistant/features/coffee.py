"""咖啡工坊。設定存在 coffee\\config.yaml，詳細設定的欄位直接引用咖啡自己的清單。"""
import re

import settings
from gui import GROUPS, row
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout

import sp_floor
import sp_motion
import sp_settings
from sp_motion import Card
from theme import Button, Chip, Meter, Number, Segmented, Switch, label, px

from .base import Feature, values_row

ACTS = re.compile(r"目前在：(?!大世界)|按|切到|第 \d+/")      # 紀錄出現這些，就是已經開始操作了

BUSY = "電腦很忙時優先執行"


class Coffee(Feature):
    key, title, icon = "coffee", "咖啡工坊", "\uEC32"
    note, short = "自動照訂單做咖啡、打發、領獎", "照訂單做咖啡"
    store, groups = settings, GROUPS
    logs = sp_settings.COFFEE / "logs"
    one_details = True
    warm = 10

    def reset_live(self):
        self.live, self.items, self.left = {}, [], 0.0

    def options(self):
        c, w = self.cfg, self.widgets
        rounds = w["rounds"] = Number(int(c["rounds"]), 1, 150, 1, 0, 70)
        rounds.setAccessibleName("要做幾局")
        rounds.valueChanged.connect(lambda v: self.change("rounds", int(v)))
        less, more = Button("−", width=50), Button("+", width=50)
        less.clicked.connect(rounds.stepDown)
        more.clicked.connect(rounds.stepUp)
        self.round_parts = (less, rounds, more)
        dry = w["dry"] = Switch(c["dry_run"], "模擬模式")
        dry.toggled.connect(lambda on: self.change("dry_run", on))
        until = w["until"] = Switch(c["until_low"], "打到領不了獎為止")
        until.toggled.connect(lambda on: self.change("until_low", on))
        keep = w["floor"] = Number(c["rechallenge_min"], 0, 999, 1, 0)
        keep.setAccessibleName("領獎下限")
        keep.valueChanged.connect(lambda v: self.change("rechallenge_min", int(v)))
        walk = w["travel"] = Switch(c["auto_travel"], "自己走到咖啡工坊")
        walk.toggled.connect(lambda on: self.change("auto_travel", on))
        self.locked = [dry, until, walk]
        return [Card(row("要做幾局", "", less, rounds, more),
                     row("打到領不了獎為止", "打開後不看局數，領不了獎才停", until),
                     sp_floor.with_help(row("領獎下限", "領獎會用掉空閒行程（體力）；低於這個數字就不領，局數照樣打完", keep)),
                     sp_floor.parts(self),
                     row("自己走到咖啡工坊", "不在咖啡機前時，從大世界自己走過去", walk),
                     row("模擬模式", "只說明會做什麼，不操作", dry))]

    def more_options(self):
        busy = self.widgets["busy"] = Switch(self.cfg["busy_first"], BUSY)
        busy.toggled.connect(self.turn_busy)
        self.demo = Button("看示範", width=90)
        self.demo.setAccessibleName(f"看「{BUSY}」的示範")
        self.demo.clicked.connect(self.show_demo)
        self.locked.append(busy)
        return [self.part(row(BUSY, "電腦同時開很多軟體、咖啡做得很慢時再開。工具會先搶到 CPU，遊戲和其他軟體可能偶爾卡一下", self.demo, busy))]

    def turn_busy(self, on):
        self.change("busy_first", on)
        if on and not self.app.cfg["tips_seen"].get("busy"):      # 第一次打開：自動播一次
            self.show_demo()

    def show_demo(self):
        """執行中不開，免得蓋住停止鈕；那時沒看到的，下次打開開關再播。"""
        import sp_guide                                 # 它會引用功能清單，不能在最上面載入
        up = self.app.updater
        if self.app.current or up.sheet or self.app.welcome:
            return
        self.app.remember("tips_seen", {**self.app.cfg["tips_seen"], "busy": True})
        up.show(label(BUSY, "state"), label("只在做咖啡的時候有效，做完或停止就會恢復。平常不慢就不用開。", wrap=True), sp_guide.Busy(),
                buttons=(up.button("知道了", up.close, True),))

    def after_change(self, values):
        if "rechallenge_min" in values:
            sp_floor.push(self)
        sp_floor.show(self)

    def group_extra(self, key, box):
        if key != "gauge":
            return []
        aim = self.widgets["aim"] = Segmented(["只按亮黃色", "深黃色也按"], int(self.cfg["gauge"]["aim"] == "outer"))
        aim.changed.connect(lambda i: self.change("gauge.aim", ("inner", "outer")[i]))
        box.addLayout(row("瞄準範圍", "亮黃色較準，深黃色較快", aim))
        return ["gauge.aim"]

    def extra_cards(self):
        return [self.deepseek_card("平常用不到，本機認不出圖示或看不出夠不夠領獎時才問")]

    def refresh(self):
        super().refresh()
        sp_floor.show(self)
        if self.cfg is not None and hasattr(self, "demo"):
            self.demo.setEnabled(self.app.current is None)
        if self.cfg is not None and hasattr(self, "round_parts"):
            for w in self.round_parts:
                w.setEnabled(self.app.current is not self and not self.cfg["until_low"])

    def status_rows(self):
        line = values_row(self.widgets, (("step", "目前步驟"), ("round", "局數"), ("stamina", "體力"), ("served", "已完成")), ("step",))
        self.order = QHBoxLayout()
        self.order.setSpacing(px(8))
        self.shown = None
        order, time = QVBoxLayout(), QVBoxLayout()
        self.meter = Meter()
        order.addWidget(label("目前訂單", "muted"))
        order.addLayout(self.order)
        time.addWidget(label("剩餘時間", "muted"))
        time.addWidget(self.meter)
        return [line, order, time]

    def show_live(self):
        for k in ("step", "round", "stamina", "served"):
            self.widgets[f"live.{k}"].setText(self.live.get(k, "—"))
        self.meter.set(self.left)
        if self.shown != self.items:
            block = self.meter.parentWidget()
            sp_motion.crossfade(block, self.show_order) if block else self.show_order()

    def show_order(self):
        from vision import NAMES
        self.shown = list(self.items)
        while (it := self.order.takeAt(0)) is not None:
            if it.widget():
                it.widget().hide()
                it.widget().deleteLater()
        dpr = self.meter.devicePixelRatioF()
        for k in self.items:
            pic = QPixmap(str(sp_settings.COFFEE / "templates" / f"icon_{k}.png")) if k else None
            if pic and not pic.isNull():
                size = round(px(26) * dpr)
                pic = pic.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                pic.setDevicePixelRatio(dpr)
            self.order.addWidget(Chip(NAMES.get(k, k) if k else "認不出", pic))
        if not self.items:
            self.order.addWidget(Chip("還沒有訂單"))
        self.order.addStretch(1)

    def receive(self, kind, data):
        if kind == "status":
            self.live["step"], self.left = data["step"], data["timer"] or 0.0
        elif kind == "order":
            self.items = list(data)
        elif kind == "round":
            self.live["round"] = f"{data[0]}/{data[1]}"
        elif kind == "stamina":
            self.live["stamina"] = str(data)
        elif kind == "served":
            self.live["served"] = f"{data} 杯"

    def begins(self, kind, data):
        return kind in ("order", "round", "served") or kind == "log" and bool(ACTS.search(str(data)))

    def result_text(self):
        why = "" if self.message.startswith(("已進入", "已在")) else self.message      # 那是開始時的提示，不是結果
        cups = f"共做了 {self.live['served']}" if "served" in self.live else ""
        return "。".join(x for x in (why, cups) if x) or "設定的局數都做完了"

    def running_text(self):
        return "模擬中，不會操作遊戲" if self.cfg["dry_run"] else "執行中"

    def idle_hint(self):
        if self.cfg["dry_run"]:
            return "模擬模式：不會動到滑鼠鍵盤"
        return "按開始後會切到遊戲，" + ("不在店裡會自己走過去" if self.cfg["auto_travel"] else "請先站在咖啡機前")

    def running_hint(self):
        return "模擬模式：只看不按" if self.cfg["dry_run"] else self.hands_off("會自己走到咖啡工坊再開始") if self.cfg["auto_travel"] else "最多等 10 秒，看到「F｜咖啡工坊」提示才會開始"
