"""領獎記帳：按「領取獎勵」之前先寫下準備扣多少，確認領完才標成完成。
中途當掉或關掉時，下次啟動停在領獎頁就不再按（數字可能還沒更新，分不清楚），由人決定；離開領獎頁之後才核對、結案。"""
import json
import time

from sc_eyes import HERE
from sc_hand import write

BOOK = HERE / "run" / "reward.json"


class Ledger:
    def __init__(self, say, path=BOOK):
        self.say, self.path = say, path

    def read(self):
        """還沒完成的那一筆；沒有就 None。檔案壞掉時丟 ValueError，不能當成沒有。"""
        if not self.path.exists():
            return None
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            assert {"state", "idle", "shares", "cost", "at"} <= set(d)
        except (ValueError, TypeError, AssertionError):
            raise ValueError(f"領獎記帳檔壞了：{self.path}")
        return d if d["state"] == "pending" else None

    def begin(self, idle, shares, cost):
        """按下去之前呼叫；寫不進檔案就會丟例外，那就不領。"""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        d = {"state": "pending", "idle": idle, "shares": shares, "cost": cost, "at": time.strftime("%Y-%m-%d %H:%M:%S"), "id": time.time_ns()}
        write(self.path, d)
        if self.read() != d:
            raise OSError("領獎記帳沒有寫成功")

    def close(self, state):
        """claimed 領到了、unclaimed 沒領成、unsure 分不清楚但已經離開領獎頁。只能在確定不在舊的領獎頁時呼叫。"""
        try:
            d = self.read()
        except ValueError as e:                               # 已經離開那一頁，壞掉的檔案留一份就好
            self.say(f"{e}，已改名留存")
            self.path.replace(self.path.with_suffix(".bad"))
            return
        if d:
            write(self.path, {**d, "state": state, "closed": time.strftime("%Y-%m-%d %H:%M:%S")})
            if self.read():
                raise OSError("領獎記帳沒有寫成功")

    def check(self, idle):
        """在選對手頁核對上次沒完成的那一筆，說明結果並結案。"""
        try:
            d = self.read()
        except ValueError:
            return self.close("unsure")
        if not d:
            return
        took = "unclaimed" if idle >= d["idle"] else "claimed" if idle < d["idle"] and idle <= d["idle"] - d["cost"] + 5 else "unsure"
        words = {"unclaimed": "看起來沒有扣", "claimed": "看起來已經扣了", "unsure": "分不清楚有沒有扣"}[took]
        self.say(f"上次領獎沒有做完（{d['at']}，{d['shares']} 份，扣 {d['cost']}，當時 {d['idle']}）；現在空閒行程 {idle}：{words}")
        self.close(took)