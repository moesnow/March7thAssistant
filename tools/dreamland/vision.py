"""二相乐园游梦记（「嗯呢」乐园交响！）的纯视觉识别与棋盘几何。

所有像素坐标均以 1920x1080 标准画面为基准；非 1080p 截图在进入识别前会缩放到 1920x1080。
本模块不直接操作键鼠或游戏窗口，便于单元测试直接喂入合成帧或真实截图。
"""
from __future__ import annotations

from dataclasses import dataclass
import re

import cv2
import numpy as np
from PIL import Image

CANONICAL_WIDTH = 1920
CANONICAL_HEIGHT = 1080

# 5 行 x 8 列透视棋盘（实机核对：二维市区、绘世学院、千星沙滩完全共用同一套透视坐标）。
ROW_Y: tuple[int, ...] = (238, 345, 462, 590, 728)
NUM_ROWS = 5
NUM_COLS = 8

# 选人面板（选择作战邦布 0/4、选择战术邦布 0/2）固定网格中心点（1920x1080）。
COMBAT_PICKER: dict[str, tuple[int, int]] = {
    "avocaboo": (120, 275),   # 果核布 (100, 远程) -> +飞靶布 = 4★ 左轮布
    "paperboo": (282, 275),   # 纸壳布 (80, 阻挡)  -> +格列佛探员 = 4★ 骑士布
    "gulliver": (444, 275),   # 格列佛探员 (120, 远程) -> +纸壳布 = 4★ 骑士布
    "snap": (606, 275),       # 咔嚓仔 (80, 控场)  -> +阿饭 = 4★ 墨丘利
    "dartboo": (120, 455),    # 飞靶布 (60, 远程)  -> +果核布 = 4★ 左轮布
    "afans": (282, 455),      # 阿饭 (80, 治疗)    -> +咔嚓仔 = 4★ 墨丘利
    "booressure": (444, 455), # 幽浮布 (40, 阻挡/闪避) -> +插头布 = 4★ 比克布利克
}
TACTICAL_PICKER: dict[str, tuple[int, int]] = {
    "sharkboo": (120, 690),   # 鲨牙布 (20, 陷阱)
    "bagboo": (282, 690),     # 纸袋布 (80, 增益)
    "penguinboo": (444, 690), # 企鹅布 (120, 冰冻范围伤)
    "resonaboo": (606, 690),  # 共鸣布 (60, 聚怪)
}

# 4 星召唤配方：(甲, 乙) -> 4 星成品名
FOUR_STAR_RECIPES: tuple[tuple[str, str, str], ...] = (
    ("dartboo", "avocaboo", "左轮布"),
    ("gulliver", "paperboo", "骑士布"),
    ("snap", "afans", "墨丘利"),
    ("plugboo", "booressure", "比克布利克"),
)

# 狸狸情报网帖子 5 列 x 2 行首屏中心坐标。
POST_GRID_X: tuple[int, ...] = (495, 795, 1090, 1390, 1685)
POST_GRID_Y: tuple[int, ...] = (280, 720)


@dataclass(frozen=True)
class DockSlot:
    index: int
    unit: str   # floatie / plugboo / dartboo / avocaboo / gulliver / snap / afans / paperboo / booressure / unknown
    role: str   # floatie / plug / dps / cc / heal / tank


@dataclass(frozen=True)
class TacticalSlot:
    index: int       # 0 = 最右 (cx=1805), 1 = 左侧 (cx=1625)
    kind: str        # buff / gather / trap
    finisher: bool   # Boss 战 0 费发光终结技（如拖动鲨牙布最后一击）


def to_canonical_bgr(image: Image.Image | np.ndarray) -> np.ndarray:
    """将 PIL 图像或 BGR/RGB numpy 数组统一转为 1920x1080 BGR 数组。"""
    if isinstance(image, Image.Image):
        if image.size != (CANONICAL_WIDTH, CANONICAL_HEIGHT):
            image = image.resize((CANONICAL_WIDTH, CANONICAL_HEIGHT), Image.Resampling.BILINEAR)
        arr = np.asarray(image.convert("RGB"))
        return cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)
    arr = np.asarray(image)
    if arr.shape[1] != CANONICAL_WIDTH or arr.shape[0] != CANONICAL_HEIGHT:
        arr = cv2.resize(arr, (CANONICAL_WIDTH, CANONICAL_HEIGHT), interpolation=cv2.INTER_LINEAR)
    return arr


