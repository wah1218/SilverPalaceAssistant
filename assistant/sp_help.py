"""讓第一次用的人看得懂：設定旁的「？」、停下來之後該怎麼辦、每一頁第一次打開時的小提醒。"""
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QPen
from PySide6.QtWidgets import QAbstractButton, QHBoxLayout

import sp_motion
import theme
from sp_menu import Tip
from sp_motion import Card
from theme import Button, KeyFocus, label, px

# 停下來的原因（開頭） -> 下一步。原因裡已經寫了「請…」的就不用再說一次
NEXT = (("沒有勾選", "到每日領獎打開至少一項，再按一次開始。"),
        ("找到不只一個", "關掉多的那個遊戲視窗，再按一次開始。"),
        ("空閒行程不到", "不用處理。想繼續領獎，就等空閒行程恢復，或把領獎下限調低。"),
        ("跳出「空閒行程補充」", "不用處理。等空閒行程恢復後，再按一次開始。"),
        ("遊戲視窗縮到最小", "把遊戲視窗叫回來，再按一次開始。"),
        ("遊戲一直不在最前面", "點一下遊戲視窗，再按一次開始。"),
        ("遊戲載入太久", "等遊戲載入完，再按一次開始。"),
        ("還在", "等遊戲裡的事做完，再按一次開始。"),
        ("執行到一半意外結束", "再按一次開始就可以。"),
        ("看不清楚", "工具認不出畫面上的字，為了不亂出牌先停下來。牌局還在，再按一次開始會接著打；還是停住，就把問題紀錄傳給做工具的人。"),
        ("程式發生錯誤", "再按一次開始試試看。"))
UNSURE = "請切回遊戲看一下畫面，再決定要不要重新開始。"

# 每一頁第一次打開時說一次，按「知道了」就不再出現
FIRST = {
    "coffee": ("「領獎下限」只管領獎：空閒行程太少就跳過領獎，局數照樣打完。",
               "想和紅藤秘弈用同一個數字，打開它下面的開關就會一起改。",
               "電腦同時開很多軟體、咖啡做得很慢時，點開「詳細設定」，第一個就是「電腦很忙時優先執行」。"),
    "scarlet": ("第一次用選「照遊戲」就好：遊戲停在哪一位、哪一關，就打那一個。",
                "想一次打好幾位選「自己挑」；想補完還沒過的關卡選「沒打過的先打」。",
                "「過關後打盡頭」會在過關後繼續往下打，比較花時間；中途輸了，這一局還是算贏。",
                "「領獎下限」只管領獎，局數照樣打完。"),
    "dodge": ("只會按兩種鍵：化解（右鍵）和閃避（Shift）。移動和攻擊都要自己來。",),
    "daily": ("「使用消耗品」會用掉一個綠底消耗品。不想用掉，就把那一項關掉。",),
    "diary": ("跑完的提示和結果字過一會會自己收起，每一次的結果都留在這裡。",
              "異常停住時會另外存一包問題紀錄，在每個功能的「執行狀況」裡按「打開問題紀錄」。截圖裡的 UID、頭像和暱稱都已經塗黑。"),
}
MARKED = ("coffee", "scarlet")                       # 有「？」的頁面
ASK = "看不懂的設定，點旁邊的「？」。想改回來，頁面最下面有「恢復預設」。"


def next_step(why, unsure=""):
    """停下來之後，使用者下一步要做什麼。unsure：不知道原因時說的話。"""
    if "請" in why or "再按一次" in why:
        return ""
    return next((do for start, do in NEXT if why.startswith(start)), unsure)


class Help(KeyFocus, QAbstractButton):
    """設定名稱旁的「？」：滑鼠停上去或點一下，就說明這是什麼。"""

    def __init__(self, name, text):
        super().__init__()
        self.setFixedSize(px(24), px(24))
        self.setToolTip(text)
        self.setAccessibleName(f"{name}是什麼")
        self.setAccessibleDescription(text)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(self.tell)

    def tell(self):
        if Tip.now:
            Tip.now.deleteLater()
        Tip.now = Tip(self, self.mapToGlobal(QPoint(0, self.height() // 2)))
        sp_motion.appear(Tip.now)
        Tip.now.show()

    def event(self, e):
        if e.type() == QEvent.Type.FocusOut:
            Tip.handle(self, QEvent(QEvent.Type.Leave))
        return Tip.handle(self, e) or super().event(e)

    def paintEvent(self, _):
        p, r = theme.painter(self), theme.area(self)
        tone = theme.q(theme.T["title" if self.underMouse() or self.ring else "muted"])
        p.setPen(QPen(tone, 1.3))
        p.drawEllipse(r.center(), 8.2, 8.2)
        theme.draw_text(p, r, "?")


def asked(line, text):
    """在 row() 做出來的那一列，名稱旁邊加上「？」。"""
    words = line.itemAt(0).layout()
    name, head = words.takeAt(0).widget(), QHBoxLayout()
    head.setSpacing(px(4))
    head.addWidget(name)
    head.addWidget(Help(name.text(), text))
    head.addStretch(1)
    words.insertLayout(0, head)
    return line


def first_card(app, key):
    """這一頁第一次打開時的小提醒；看過了，或導覽還開著時，回傳 None。"""
    seen = app.cfg["tips_seen"]
    if key not in FIRST or key in seen or not app.cfg["welcomed"]:
        return None
    lines, know = list(FIRST[key]), Button("知道了", width=90)
    know.setAccessibleName("知道了，收起這個提醒")
    if "help" not in seen and key in MARKED:
        lines.append(ASK)
    top = QHBoxLayout()
    top.addWidget(label("第一次用，先知道這些", "section"), 1)
    top.addWidget(know)
    card = Card(top, label("\n".join(f"・{x}" for x in lines), "label", True), spacing=8)

    def done():
        app.remember("tips_seen", {**app.cfg["tips_seen"], key: True, **({"help": True} if key in MARKED else {})})
        sp_motion.crossfade(app.areas[key], lambda: sp_motion.shown(card, False))
    know.clicked.connect(done)
    return card
