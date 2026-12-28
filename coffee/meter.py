"""每一杯花在哪一步的計時，和電腦有多忙。只寫紀錄，不影響做咖啡：量不到就略過，出錯也不往外丟。
只記數字，不記其他軟體、視窗標題、使用者或電腦名稱、路徑。"""
import ctypes
import functools
import json
import os
import time
from ctypes import wintypes
from pathlib import Path
from statistics import median

VERSION = Path(__file__).resolve().parents[1] / "assistant" / "version.json"
STEPS = {"read": "讀訂單", "step1": "選咖啡豆和杯型", "turn": "換到配料頁", "step2": "選配料", "gauge": "打發", "next": "等下一位客人"}


class _Memory(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("load", wintypes.DWORD)] + [(f"n{i}", ctypes.c_ulonglong) for i in range(7)]


def cpu_times():
    """整台電腦從開機到現在的 (閒置, 全部) CPU 時間。"""
    idle, kernel, user = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
    if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
        raise OSError("讀不到 CPU 用量")
    i, k, u = ((t.dwHighDateTime << 32) + t.dwLowDateTime for t in (idle, kernel, user))
    return i, k + u                                     # kernel 已經包含 idle


def memory_load():
    m = _Memory()
    m.size = ctypes.sizeof(m)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
        raise OSError("讀不到記憶體用量")
    return int(m.load)


def quiet(f):
    """計時出錯不能影響做咖啡。"""
    @functools.wraps(f)
    def run(*a, **k):
        try:
            return f(*a, **k)
        except Exception:
            return None
    return run


def _ms(xs):
    return {"n": len(xs), "mid": round(median(xs) * 1000), "max": round(max(xs) * 1000)} if xs else {"n": 0}


class Load:
    """兩次呼叫之間的平均用量（百分比）。own 是我們自己用掉整台電腦的多少。"""

    def __init__(self):
        self.last = self.now()

    @staticmethod
    def now():
        return (*cpu_times(), time.process_time(), time.perf_counter())

    def take(self):
        a, b = self.last, self.now()
        self.last = b
        total, wall = b[1] - a[1], b[3] - a[3]
        if total <= 0 or wall <= 0:
            return {}
        return {"cpu": round(100 * (1 - (b[0] - a[0]) / total)), "own": round(100 * (b[2] - a[2]) / wall / (os.cpu_count() or 1)), "mem": memory_load()}


