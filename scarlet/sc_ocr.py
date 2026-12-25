"""離線文字辨識：開一個 PowerShell 用 Windows 內建的辨識引擎，不連網、不用安裝。"""
import base64
import json
import re
import subprocess
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
FIX = str.maketrans({"O": "0", "o": "0", "〇": "0", "l": "1", "I": "1", "丨": "1", "|": "1", "]": "1", "Z": "2", "S": "5", "B": "8",
                     "（": "(", "）": ")", "：": ":", ",": "", "，": "", ".": "", " ": ""})


class OcrError(Exception):
    pass


class Ocr:
    def __init__(self):
        self.p = subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(HERE / "ocr.ps1")],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  encoding="utf-8", creationflags=0x08000000)
        if (first := self.p.stdout.readline().strip()) != "READY":
            raise OcrError(f"Windows 的繁體中文文字辨識不能用：{first or '沒有回應'}")

    def close(self):
        self.p.stdin.close()
        self.p.wait(5)

    def lines(self, img, zoom=1.0):
        """[(x, y, w, h, 文字)]，座標換回原圖。"""
        big = img if zoom == 1 else cv2.resize(img, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_CUBIC)
        data = base64.b64encode(cv2.imencode(".png", big, [cv2.IMWRITE_PNG_COMPRESSION, 1])[1]).decode()
        self.p.stdin.write(data + "\n")
        self.p.stdin.flush()
        out = self.p.stdout.readline().strip()
        if not out.startswith("["):
            raise OcrError(out or "文字辨識程式已結束")
        return [(*(round(v / zoom) for v in l[:4]), l[4]) for l in json.loads(out)]

    def rows(self, img, boxes, zoom=2.0, gap=30):
        """一次讀好幾塊：每塊放大後疊成一張圖。回傳和 boxes 一樣順序的文字。"""
        cuts = [cv2.resize(img[y0:y1, x0:x1], None, fx=zoom, fy=zoom, interpolation=cv2.INTER_CUBIC) for x0, y0, x1, y1 in boxes]
        w = max(c.shape[1] for c in cuts) + 2 * gap
        sheet, tops, y = [], [], 0
        for c in cuts:
            row = np.full((c.shape[0] + gap, w, 3), c[:3].reshape(-1, 3).mean(0), np.uint8)
            row[gap // 2:gap // 2 + c.shape[0], gap:gap + c.shape[1]] = c
            tops.append((y, y + row.shape[0]))
            sheet.append(row)
            y += row.shape[0]
        got = self.lines(np.vstack(sheet))
        return ["".join(t for x, ly, _, h, t in sorted(got, key=lambda l: (l[1] // 30, l[0])) if a <= ly + h / 2 < b) for a, b in tops]


def digits(ocr, img, boxes):
    """讀單獨的小數字，讀不到的換一個亮度門檻再試。"""
    out = [None] * len(boxes)
    for bright in (135, 110, 90):
        todo = [i for i, v in enumerate(out) if v is None]
        for i, v in zip(todo, _digits(ocr, img, [boxes[i] for i in todo], bright) if todo else ()):
            out[i] = v
    return out


def _digits(ocr, img, boxes, bright):
    """讀單獨的小數字：只留亮的字、並排三份再讀，三份一樣才算數，否則 None。"""
    sheet, spots = [], []                                # 空的格子不放進去，不然整張都會讀不到
    for x0, y0, x1, y1 in boxes:
        mask = (img[y0:y1, x0:x1].min(axis=2) > bright).astype(np.uint8)
        n, lab, stat, _ = cv2.connectedComponentsWithStats(mask)
        keep = [i for i in range(1, n) if stat[i, 3] >= 0.35 * (y1 - y0) and stat[i, 2] <= 0.9 * (x1 - x0)]
        if keep:
            row = np.full((120, 900, 3), 255, np.uint8)
            on = np.isin(lab, keep).astype(np.uint8)
            ys, xs = np.where(on)
            soft = np.where(cv2.dilate(on, np.ones((3, 3), np.uint8)) > 0, 255 - img[y0:y1, x0:x1].min(axis=2), 255).astype(np.uint8)
            cut = np.pad(soft, 1, constant_values=255)[ys.min():ys.max() + 3, xs.min():xs.max() + 3]        # 連同柔邊一圈
            cut = cv2.resize(cut, None, fx=60 / cut.shape[0], fy=60 / cut.shape[0], interpolation=cv2.INTER_CUBIC)
            cut = cv2.normalize(cut, None, 0, 255, cv2.NORM_MINMAX)
            cut[cut > 170] = 255
            one = cv2.copyMakeBorder(cut, 0, 0, 4, 4, cv2.BORDER_CONSTANT, value=255)
            three = np.hstack([one] * 3)[:, :860]
            row[30:30 + three.shape[0], 20:20 + three.shape[1]] = three[..., None]
            sheet.append(row)
        spots.append(len(sheet) - 1 if keep else -1)
    if not sheet:
        return [None] * len(boxes)
    got = ocr.lines(np.vstack(sheet))
    out = []
    for i in spots:
        text = "".join(l[4] for l in sorted(got) if i * 120 <= l[1] + l[3] / 2 < (i + 1) * 120).translate(FIX)
        k = len(text) // 3
        out.append(int(text[:k]) if k and len(text) % 3 == 0 and text.isdigit() and text[:k] * 3 == text else None)
    return out


def number(text):
    """文字裡的第一個整數，沒有就 None。"""
    m = re.search(r"\d+", text.translate(FIX))
    return int(m[0]) if m else None


def fraction(text):
    """「8/8」這種 -> (8, 8)。"""
    m = re.search(r"(\d+)/(\d+)", text.translate(FIX))
    return (int(m[1]), int(m[2])) if m else None