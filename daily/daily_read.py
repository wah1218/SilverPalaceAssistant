"""離線讀地產頁上的兩個小字：右上角協助圖示下面的「2/3」（派出幾個／最多幾個）和收益的倒數。
借用紅藤的 Windows 文字辨識（只用不改）。同一塊放大三種倍率各讀一次，讀到的要一致才算；讀不到、對不起來一律回 None，不猜。"""
import re
import sys
import threading

import cv2

import daily_vision
from daily_settings import HERE

COUNT = (1795, 190, 1885, 222)          # 「2/3」的位置（1920x1080）；其他比例跟著右上角走，位置不對只會讀不到
COOL = (190, 100, 445, 138)             # 「04:58後可領取收益」整條
SCALES = (3, 4, 6)
LIMIT = 10                              # 最多等幾秒；平常 1～2 秒


def read_lines(crops):
    """每張小圖各自讀出的字（去掉空白）。讀不到就丟例外。"""
    folder = str(HERE.parent / "scarlet")
    if folder not in sys.path:
        sys.path.append(folder)
    from sc_ocr import Ocr
    ocr, box = Ocr.__new__(Ocr), []

    def work():
        try:
            box.append(_read(ocr, crops))
        except Exception as e:
            box.append(e)

    t = threading.Thread(target=work, daemon=True)               # 讀字程式卡住時不能把領獎也卡住
    t.start()
    t.join(LIMIT)
    if not box:
        if getattr(ocr, "p", None) is not None:
            ocr.p.kill()
        raise TimeoutError("文字辨識太久沒回應")
    if isinstance(box[0], Exception):
        raise box[0]
    return box[0]


def _read(ocr, crops):
    ocr.__init__()
    try:
        out = []
        for c in crops:
            for k in SCALES:
                big = cv2.resize(c, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
                big = cv2.copyMakeBorder(big, 40, 40, 60, 60, cv2.BORDER_REPLICATE)
                out.append("".join("".join(line[4].split()) for line in ocr.lines(big, 1.0)).replace("：", ":"))
        return out
    finally:
        ocr.close()


# 「04:58後可領取收益」「11後可領取收益」。前面多出數字、少了冒號或位數不對都不算，寧可不寫
TIME = r"^[^0-9:]{0,3}((?:[0-9]{1,2}:)?[0-9]{2}:[0-9]{2}|[0-9]{1,2})後可領"


def _crop(img, box, dx=0, dy=0):
    x0, y0, x1, y1 = box
    x0, y0, x1, y1 = x0 + dx, y0 + dy, x1 + dx, y1 + dy
    if x0 < 0 or y0 < 0 or x1 > img.shape[1] or y1 > img.shape[0]:
        return None
    return img[y0:y1, x0:x1]


def _agree(crops, pattern, read):
    """讀到至少兩次、而且全部一樣才回傳 match。"""
    crops = [c for c in crops if c is not None]
    if not crops:
        return None
    try:
        hits = [m for m in (re.search(pattern, t) for t in (read or read_lines)(crops)) if m]
    except Exception:                                    # 沒有文字辨識也照常領獎，只是少一句說明
        return None
    return hits[0] if len(hits) >= 2 and len({m.group() for m in hits}) == 1 else None


def dispatched(imgs, read=None):
    """(派出幾個, 最多幾個)；看不清楚回 None。"""
    m = _agree([_crop(i, COUNT, i.shape[1] - daily_vision.W) for i in imgs], r"^([0-9])/([1-9])$", read)
    n = m and (int(m[1]), int(m[2]))
    return n if n and n[0] <= n[1] else None


def time_left(img, hit, read=None):
    """「還要 4 分 58 秒」；看不清楚回 None。hit 是倒數標記找到的位置。"""
    box = daily_vision.load_labels()["estate_cooldown"]["box"]
    m = _agree([_crop(img, COOL, hit.rect[0] - box[0], hit.rect[1] - box[1])], TIME, read)
    if not m:
        return None
    part = [int(x) for x in m[1].split(":")]
    if any(x > 59 for x in part[-2:]) or not any(part):
        return None
    return "還要 " + " ".join(f"{n} {u}" for n, u in zip(part, ("小時", "分", "秒")[-len(part):]) if n or len(part) == 1)
