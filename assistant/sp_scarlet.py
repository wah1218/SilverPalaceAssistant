"""紅藤秘弈在總介面裡的設定。存在 assistant\\scarlet.yaml，執行時當成參數交給 scarlet 的 sc_loop.py。

scarlet 資料夾只讀：對手和難度從它的 rivals.yaml 讀出來，之後它加了對手這裡會自動跟上。
"""
import copy

import yaml

import sp_settings

SCARLET = sp_settings.ROOT / "scarlet"
CONFIG = sp_settings.HERE / "scarlet.yaml"
DEFAULTS = {
    "games": 1,                 # 要打幾局
    "until_low": False,         # True = 不看局數，打到領不了獎為止
    "floor": 20,                # 領獎下限：空閒行程要超過這個數才領。只管領獎，不影響打幾局
    "claim": True,              # 自動領獎
    "shares": 0,                # 每局最多領幾份，0 = 付得起的最高份數
    "roam": True,               # 紅藤漫遊有紅點時順便領
    "lose_stop": 3,             # 連輸幾局就停
    "rival": "",                # 空白 = 照遊戲停在的那一位
    "difficulty": 0,            # 0 = 照遊戲停的那一關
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
    data.setdefault("rival", "紅薔薇")    # 以前的預設：存過檔的人維持原本打的對手
    data.pop("stop_low", None)           # 舊版的「到下限就停」，2026-12-24 起由 until_low 決定
    for k, v in data.items():
        if k not in DEFAULTS:
            raise ConfigError(f"scarlet.yaml 有不認得的設定：{k}")
        if type(v) is not type(DEFAULTS[k]) or k in LIMITS and not LIMITS[k][0] <= v <= LIMITS[k][1]:
            raise ConfigError(f"{k} 的值不對：{v}")
        cfg[k] = v
    if cfg["rival"] and cfg["rival"] not in rivals():
        raise ConfigError(f"沒有這位對手：{cfg['rival']}")
    if cfg["difficulty"] > tiers(cfg["rival"]):
        raise ConfigError(f"{cfg['rival'] or '照遊戲的對手'}沒有難度 {cfg['difficulty']}")
    return cfg


def save(cfg, path=None):
    sp_settings.write(path or CONFIG, "# 紅藤秘弈在輔助工具裡的設定，由程式自動存檔。\n" + yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False))


def problem(cfg):
    """這樣設定會停不下來就回傳原因，沒問題回傳空字串。"""
    if cfg["until_low"] and not cfg["claim"]:
        return "「打到領不了獎為止」要同時打開「自動領獎」，不然不會停"
    return ""


def args(cfg):
    """交給 sc_loop.py 的參數。每一項都明講，不受 scarlet 自己的 config.yaml 影響。"""
    word = lambda v: str(v).lower() if isinstance(v, bool) else str(v) or "''"      # 空白要寫成 ''，不然它會當成沒填
    out = {k: cfg[k] for k in ("floor", "claim", "shares", "roam", "lose_stop", "difficulty", "rival", "endless")}
    out["stop_low"] = cfg["until_low"]          # 設了局數就一定打完，空閒行程不夠只是跳過領獎
    out |= {"net": True, "mark_seals": False}          # 介面還沒開放的選項：固定用紅藤的預設
    return [f"games={0 if cfg['until_low'] else cfg['games']}"] + [f"{k}={word(v)}" for k, v in out.items()]