def norm_xy(x: float, y: float) -> tuple[float, float]:
    return x / CANONICAL_WIDTH, y / CANONICAL_HEIGHT


def cell_xy(row: int, col: int) -> tuple[int, int]:
    y = ROW_Y[row]
    t = (y - 238.0) / (728.0 - 238.0)
    cx = 998.0 + t * 8.0
    pitch = 140.0 + t * 27.7
    return round(cx + (col - 3.5) * pitch), y


def cell_pos(row: int, col: int) -> tuple[float, float]:
    x, y = cell_xy(row, col)
    return norm_xy(x, y)


def card_xy(slot: int) -> tuple[int, int]:
    return int(round(324.0 + slot * 143.0)), 930


def card_pos(slot: int) -> tuple[float, float]:
    x, y = card_xy(slot)
    return norm_xy(x, y)


def tactical_xy(idx: int) -> tuple[int, int]:
    return 1805 - idx * 180, 920


def tactical_pos(idx: int) -> tuple[float, float]:
    x, y = tactical_xy(idx)
    return norm_xy(x, y)


def in_battle(bgr: np.ndarray) -> bool:
    """判定当前是否处于战斗中（兼容常规波次条、Boss 血条与无尽模式，排除备战选人界面）。"""
    dock = bgr[1025:1060, 500:1400]
    if not (25.0 < float(dock.mean()) < 75.0 and float(dock.std()) < 25.0):
        return False
    # 战斗中左上角有圆形 i 详情按钮，右上角有圆形二倍速按钮；备战界面均无这两个按钮。
    ibtn = bgr[45:105, 160:220]
    if float((ibtn.max(axis=2) < 85).mean()) < 0.45 or float((ibtn.min(axis=2) > 190).mean()) < 0.05:
        return False
    sbtn = bgr[45:105, 1825:1885]
    if float((sbtn.max(axis=2) < 85).mean()) < 0.45:
        return False
    if float(((sbtn[:, :, 2] > 180) | (sbtn.min(axis=2) > 190)).mean()) < 0.08:
        return False
    back = bgr[45:100, 50:120]
    return float((back.mean(axis=2) > 190).mean()) > 0.05


def is_speed_2x(bgr: np.ndarray) -> bool:
    """二倍速按钮点亮为橙色（开启），白色为 1x。"""
    patch = bgr[55:95, 1835:1875]
    b, g, r = patch[:, :, 0], patch[:, :, 1], patch[:, :, 2]
    orange = (r > 180) & (g > 70) & (g < 170) & (b < 80)
    return float(orange.mean()) > 0.08


def has_boss_hp_bar(bgr: np.ndarray) -> bool:
    """顶部中央是否存在红/白 Boss 血条（如黄金魔神号、巨大化·鲨牙布）。"""
    bar = bgr[88:116, 760:1220]
    red = (bar[:, :, 2] > 185) & (bar[:, :, 1] < 85) & (bar[:, :, 0] < 75)
    return float(red.mean()) > 0.08


def card_present(bgr: np.ndarray, slot: int) -> bool:
    """底部作战卡槽是否已放入卡片（空槽为深灰背景，均值约 45；有卡时价格条均值 >= 85）。"""
    cx, _ = card_xy(slot)
    bar = bgr[970:1005, cx - 50:cx + 50]
    return float(bar.mean()) >= 85.0


def card_ready(bgr: np.ndarray, slot: int) -> bool:
    """作战卡是否冷却完成且当前电力足够。"""
    cx, _ = card_xy(slot)
    patch = bgr[969:975, cx - 55:cx + 55]
    if float(patch.mean()) < 218.0:
        return False
    digits = bgr[974:1002, cx - 35:cx + 45]
    red = (digits[:, :, 2].astype(int) - digits[:, :, 0].astype(int)) > 65
    return float(red.mean()) < 0.03


def card_waiting_power(bgr: np.ndarray, slot: int) -> bool:
    """作战卡已冷却完毕（中央无白色倒计时数字）但当前电力尚缺（数字发红），适合短暂攒电。"""
    if card_ready(bgr, slot) or not card_present(bgr, slot):
        return False
    cx, _ = card_xy(slot)
    mid = bgr[900:940, cx - 24:cx + 24]
    if float((mid.min(axis=2) > 200).mean()) >= 0.03:
        return False
    digits = bgr[974:1002, cx - 35:cx + 45]
    red = (digits[:, :, 2].astype(int) - digits[:, :, 0].astype(int)) > 55
    return float(red.mean()) >= 0.03


