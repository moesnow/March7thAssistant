"""欢闹厨房第二话的鲷鱼烧识别。"""
from __future__ import annotations

import cv2
import numpy as np
from PIL import Image


WIDTH = 1280
HEIGHT = 720
GRILL_CENTERS = (82, 160, 245, 320)


def _hsv(image: Image.Image) -> np.ndarray:
    if abs(image.width / image.height - 16 / 9) > .02:
        raise ValueError("欢闹厨房需要 16:9 的游戏客户区截图")
    rgb = np.asarray(image.convert("RGB").resize((WIDTH, HEIGHT), Image.Resampling.BILINEAR))
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)


def fish_orders(image: Image.Image, *, hsv: np.ndarray | None = None) -> tuple[tuple[float, float], ...]:
    """返回待交付鲷鱼烧的订单图标中心，坐标按游戏客户区归一化。"""
    hsv = _hsv(image) if hsv is None else hsv
    orange = cv2.inRange(hsv[120:335, 220:1230], (3, 125, 155), (30, 255, 255))
    _, _, regions, _ = cv2.connectedComponentsWithStats(orange)
    result = []
    for x, y, width, height, area in regions[1:]:
        if not (28 <= width <= 45 and 18 <= height <= 32 and area >= 350):
            continue
        x, y = int(x + 220), int(y + 120)
        width, height = int(width), int(height)
        background = hsv[y - 8:y + height + 8, x - 8:x + width + 8]
        hue, saturation, value = background.transpose(2, 0, 1)
        pale = (value > 165) & ((saturation < 35) | ((hue > 64) & (hue < 80) & (saturation < 110)))
        if pale.mean() >= .49:
            result.append(((x + width / 2) / WIDTH, (y + height / 2) / HEIGHT))
    return tuple(sorted(result))


def grill_states(image: Image.Image | np.ndarray) -> tuple[str, ...]:
    """返回四个烤位状态，只有看到星光时才报告 ready。

    星光会闪烁，调用方应在同一条鱼仍在烤位时保留已确认的 ready 状态。
    """
    hsv = cv2.cvtColor(image, cv2.COLOR_RGB2HSV) if isinstance(image, np.ndarray) else _hsv(image)
    states = []
    for x in GRILL_CENTERS:
        hue, saturation, value = hsv[419:461, x - 24:x + 24].transpose(2, 0, 1)
        fish = (hue < 28) & (saturation > 80) & (value > 95)
        if fish.mean() < .25:
            states.append("empty")
        else:
            # 鱼肉本身较浅，星光接近白色且会有高亮中心。
            # 排除较淡的鱼和冰淇淋转移动画造成的高亮遮挡。
            sparkle = hsv[416:466, x - 26:x + 26]
            bright = (sparkle[..., 2] >= 250) & (sparkle[..., 1] < 90)
            _, _, components, _ = cv2.connectedComponentsWithStats(bright.astype(np.uint8))
            largest = max((area for _, _, _, _, area in components[1:]), default=0)
            confirmed = np.median(saturation[fish]) >= 150 and bright.sum() >= 5 and largest >= 3
            states.append("ready" if confirmed else "cooking")
    return tuple(states)
