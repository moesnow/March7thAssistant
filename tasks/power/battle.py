import cv2
import numpy as np

from utils.image_utils import ImageUtils


SPEED_BUTTON = (0.805, 0.018, 0.092, 0.062)
SPEED_TEMPLATE = "./assets/images/purefiction/battle_speed.png"
SPEED_SCALES = (0.58, 1.05)
TOUCH_PAUSE_TEMPLATE = "./assets/touch_720/images/power/pause.png"


def classify_combat_button(pixels):
    """按战斗开关上下亮边框判断状态；不完整的边框返回未知。"""
    if pixels.shape != (36, 70, 3):
        return None
    luma = cv2.cvtColor(pixels, cv2.COLOR_RGB2YUV)[:, :, 0]
    rows = cv2.reduce(luma, 1, cv2.REDUCE_AVG).ravel().astype(float)

    # 沿用 StarRailCopilot tasks/combat/state.py 的行亮度峰值条件。
    # 只有 36 行，直接计算，避免给 Android 增加 SciPy 依赖。
    candidates = []
    index = 1
    while index < len(rows) - 1:
        end = index
        if rows[index] > rows[index - 1]:
            while end + 1 < len(rows) and rows[end + 1] == rows[index]:
                end += 1
            if end + 1 < len(rows) and rows[end] > rows[end + 1] and rows[index] >= 96:
                candidates.append((index + end) // 2)
        index = end + 1

    spaced = []
    for candidate in np.argsort(rows[candidates])[::-1]:
        peak = candidates[candidate]
        if all(abs(peak - other) >= 7 for other in spaced):
            spaced.append(peak)

    borders = 0
    for peak in spaced:
        left = right = peak
        while left > 0 and rows[left - 1] <= rows[peak]:
            left -= 1
        while right + 1 < len(rows) and rows[right + 1] <= rows[peak]:
            right += 1
        prominence = rows[peak] - max(rows[left:peak + 1].min(), rows[peak:right + 1].min())
        if prominence < 35:
            continue
        half = rows[peak] - prominence / 2
        left = right = peak
        while rows[left] > half:
            left -= 1
        while rows[right] > half:
            right += 1
        left_edge = left + (half - rows[left]) / (rows[left + 1] - rows[left])
        right_edge = right - (half - rows[right]) / (rows[right - 1] - rows[right])
        if 0 < right_edge - left_edge <= 7:
            borders += 1
    return True if borders == 2 else False if borders == 0 else None


def _capture_speed_button(auto):
    frame, _, _ = auto.take_screenshot(crop=SPEED_BUTTON)
    return frame, cv2.cvtColor(np.asarray(frame), cv2.COLOR_RGB2BGR)


def _double_speed_score(pixels, template):
    score, _ = ImageUtils.scale_and_match_template(pixels, template, scale_range=SPEED_SCALES)
    return score


def battle_speed_visible(auto):
    """用战斗 HUD 上的双箭头确认已经进入战斗。"""
    template = ImageUtils.read_image(SPEED_TEMPLATE)
    if template is None:
        return False
    _, pixels = _capture_speed_button(auto)
    return _double_speed_score(pixels, template) >= 0.90


def _ensure_touch_double_speed(auto):
    pause = ImageUtils.read_image(TOUCH_PAUSE_TEMPLATE)
    arrows = ImageUtils.read_image(SPEED_TEMPLATE)
    if pause is None or arrows is None:
        return False
    frame, _, _ = auto.take_screenshot()
    pixels = np.asarray(frame.convert("RGB"))
    if pixels.shape != (720, 1280, 3):
        return False
    # 用同一帧确认战斗控件仍然可见，技能动画遮住 HUD 时不点击。
    controls = cv2.cvtColor(pixels[20:62, 1110:1250], cv2.COLOR_RGB2BGR)
    score = cv2.minMaxLoc(cv2.matchTemplate(controls, pause, cv2.TM_CCOEFF_NORMED))[1]
    speed = pixels[22:58, 1029:1099]
    if score < 0.86 or _double_speed_score(cv2.cvtColor(speed, cv2.COLOR_RGB2BGR), arrows) < 0.83:
        return False
    enabled = classify_combat_button(speed)
    if enabled is True:
        return True
    if enabled is False:
        auto.click_element((1064 / 1280, 40 / 720, 0, 0), "crop", take_screenshot=False)
    return False


def ensure_double_speed(auto, *, touch=False):
    """触屏按边框、桌面按单双箭头确认倍速，关闭时才尝试开启。"""
    if touch:
        return _ensure_touch_double_speed(auto)
    template = ImageUtils.read_image(SPEED_TEMPLATE)
    if template is None:
        return False
    frame, pixels = _capture_speed_button(auto)
    if _double_speed_score(pixels, template) >= 0.83:
        return True
    # 1 倍速图标只有右侧箭头。排除双箭头匹配后才核对其形状。
    single = template[:, template.shape[1] // 2:]
    score, (left, top) = ImageUtils.scale_and_match_template(pixels, single, scale_range=SPEED_SCALES)
    if score >= 0.90:
        x, y, width, height = SPEED_BUTTON
        cx = x + (left + single.shape[1] / 2) * width / frame.width
        cy = y + (top + single.shape[0] / 2) * height / frame.height
        auto.click_element((cx, cy, 0, 0), "crop")
    return False
