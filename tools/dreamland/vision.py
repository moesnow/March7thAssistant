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
    "bagboo": (282, 690),     # 纸袋布 (80, 近战高伤斩击)
    "penguinboo": (444, 690), # 企鹅布 (120, 冰冻范围伤)
    "resonaboo": (606, 690),  # 共鸣布 (60, 聚怪)
}

COMBAT_COST: dict[str, int] = {
    "floatie": 20,
    "plugboo": 40,
    "booressure": 40,
    "dartboo": 60,
    "paperboo": 80,
    "snap": 80,
    "afans": 80,
    "avocaboo": 100,
    "gulliver": 120,
}

TACTICAL_COST: dict[str, int] = {
    "sharkboo": 20,
    "resonaboo": 60,
    "bagboo": 80,
    "penguinboo": 120,
}

TACTICAL_KIND: dict[str, str] = {
    "sharkboo": "trap",
    "bagboo": "melee",
    "penguinboo": "damage",
    "resonaboo": "gather",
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
    index: int             # 0 = 最右 (cx=1805), 1 = 左侧 (cx=1625)
    kind: str              # melee / gather / trap / damage
    finisher: bool         # Boss 战 0 费发光终结技（如拖动鲨牙布最后一击）
    unit: str = "unknown"  # bagboo / resonaboo / penguinboo / sharkboo / unknown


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
    # 卡槽底条为深色：陆地关约 40，泳池/千星沙滩关实测约 21（仍是低方差纯色条），
    # 下限放到 12 才能兼容两套主题；纯黑转场均值接近 0 且顶部按钮条件也不满足。
    if not (12.0 < float(dock.mean()) < 75.0 and float(dock.std()) < 25.0):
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
    """顶部中央是否存在红/白 Boss 血条（校验长条连续性与上下边界，排除普通关顶部红背景/色偏误报）。"""
    bar = bgr[88:116, 760:1220]
    r_ch = bar[:, :, 2].astype(int)
    g_ch = bar[:, :, 1].astype(int)
    b_ch = bar[:, :, 0].astype(int)
    red = (r_ch > 185) & (g_ch < 85) & (b_ch < 75) & ((r_ch - g_ch) > 100)
    if float(red.mean()) < 0.02:
        return False

    # 水平形态闭运算桥接 1~2px 像素缝，检查连续水平红条几何特征。
    red_u8 = cv2.morphologyEx(red.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((1, 5), np.uint8))
    n, _, stats, _ = cv2.connectedComponentsWithStats(red_u8)
    best_red: tuple[int, int, int, int, int] | None = None  # (w, x, y, h, area)
    for i in range(1, n):
        x = int(stats[i, cv2.CC_STAT_LEFT])
        y = int(stats[i, cv2.CC_STAT_TOP])
        w = int(stats[i, cv2.CC_STAT_WIDTH])
        h = int(stats[i, cv2.CC_STAT_HEIGHT])
        area = int(stats[i, cv2.CC_STAT_AREA])
        if 5 <= h <= 26 and w >= 25 and area / max(1, w * h) >= 0.50:
            if best_red is None or w > best_red[0]:
                best_red = (w, x, y, h, area)
    if best_red is None:
        return False

    rw, rx, _ry, _rh, _rarea = best_red
    # 上下邻域不得同为大片红色（排除红色背景墙/HDR 偏红天空造成的假血条）。
    gx1 = 760 + rx
    gx2 = min(1220, gx1 + rw)
    above = bgr[64:82, gx1:gx2]
    below = bgr[122:140, gx1:gx2]
    above_red = float(((above[:, :, 2] > 185) & (above[:, :, 1] < 85) & (above[:, :, 0] < 75)).mean())
    below_red = float(((below[:, :, 2] > 185) & (below[:, :, 1] < 85) & (below[:, :, 0] < 75)).mean())
    if above_red > 0.25 or below_red > 0.25:
        return False

    # 常规血量（红条宽度 >= 110px 且占比 > 0.08）。
    if rw >= 110 and float(red.mean()) > 0.08:
        return True

    # 残血 Boss 血条：左侧红条 + 右侧暗底槽共同构成宽长条（宽度 >= 240px）。
    dark_track = bar.max(axis=2) < 75
    track = cv2.morphologyEx((red | dark_track).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((1, 7), np.uint8))
    tn, _, tstats, _ = cv2.connectedComponentsWithStats(track)
    for i in range(1, tn):
        tw = int(tstats[i, cv2.CC_STAT_WIDTH])
        th = int(tstats[i, cv2.CC_STAT_HEIGHT])
        tarea = int(tstats[i, cv2.CC_STAT_AREA])
        if tw >= 240 and 6 <= th <= 26 and tarea / max(1, tw * th) >= 0.55:
            return True
    return False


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
    """右下角战术卡槽是否已装备战术邦布（兼容低电力时变暗的 80/120 费红字价格框）。"""
    cx, _ = tactical_xy(idx)
    bar = bgr[963:992, cx - 32:cx + 32]
    # 常规亮字直接放行；缺电变暗时要求同时具备深色价格条底色与暗红/浅灰数字对比，排除均匀空底误报。
    if float((bar.max(axis=2) > 155).mean()) > 0.05:
        return True
    return float((bar.min(axis=2) < 75).mean()) > 0.15 and float((bar.max(axis=2) > 115).mean()) > 0.05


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
    """检测 Boss 战最后阶段 0 费发光终结战术卡的外围青色光环（排除卡面内部鲨牙布蓝青立绘误判）。"""
    if not tactical_present(bgr, idx):
        return False
    cx, _ = tactical_xy(idx)
    # 0 费终结技不会显示红色缺电数字。
    bot_digits = bgr[963:990, cx - 30:cx + 30]
    if float(((bot_digits[:, :, 2].astype(int) - bot_digits[:, :, 0].astype(int)) > 60).mean()) >= 0.05:
        return False

    # 仅检查卡槽外框（顶边 + 左外缘 + 右外缘），完全避开内部立绘 [845:980, cx-64:cx+64]。
    def _cyan_ratio(patch: np.ndarray) -> float:
        if patch.size == 0:
            return 0.0
        hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
        cyan = (hsv[:, :, 0] >= 82) & (hsv[:, :, 0] <= 105) & (hsv[:, :, 1] > 110) & (hsv[:, :, 2] > 200)
        return float(cyan.mean())

    top_cyan = _cyan_ratio(bgr[825:844, max(0, cx - 84):min(CANONICAL_WIDTH, cx + 84)])
    left_cyan = _cyan_ratio(bgr[844:980, max(0, cx - 86):max(1, cx - 68)])
    right_cyan = _cyan_ratio(bgr[844:980, min(CANONICAL_WIDTH - 1, cx + 68):min(CANONICAL_WIDTH, cx + 86)])
    sides_hit = int(top_cyan > 0.10) + int(left_cyan > 0.10) + int(right_cyan > 0.10)
    return top_cyan > 0.08 and sides_hit >= 2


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


def classify_tactical_dock(
    bgr: np.ndarray,
    *,
    known_units: tuple[str, ...] | list[str] | None = None,
) -> list[TacticalSlot]:
    """识别右下角已装备的战术邦布类型（近战伤/聚怪/陷阱/冰冻伤）及终结技状态，支持用编队清单回退校验。"""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    raw: list[tuple[int, str, str, bool, bool, int]] = []  # (idx, unit, kind, finisher, confident, sat_count)
    for idx in (0, 1):
        if not tactical_present(bgr, idx):
            continue
        cx, _ = tactical_xy(idx)
        badge = hsv[845:882, cx - 68:cx - 30]
        sat = badge[badge[:, :, 1] > 100]
        sat_count = len(sat)
        badge_h = int(np.median(sat[:, 0])) if sat_count > 15 else -1
        finisher = tactical_has_finisher_glow(bgr, idx)
        if 7 <= badge_h <= 25:
            unit, kind, confident = "bagboo", "melee", True
        elif 115 <= badge_h <= 162:
            unit, kind, confident = "resonaboo", "gather", True
        elif 0 <= badge_h <= 6 or badge_h >= 163:
            # 鲨牙布（20 费陷阱，蓝青鲨鱼帽）与企鹅布（120 费大伤，深灰+亮黄条纹）共用红色爆发角标，需结合立绘区分！
            port = hsv[865:950, max(0, cx - 48):min(CANONICAL_WIDTH, cx + 48)]
            cyan_p = float(
                ((port[:, :, 0] >= 88) & (port[:, :, 0] <= 116) & (port[:, :, 1] > 80) & (port[:, :, 2] > 80)).mean()
            )
            yellow_p = float(
                ((port[:, :, 0] >= 18) & (port[:, :, 0] <= 36) & (port[:, :, 1] > 120) & (port[:, :, 2] > 140)).mean()
            )
            if yellow_p > 0.04 and cyan_p < 0.06:
                unit, kind, confident = "penguinboo", "damage", True
            else:
                unit, kind, confident = "sharkboo", "trap", True
        elif 90 <= badge_h <= 114:
            unit, kind, confident = "penguinboo", "damage", True
        else:
            unit, kind, confident = "unknown", "trap", False
        raw.append((idx, unit, kind, finisher, confident, sat_count))

    known = [u for u in (known_units or ()) if u in TACTICAL_KIND]
    if not known or not raw:
        return [TacticalSlot(idx, kind, fin, unit) for idx, unit, kind, fin, _c, _s in raw]

    # 结合已选编队回退校验，防止冷却变暗把共鸣布/企鹅布误判成纸袋布或未知陷阱。
    resolved: dict[int, tuple[str, str, bool]] = {}
    if len(raw) == 1 and len(known) == 1:
        idx, unit, kind, fin, conf, _s = raw[0]
        if fin:
            resolved[idx] = (unit if conf else "sharkboo", kind if conf else "trap", fin)
        else:
            u = known[0]
            resolved[idx] = (u, TACTICAL_KIND[u], fin)
    elif len(raw) == 2 and len(known) >= 2:
        expected = known[:2]
        # 若有明显发光终结技槽位，保持其视觉识别不被编队覆盖。
        non_fin = [item for item in raw if not item[3]]
        for idx, unit, kind, fin, _c, _s in raw:
            if fin:
                resolved[idx] = (unit if unit != "unknown" else "sharkboo", kind, True)
        if len(non_fin) == 2:
            a, b = non_fin[0], non_fin[1]
            u_a, u_b = a[1], b[1]
            # 两者视觉识别恰好组成 expected 集合，直接信任。
            if {u_a, u_b} == set(expected):
                resolved[a[0]] = (u_a, TACTICAL_KIND[u_a], False)
                resolved[b[0]] = (u_b, TACTICAL_KIND[u_b], False)
            else:
                # 仅保留角标饱和像素更多且属于 expected 的一方，另一方回退补全为余下已知战术卡。
                candidates = sorted(
                    (item for item in non_fin if item[4] and item[1] in expected),
                    key=lambda it: -it[5],
                )
                if candidates:
                    best = candidates[0]
                    other = b if best[0] == a[0] else a
                    rem = next((u for u in expected if u != best[1]), expected[-1])
                    resolved[best[0]] = (best[1], TACTICAL_KIND[best[1]], False)
                    resolved[other[0]] = (rem, TACTICAL_KIND[rem], False)
                else:
                    # 均变暗无法辨认时，按左侧 idx=1 -> expected[0]、右侧 idx=0 -> expected[1] 回退。
                    resolved[1] = (expected[0], TACTICAL_KIND[expected[0]], False)
                    resolved[0] = (expected[1], TACTICAL_KIND[expected[1]], False)
        elif len(non_fin) == 1:
            only = non_fin[0]
            u = only[1] if (only[4] and only[1] in expected) else expected[0]
            resolved[only[0]] = (u, TACTICAL_KIND[u], False)
    else:
        for idx, unit, kind, fin, conf, _s in raw:
            if not fin and (not conf or unit not in known):
                u = known[0]
                resolved[idx] = (u, TACTICAL_KIND[u], fin)
            else:
                resolved[idx] = (unit, kind, fin)

    return [
        TacticalSlot(idx, resolved[idx][1], resolved[idx][2], resolved[idx][0])
        for idx, *_ in raw
        if idx in resolved
    ]


def cell_dark(hsv: np.ndarray, row: int, col: int) -> float:
    """格子内邦布躯干特征占比：黑色轮廓/眼睛（V<55）或绿色系邦布躯干（果核布等，排除水面蓝青色）。"""
    cx, cy = cell_xy(row, col)
    body = hsv[max(0, cy - 55):cy + 25, max(0, cx - 48):cx + 48]
    dark = body[:, :, 2] < 55
    green_body = (body[:, :, 0] >= 28) & (body[:, :, 0] <= 72) & (body[:, :, 1] > 95) & (body[:, :, 2] > 90)
    return float((dark | green_body).mean())


def cell_has_floatie(hsv: np.ndarray, row: int, col: int) -> bool:
    """泳池格内是否已放置蓝色泳圈（结合环形分布与内外对比，排除鲨牙布大面积蓝青水浪误判并兼容局部阴影）。"""
    cx, cy = cell_xy(row, col)
    y1, y2 = max(0, cy - 48), min(CANONICAL_HEIGHT, cy + 48)
    x1, x2 = max(0, cx - 58), min(CANONICAL_WIDTH, cx + 58)
    patch = hsv[y1:y2, x1:x2]
    if patch.size == 0:
        return False
    # 泳圈为深钴蓝（H∈[102,126]），适当放宽 V>75 兼容单位阴影。
    blue = (
        (patch[:, :, 0] >= 102) & (patch[:, :, 0] <= 126)
        & (patch[:, :, 1] > 95) & (patch[:, :, 2] > 75)
    )
    h, w = blue.shape
    yy, xx = np.ogrid[:h, :w]
    dy = yy - (cy - y1)
    dx = xx - (cx - x1)
    dist2 = (dx / 46.0) ** 2 + (dy / 38.0) ** 2

    ring_mask = (dist2 >= 0.30) & (dist2 <= 1.25)
    center_mask = dist2 < 0.20
    outer_mask = dist2 > 1.35

    ring_ratio = float(blue[ring_mask].mean()) if ring_mask.any() else 0.0
    if ring_ratio <= 0.14:
        return False
    center_ratio = float(blue[center_mask].mean()) if center_mask.any() else 0.0
    outer_ratio = float(blue[outer_mask].mean()) if outer_mask.any() else 0.0
    # 均匀整片蓝色水浪会同时淹没环带、中心洞与四角外缘，缺乏环形对比。
    if (ring_ratio - outer_ratio) < 0.07 and (ring_ratio - center_ratio) < 0.07:
        return False

    # 8 方位扇区覆盖检查：完整或局部被单位遮挡的泳圈至少覆盖 5 个扇区，排除单侧水花。
    angles = np.linspace(0.0, 2.0 * np.pi, 8, endpoint=False)
    sectors = 0
    for ca, sa in zip(np.cos(angles), np.sin(angles)):
        for scale in (0.70, 0.85, 1.00):
            px = int(round((cx - x1) + ca * 42.0 * scale))
            py = int(round((cy - y1) + sa * 35.0 * scale))
            if 0 <= py < h and 0 <= px < w and blue[py, px]:
                sectors += 1
                break
    return sectors >= 5


def cell_stars(hsv: np.ndarray, row: int, col: int) -> int:
    """格子头顶的亮黄色星级数量（0~3 星），过滤非水平带/细长/不规则黄色弹道与技能粒子。"""
    cx, cy = cell_xy(row, col)
    sp = hsv[max(0, cy - 115):max(1, cy - 68), max(0, cx - 42):cx + 42]
    mask = ((sp[:, :, 0] >= 20) & (sp[:, :, 0] <= 34) & (sp[:, :, 1] > 140) & (sp[:, :, 2] > 200)).astype(np.uint8)
    n, labels, stats, cents = cv2.connectedComponentsWithStats(mask)
    candidates: list[tuple[float, float]] = []  # (cent_x, cent_y)
    for i in range(1, n):
        area = int(stats[i, cv2.CC_STAT_AREA])
        # 1080p 实机四角星约 70~78px（含尖角外接框占空比 0.34~0.38），720p/云游戏压缩缩放后核心约 26~45px。
        if not (24 <= area <= 105):
            continue
        w = int(stats[i, cv2.CC_STAT_WIDTH])
        h = int(stats[i, cv2.CC_STAT_HEIGHT])
        if w < 5 or h < 5:
            continue
        aspect = w / h
        if not (0.60 <= aspect <= 1.60):
            continue
        if area / (w * h) < 0.24:
            continue
        comp_mask = (labels == i).astype(np.uint8)
        contours, _ = cv2.findContours(comp_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if contours:
            hull = cv2.convexHull(contours[0])
            hull_area = float(cv2.contourArea(hull))
            if hull_area > 0 and float(cv2.contourArea(contours[0])) / hull_area < 0.42:
                continue
        candidates.append((float(cents[i][0]), float(cents[i][1])))

    if not candidates:
        return 0

    roi_cx = sp.shape[1] / 2.0
    best_count = 0
    best_center_dist = 1e9
    for _ax, ay in candidates:
        band = sorted(
            (pt for pt in candidates if 0.0 <= pt[1] - ay <= 8.0),
            key=lambda pt: pt[0],
        )
        # 在同一水平带内提取相邻间距合理（<= 38px）的连续星标链。
        chain: list[tuple[float, float]] = []
        for pt in band:
            if not chain or (pt[0] - chain[-1][0]) <= 38.0:
                chain.append(pt)
            else:
                cnt = min(3, len(chain))
                dist = abs(sum(p[0] for p in chain[:cnt]) / cnt - roi_cx)
                if cnt > best_count or (cnt == best_count and dist < best_center_dist):
                    best_count, best_center_dist = cnt, dist
                chain = [pt]
        if chain:
            cnt = min(3, len(chain))
            dist = abs(sum(p[0] for p in chain[:cnt]) / cnt - roi_cx)
            if cnt > best_count or (cnt == best_count and dist < best_center_dist):
                best_count, best_center_dist = cnt, dist
    return min(3, best_count)


def detect_crate_lanes(bgr: np.ndarray, hsv: np.ndarray) -> list[float]:
    """检测 2-2 等关卡右侧敌方区（col 6~7）的棕色纸箱，排除平坦地板与我方 col 5 纸壳布，按分路返回威胁加权。"""
    m_crate = (
        (hsv[:, :, 0] >= 10) & (hsv[:, :, 0] <= 25)
        & (hsv[:, :, 1] >= 60) & (hsv[:, :, 1] <= 195)
        & (hsv[:, :, 2] >= 85) & (hsv[:, :, 2] <= 245)
    ).astype(np.uint8)
    scores: list[float] = []
    for y in ROW_Y:
        y1, y2 = max(180, y - 55), min(810, y + 55)
        # 严格从 x=1300（col 6~7）开始扫描，避免把我方驻守在 col 5 的纸壳布（paperboo）误报成敌方纸箱。
        roi = m_crate[y1:y2, 1300:1780]
        n, _, stats, _ = cv2.connectedComponentsWithStats(roi)
        crates = 0
        for i in range(1, n):
            w = int(stats[i, cv2.CC_STAT_WIDTH])
            h = int(stats[i, cv2.CC_STAT_HEIGHT])
            area = int(stats[i, cv2.CC_STAT_AREA])
            if 35 <= w <= 165 and 35 <= h <= 115 and 1000 <= area <= 14000 and area / max(1, w * h) >= 0.42:
                crates += 1
        scores.append(min(0.12, crates * 0.035))
    return scores


def lane_threats(bgr: np.ndarray, hsv: np.ndarray, *, include_crates: bool = True) -> list[float]:
    """按 5 条分路评估威胁度：右侧来袭敌人 + 突入中场未受伤敌人 + 敌方/纸箱红血条 + 离散纸箱目标。"""
    scores: list[float] = []
    m_yellow = (hsv[:, :, 0] >= 10) & (hsv[:, :, 0] <= 34) & (hsv[:, :, 1] > 120) & (hsv[:, :, 2] > 175)
    m_mid_yellow = (hsv[:, :, 0] >= 10) & (hsv[:, :, 0] <= 32) & (hsv[:, :, 1] > 115) & (hsv[:, :, 2] > 215)
    m_special = (
        (((hsv[:, :, 0] >= 42) & (hsv[:, :, 0] <= 75)) | ((hsv[:, :, 0] >= 125) & (hsv[:, :, 0] <= 165)))
        & (hsv[:, :, 1] > 100)
        & (hsv[:, :, 2] > 90)
    )
    incoming = m_yellow | m_special
    r_ch = bgr[:, :, 2].astype(int)
    g_ch = bgr[:, :, 1].astype(int)
    b_ch = bgr[:, :, 0].astype(int)
    hp_red = (r_ch > 190) & (g_ch < 75) & (b_ch < 75) & ((r_ch - g_ch) > 110)
    crate_scores = detect_crate_lanes(bgr, hsv) if include_crates else [0.0] * NUM_ROWS
    for idx, y in enumerate(ROW_Y):
        y1, y2 = max(180, y - 48), min(810, y + 48)
        # 敌方与纸箱红血条位于格子上方 y-84..y-28，避开上一行底部的红色捕兽夹，同时兼容中场血条。
        prev_cut = (ROW_Y[idx - 1] + 30) if idx > 0 else 155
        hp_y1 = max(prev_cut, y - 84)
        hp_y2 = min(810, y + 15)
        inc_score = float(incoming[y1:y2, 1250:1900].mean())
        mid_score = float(m_mid_yellow[y1:y2, 820:1250].mean()) * 2.0
        hp_score = float(hp_red[hp_y1:hp_y2, 420:1850].mean()) * 8.0
        scores.append(inc_score + mid_score + hp_score + crate_scores[idx])
    return scores


def detect_front_enemy_col(
    bgr: np.ndarray,
    hsv: np.ndarray,
    row: int,
    *,
    cols: tuple[int, ...] = (4, 5, 6),
    default: int = 5,
) -> int:
    """定位指定分路最靠前的敌人所在列（用于纸袋布近战斩击/鲨牙布解场，严禁落到我方后排 col 2）。"""
    y = ROW_Y[row]
    y1, y2 = max(180, y - 55), min(810, y + 55)
    hp_red = (bgr[y1:y2, :, 2] > 205) & (bgr[y1:y2, :, 1] < 55) & (bgr[y1:y2, :, 0] < 55)
    m_enemy = (
        ((hsv[y1:y2, :, 0] >= 14) & (hsv[y1:y2, :, 0] <= 34) & (hsv[y1:y2, :, 1] > 125) & (hsv[y1:y2, :, 2] > 165))
        | (
            (((hsv[y1:y2, :, 0] >= 42) & (hsv[y1:y2, :, 0] <= 75)) | ((hsv[y1:y2, :, 0] >= 125) & (hsv[y1:y2, :, 0] <= 165)))
            & (hsv[y1:y2, :, 1] > 100)
            & (hsv[y1:y2, :, 2] > 90)
        )
    )
    for c in cols:
        cx, _ = cell_xy(row, c)
        x1, x2 = max(0, cx - 72), min(CANONICAL_WIDTH, cx + 72)
        if float(hp_red[:, x1:x2].mean()) > 0.002 or float(m_enemy[:, x1:x2].mean()) > 0.025:
            return c
    return default


def is_battle_dimmed(bgr: np.ndarray) -> bool:
    """判断棋盘区域是否被局内教学暗幕压暗，用于防止正常高速泳池实战误触发引导拖拽。"""
    hsv = cv2.cvtColor(bgr[180:780, 380:1620], cv2.COLOR_BGR2HSV)
    return float(np.median(hsv[:, :, 2])) < 105.0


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
    """定位右侧 Boss（如黄金魔神号）最大亮金色身躯连通域重心，并限幅在有效棋盘右侧受击区。"""
    roi = hsv[240:640, 1260:1640]
    gold = (
        (roi[:, :, 0] >= 16) & (roi[:, :, 0] <= 30)
        & (roi[:, :, 1] > 130) & (roi[:, :, 2] > 150)
    ).astype(np.uint8)
    n, _, stats, cents = cv2.connectedComponentsWithStats(gold)
    best_i = -1
    best_area = 0
    for i in range(1, n):
        area = int(stats[i, cv2.CC_STAT_AREA])
        if area > best_area:
            best_area = area
            best_i = i
    if best_i < 0 or best_area < 200:
        return 1390, 420
    raw_x = int(round(float(cents[best_i][0]) + 1260))
    raw_y = int(round(float(cents[best_i][1]) + 240))
    return max(1340, min(1460, raw_x)), max(330, min(510, raw_y))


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
    """通过 8 方位径向采样定位棋盘上被青色引导圆环包围的精确格子 (row, col)，兼容暗幕云游戏压缩并防泳池水面误报。"""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    med_v = float(np.median(hsv[180:780, 380:1620, 2]))
    dimmed = med_v < 95.0
    if dimmed:
        cyan = (
            (hsv[:, :, 0] >= 74) & (hsv[:, :, 0] <= 102)
            & (hsv[:, :, 1] > 38)
            & (hsv[:, :, 2] > max(125.0, med_v + 28.0))
        )
        min_sectors = 6
        radii = range(58, 116, 4)
    else:
        cyan = (
            (hsv[:, :, 0] >= 78) & (hsv[:, :, 0] <= 98)
            & (hsv[:, :, 1] > 55)
            & (hsv[:, :, 2] > max(150.0, med_v + 40.0))
        )
        min_sectors = 7
        radii = range(62, 112, 4)
    if float(cyan[180:780, 380:1620].mean()) > 0.18:
        return []
    angles = np.linspace(0.0, 2.0 * np.pi, 8, endpoint=False)
    cos_a = np.cos(angles)
    sin_a = np.sin(angles)
    hits: list[tuple[int, int]] = []
    for r in range(NUM_ROWS):
        for c in range(NUM_COLS):
            cx, cy = cell_xy(r, c)
            # 真正的引导圆环内部为空心暗底（格子/邦布躯干）；排除剧情背景大片实心青色墙面/光柱误报。
            center = cyan[max(0, cy - 28):min(CANONICAL_HEIGHT, cy + 22), max(0, cx - 28):min(CANONICAL_WIDTH, cx + 28)]
            if center.size > 0 and float(center.mean()) > 0.30:
                continue
            sectors = 0
            for ca, sa in zip(cos_a, sin_a):
                for rad in radii:
                    px = int(round(cx + ca * rad))
                    py = int(round(cy - 6 + sa * rad))
                    if 0 <= py < CANONICAL_HEIGHT and 0 <= px < CANONICAL_WIDTH and cyan[py, px]:
                        sectors += 1
                        break
            if sectors >= min_sectors:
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