def tactical_present(bgr: np.ndarray, idx: int) -> bool:
    """右下角战术卡槽是否已装备战术邦布。"""
    cx, _ = tactical_xy(idx)
    bar = bgr[963:992, cx - 32:cx + 32]
    # 有装备时价格框内有明亮白色或红色数字；空槽为纯深灰。
    bright = (bar.max(axis=2) > 155)
    return float(bright.mean()) > 0.05


def tactical_ready(bgr: np.ndarray, idx: int = 0) -> bool:
    """战术卡是否冷却完毕且电力足够（先确认卡槽有装备，兼容深色兜帽的共鸣布与白字倒计时过滤）。"""
    if not tactical_present(bgr, idx):
        return False
    cx, _ = tactical_xy(idx)
    top_half = bgr[875:905, cx - 20:cx + 20]
    bot_digits = bgr[963:990, cx - 30:cx + 30]
    mid = bgr[902:938, cx - 23:cx + 23]
    red = float(((bot_digits[:, :, 2].astype(int) - bot_digits[:, :, 0].astype(int)) > 60).mean())
    mid_white = float((mid.min(axis=2) > 220).mean())
    return red < 0.08 and mid_white < 0.14 and float(top_half.mean()) > 80.0


def tactical_has_finisher_glow(bgr: np.ndarray, idx: int) -> bool:
    """检测 Boss 战最后阶段 0 费发光终结战术卡（如「拖动鲨牙布给邦王博士最后一击吧！」）。"""
    cx, _ = tactical_xy(idx)
    hsv = cv2.cvtColor(bgr[825:990, cx - 88:cx + 88], cv2.COLOR_BGR2HSV)
    cyan = (hsv[:, :, 0] >= 82) & (hsv[:, :, 0] <= 105) & (hsv[:, :, 1] > 110) & (hsv[:, :, 2] > 200)
    return float(cyan.mean()) > 0.035


def classify_combat_dock(bgr: np.ndarray, *, known_units: tuple[str, ...] | None = None) -> list[DockSlot]:
    """根据底部作战卡槽的角标色相与立绘颜色自动识别每张卡的角色与职能。"""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    slots: list[DockSlot] = []
    for idx in range(6):
        if not card_present(bgr, idx):
            continue
        if known_units is not None and idx < len(known_units):
            unit = known_units[idx]
            slots.append(DockSlot(idx, unit, _unit_role(unit)))
            continue
        cx, _ = card_xy(idx)
        port_hsv = hsv[855:960, cx - 50:cx + 50]
        port_bgr = bgr[855:960, cx - 50:cx + 50]
        blue = float(((port_hsv[:, :, 0] >= 100) & (port_hsv[:, :, 0] <= 126)
                      & (port_hsv[:, :, 1] > 100) & (port_hsv[:, :, 2] > 80)).mean())
        if idx == 0 and blue > 0.30:
            slots.append(DockSlot(idx, "floatie", "floatie"))
            continue

        # 插头布固定位于泳圈之后的首个作战卡槽（陆地 0 号槽、泳池 1 号槽）。
        plug_idx = 1 if (slots and slots[0].unit == "floatie") else 0
        if idx == plug_idx:
            slots.append(DockSlot(idx, "plugboo", "plug"))
            continue

        icon = hsv[848:878, cx - 58:cx - 28]
        sat = icon[icon[:, :, 1] > 90]
        icon_h = int(np.median(sat[:, 0])) if len(sat) > 15 else -1
        green = float(((port_hsv[:, :, 0] >= 30) & (port_hsv[:, :, 0] <= 80)
                       & (port_hsv[:, :, 1] > 80) & (port_hsv[:, :, 2] > 80)).mean())
        red = float((((port_hsv[:, :, 0] <= 10) | (port_hsv[:, :, 0] >= 170))
                     & (port_hsv[:, :, 1] > 120) & (port_hsv[:, :, 2] > 100)).mean())
        white = float((port_bgr.min(axis=2) > 200).mean())

        if 40 <= icon_h <= 84:
            unit = "afans"
        elif 85 <= icon_h <= 106:
            # 幽浮布为白身且偏亮，纸壳布为纸箱灰白带红字；两者皆归入 tank 职能。
            unit = "booressure" if (white > 0.25 and red < 0.04) else "paperboo"
        elif 20 <= icon_h <= 38 and red > 0.06:
            unit = "snap"
        elif 107 <= icon_h <= 135:
            if white > 0.18 and red > 0.04:
                unit = "dartboo"
            elif green > 0.10:
                unit = "avocaboo"
            else:
                unit = "gulliver"
        elif red > 0.08:
            unit = "snap"
        elif green > 0.10:
            unit = "avocaboo"
        elif white > 0.22:
            unit = "dartboo"
        else:
            unit = "gulliver"
        slots.append(DockSlot(idx, unit, _unit_role(unit)))
    return slots


