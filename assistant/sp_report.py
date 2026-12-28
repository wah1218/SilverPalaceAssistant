"""出錯自動打包：功能異常停住時，把當時的截圖和這次的執行紀錄存成一個 zip，方便找問題。

所有功能共用，不必各自寫：執行器回報「異常停住」時，總介面就會呼叫這裡。
截圖遮住左下角的 UID，以及主選單上的頭像、稱號、暱稱；文字拿掉 API Key、UID、信箱、電腦名稱和個人路徑。
暱稱每個人不同，程式不知道是什麼，所以不管是哪個畫面，那個位置一律塗黑（開選單的動畫途中也會出現，靠辨識會漏）。
原本的紀錄資料夾只讀不改。
"""
import json
import os
import re
import traceback
import zipfile
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

import sp_card
import sp_settings
import sp_update

FOLDER = sp_settings.HERE / "問題紀錄"
ERRORS = sp_settings.ROOT / ".cache" / "assistant_runtime_error.txt"      # 介面本身的錯誤
KEEP = 20                                       # 最多留幾包，超過就刪最舊的
IMAGES, TEXTS = 8, 12                           # 每包最多放幾張最近的截圖、幾個文字檔
NAME = re.compile(r"\d{8}-\d{6} .+\.zip")       # 只清理自己存的檔，使用者放進來的東西不動
# 要遮的地方，用 1920x1080 的座標寫，再換算到實際大小（2026-12-24 用實機截圖量的）
UID_BOX = (0, 1031, 326, 1080)
NAME_BOX = (350, 145, 860, 300)                 # 主選單的頭像、稱號、暱稱，含開關選單時的移動範圍
# 16:9 以外的畫面被功能換成 1920x1080 後，各種排法、5:4 到 32:9 會落在的範圍；分不出是哪一種，所以全部遮
UID_WIDE, NAME_WIDE = (0, 795, 672, 1080), (85, 0, 1030, 426)


def _path(folder):
    """同一個路徑的各種寫法：斜線、反斜線、JSON 裡重複的反斜線。"""
    return r"[\\/]+".join(re.escape(x) for x in re.split(r"[\\/]+", str(folder).rstrip("\\/")))


def scrub(text):
    """拿掉金鑰、UID、信箱、電腦名稱、個人路徑。"""
    for key in {sp_settings.saved_key(), sp_settings.env_key()}:
        if len(key) >= 8:
            text = text.replace(key, "（金鑰已移除）")
    text = re.sub(r"sk-[A-Za-z0-9_-]{12,}", "（金鑰已移除）", text)
    text = re.sub(r"[\w.+-]+@[\w-]+(\.[\w-]+)+", "（信箱已移除）", text)
    for folder, say in ((sp_settings.ROOT, "（程式資料夾）"), (Path.home(), "（使用者資料夾）")):
        text = re.sub(_path(folder), lambda _, say=say: say, text, flags=re.I)
    text = re.sub(r"(?i)([a-z]:[\\/]+users[\\/]+)[^\\/\s\"'<>|:*?]+", r"\1（已移除）", text)
    if len(pc := os.environ.get("COMPUTERNAME", "")) >= 4:
        text = re.sub(rf"(?i)(?<!\w){re.escape(pc)}(?!\w)", "（電腦名稱）", text)
    text = re.sub(r"(?i)(uid\W{0,4})\d{5,}", r"\1（已移除）", text)
    return re.sub(r"(?<![\d.])\d{9,12}(?![\d.])", "（長數字已移除）", text)       # 沒寫「UID」的 UID


def trace(*error):
    """介面執行中的錯誤：Qt 只會略過，畫面看起來像「點了沒反應」，所以記下來。只留最近的。"""
    text = "".join(traceback.format_exception(*error) if error else traceback.format_exc())
    try:
        old = ERRORS.read_text(encoding="utf-8")[-100_000:] if ERRORS.exists() else ""
        sp_settings.write(ERRORS, old + f"== {datetime.now():%Y-%m-%d %H:%M:%S}\n{scrub(text)}\n")
    except (OSError, UnicodeDecodeError):
        pass


