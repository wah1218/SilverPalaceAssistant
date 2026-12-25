"""本機辨識不確定時問 DeepSeek。只送裁下來的小圖，不含 UID；金鑰不會出現在錯誤訊息裡。"""
import base64
import json
import re

import cv2
import numpy as np

import settings
import vision

KEYS = list(vision.NAMES)


def question_sheet(crop):
    """上排左邊是要認的圖示，下面是 1~13 號的對照圖。附對照圖比只給名稱準得多。"""
    size = 150
    sheet = np.full((size * 4 + 30, size * 5, 3), 40, np.uint8)
    q = cv2.resize(crop, (size, size), interpolation=cv2.INTER_CUBIC)
    sheet[:size, :size] = q
    cv2.rectangle(sheet, (0, 0), (size - 1, size - 1), (0, 255, 255), 3)
    cv2.putText(sheet, "?", (size + 12, 100), cv2.FONT_HERSHEY_SIMPLEX, 3, (0, 255, 255), 5)
    for i, k in enumerate(KEYS):
        t = vision.read_image(vision.TEMPLATES / f"icon_{k}.png", cv2.IMREAD_UNCHANGED)
        s = 108 / max(t.shape[:2])
        t = cv2.resize(t, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
        h, w = t.shape[:2]
        y, x = size + 30 + size * (i // 5) + (size - h) // 2, size * (i % 5) + 36 + (size - 36 - w) // 2
        a = t[:, :, 3:] / 255
        sheet[y:y + h, x:x + w] = (t[:, :, :3] * a + sheet[y:y + h, x:x + w] * (1 - a)).astype(np.uint8)
        cv2.putText(sheet, str(i + 1), (size * (i % 5) + 4, size + 60 + size * (i // 5)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2)
    return sheet


class Asker:
    def __init__(self, cfg, log, client=None):
        self.cfg, self.log, self.client = cfg, log, client
        if client is None and cfg["enabled"]:
            key = settings.read_key()
            if not key:
                log("沒有 DeepSeek 金鑰，不確定時無法求助")
                return
            from openai import OpenAI
            self.client = OpenAI(api_key=key, base_url=cfg["base_url"], timeout=cfg["timeout"], max_retries=0)

    def _ask(self, img, prompt):
        if self.client is None:
            return None
        big = cv2.resize(img, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC) if img.shape[0] < 200 else img
        _, buf = cv2.imencode(".png", big)
        url = "data:image/png;base64," + base64.b64encode(buf).decode()
        try:
            r = self.client.chat.completions.create(
                model=self.cfg["model"], response_format={"type": "json_object"},
                extra_body={"thinking": {"type": "disabled"}},
                messages=[{"role": "user", "content": [{"type": "image_url", "image_url": {"url": url}},
                                                       {"type": "text", "text": prompt}]}])
            obj = json.loads(r.choices[0].message.content)
            return obj if isinstance(obj, dict) else None
        except Exception as e:
            self.log(f"DeepSeek 沒有回答（{type(e).__name__}）")      # 只記錯誤種類，避免訊息夾帶金鑰
            return None

    def icon(self, img):
        """回傳材料代號，或 None（不知道）。"""
        obj = self._ask(question_sheet(img), "左上角黃框裡是要辨認的圖示，下面是編號 1 到 13 的對照圖。"
                        "比對形狀和顏色，黃框裡的是哪一個編號？都不像就回 0。"
                        '只回 JSON：{"look": "黃框圖示的形狀與主要顏色", "number": 編號}')
        n = (obj or {}).get("number")
        return KEYS[n - 1] if isinstance(n, int) and 1 <= n <= len(KEYS) else None

    def stamina(self, img):
        """回傳 (目前, 上限)，或 None。"""
        obj = self._ask(img, '讀出圖中「目前/上限」格式的數字。只回 JSON：{"text": "目前/上限"}，看不清楚回 {"text": ""}')
        m = re.fullmatch(r"\s*(\d{1,4})\s*/\s*(\d{1,4})\s*", str((obj or {}).get("text", "")))
        if not m:
            return None
        return int(m[1]), int(m[2])
