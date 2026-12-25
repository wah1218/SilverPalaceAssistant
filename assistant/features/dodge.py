"""輔助閃避。反應時間已經定案，這裡只顯示，不能改。"""
import ast

from gui import row

import sp_settings
from sp_motion import Card
from theme import Segmented, label

from .base import Feature, values_row

COUNTS = (("seen_parry", "看到化解"), ("seen_dodge", "看到閃避"), ("pressed", "已按"), ("again", "補按"), ("player", "你先按"), ("missed", "沒按到"))

GAME_SETTINGS = (("操作模式", "簡化模式"), ("輔助化解", "開"))      # 遊戲「設定 → 基礎」裡要先調好的兩項


def reactions():
    """直接從輔助閃避的程式讀出反應時間來顯示，不另外抄一份數字。"""
    tree = ast.parse((sp_settings.DODGE / "assist.py").read_text(encoding="utf-8"))
    for n in tree.body:
        if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "REACT":
            return ast.literal_eval(n.value)
    return {}


class Dodge(Feature):
    key, title, icon = "dodge", "輔助閃避", "\uEA18"
    note = "看到「化解」按右鍵，看到「閃避」按 Shift；你先按了就不按"
    short = "自動化解與閃避"
    logs = sp_settings.DODGE / "logs"
    dry_name, dry_off = "只偵測", "改成會按鍵，直接開始"
    dry_keep, dry_note = "照樣只偵測", "看到提示只會記錄，不會按任何鍵。"

    def reset_live(self):
        self.state, self.counts = "—", {}

    def reload(self):
        self.cfg = {}                                     # 沒有自己的設定檔，模式存在總介面的設定裡
        return False

    def request(self):
        return {"press": self.app.cfg["dodge_press"]}

    def options(self):
        mode = self.widgets["mode"] = Segmented(["只偵測", "會按鍵"], int(self.app.cfg["dodge_press"]))
        mode.changed.connect(self.change_mode)
        self.locked = [mode]
        rows = [row("模式", "只偵測時只記錄，不會按任何鍵", mode)]
        for kind, parts in reactions().items():
            text = "　".join(f"{p:.0%}：{lo:.3f}～{hi:.3f}" for p, lo, _, hi in parts)
            rows.append(row(f"{kind}的反應時間（秒）", text + "　（已定案，不能改）"))
        need = [row(name, "", label(value, "value")) for name, value in GAME_SETTINGS]
        return [Card(label("使用前，先調好遊戲設定", "section"), label("在遊戲的「設定 → 基礎」，兩項都要調好才可以使用", "muted", True), *need), Card(*rows)]

    def change_mode(self, i):
        self.app.remember("dodge_press", bool(i))
        self.refresh()

    def simulated(self):
        return not self.app.cfg["dodge_press"]

    def simulate(self, on):
        self.widgets["mode"].group.button(int(not on)).setChecked(True)
        self.change_mode(int(not on))

    def status_rows(self):
        return [values_row(self.widgets, (("state", "目前狀態"),)), values_row(self.widgets, COUNTS)]

    def show_live(self):
        self.widgets["live.state"].setText(self.state)
        for key, _ in COUNTS:
            self.widgets[f"live.{key}"].setText(str(self.counts.get(key, 0)))

    def receive(self, kind, data):
        if kind == "status":
            self.state = str(data)
        elif kind == "counts":
            self.counts = data

    def running_text(self):
        return "執行中" if self.app.cfg["dodge_press"] else "只偵測，不會按鍵"

    def idle_hint(self):
        return "按開始後切回遊戲就會開始看" + ("，看到提示會真的按鍵" if self.app.cfg["dodge_press"] else "，不會按鍵")

    def running_hint(self):
        return "切到遊戲就會開始看"
