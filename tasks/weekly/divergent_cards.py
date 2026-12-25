"""差分宇宙 选卡与攻略推荐标记识别。所有检测在同一张 1920×1080 游戏画面上完成。"""

from dataclasses import dataclass
from functools import lru_cache

import cv2
import numpy as np

from module.config.platform import InvalidGameConnection
from module.game.adb_transport import AdbError
from module.logger import log
from utils.image_utils import ImageUtils


# 相邻卡片中心间距、品质色带的纵坐标。奇物看底部光带，奇迹看顶部，其余看插画下沿。
CARD_LAYOUT = {
    "equation": (470, 535),
    "blessing": (476, 535),
    "relic": (476, 824),
    "wish": (488, 315),
}
QUALITY = {"白": 1, "蓝": 2, "紫": 3, "金": 4}


@dataclass(frozen=True)
class Card:
    x: int
    quality: str = ""
    new: bool = False
    expanded: bool = False
    recommendation: int = 0  # 2 橙色书，1 蓝色书或普通建议


def game_frame(screenshot):
    rgb = np.asarray(screenshot)
    if rgb.shape[:2] != (1080, 1920):
        rgb = cv2.resize(rgb, (1920, 1080), interpolation=cv2.INTER_LINEAR)
    return rgb[:, :, :3]


def read_line(pixels):
    from module.ocr import ocr

    # OCR 后端会直接抛出推理异常。单帧失败可重试，设备和连接错误仍交由上层处理。
    try:
        lines = ocr.recognize_multi_lines(np.ascontiguousarray(pixels), recognition_only=True)
        return lines[0][1][0].strip() if lines else ""
    except (InvalidGameConnection, AdbError, ConnectionError):
        raise
    except Exception as error:
        log.warning(f"差分宇宙单行 OCR 识别失败，本帧按未识别处理：{error}")
        return ""


@lru_cache(maxsize=5)
def _template(name):
    bgr = ImageUtils.read_image(f"./assets/images/screen/divergent_universe/{name}.png")
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def _has_icon(card, name):
    score, _ = ImageUtils.scale_and_match_template(card, _template(name))
    return score >= 0.9


def _card_centers(hsv, spacing, y):
    # 三选一的两条暗缝正好是二选一的卡心。只检查色带中间，避免跨到相邻卡。
    def present(x):
        return np.median(hsv[y - 10:y + 11, x - 18:x + 18, 2]) > 80

    if present(960 - spacing) or present(960 + spacing):
        return (960 - spacing, 960, 960 + spacing)
    left, right = 960 - spacing // 2, 960 + spacing // 2
    if present(left) and present(right):
        return (left, right)
    return (960,)


def _quality(hsv, x, y, kind):
    # 取宽条中位数，排除星级、文字、图案和少量闪光。低亮度或颜色不明确时留空。
    hue, saturation, value = np.median(hsv[y - 10:y + 11, x - 145:x + 145], axis=(0, 1))
    if value < 80:
        return ""
    if saturation < 45:
        return "白" if kind in ("relic", "blessing") else ""
    if 5 <= hue <= 32:
        return "金"
    if 94 <= hue <= 119:
        return "蓝"
    if 121 <= hue <= 145 and kind in ("equation", "wish"):
        return "紫"
    return ""


def _book_priority(hsv, x):
    # 右上角的推荐图标同时有深色圆底和高亮书页。排除同色卡面和奇迹的切角。
    h, s, v = cv2.split(hsv[255:294, x + 156:x + 195])
    dark = (v[5:33, 5:33] < 75).reshape(2, 14, 2, 14).sum(axis=(1, 3))
    if dark.min() < 22:
        return 0
    if np.count_nonzero((h <= 25) & (s > 175) & (v > 195)) >= 150:
        return 2
    if np.count_nonzero((h > 96) & (h < 118) & (s > 105) & (v > 180)) >= 150:
        return 1
    return 0


def detect_cards(rgb, kind):
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    spacing, y = CARD_LAYOUT[kind]
    cards = []
    for x in _card_centers(hsv, spacing, y):
        area = rgb[225:880, x - 214:x + 214]
        expanded = kind == "equation" and "已展开" in read_line(rgb[250:292, x - 205:x - 119])
        recommendation = _book_priority(hsv, x)
        if not recommendation and kind == "blessing" and _has_icon(area, "rec_blessing"):
            recommendation = 1
        cards.append(Card(x, _quality(hsv, x, y, kind), _has_icon(area, "new_" + kind),
                          expanded, recommendation))
    return cards


def selection_matches(before, after, kind, cards):
    """点击前复核静态区域，避免重新执行整套 OCR 和模板匹配。"""
    def changed(left, top, right, bottom):
        # 先平滑图标边缘的压缩噪声，再判断局部是否有明显变化。
        old = cv2.blur(before[top:bottom, left:right], (5, 5))
        new = cv2.blur(after[top:bottom, left:right], (5, 5))
        return np.mean(cv2.absdiff(old, new) > 32) > 0.03

    if changed(96, 63, 238, 97):  # 前一帧已识别的标题
        return False
    spacing, y = CARD_LAYOUT[kind]
    centers = _card_centers(cv2.cvtColor(after, cv2.COLOR_RGB2HSV), spacing, y)
    if centers != tuple(card.x for card in cards):
        return False
    for x in centers:
        if (changed(x - 205, 250, x - 119, 292)  # 左上角标记
                or changed(x + 156, 255, x + 195, 294)  # 推荐标记
                or changed(x - 145, y - 10, x + 145, y + 11)  # 品质色带
                or changed(x - 145, 555, x + 145, 650)):  # 卡片内容
            return False
    return True


def choose_card(cards, *, prefer_new=True, prefer_expanded=True, prefer_recommended=True, prefer_quality=True):
    """逐级查找，命中同一优先级时取最左侧。二选一无可用信息时沿用左侧。"""
    for enabled, attr, label in (
        (prefer_new, "new", "图鉴未收集"),
        (prefer_expanded, "expanded", "已展开"),
        (prefer_recommended, "recommendation", "攻略推荐"),
    ):
        if enabled:
            best = max(cards, key=lambda card: getattr(card, attr))
            if getattr(best, attr):
                return best, label
    if prefer_quality and all(card.quality for card in cards):
        best = max(cards, key=lambda card: QUALITY[card.quality])
        return best, f"最高品质（{best.quality}）"
    return cards[(len(cards) - 1) // 2], "默认位置"
