"""紅藤秘弈在總介面裡的設定。存在 assistant\\scarlet.yaml，執行時當成參數交給 scarlet 的 sc_loop.py。

scarlet 資料夾只讀：對手和難度從它的 rivals.yaml 讀出來，之後它加了對手這裡會自動跟上。
"""
import copy

import yaml

import sp_settings

SCARLET = sp_settings.ROOT / "scarlet"
CONFIG = sp_settings.HERE / "scarlet.yaml"
MODES = ("game", "pick", "fresh")       # 照遊戲停在的那一位／自己挑幾位照順序打／還沒打過的先打
DEFAULTS = {
    "mode": "game",
    "picks": [],                # 自己挑的，照打的順序：[{rival: 阿芙, difficulty: 2, games: 3}, …]；difficulty 0 = 照遊戲停的那一關
    "games": 1,                 # 要打幾局
    "until_low": False,         # True = 不看局數，打到領不了獎為止
    "floor": 20,                # 領獎下限：空閒行程要超過這個數才領。只管領獎，不影響打幾局
    "claim": True,              # 自動領獎
    "shares": 0,                # 每局最多領幾份，0 = 付得起的最高份數
    "roam": True,               # 紅藤漫遊有紅點時順便領
    "lose_stop": 3,             # 連輸幾局就停
    "difficulty": 0,            # 照遊戲時指定難度；0 = 照遊戲停的那一關
    "endless": False,           # 過關後接著打紅藤盡頭
}
LIMITS = {"games": (1, 99), "floor": (0, 300), "shares": (0, 15), "lose_stop": (1, 20), "difficulty": (0, 20)}
ROMAN = ("", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII")


class ConfigError(Exception):
    pass


def rivals():
    """{對手: 有幾個難度}，照遊戲裡的順序。"""
    try:
        data = yaml.safe_load((SCARLET / "rivals.yaml").read_text(encoding="utf-8"))
        rows = [(v["order"], k, len(v["tiers"])) for k, v in data.items()]
        return {k: n for _, k, n in sorted(rows)}
    except (OSError, UnicodeDecodeError, yaml.YAMLError, KeyError, TypeError, AttributeError):
        return {"紅薔薇": 8}


def tiers(rival):
    """這位對手可以選幾個難度；照遊戲時不知道會是誰，只給每一位都有的。"""
    known = rivals()
    return known[rival] if rival else min(known.values())


def load(path=None):
    path, cfg = path or CONFIG, copy.deepcopy(DEFAULTS)
    if not path.exists():
        return cfg
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise ConfigError(f"scarlet.yaml 格式錯誤：{e}") from e
    if not isinstance(data, dict):
        raise ConfigError("scarlet.yaml 格式錯誤")
    if "mode" not in data:               # 1.2.0 以前只能選一位：沒寫是紅薔薇，空白是照遊戲
        old = data.pop("rival", "紅薔薇")
        data["mode"] = "pick" if old else "game"
        if old:
            data["picks"] = [{"rival": old, "difficulty": data.pop("difficulty", 0), "games": data.get("games", 1)}]
    data.pop("stop_low", None)           # 舊版的「到下限就停」，2026-12-24 起由 until_low 決定
    for k, v in data.items():
        if k not in DEFAULTS:
            raise ConfigError(f"scarlet.yaml 有不認得的設定：{k}")
        if type(v) is not type(DEFAULTS[k]) or k in LIMITS and not LIMITS[k][0] <= v <= LIMITS[k][1]:
            raise ConfigError(f"{k} 的值不對：{v}")
        cfg[k] = v
    if cfg["mode"] not in MODES:
        raise ConfigError(f"mode 的值不對：{cfg['mode']}")
    if cfg["difficulty"] > tiers(""):
        raise ConfigError(f"照遊戲的對手沒有難度 {cfg['difficulty']}")
    known, seen = rivals(), set()
    for p in cfg["picks"]:
        if not isinstance(p, dict) or set(p) != {"rival", "difficulty", "games"} or type(p["difficulty"]) is not int or type(p["games"]) is not int:
            raise ConfigError(f"挑的對手看不懂：{p}")
        who = p["rival"]
        if not isinstance(who, str) or who not in known or who in seen:
            raise ConfigError(f"沒有這位對手，或重複了：{who}")
        if not 0 <= p["difficulty"] <= known[who]:
            raise ConfigError(f"{who}沒有難度 {p['difficulty']}")
        if not LIMITS["games"][0] <= p["games"] <= LIMITS["games"][1]:
            raise ConfigError(f"{who} 的局數不對：{p['games']}")
        seen.add(who)
    return cfg


def save(cfg, path=None):
    sp_settings.write(path or CONFIG, "# 紅藤秘弈在輔助工具裡的設定，由程式自動存檔。\n" + yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False))


def problem(cfg):
    """這樣設定會停不下來就回傳原因，沒問題回傳空字串。"""
    if cfg["until_low"] and not cfg["claim"]:
        return "「打到領不了獎為止」要同時打開「自動領獎」，不然不會停"
    if cfg["mode"] == "pick" and not cfg["picks"]:
        return "還沒挑對手：先打開至少一位"
    return ""


def tier_name(n):
    return f"難度 {ROMAN[n]}" if n else "難度照遊戲"


def summary(cfg):
    """一句話：會打誰、打幾局。"""
    until = "打到領不了獎為止"
    if cfg["mode"] == "pick":
        n = len(cfg["picks"])
        if not n:
            return "還沒挑對手"
        first = cfg["picks"][0]
        who = f"{first['rival']}　{tier_name(first['difficulty'])}" if n == 1 else f"照順序打 {n} 位"
        return f"{who}　" + (until if cfg["until_low"] else f"{sum(p['games'] for p in cfg['picks'])} 局")
    many = until if cfg["until_low"] else f"{cfg['games']} 局"
    if cfg["mode"] == "fresh":
        return f"沒打過的先打　最多 {many}" if not cfg["until_low"] else f"沒打過的先打　{until}"
    return f"對手照遊戲　{tier_name(cfg['difficulty'])}　{many}"


def order(cfg):
    """清單的順序：1 阿芙 II × 3 局 → 2 勞倫 × 1 局。"""
    return " → ".join(f"{p['rival']}{' ' + ROMAN[p['difficulty']] if p['difficulty'] else ''} {p['games']} 局" for p in cfg["picks"])


def args(cfg):
    """交給 sc_loop.py 的參數。每一項都明講，不受 scarlet 自己的 config.yaml 影響。"""
    word = lambda v: str(v).lower() if isinstance(v, bool) else str(v) or "''"      # 空白要寫成 ''，不然它會當成沒填
    out = {k: cfg[k] for k in ("floor", "claim", "shares", "roam", "lose_stop", "endless")}
    pick = cfg["mode"] == "pick"
    out |= {"rival": "", "difficulty": cfg["difficulty"] if cfg["mode"] == "game" else 0, "fresh": cfg["mode"] == "fresh",
            "plan": ",".join(f"{p['rival']}:{p['difficulty']}:{p['games']}" for p in cfg["picks"]) if pick else ""}
    out["stop_low"] = cfg["until_low"]          # 設了局數就一定打完，空閒行程不夠只是跳過領獎
    out |= {"net": True, "mark_seals": False}          # 介面還沒開放的選項：固定用紅藤的預設
    return [f"games={0 if cfg['until_low'] else 1 if pick else cfg['games']}"] + [f"{k}={word(v)}" for k, v in out.items()]
