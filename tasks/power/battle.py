import cv2
import numpy as np

from utils.game_key_templates import find_character_details_prompt
from utils.image_utils import ImageUtils


SPEED_BUTTON = (0.805, 0.018, 0.092, 0.062)
SPEED_TEMPLATE = "./assets/images/purefiction/battle_speed.png"
SPEED_SCALES = (0.58, 1.05)
TOUCH_PAUSE_TEMPLATE = "./assets/touch_720/images/power/pause.png"
PC_PAUSE_TEMPLATE = "./assets/images/purefiction/battle_pause.png"
PC_AUTO_ICON_TEMPLATE = "./assets/images/screen/currency_wars/s2_auto_button.png"
LEGACY_AUTO_DISABLED_TEMPLATE = "./assets/images/share/base/not_auto.png"
LEGACY_AUTO_DISABLED_CROP = (0, 903 / 1080, 144 / 1920, 120 / 1080)
PC_BATTLE_CONTROLS = (1592 / 1920, 17 / 1080, 320 / 1920, 81 / 1080)
PC_PAUSE_SEARCH_LEFT = 210
# 相对 battle_pause.png 左上角偏移，在 1920x1080 下对应 (1728..1801, 26..70)，
# 使外圈半透明胶囊上下边恰好落在 classify_combat_button 排除的首尾行。
PC_AUTO_BOX_OFFSET = (-129, -56, -10, 34)
_TEMPLATE_CACHE: dict[tuple[str, int], np.ndarray] = {}


def _read_cached_template(path: str, flags: int = cv2.IMREAD_COLOR):
    key = (path, flags)
    cached = _TEMPLATE_CACHE.get(key)
    if cached is not None:
        return cached
    image = ImageUtils.read_image(path, flags)
    if image is not None:
        _TEMPLATE_CACHE[key] = image
    return image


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


def pc_auto_battle_status(auto):
    """通过 PC 右上角暂停图标定位自动战斗按钮并按亮边框判断开关状态。"""
    result = auto.take_screenshot(crop=PC_BATTLE_CONTROLS)
    if not isinstance(result, (tuple, list)) or len(result) < 1 or not hasattr(result[0], "convert"):
        return None
    pixels = np.asarray(result[0].convert("RGB"))
    if pixels.ndim != 3 or pixels.shape[2] != 3 or pixels.shape[0] < 40 or pixels.shape[1] < 160:
        return None
    if pixels.shape[:2] != (81, 320):
        interpolation = cv2.INTER_AREA if pixels.shape[1] > 320 or pixels.shape[0] > 81 else cv2.INTER_CUBIC
        pixels = cv2.resize(pixels, (320, 81), interpolation=interpolation)

    pause = _read_cached_template(PC_PAUSE_TEMPLATE)
    auto_icon = _read_cached_template(PC_AUTO_ICON_TEMPLATE, cv2.IMREAD_GRAYSCALE)
    if pause is None or auto_icon is None:
        return None

    pause_area = cv2.cvtColor(pixels[:, PC_PAUSE_SEARCH_LEFT:], cv2.COLOR_RGB2BGR)
    if pause_area.shape[0] < pause.shape[0] or pause_area.shape[1] < pause.shape[1]:
        return None
    _, pause_score, _, pause_loc = cv2.minMaxLoc(cv2.matchTemplate(pause_area, pause, cv2.TM_CCOEFF_NORMED))
    if pause_score < 0.88:
        return None

    px = PC_PAUSE_SEARCH_LEFT + pause_loc[0]
    py = pause_loc[1]
    dx1, dx2, dy1, dy2 = PC_AUTO_BOX_OFFSET
    x1, x2, y1, y2 = px + dx1, px + dx2, py + dy1, py + dy2
    if x1 < 0 or y1 < 0 or x2 > pixels.shape[1] or y2 > pixels.shape[0] or x2 <= x1 or y2 <= y1:
        return None

    patch = pixels[y1:y2, x1:x2]
    gray = cv2.cvtColor(patch, cv2.COLOR_RGB2GRAY)
    if gray.shape[0] < auto_icon.shape[0] or gray.shape[1] < auto_icon.shape[1]:
        return None
    _, icon_score, _, _ = cv2.minMaxLoc(cv2.matchTemplate(gray, auto_icon, cv2.TM_CCOEFF_NORMED))
    if icon_score < 0.70:
        return None

    resized = cv2.resize(patch, (70, 36), interpolation=cv2.INTER_AREA)
    return classify_combat_button(resized)


def pc_auto_battle_disabled_hint(auto, config=None, *, legacy_threshold: float = 0.9) -> bool:
    """检查 PC 战斗左下角角色详情键帽提示（仅手动战斗显示）。"""
    key = (
        config.get_game_hotkey("hotkey_character_details", "c")
        if config is not None and hasattr(config, "get_game_hotkey")
        else "c"
    )
    if key == "c":
        if auto.find_element(
            LEGACY_AUTO_DISABLED_TEMPLATE, "image", legacy_threshold,
            crop=LEGACY_AUTO_DISABLED_CROP, scale_range=(0.95, 1.05),
        ):
            return True
    return bool(find_character_details_prompt(auto, key))


class PCAutoBattleMonitor:
    """结合右上角自动战斗按钮状态与左下角提示，避免误判与重复误关自动战斗。"""

    def __init__(self, *, confirm_off_frames: int = 2, legacy_threshold: float = 0.9):
        self.confirm_off_frames = max(1, int(confirm_off_frames))
        self.legacy_threshold = float(legacy_threshold)
        self._off_streak = 0

    def reset(self):
        self._off_streak = 0

    def check(self, auto, config, *, check_hud: bool = True, check_hint: bool = True) -> tuple[bool, bool]:
        """返回 (should_enable, matched_hint)。"""
        from tasks.base.task_steps import FATAL_GAME_ERRORS

        status = None
        if check_hud:
            try:
                status = pc_auto_battle_status(auto)
            except FATAL_GAME_ERRORS:
                raise
            except Exception:
                status = None
        if status is True:
            self._off_streak = 0
            return False, False
        if check_hint and pc_auto_battle_disabled_hint(auto, config, legacy_threshold=self.legacy_threshold):
            self._off_streak = 0
            return True, True
        if status is False:
            self._off_streak += 1
            if self._off_streak >= self.confirm_off_frames:
                self._off_streak = 0
                return True, False
            return False, False
        self._off_streak = 0
        return False, False
