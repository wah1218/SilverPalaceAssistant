"""每日領獎。設定存在 daily\\config.yaml；項目清單直接引用 daily 自己的，之後加項目會自動出現。"""
import daily_settings
from gui import row
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QVBoxLayout

import daily_flow
import daily_session
import daily_vision
import sp_motion
import sp_settings
import theme
from sp_motion import Card
from theme import Switch, label, px

from .base import Feature, values_row

NOTES = {"estate": "領「目前可領取」的收益", "assist": "領協助完成的獎勵", "mail": "領取全部郵件", "signin": "十四日推演逐張領",
         "detective": "先領紀事、再領行錄", "consume": "有這個任務才做；會用掉一個綠底消耗品",
         "roam": "領清單和進度禮物，固定最後做"}
BEFORE_USE = "停在使用之前"


def outcome(r):
    """把 daily 的結果換成畫面上的短字。選好消耗品但沒按「使用」時，daily 也算略過，這裡分開寫。"""
    if r["status"] != daily_flow.SKIPPED:
        return r["status"]
    return BEFORE_USE if r["key"] == "consume" and "已選好" in r["note"] else "跳過"


def sentence(status, note):
    """一項的結果寫成一句話。daily 的 note 本身就是整句話；真的出錯才寫「失敗」。"""
    if status in ("跳過", BEFORE_USE):
        return status + (f"（{note}）" if note else "")
    if status == daily_flow.FAIL:
        return status + (f"，{note}" if note else "")
    return note or status


_F, _C = daily_settings.FLOORS, daily_settings.CEILINGS
_LIMIT = {".".join(p): (lo, hi) for p, lo, hi in daily_settings.LIMITS}


def _delay(key, title, note=""):
    return (f"delay.{key}", title, note, _F[key], _C[key], 0.05, 2)


def _limit(path, title, note, step, digits):
    return (path, title, note, *_LIMIT[path], step, digits)


GROUPS = [
    ("delay", "隨機延遲（秒，在兩個數字之間隨機）", [
        _delay("before_click", "點擊前"), _delay("click_hold", "按住滑鼠"), _delay("after_click", "點擊後"),
        _delay("before_key", "按鍵前"), _delay("key_hold", "按住按鍵"), _delay("mouse_move", "滑鼠移動"),
        _delay("between_items", "兩個項目之間"), _delay("min_gap", "人類下限", "兩次點擊或按鍵至少隔多久"),
    ]),
    ("click", "點擊", [("click_radius", "隨機半徑", "每次離按鈕中心多遠：0 = 正中央，1 = 邊緣", 0, 0.9, 0.05, 2)]),
    ("match", "圖片比對", [
        _limit("match.score", "按鈕最低分數", "低於這個分數就不點", 0.01, 2),
        _limit("match.ask_score", "詢問 DeepSeek 的最低分數", "一定會比上面的分數低", 0.01, 2),
        _limit("match.color_dist", "顏色容許差距", "越小越嚴格", 1, 0),
    ]),
    ("timeout", "逾時（秒）", [
        _limit("timeout.page", "等待換頁", "", 0.5, 1),
        _limit("timeout.page_slow", "等待較慢的頁面", "城市地產載入比較久", 1, 0),
        _limit("timeout.claim", "等待領取結果", "", 0.5, 1),
        _limit("timeout.popup_close", "等待彈窗關閉", "", 0.5, 1),
        _limit("timeout.unknown_screen", "不認得的畫面", "超過就停止並存截圖", 1, 0),
    ]),
]