class Meter:
    def __init__(self, log, clock):
        self.log, self.clock, self.load, self.cup, self.rows, self.seen, self.on = log, clock, None, None, [], None, False
        self.first = False                             # 這次有沒有開「電腦很忙時優先執行」

    # ---- 一局 ----
    @quiet
    def begin(self, game):
        self.on, self.rows, self.cup, self.seen, self.load = True, [], None, None, None
        info = {"threads": os.cpu_count(), "busy_first": bool(self.first)}
        try:
            info["version"] = json.loads(VERSION.read_text(encoding="utf-8"))["app"]["version"]
        except Exception:
            pass
        try:
            w, h = game.rect()[2:]
            if w > 0 and h > 0:
                info["game"] = [w, h]
        except Exception:
            pass
        try:
            self.load, info["mem"] = Load(), memory_load()
        except Exception:
            pass
        self.log.event("machine", **info)
        size = "×".join(map(str, info["game"])) if "game" in info else None
        self.log("這台電腦：" + "，".join(t for t, v in ((f"工具 {info.get('version')}", info.get("version")), (f"遊戲 {size}", size),
                                                  (f"處理器 {info['threads']} 執行緒", info["threads"]), (f"記憶體用了 {info.get('mem')}%", info.get("mem")),
                                                  ("優先執行：" + ("開" if self.first else "關"), True)) if v))

    @quiet
    def finish(self):
        """一局結束：用一句白話說平均每杯幾秒、最花時間的是哪一步。最後沒做完的那杯不算。"""
        rows, self.on, self.cup = self.rows, False, None
        if not rows:
            return
        avg = {k: sum(r["steps"][k] for r in rows) / len(rows) for k in STEPS}
        slow = max(avg, key=avg.get)
        text = f"這一局平均每杯 {sum(r['total'] for r in rows) / len(rows):.1f} 秒，最花時間的是「{STEPS[slow]}」（平均 {avg[slow]:.1f} 秒）"
        cpu = [r["cpu"] for r in rows if "cpu" in r]
        if cpu:
            text += f"。電腦 CPU 平均用了 {sum(cpu) / len(cpu):.0f}%，最高 {max(cpu)}%"
        self.log.event("timing_total", cups=len(rows), steps={k: round(v, 2) for k, v in avg.items()})
        self.log(text)

    # ---- 一杯：從讀好訂單，到讀好下一張訂單 ----
    @quiet
    def look(self, t0, t1, t2, sc):
        """看了一次畫面：t0 開始抓圖、t1 抓好、t2 認完。"""
        if not self.on:
            return
        name = sc.kind if sc.kind != "ingame" else f"ingame:{sc.label}"
        if name != self.seen:
            self.seen = name
            if self.cup:
                self.cup["pages"].append((t1, name))
        if self.cup:
            self.cup["looks"].append((t1, t1 - t0, t2 - t1))

    @quiet
    def read(self, t0, t1, why):
        """讀了一次訂單。why 是還不能用的原因，讀好了是 None。"""
        if self.cup:
            self.cup["reads"].append((t0, t1, why))

    @quiet
    def sent(self, step, ok):
        """按了一次空白鍵；ok 是有沒有在時限內換頁。"""
        if self.cup:
            self.cup["keys"].append((self.pressed, step, bool(ok)))

    @quiet
    def press(self):
        self.pressed = self.clock()

    @quiet
    def gauge(self, t0, t1):
        if self.cup:
            self.cup["gauge"] += t1 - t0

    @quiet
    def paused(self):
        """切出遊戲：這一杯的時間不準，不算。"""
        self.cup = None

    @quiet
    def ready(self):
        """訂單讀好了。上一杯已經送出就結算上一杯，開始計下一杯；同一杯重看不算。"""
        if not self.on:
            return
        c, now = self.cup, self.clock()
        if c and not any(s == "step2" for _, s, _ in c["keys"]):
            return
        self.cup = {"t": now, "pages": [], "looks": [], "reads": [], "keys": [], "gauge": 0.0}
        if c:
            self._close(c, now)

    def _close(self, c, now):
        one = [t for t, s, _ in c["keys"] if s == "step1"]
        two = [t for t, s, _ in c["keys"] if s == "step2"]
        page2 = next((t for t, p in c["pages"] if p == "step2"), two[0])
        sent = two[-1]
        left = next((t for t, p in c["pages"] if t > two[0] and p != "step2"), None)       # 送出後第一次看到不是 Step2
        back = next((t for t, p in c["pages"] if t > two[0] and p == "step1"), now)        # 換到下一位的 Step1
        turn = one[-1] if one else c["t"]
        steps = {"step1": turn - c["t"], "turn": page2 - turn, "step2": two[0] - page2, "gauge": c["gauge"], "next": max(0.0, back - two[0] - c["gauge"]), "read": now - back}
        after = [x for x in c["looks"] if x[0] >= two[0]]
        reads = [r for r in c["reads"] if r[0] >= two[0]]
        rel = lambda t: None if t is None else round(t - two[0], 2)
        row = {"total": round(now - c["t"], 2), "steps": {k: round(max(0.0, v), 2) for k, v in steps.items()},
               # 以下都是「送出 Step2 之後」幾秒
               "left": rel(left), "back": rel(back), "read_from": rel(reads[0][0]) if reads else None, "read_done": rel(now),
               "pages": [[rel(t), p] for t, p in c["pages"] if t > two[0]][:12],
               "grab": _ms([x[1] for x in after]), "see": _ms([x[2] for x in after]), "read": _ms([r[1] - r[0] for r in reads]),
               "not_yet": {w: sum(r[2] == w for r in reads) for w in sorted({r[2] for r in reads if r[2]})},
               "all_grab": _ms([x[1] for x in c["looks"]]), "all_see": _ms([x[2] for x in c["looks"]]),
               "again": [s for i, (_, s, _) in enumerate(c["keys"]) if any(s == q for _, q, _ in c["keys"][:i])], "no_turn": [s for _, s, ok in c["keys"] if not ok]}
        if sent != two[0]:
            row["last_sent"] = rel(sent)
        try:
            row.update(self.load.take())
        except Exception:
            pass
        self.rows.append(row)
        self.log.event("timing", **row)