def _unit_role(unit: str) -> str:
    if unit == "floatie":
        return "floatie"
    if unit == "plugboo":
        return "plug"
    if unit in ("dartboo", "avocaboo", "gulliver"):
        return "dps"
    if unit == "snap":
        return "cc"
    if unit == "afans":
        return "heal"
    if unit in ("paperboo", "booressure"):
        return "tank"
    return "dps"


def classify_tactical_dock(bgr: np.ndarray) -> list[TacticalSlot]:
    """识别右下角已装备的战术邦布类型（增益/聚怪/陷阱伤）及终结技状态。"""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    result: list[TacticalSlot] = []
    for idx in (0, 1):
        if not tactical_present(bgr, idx):
            continue
        cx, _ = tactical_xy(idx)
        badge = hsv[845:882, cx - 68:cx - 30]
        sat = badge[badge[:, :, 1] > 100]
        badge_h = int(np.median(sat[:, 0])) if len(sat) > 15 else -1
        if 7 <= badge_h <= 25:
            kind = "buff"
        elif 115 <= badge_h <= 162:
            kind = "gather"
        else:
            kind = "trap"
        result.append(TacticalSlot(idx, kind, tactical_has_finisher_glow(bgr, idx)))
    return result


def cell_dark(hsv: np.ndarray, row: int, col: int) -> float:
    """格子内邦布躯干特征占比：黑色轮廓/眼睛（V<55）或绿色系邦布躯干（果核布等，排除水面蓝青色）。"""
    cx, cy = cell_xy(row, col)
    body = hsv[max(0, cy - 55):cy + 25, max(0, cx - 48):cx + 48]
    dark = body[:, :, 2] < 55
    green_body = (body[:, :, 0] >= 28) & (body[:, :, 0] <= 72) & (body[:, :, 1] > 95) & (body[:, :, 2] > 90)
    return float((dark | green_body).mean())


def cell_has_floatie(hsv: np.ndarray, row: int, col: int) -> bool:
    """泳池格内是否已放置蓝色泳圈（实时采样，避免 Boss 冲毁泳圈后的缓存失效）。"""
    cx, cy = cell_xy(row, col)
    ring = hsv[max(0, cy - 40):cy + 45, max(0, cx - 55):cx + 55]
    blue = (ring[:, :, 0] >= 102) & (ring[:, :, 0] <= 126) & (ring[:, :, 1] > 110) & (ring[:, :, 2] > 100)
    return float(blue.mean()) > 0.12


def cell_stars(hsv: np.ndarray, row: int, col: int) -> int:
    """格子头顶的亮黄色星级数量（1~3 星），实测星标位于 cy-115..cy-68，面积 65~80px。"""
    cx, cy = cell_xy(row, col)
    sp = hsv[max(0, cy - 115):max(1, cy - 68), max(0, cx - 42):cx + 42]
    mask = ((sp[:, :, 0] >= 20) & (sp[:, :, 0] <= 34) & (sp[:, :, 1] > 140) & (sp[:, :, 2] > 200)).astype(np.uint8)
    n, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    return sum(1 for i in range(1, n) if 55 <= stats[i, cv2.CC_STAT_AREA] <= 95)