def _spread(box, w, h, ky):
    """box 在 w×h 的畫面上可能出現的範圍。16:9 時就是等比例縮放；其他比例不知道遊戲怎麼排（靠邊、置中、拉伸、放大），
    所以把每種排法的位置整個包起來，寧可多遮。ky：上下可能靠哪裡（0 上、.5 中、1 下）。"""
    x0, y0, x1, y1 = box
    a, b = sorted((w / 1920, h / 1080))
    spots = [(x0 * w / 1920, y0 * h / 1080, x1 * w / 1920, y1 * h / 1080)]
    for s, kxs, kys in ((a, (0, .5), ky), ((a * b) ** .5, (0, .5), ky), (b, (.5,), (.5,))):
        for left in ((w - 1920 * s) * k for k in kxs):
            for top in ((h - 1080 * s) * k for k in kys):
                spots.append((left + x0 * s, top + y0 * s, left + x1 * s, top + y1 * s))
    spots = [p for p in spots if p[2] > 0 and p[3] > 0 and p[0] < w and p[1] < h]
    return min(p[0] for p in spots), min(p[1] for p in spots), max(p[2] for p in spots), max(p[3] for p in spots)


def _bars(img):
    """畫面裡的黑邊有多寬：(上下, 左右)。遊戲的比例和視窗不同時會補黑邊，裡面的東西就會往內移。"""
    dark = img.max(axis=2) <= 16
    h, w = dark.shape
    rows, cols = np.flatnonzero(dark.mean(axis=1) < .995), np.flatnonzero(dark.mean(axis=0) < .995)
    if not len(rows) or not len(cols):
        return 0, 0
    y, x = max(rows[0], h - 1 - rows[-1]), max(cols[0], w - 1 - cols[-1])
    return (int(y) if .03 * h < y < .4 * h else 0), (int(x) if .03 * w < x < .4 * w else 0)


def hide(img, wide, full=False):
    """遮掉 UID、頭像、稱號、暱稱，任何解析度都一樣。wide：遊戲視窗不是 16:9（或不知道）。
    full：確定是整張畫面，再小也遮；否則太小的當成裁下來的小圖，沒有這些位置。"""
    h, w = img.shape[:2]
    if not full and (w < 640 or h < 360):
        return img
    y, x = _bars(img)
    areas = [(0, 0, w, h)] + ([(x, y, w - 2 * x, h - 2 * y)] if x or y else [])
    img = img.copy()

    def black(x0, y0, x1, y1):
        img[max(0, int(y0)):max(0, int(np.ceil(y1))), max(0, int(x0)):max(0, int(np.ceil(x1)))] = 0
    for left, top, aw, ah in areas:
        _, y0, x1, _ = _spread(UID_BOX, aw, ah, (.5, 1))
        black(0, top + y0, left + x1, h)                                # UID 一路遮到左下角
        x0, y0, x1, y1 = _spread(NAME_BOX, aw, ah, (0, .5))
        black(left + x0, top + y0, left + x1, top + y1)
    if wide and abs(w / h - 16 / 9) < .03:
        for x0, y0, x1, y1 in (UID_WIDE, NAME_WIDE):
            black(x0 * w / 1920, y0 * h / 1080, x1 * w / 1920, y1 * h / 1080)
    return img


def capture():
    """現在的遊戲畫面。回傳 (圖或 None, 是不是 16:9 以外的比例, 沒有圖的原因)。遊戲不在最前面就不截，免得截到別的視窗。"""
    try:
        import game
        import mss
        import settings
        import vision
        g = game.Game({"window": settings.DEFAULTS["window"]}, None)
        g.locate()
        left, top, w, h = g.rect()
        wide = w < 1 or h < 1 or not vision.is_16_9(w, h)
        if not g.ready():
            return None, wide, f"停住時遊戲不在最前面，沒有另外截圖（遊戲畫面 {w}×{h}）"
        with mss.MSS() as s:
            img = np.array(s.grab({"left": left, "top": top, "width": w, "height": h}), dtype=np.uint8)[:, :, :3].copy()
        return img, wide, ""
    except Exception as e:                      # 截不到圖不能影響其他紀錄；不知道比例時當作要遮大一點
        return None, True, f"停住時截不到圖：{e}"


