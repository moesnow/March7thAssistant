"""欢闹厨房的装盘订单识别。配料按从盘底到顶部记录。"""
from __future__ import annotations

import cv2
import numpy as np


TOFU = "油豆腐"
FISH = "鲷鱼烧"
SCOOP = "冰淇淋球"


def _three_fish_layout(fish: np.ndarray, width: int) -> bool:
    # 上面两只横着相接，下面只剩中间的一只竖着。用占比容忍缩放时鱼的轮廓连在一起。
    rows = np.flatnonzero(fish.sum(axis=1) > .18 * width)
    cols = np.flatnonzero(fish.sum(axis=0) > .13 * width)
    if not len(rows) or not len(cols):
        return False
    if not (.65 * width <= rows[-1] - rows[0] <= .85 * width and cols[-1] - cols[0] >= .89 * width):
        return False
    start = rows[0]
    upper = fish[start + int(.09 * width):start + int(.25 * width)]
    lower = fish[start + int(.45 * width):start + int(.64 * width)]
    middle = fish.shape[1] // 2
    left = slice(middle - int(.44 * width), middle - int(.17 * width))
    center = slice(middle - int(.16 * width), middle + int(.16 * width))
    right = slice(middle + int(.17 * width), middle + int(.44 * width))
    return bool(
        min(upper[:, left].mean(), upper[:, right].mean()) > .55
        and lower[:, center].mean() > .55
        and max(lower[:, left].mean(), lower[:, right].mean()) < .22
    )


def stacked_ingredients(hsv: np.ndarray, plate_width: int) -> tuple[str, ...]:
    """识别装盘组合，未确认全部配料时返回空元组。"""
    tofu_mask = cv2.inRange(hsv, (18, 115, 170), (35, 255, 255))
    fish_mask = cv2.inRange(hsv, (4, 145, 150), (15, 255, 255))
    _, _, tofu_regions, _ = cv2.connectedComponentsWithStats(tofu_mask)
    parts = []
    for x, y, width, height, area in tofu_regions[1:]:
        if (
            .20 * plate_width < width < .48 * plate_width
            and .20 * plate_width < height < .48 * plate_width
            and area > .033 * plate_width**2
        ):
            parts.append((x + width / 2, y + height / 2, TOFU))
            fish_mask[y:y + height, x:x + width] = 0
    _, _, fish_regions, _ = cv2.connectedComponentsWithStats(fish_mask)
    for x, y, width, height, area in fish_regions[1:]:
        short, long = sorted((width, height))
        if (
            .43 * plate_width < long < .80 * plate_width
            and .16 * plate_width < short < .48 * plate_width
            and long > 1.3 * short
            and area > .055 * plate_width**2
        ):
            parts.append((x + width / 2, y + height / 2, FISH))

    hue, saturation, value = hsv.transpose(2, 0, 1)
    pink = ((hue < 18) | (hue > 165)) & (saturation > 30) & (saturation < 127) & (value > 193)
    _, _, scoop_regions, _ = cv2.connectedComponentsWithStats(pink.astype("uint8"))
    for x, y, width, height, area in scoop_regions[1:]:
        if (
            .25 * plate_width < width < .65 * plate_width
            and .22 * plate_width < height < .55 * plate_width
            and area > .055 * plate_width**2
        ):
            parts.append((x + width / 2, y + height / 2, SCOOP))
    if len(parts) < 3 and all(part[2] == FISH for part in parts) and _three_fish_layout(fish_mask > 0, plate_width):
        return FISH, FISH, FISH
    parts.sort(key=lambda item: -item[1])
    if len(parts) == 2:
        bottom, top = parts
        # 实测两配料订单是一个冰淇淋球紧贴下方的一块豆腐。
        if (
            (bottom[2], top[2]) == (TOFU, SCOOP)
            and abs(bottom[0] - top[0]) <= .14 * plate_width
            and .23 * plate_width <= bottom[1] - top[1] <= .48 * plate_width
        ):
            return TOFU, SCOOP
        return ()
    if len(parts) != 3:
        return ()
    result = []
    while parts:
        bottom = parts[0][1]
        same_row = [part for part in parts if bottom - part[1] < .10 * plate_width]
        result.extend(part[2] for part in sorted(same_row))
        del parts[:len(same_row)]
    return tuple(result)