def lane_threats(bgr: np.ndarray, hsv: np.ndarray) -> list[float]:
    """按 5 条分路评估威胁度：右侧来袭敌人色块 + 场上亮红色敌方血条（对红色跑道零误报）。"""
    scores: list[float] = []
    m_yellow = (hsv[:, :, 0] >= 14) & (hsv[:, :, 0] <= 34) & (hsv[:, :, 1] > 125) & (hsv[:, :, 2] > 165)
    m_special = (
        (((hsv[:, :, 0] >= 42) & (hsv[:, :, 0] <= 75)) | ((hsv[:, :, 0] >= 125) & (hsv[:, :, 0] <= 165)))
        & (hsv[:, :, 1] > 100)
        & (hsv[:, :, 2] > 90)
    )
    incoming = m_yellow | m_special
    hp_red = (bgr[:, :, 2] > 205) & (bgr[:, :, 1] < 55) & (bgr[:, :, 0] < 55)
    for y in ROW_Y:
        y1, y2 = max(180, y - 55), min(810, y + 55)
        inc_score = float(incoming[y1:y2, 1250:1900].mean())
        hp_score = float(hp_red[y1:y2, 420:1850].mean()) * 8.0
        scores.append(inc_score + hp_score)
    return scores


def has_gold_4star_card(bgr: np.ndarray) -> bool:
    """召唤 4 星邦布后，底部变为居中的单卡深色托盘，左右两侧为空白深灰，中央 [960, 915] 显示带 4 颗紫金星的卡片。"""
    left_empty = bgr[920:980, 440:760]
    right_empty = bgr[920:980, 1160:1480]
    if not (15.0 < float(left_empty.mean()) < 75.0 and float(left_empty.std()) < 15.0):
        return False
    if not (15.0 < float(right_empty.mean()) < 75.0 and float(right_empty.std()) < 15.0):
        return False
    card = bgr[840:1010, 895:1025]
    if float(card.std()) < 35.0:
        return False
    stars_bar = cv2.cvtColor(bgr[960:1005, 900:1020], cv2.COLOR_BGR2HSV)
    purple_or_gold = (
        (((stars_bar[:, :, 0] >= 120) & (stars_bar[:, :, 0] <= 170))
         | ((stars_bar[:, :, 0] >= 15) & (stars_bar[:, :, 0] <= 36)))
        & (stars_bar[:, :, 1] > 75)
        & (stars_bar[:, :, 2] > 140)
    )
    return float(purple_or_gold.mean()) > 0.04


def detect_boss_pos(hsv: np.ndarray) -> tuple[int, int]:
    """定位右侧 Boss（如黄金魔神号）的亮金色身躯重心，用于拖动终结战术卡。"""
    roi = hsv[140:760, 1250:1760]
    gold = ((roi[:, :, 0] >= 16) & (roi[:, :, 0] <= 30) & (roi[:, :, 1] > 130) & (roi[:, :, 2] > 150)).astype(np.uint8)
    ys, xs = np.nonzero(gold)
    if len(xs) < 400:
        return 1460, 400
    return int(round(float(xs.mean()) + 1250)), int(round(float(ys.mean()) + 140))


def picker_selected(bgr: np.ndarray, px: int, py: int) -> bool:
    """备战选人卡片右上角白色圆勾标记。"""
    badge = bgr[py - 90:py - 62, px + 52:px + 80]
    return float((badge.min(axis=2) > 215).mean()) > 0.28


def picker_available(bgr: np.ndarray, px: int, py: int) -> bool:
    """备战选人卡片是否已解锁且未被禁用（排除空格与巨大化鲨牙布的 ⊘ 禁用态）。"""
    # 未解锁空位为深灰背景（价格条均值 < 110）；禁用卡整体发暗（价格条均值 < 145）。
    price_bar = bgr[py + 50:py + 82, px - 55:px + 55]
    return float(price_bar.mean()) >= 150.0


def picker_has_thumbs_up(bgr: np.ndarray, px: int, py: int) -> bool:
    """备战选人卡片左下角金色推荐点赞标记。"""
    patch = bgr[py + 6:py + 46, px - 72:px - 32]
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    gold = (hsv[:, :, 0] >= 15) & (hsv[:, :, 0] <= 30) & (hsv[:, :, 1] > 140) & (hsv[:, :, 2] > 170)
    return float(gold.mean()) > 0.14


def detect_hub_orange_bubble(bgr: np.ndarray) -> tuple[int, int] | None:
    """识别活动主界面角色头顶的橙色「基地趣闻」气泡，返回 1920x1080 中心坐标。"""
    roi = bgr[120:760, 220:1260]
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    mask = ((hsv[:, :, 0] >= 10) & (hsv[:, :, 0] <= 18) & (hsv[:, :, 1] > 120) & (hsv[:, :, 2] > 225)).astype(np.uint8)
    n, _, stats, cents = cv2.connectedComponentsWithStats(mask)
    best: tuple[int, tuple[int, int]] | None = None
    for i in range(1, n):
        area = int(stats[i, cv2.CC_STAT_AREA])
        w = int(stats[i, cv2.CC_STAT_WIDTH])
        h = int(stats[i, cv2.CC_STAT_HEIGHT])
        if 1500 <= area <= 7500 and 0.7 <= w / max(1, h) <= 1.4 and area / max(1, w * h) > 0.55:
            pos = (int(round(cents[i][0] + 220)), int(round(cents[i][1] + 120)))
            if best is None or area > best[0]:
                best = (area, pos)
    return best[1] if best is not None else None