def run_folder(logs, started):
    """這次執行的紀錄資料夾（開始之後才建立的最新一個）。"""
    if not logs or not Path(logs).is_dir():
        return None
    new = [d for d in Path(logs).iterdir() if d.is_dir() and d.stat().st_ctime >= started - 1]
    return max(new, key=lambda d: d.stat().st_ctime, default=None)


def newest(folder, kinds, n):
    files = [f for f in folder.rglob("*") if f.suffix.lower() in kinds and f.is_file()]
    return sorted(files, key=lambda f: (f.stat().st_mtime, f.name))[-n:]


def facts(img, where):
    """找問題要先知道的幾件事：版本、停在哪一步、遊戲畫面多大、像不像月卡。"""
    out = ["版本：" + ("、".join(f"{sp_update.PARTS[p]} {d['version']}" for p, d in sp_update.installed().items()) or "不知道"), f"停在哪一步：{where or '不知道'}"]
    if img is None:
        return out
    h, w = img.shape[:2]
    try:
        card = "、".join(f"{k} {v:.2f}" for k, v in sp_card.scores(img).items()) + f"（要 {sp_card.SCORE} 才算認得）"
    except Exception as e:                      # 量不出來不能影響存檔
        card = f"量不出來：{e}"
    return [*out, f"遊戲畫面：{w}×{h}（{'16:9' if abs(w / h - 16 / 9) < .02 else f'{w / h:.2f}:1，不是 16:9'}）", f"月卡畫面像似度：{card}"]


def pack(title, why, logs, started, lines, request, shot, where=""):
    """存成一包，回傳檔案位置。shot 是 capture() 的結果，where 是停在哪一步。"""
    img, wide, no_shot = shot
    FOLDER.mkdir(parents=True, exist_ok=True)
    now = datetime.now()
    out = FOLDER / f"{now:%Y%m%d-%H%M%S} {title}.zip"
    tmp, notes = out.with_suffix(".tmp"), [no_shot] if no_shot else []
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            def add(name, picture, full=False):
                z.writestr(name, cv2.imencode(".jpg", hide(picture, wide, full), [cv2.IMWRITE_JPEG_QUALITY, 88])[1].tobytes())
            if img is not None:
                add("停住時的畫面.jpg", img, True)
            folder = run_folder(logs, started)
            if folder is None:
                notes.append("沒有找到這次執行的紀錄資料夾")
            else:
                for f in newest(folder, (".jpg", ".png"), IMAGES):
                    picture = cv2.imdecode(np.fromfile(f, np.uint8), cv2.IMREAD_COLOR)
                    if picture is None:
                        notes.append(f"圖片讀不進來：{f.name}")
                    else:
                        add(f"截圖/{f.stem}.jpg", picture)
                for f in newest(folder, (".txt", ".jsonl", ".csv"), TEXTS):
                    z.writestr(f"紀錄/{f.name}", scrub(f.read_text(encoding="utf-8", errors="replace")))
            z.writestr("畫面上的紀錄.txt", scrub("\n".join(lines)))
            z.writestr("這次的設定.json", scrub(json.dumps(request, ensure_ascii=False, indent=1, default=str)))
            z.writestr("說明.txt", scrub("\n".join([f"功能：{title}", f"時間：{now:%Y-%m-%d %H:%M:%S}", f"原因：{why}", *facts(img, where), *notes,
                                                   "截圖已遮住 UID、頭像、稱號、暱稱（黑色方塊是遮住的地方，不是畫面壞掉）；文字已拿掉 API Key、UID、信箱、電腦名稱和個人路徑。"])))
        tmp.replace(out)
    finally:
        tmp.unlink(missing_ok=True)
    prune()
    return out


def prune():
    mine = sorted(f for f in FOLDER.iterdir() if NAME.fullmatch(f.name))
    for f in mine[:-KEEP]:
        try:
            f.unlink()
        except OSError:                         # 正被別的程式打開：下次再清
            pass