class Daily(Feature):
    key, title, icon = "daily", "每日領獎", "\uE787"
    note, short = "照順序領取勾選的獎勵", "照順序領取獎勵"
    store, groups = daily_settings, GROUPS
    logs = daily_session.LOGS
    one_details = True
    warm = 10

    def reset_live(self):
        self.step, self.results, self.why = "—", {}, {}

    def reload(self):
        changed = super().reload()
        self.load_notes = list(daily_settings.NOTES)      # 存檔時也會重讀，所以先記下來
        return changed

    def write(self, cfg, top):
        self.store.save(cfg, keys=(top,))                 # 只寫改到的那一項，其他手改的值保留

    def request(self):
        return {**super().request(), "notes": self.load_notes}

    def selected(self):
        return [k for k in daily_settings.ITEM_KEYS if self.cfg["items"][k]]

    def options(self):
        rows = [label("要領的項目", "section")]
        for key in daily_settings.ITEM_KEYS:
            sw = self.widgets[f"item.{key}"] = Switch(self.cfg["items"][key], daily_flow.TITLES[key])
            sw.toggled.connect(lambda on, k=key: self.change_item(k, on))
            res = self.widgets[f"result.{key}"] = label("", "value")
            res.setFixedWidth(px(112))                    # 字出現、消失時，旁邊不會跳
            res.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            line = row(daily_flow.TITLES[key], "", res, sw)
            says = self.widgets[f"says.{key}"] = label(NOTES.get(key, ""), "muted", True)      # 跑完後換成結果的那句話
            line.itemAt(0).layout().addWidget(says)
            rows.append(line)
            self.locked.append(sw)
            if key == "assist":
                again = self.widgets["again"] = Switch(self.cfg["assist_again"], "再按一次「一鍵協助」")
                again.toggled.connect(lambda on: self.change("assist_again", on))
                rows.append(row("再按一次「一鍵協助」", "領完協助獎勵之後接著按", again))
                self.locked.append(again)
        dry = self.widgets["dry"] = Switch(self.cfg["dry_run"], "模擬模式")
        dry.toggled.connect(lambda on: self.change("dry_run", on))
        self.locked.append(dry)
        self.missing = label("", "muted", True)
        self.show_missing()
        return [Card(*rows), Card(row("模擬模式", "只看畫面、說明會點什麼，請自己在遊戲裡翻頁", dry), self.missing)]

    def change_item(self, key, on):
        self.change(f"items.{key}", on)
        self.show_missing()

    def show_missing(self):
        """缺圖片時先說清楚，不用等到執行才知道。"""
        common, per, danger = daily_session.template_status(self.selected())
        lines = []
        if common:
            hard = [n for n in common if n not in daily_flow.SOFT_COMMON]
            lines.append("缺少共同的圖片範本：" + "、".join(common) + ("（關掉模擬模式也無法開始）" if hard else "（領完一次就會停）"))
        lines += [f"「{daily_flow.TITLES[k]}」缺圖片範本，不會做，結果寫失敗：" + "、".join(names) for k, names in per.items() if names]
        for k in self.selected():
            if "roam_row_consume" in daily_flow.BY_KEY[k].optional and not (daily_vision.TEMPLATES / "roam_row_consume.png").exists():
                lines.append(f"「{daily_flow.TITLES[k]}」還沒有清單那一列的截圖，不會做，結果寫失敗")
        if danger:
            lines.append("還認不出這些危險畫面：" + "、".join(daily_vision.DANGER_TEXT.get(n, n) for n in danger))
        text = "\n".join(lines)

        def change():
            self.missing.setText(text)
            sp_motion.shown(self.missing, bool(text))
        if text != self.missing.text() and self.missing.window() is self.app:
            sp_motion.crossfade(self.app.areas[self.key], change)      # 提示多一行、少一行，下面的內容會跟著移動
        else:
            change()

    def extra_cards(self):
        return [self.deepseek_card("本機不確定時才問，只送按鈕的小圖")]

    def status_rows(self):
        v = QVBoxLayout()
        v.setSpacing(px(2))
        self.widgets["live.results"] = text = label("—", "label", True)
        v.addWidget(label("各項結果", "muted"))
        v.addWidget(text)
        return [values_row(self.widgets, (("step", "目前步驟"), ("count", "已完成")), ("step",)), v]

    def show_live(self):
        self.widgets["live.step"].setText(self.step)
        self.widgets["live.count"].setText(f"{list(self.results.values()).count(daily_flow.OK)} 項" if self.results else "—")
        self.widgets["live.results"].setText("\n".join(
            f"{daily_flow.TITLES[k]}：{sentence(s, self.why[k])}" for k, s in self.results.items()) or "—")
        for key in daily_settings.ITEM_KEYS:
            if (w := self.widgets.get(f"result.{key}")) is not None:
                s, says = "" if self.faded else self.results.get(key, ""), self.widgets[f"says.{key}"]
                w.setText(s)
                w.setStyleSheet(f"color: {theme.T['red']}" if s == daily_flow.FAIL else "")
                text = sentence(s, self.why[key]) if s else NOTES.get(key, "")
                says.setText(NOTES.get(key, "") if text == s else text)             # 沒有說明時，右邊的短字就夠了

    def receive(self, kind, data):
        if kind == "status":
            self.step = str(data)
        elif kind == "result":
            self.results[data["key"]], self.why[data["key"]] = outcome(data), sp_settings.mask(data["note"])
        elif kind == "summary":
            self.say("—— 結果 ——\n" + str(data))

    def result_text(self):
        seen = list(self.results.values())
        got, none, wait = (seen.count(s) for s in (daily_flow.OK, daily_flow.DONE, daily_flow.COOL))
        text = "，".join(x for x in (f"領到 {got} 項" if got else "", f"{none} 項現在沒有東西可領" if none else "", f"{wait} 項還沒到時間" if wait else "") if x) or "沒有領到東西"
        bad = [f"{daily_flow.TITLES[k]}：{sentence(s, self.why[k])}" for k, s in self.results.items() if s in (daily_flow.FAIL, daily_flow.UNSURE)]
        return text + ("。請看一下：\n" + "\n".join(bad) if bad else "")

    def entries(self):
        return [(daily_flow.TITLES[k], sentence(s, self.why[k]), "") for k, s in self.results.items()]

    def begins(self, kind, data):
        return kind in ("status", "result")

    def running_text(self):
        return "模擬中，不會操作遊戲" if self.cfg["dry_run"] else "執行中"

    def idle_hint(self):
        return "模擬模式：不會動到滑鼠鍵盤" if self.cfg["dry_run"] else "按開始後會切到遊戲並真的點擊，請先停在主畫面"

    def running_hint(self):
        return "模擬模式：請在遊戲裡自己翻頁" if self.cfg["dry_run"] else self.hands_off("正在領獎")