def detect_unread_post_slots(bgr: np.ndarray) -> list[tuple[int, int]]:
    """识别狸狸情报网首屏 5x2 帖子网格中未读（明亮、无已读暗幕）的帖子坐标。"""
    unread: list[tuple[int, int]] = []
    for cy in POST_GRID_Y:
        for cx in POST_GRID_X:
            img_patch = bgr[cy - 90:cy + 70, cx - 100:cx + 100]
            # 空位（右侧背景纯深灰 #242424）均值 ~36 且标准差 < 10；已读帖子盖暗幕均值 < 92；未读高亮 > 100。
            mean_v = float(img_patch.mean())
            std_v = float(img_patch.std())
            if std_v > 18.0 and mean_v > 98.0:
                unread.append((cx, cy))
    return unread


def detect_endless_tab_active(bgr: np.ndarray) -> bool:
    """深潜探索顶部切换条：黄色高亮在右侧「无尽模式」时返回 True。"""
    right_pill = bgr[105:155, 1020:1260]
    hsv = cv2.cvtColor(right_pill, cv2.COLOR_BGR2HSV)
    yellow = (hsv[:, :, 0] >= 22) & (hsv[:, :, 0] <= 38) & (hsv[:, :, 1] > 140) & (hsv[:, :, 2] > 180)
    return float(yellow.mean()) > 0.35


def chapter_cleared_checkmark(bgr: np.ndarray, rx: int, ry: int) -> bool:
    """深潜探索剧情模式中，已全通区域的徽章上方会显示亮绿色对勾圆标（约 ry-184 处）。"""
    y1, y2 = max(0, ry - 220), max(1, ry - 150)
    x1, x2 = max(0, rx - 60), min(CANONICAL_WIDTH, rx + 60)
    hsv = cv2.cvtColor(bgr[y1:y2, x1:x2], cv2.COLOR_BGR2HSV)
    green = (hsv[:, :, 0] >= 42) & (hsv[:, :, 0] <= 80) & (hsv[:, :, 1] > 100) & (hsv[:, :, 2] > 120)
    return int(green.sum()) >= 250


def detect_cyan_guide_cells(bgr: np.ndarray) -> list[tuple[int, int]]:
    """通过 8 方位径向采样定位棋盘上被青色引导圆环包围的精确格子 (row, col)，兼容相邻双圆环重叠并防泳池水面误报。"""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    med_v = float(np.median(hsv[180:780, 380:1620, 2]))
    cyan = (
        (hsv[:, :, 0] >= 78) & (hsv[:, :, 0] <= 98)
        & (hsv[:, :, 1] > 50)
        & (hsv[:, :, 2] > max(145.0, med_v + 38.0))
    )
    if float(cyan[180:780, 380:1620].mean()) > 0.18:
        return []
    angles = np.linspace(0.0, 2.0 * np.pi, 8, endpoint=False)
    cos_a = np.cos(angles)
    sin_a = np.sin(angles)
    hits: list[tuple[int, int]] = []
    for r in range(NUM_ROWS):
        for c in range(NUM_COLS):
            cx, cy = cell_xy(r, c)
            sectors = 0
            for ca, sa in zip(cos_a, sin_a):
                for rad in range(62, 112, 4):
                    px = int(round(cx + ca * rad))
                    py = int(round(cy - 6 + sa * rad))
                    if 0 <= py < CANONICAL_HEIGHT and 0 <= px < CANONICAL_WIDTH and cyan[py, px]:
                        sectors += 1
                        break
            if sectors >= 7:
                hits.append((r, c))
    return hits if len(hits) <= 4 else []


