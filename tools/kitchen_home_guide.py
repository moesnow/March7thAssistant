"""首单结束后，识别厨房主页和首次营业的高亮教学。"""
from __future__ import annotations

import cv2
import numpy as np
from PIL import Image

from tools.kitchen import _read_label, _rgb


# 点位来自实机点击。旁白只取第一行，避免换行处的半个词被 OCR 吞掉。
# 每项为高亮区内的点、旁白第一行的位置和该行需要同时出现的词。
_GUIDES = {
    "home-guide-progress": ((.793, .253), (.424, .218, .598, .254), ("这里显示", "赶稿")),
    "home-guide-objectives": ((.778, .412), (.386, .400, .571, .435), ("甜品店", "经营目标")),
    "home-guide-open": ((.845, .676), (.501, .665, .687, .699), ("准备好", "正式开业")),
}
HOME_GUIDE_POINTS = {name: point for name, (point, _, _) in _GUIDES.items()}


def _has_highlight(cyan: np.ndarray, point: tuple[float, float]) -> bool:
    # 高亮框出现时先大后小。分别在点位的上下左右找长直边，不依赖某一帧的边框大小。
    height, width = cyan.shape
    x, y = round(point[0] * width), round(point[1] * height)
    if cyan[y - 8:y + 9, x - 16:x + 17].mean() > .80:
        return False
    rows = cyan[:, x - 65:x + 66].mean(axis=1) > .86
    columns = cyan[max(0, y - 12):y + 13].mean(axis=0) > .86
    return bool(rows[max(0, y - 175):y - 12].any() and rows[y + 12:y + 175].any()
                and columns[max(0, x - 320):x - 35].any() and columns[x + 35:x + 320].any())


def identify_home_guide(image: Image.Image) -> str | None:
    """仅返回旁白与高亮目标相符的教学动作，由调用方在点击后重新识别。"""
    hsv = cv2.cvtColor(_rgb(image), cv2.COLOR_RGB2HSV)
    cyan = cv2.inRange(hsv, (79, 51, 179), (99, 255, 255)) != 0
    matches = []
    for name, (point, box, marks) in _GUIDES.items():
        if _has_highlight(cyan, point):
            prompt = _read_label(image, box)
            if all(mark in prompt for mark in marks):
                matches.append(name)
    return matches[0] if len(matches) == 1 else None
