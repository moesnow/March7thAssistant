"""欢闹厨房的装盘订单识别。配料按从盘底到顶部记录。"""
from __future__ import annotations

import cv2
import numpy as np


TOFU = "油豆腐"
FISH = "鲷鱼烧"
SCOOP = "冰淇淋球"


def stacked_ingredients(hsv: np.ndarray, plate_width: int) -> tuple[str, ...]:
    """识别三层组合，未确认全部配料时返回空元组。"""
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
        if (
            .43 * plate_width < width < .80 * plate_width
            and .16 * plate_width < height < .48 * plate_width
            and width > 1.3 * height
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
    if len(parts) != 3:
        return ()
    parts.sort(key=lambda item: -item[1])
    result = []
    while parts:
        bottom = parts[0][1]
        same_row = [part for part in parts if bottom - part[1] < .10 * plate_width]
        result.extend(part[2] for part in sorted(same_row))
        del parts[:len(same_row)]
    return tuple(result)