def detect_cyan_guide_boxes(bgr: np.ndarray) -> list[tuple[int, int, int, int]]:
    """检测局内/界面青色高亮引导框或暗幕圆环（如点击查看能力、拖放引导），返回 (x, y, w, h) 列表。"""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)

    def _extract(mask: np.ndarray, *, min_side: int, min_area: int) -> list[tuple[int, int, int, int]]:
        n, _, stats, _ = cv2.connectedComponentsWithStats(mask)
        found: list[tuple[int, int, int, int]] = []
        for i in range(1, n):
            x = int(stats[i, cv2.CC_STAT_LEFT])
            y = int(stats[i, cv2.CC_STAT_TOP])
            w = int(stats[i, cv2.CC_STAT_WIDTH])
            h = int(stats[i, cv2.CC_STAT_HEIGHT])
            area = int(stats[i, cv2.CC_STAT_AREA])
            if min_side <= w <= 360 and min_side <= h <= 360 and area >= min_area:
                found.append((x, y, w, h))
        return found

    bright = ((hsv[:, :, 0] >= 80) & (hsv[:, :, 0] <= 98) & (hsv[:, :, 1] > 120) & (hsv[:, :, 2] > 185)).astype(np.uint8)
    boxes = _extract(bright, min_side=60, min_area=350)
    if boxes:
        return boxes

    # 局内拖放引导常盖暗幕，目标青色圆环饱和度降到 55~100、且明显亮于棋盘暗幕（防止泳池水面误报）。
    med_v = float(np.median(hsv[180:780, 380:1620, 2]))
    dimmed = (
        (hsv[:, :, 0] >= 78) & (hsv[:, :, 0] <= 96)
        & (hsv[:, :, 1] > 55)
        & (hsv[:, :, 2] > max(145.0, med_v + 38.0))
    ).astype(np.uint8)
    if float(dimmed[180:780, 380:1620].mean()) > 0.18:
        return []
    dimmed = cv2.morphologyEx(dimmed, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    return _extract(dimmed, min_side=80, min_area=500)


def has_battle_dialogue_bubble(bgr: np.ndarray) -> bool:
    """检测局内暂停战斗的角色提示气泡（深色底板 + 宽青色横框，如「鲨呀...没见过的尘灵？！」）。"""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    cyan = (
        (hsv[:, :, 0] >= 78) & (hsv[:, :, 0] <= 100)
        & (hsv[:, :, 1] > 110) & (hsv[:, :, 2] > 150)
    )
    for y_start, y_end, x1, x2 in ((140, 320, 400, 1550), (820, 960, 150, 1100)):
        for y in range(y_start, y_end, 2):
            cols = cyan[y:y + 4, x1:x2].any(axis=0)
            if int(cols.sum()) >= 320:
                xs = np.nonzero(cols)[0]
                bx1, bx2 = int(xs[0]) + x1 + 20, int(xs[-1]) + x1 - 20
                if bx2 > bx1 + 100 and float(bgr[y + 10:min(1070, y + 65), bx1:bx2].mean()) < 65.0:
                    return True
    return False


def has_tutorial_modal(bgr: np.ndarray) -> bool:
    """检测星铁通用图文教学弹窗（顶部青色书本徽标 + 青色标题 + 两侧纯深灰平整底板），避免异容所电视墙误判。"""
    lpanel = bgr[250:750, 150:320]
    rpanel = bgr[250:750, 1600:1770]
    if (
        float(lpanel.mean()) >= 45.0
        or float(rpanel.mean()) >= 45.0
        or float(lpanel.std()) >= 12.0
        or float(rpanel.std()) >= 12.0
    ):
        return False
    book = cv2.cvtColor(bgr[145:195, 935:985], cv2.COLOR_BGR2HSV)
    cyan_book = (
        (book[:, :, 0] >= 78) & (book[:, :, 0] <= 102)
        & (book[:, :, 1] > 110) & (book[:, :, 2] > 150)
    )
    if float(cyan_book.mean()) <= 0.06:
        return False
    title = cv2.cvtColor(bgr[205:248, 820:1100], cv2.COLOR_BGR2HSV)
    cyan_title = (
        (title[:, :, 0] >= 78) & (title[:, :, 0] <= 102)
        & (title[:, :, 1] > 100) & (title[:, :, 2] > 150)
    )
    return float(cyan_title.mean()) > 0.025


def parse_fraction(text: str) -> tuple[int, int] | None:
    """从 OCR 文本中提取形如 '3/6'、'1/10' 的进度分数。"""
    match = re.search(r"(\d+)\s*/\s*(\d+)", text)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))
