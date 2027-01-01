"""二相乐园游梦记（「嗯呢」乐园交响！）战斗引擎、备战选人、局内教学与无尽模式控制。"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Callable

import cv2
import numpy as np

from tools.dreamland.io import (
    Frame,
    OcrLine,
    click_xy,
    drag_xy,
    find_line,
    is_story_dialogue_active,
    joined_text,
    ocr_frame,
    skip_story,
    sleep_work,
    wait_for_frame,
    work_clock,
)
from tools.dreamland.vision import (
    COMBAT_COST,
    COMBAT_PICKER,
    FOUR_STAR_RECIPES,
    NUM_ROWS,
    TACTICAL_COST,
    TACTICAL_PICKER,
    DockSlot,
    TacticalSlot,
    _unit_role,
    card_ready,
    card_waiting_power,
    card_xy,
    cell_dark,
    cell_has_floatie,
    cell_stars,
    cell_xy,
    classify_combat_dock,
    classify_tactical_dock,
    detect_boss_pos,
    detect_cyan_guide_boxes,
    detect_cyan_guide_cells,
    detect_front_enemy_col,
    has_battle_dialogue_bubble,
    has_boss_hp_bar,
    has_gold_4star_card,
    has_tutorial_modal,
    in_battle,
    is_battle_dimmed,
    is_speed_2x,
    lane_threats,
    picker_available,
    picker_has_thumbs_up,
    picker_selected,
    tactical_ready,
    tactical_xy,
)

# 推荐 4 星组合顺序：优先低费强输出（左轮布）+ 治疗控场生存（墨丘利，大幅提高鲨牙布 Boss 与泳池续航）+ 穿甲护盾（骑士布）+ 闪避激光（比克布利克）。
PREFERRED_COMBAT_PAIRS: tuple[tuple[str, ...], ...] = (
    ("dartboo", "avocaboo"),
    ("snap", "afans"),
    ("gulliver", "paperboo"),
    ("booressure",),
)
FALLBACK_COMBAT_ORDER: tuple[str, ...] = (
    "dartboo",
    "avocaboo",
    "afans",
    "snap",
    "gulliver",
    "paperboo",
    "booressure",
)
PREFERRED_TACTICAL_ORDER: tuple[str, ...] = (
    "bagboo",
    "resonaboo",
    "penguinboo",
    "sharkboo",
)

STAGE_COL_UNIT_PRIORITY = ("dps", "cc", "heal", "tank")


@dataclass
class BattleOutcome:
    status: str  # "victory" | "defeat" | "wave_briefing" | "story" | "timeout" | "epilogue_walk" | "sms" | "event"
    elapsed: float = 0.0
    summons_4star: int = 0
    endless_wave: int | None = None
    board: dict[tuple[int, int], tuple[int, int]] | None = None
    picked_combat: list[str] | None = None
    picked_tactical: list[str] | None = None
    is_pool: bool | None = None


def handle_modal_or_banner(
    frame: Frame,
    lines: list[OcrLine],
    *,
    echo: Callable[[str], None] | None = None,
) -> str:
    """处理教学弹窗、回归队伍横幅、结算按钮与失败重试。

    返回值：'victory' | 'defeat' | 'dismissed' | 'briefing' | 'other'
    """
    log = echo or (lambda _m: None)
    text = joined_text(lines)

    if "重新挑战" in text or "挑战失败" in text:
        return "defeat"
    if "挑战成功" in text or "退出关卡" in text:
        return "victory"
    if "选择作战邦布" in text or find_line(lines, "开始战斗", exact=True) is not None:
        return "briefing"

    close_btn = find_line(lines, "点击空白处关闭", "关闭", exact=True)
    if close_btn is not None:
        click_xy(frame, close_btn.cx, close_btn.cy)
        log(f"关闭弹窗：{close_btn.text}")
        sleep_work(0.8)
        return "dismissed"

    modal_title = find_line(
        lines,
        "玩法教学",
        "规则说明",
        "场地机制",
        x_range=(650, 1270),
        y_range=(150, 320),
    )
    if modal_title is not None or has_tutorial_modal(frame.bgr):
        # 多页教学弹窗需先点右侧翻页箭头直到「关闭」出现（排除右上角常驻的「规则说明」按钮）。
        click_xy(frame, 1845, 505)
        log(f"翻页教学弹窗：{modal_title.text if modal_title else '图文教学'}")
        sleep_work(0.55)
        return "dismissed"

    if "回归队伍" in text:
        click_xy(frame, 960, 820)
        log("关闭新邦布回归横幅")
        sleep_work(0.9)
        return "dismissed"

    return "other"


def parse_endless_wave(lines: list[OcrLine]) -> int | None:
    """从无尽模式备战界面顶部圆环（x∈[320,440], y∈[55,140]）解析当前波次号。"""
    for line in lines:
        if 300 <= line.cx <= 460 and 50 <= line.cy <= 135:
            m = re.fullmatch(r"\d+", line.text)
            if m:
                return int(m.group())
    text = joined_text(lines)
    m = re.search(r"第\s*(\d+)\s*波", text)
    if m:
        return int(m.group(1))
    return None


def pick_loadout(
    frame: Frame,
    *,
    prefer_thumbs_up: bool = True,
    allow_underfull: bool = False,
    echo: Callable[[str], None] | None = None,
) -> tuple[list[str], list[str]]:
    """在「选择作战邦布 / 选择战术邦布」界面等待卡片淡入稳定后自动勾选最佳 4 星搭档组合并点击开始战斗。

    遵守关卡预锁定的「教学 / 剧情」卡与禁用（⊘）卡，不误取消已选卡片；卡片未稳定且不足 4 张时不盲点勾选或开战。
    """
    log = echo or (lambda _m: None)
    cur = frame

    # 等待淡入动画稳定：至少 4 张可用且连续两帧可用集一致（最多等 3.0s）。
    wait_started = work_clock()
    prev_avail: list[str] | None = None
    avail_combat: list[str] = []
    while True:
        avail_combat = [u for u, (px, py) in COMBAT_PICKER.items() if picker_available(cur.bgr, px, py)]
        if len(avail_combat) >= 4 and avail_combat == prev_avail:
            break
        if work_clock() - wait_started >= 3.0:
            break
        prev_avail = avail_combat
        sleep_work(0.35)
        cur = wait_for_frame(20.0)

    if len(avail_combat) == 0 or (len(avail_combat) < 4 and not allow_underfull):
        log(f"备战选人卡片未完全加载（仅识别到 {len(avail_combat)} 张：{avail_combat}），暂不勾选与开战")
        return [], []

    selected_combat = [u for u in avail_combat if picker_selected(cur.bgr, *COMBAT_PICKER[u])]
    thumbs_combat = [u for u in avail_combat if picker_has_thumbs_up(cur.bgr, *COMBAT_PICKER[u])]

    target_combat = list(selected_combat)

    def _add_pair(pair: tuple[str, ...]) -> None:
        if all(u in avail_combat for u in pair):
            needed = [u for u in pair if u not in target_combat]
            if len(target_combat) + len(needed) <= 4:
                target_combat.extend(needed)

    # 先补全已选卡的 4 星搭档，再按推荐点赞与强势 4 星组合填充到 4 张。
    for pair in PREFERRED_COMBAT_PAIRS:
        if any(u in target_combat for u in pair):
            _add_pair(pair)
    if prefer_thumbs_up and thumbs_combat:
        for pair in PREFERRED_COMBAT_PAIRS:
            if any(u in thumbs_combat for u in pair):
                _add_pair(pair)
    for pair in PREFERRED_COMBAT_PAIRS:
        _add_pair(pair)
    for u in FALLBACK_COMBAT_ORDER:
        if len(target_combat) >= 4:
            break
        if u in avail_combat and u not in target_combat:
            target_combat.append(u)

    if len(target_combat) == 0 or (len(target_combat) < 4 and not allow_underfull):
        log(f"备战选人目标不足 4 张（{target_combat}），暂不点击开始战斗")
        return [], []

    for u in target_combat:
        px, py = COMBAT_PICKER[u]
        cur = wait_for_frame(20.0)
        if not picker_selected(cur.bgr, px, py):
            click_xy(cur, px, py)
            sleep_work(0.32)

    avail_tact = [u for u, (px, py) in TACTICAL_PICKER.items() if picker_available(cur.bgr, px, py)]
    selected_tact = [u for u in avail_tact if picker_selected(cur.bgr, *TACTICAL_PICKER[u])]
    target_tact = list(selected_tact)
    for u in PREFERRED_TACTICAL_ORDER:
        if len(target_tact) >= 2:
            break
        if u in avail_tact and u not in target_tact:
            target_tact.append(u)

    for u in target_tact:
        px, py = TACTICAL_PICKER[u]
        cur = wait_for_frame(20.0)
        if not picker_selected(cur.bgr, px, py):
            click_xy(cur, px, py)
            sleep_work(0.32)

    log(f"编队完成：作战 {target_combat}，战术 {target_tact}")
    sleep_work(0.3)
    cur = wait_for_frame(20.0)
    click_xy(cur, 1815, 759)  # 开始战斗
    sleep_work(2.0)
    return target_combat, target_tact


def _build_layout(slots: list[DockSlot]) -> tuple[
    int,                           # float_slot (-1 if land)
    int,                           # plug_slot (-1 if none)
    dict[int, int],                # slot_idx -> assigned column (2..5)
    list[tuple[int, int, int, int]],  # 4-star recipes: (slot_a, col_a, slot_b, col_b)
]:
    """根据识别出的底栏作战卡动态分配防线列位（0=插头布, 1=安全升星中转列, 2..5=输出/控场/治疗/阻挡）和 4 星合成对。"""
    float_slot = -1
    plug_slot = -1
    others: list[DockSlot] = []
    for s in slots:
        if s.role == "floatie":
            float_slot = s.index
        elif s.role == "plug" and plug_slot < 0:
            plug_slot = s.index
        else:
            others.append(s)

    # 排序：远程输出（优先低费飞靶布 -> 果核布 -> 探员）在前排安全列 2/3，控场/治疗在 4，阻挡在 5。
    unit_rank = {
        "dartboo": 0,
        "avocaboo": 1,
        "gulliver": 2,
        "snap": 3,
        "afans": 4,
        "paperboo": 5,
        "booressure": 6,
    }
    others.sort(key=lambda s: (unit_rank.get(s.unit, 10), s.index))

    slot_to_col: dict[int, int] = {}
    cols = [2, 3, 4, 5]
    for s, col in zip(others, cols):
        slot_to_col[s.index] = col

    unit_to_slot_col: dict[str, tuple[int, int]] = {}
    if plug_slot >= 0:
        unit_to_slot_col["plugboo"] = (plug_slot, 0)
    for s in others:
        if s.index in slot_to_col:
            unit_to_slot_col[s.unit] = (s.index, slot_to_col[s.index])

    recipes: list[tuple[int, int, int, int]] = []
    for ua, ub, _name in FOUR_STAR_RECIPES:
        if ua in unit_to_slot_col and ub in unit_to_slot_col:
            sa, ca = unit_to_slot_col[ua]
            sb, cb = unit_to_slot_col[ub]
            recipes.append((sa, ca, sb, cb))

    return float_slot, plug_slot, slot_to_col, recipes


def _handle_in_battle_guide(
    frame: Frame,
    slots: list[DockSlot],
    *,
    echo: Callable[[str], None] | None = None,
) -> bool:
    """识别并推进局内引导遮罩（如 1-2 升星引导、2-1 鲨牙布引导、3-2 四星召唤引导与教学弹窗）。"""
    log = echo or (lambda _m: None)
    lines = ocr_frame(frame)
    text = joined_text(lines)

    # 1. 常规教学弹窗 / 回归横幅。
    res = handle_modal_or_banner(frame, lines, echo=echo)
    if res == "dismissed":
        return True

    if "开启加速" in text:
        click_xy(frame, 1854, 73)
        log("引导点击开启二倍速")
        sleep_work(0.6)
        return True

    # 2. 若底部中央已出现 4 星金边卡片，直接拖到棋盘中心或青色高亮格。
    if has_gold_4star_card(frame.bgr):
        boxes = [b for b in detect_cyan_guide_boxes(frame.bgr) if b[1] < 780]
        if boxes:
            bx, by, bw, bh = boxes[0]
            tx, ty = bx + bw / 2, by + bh / 2
        else:
            tx, ty = cell_xy(2, 2)
        drag_xy(frame, 960, 915, tx, ty, duration=0.30, end_pause=0.06)
        log(f"引导放置 4 星邦布 -> ({tx:.0f},{ty:.0f})")
        sleep_work(0.8)
        return True

    # 3. 仅在暗幕压暗、暂停气泡、脱离正常战斗 HUD 或存在明确教学文案时才启用青色引导框/圆环检测，
    # 严禁在正常高速泳池实战中把水花/技能条误判为双框引导乱拖。
    live_battle = in_battle(frame.bgr)
    dimmed = is_battle_dimmed(frame.bgr)
    has_bubble = has_battle_dialogue_bubble(frame.bgr)
    reject_toast = "无法放置在当前位置" in text or "需要先放置泳圈" in text
    has_guide_prompt = (not reject_toast) and any(
        k in text for k in ("拖动", "升星", "召唤", "合体", "尝试", "点击查看", "查看", "开启加速", "最后一击", "教学")
    )
    allow_guide_overlay = dimmed or has_bubble or (not live_battle) or has_guide_prompt

    if not allow_guide_overlay:
        return False

    boxes = detect_cyan_guide_boxes(frame.bgr)
    ring_cells = detect_cyan_guide_cells(frame.bgr)
    if "点击查看" in text or ("查看" in text and "能力" in text):
        if boxes:
            bx, by, bw, bh = boxes[0]
            click_xy(frame, bx + bw / 2, by + bh / 2)
        else:
            click_xy(frame, 1805, 920)
        log(f"处理查看引导：{text[:40]}")
        sleep_work(0.9)
        cur = wait_for_frame(15.0)
        click_xy(cur, 960, 540)  # 关闭能力说明浮层
        sleep_work(0.7)
        return True

    # 3a. 棋盘双圆环引导（如 1-2 升 3 星、3-2 召唤 4 星）：正反双向尝试，确保符合教学指定拖拽方向。
    if len(ring_cells) >= 2:
        (r1, c1), (r2, c2) = ring_cells[0], ring_cells[1]
        x1, y1 = cell_xy(r1, c1)
        x2, y2 = cell_xy(r2, c2)
        drag_xy(frame, x1, y1 - 12, x2, y2 - 12, duration=0.35, end_pause=0.08)
        log(f"执行双圆环引导拖拽 ({r1},{c1}) -> ({r2},{c2})")
        sleep_work(0.75)
        after = wait_for_frame(15.0)
        if len(detect_cyan_guide_cells(after.bgr)) >= 2:
            drag_xy(after, x2, y2 - 12, x1, y1 - 12, duration=0.35, end_pause=0.08)
            log(f"反向执行双圆环引导拖拽 ({r2},{c2}) -> ({r1},{c1})")
            sleep_work(0.9)
        return True

    if len(boxes) >= 2 and (dimmed or has_bubble or (not live_battle) or has_guide_prompt):
        boxes_sorted = sorted(boxes, key=lambda b: -b[1])
        src, dst = boxes_sorted[0], boxes_sorted[1]
        sx, sy = src[0] + src[2] / 2, src[1] + src[3] / 2
        dx, dy = dst[0] + dst[2] / 2, dst[1] + dst[3] / 2
        if abs(sx - dx) + abs(sy - dy) >= 60:
            drag_xy(frame, sx, sy, dx, dy, duration=0.30, end_pause=0.06)
            log(f"执行双框引导拖拽 ({sx:.0f},{sy:.0f}) -> ({dx:.0f},{dy:.0f})")
            sleep_work(0.9)
            return True

    target_xy: tuple[float, float] | None = None
    if len(ring_cells) == 1:
        tx, ty = cell_xy(*ring_cells[0])
        target_xy = (float(tx), float(ty))
    elif len(boxes) == 1:
        bx, by, bw, bh = boxes[0]
        cx, cy = bx + bw / 2, by + bh / 2
        if cy > 780:
            click_xy(frame, cx, cy)
            log(f"点击底部引导高亮 ({cx:.0f},{cy:.0f})")
            sleep_work(0.8)
            click_xy(wait_for_frame(15.0), 960, 540)
            sleep_work(0.6)
            return True
        target_xy = (cx, cy)

    if target_xy is not None:
        cx, cy = target_xy
        # 棋盘格单个青色框/圆环：先按提示点名匹配的邦布，再尝试就绪的战术卡或作战卡。
        unit_hints = {
            "插头布": "plugboo", "果核布": "avocaboo", "飞靶布": "dartboo",
            "格列佛": "gulliver", "纸壳布": "paperboo", "咔嚓": "snap",
            "阿饭": "afans", "幽浮": "booressure", "泳圈": "floatie",
        }
        hint_unit = next((u for kw, u in unit_hints.items() if kw in text), None)
        if hint_unit is not None:
            for s in slots:
                if s.unit == hint_unit:
                    sx, sy = card_xy(s.index)
                    drag_xy(frame, sx, sy, cx, cy, duration=0.30, end_pause=0.06)
                    log(f"引导拖放点名邦布 {hint_unit}(slot{s.index}) -> ({cx:.0f},{cy:.0f})")
                    sleep_work(0.9)
                    return True
        if any(k in text for k in ("鲨牙布", "共鸣布", "企鹅布", "纸袋布", "战术")):
            for tidx in (0, 1):
                if tactical_ready(frame.bgr, tidx):
                    tx, ty = tactical_xy(tidx)
                    drag_xy(frame, tx, ty, cx, cy, duration=0.30, end_pause=0.06)
                    log(f"引导拖放战术卡 {tidx} -> ({cx:.0f},{cy:.0f})")
                    sleep_work(0.9)
                    return True
        for s in slots:
            if s.role != "floatie" and card_ready(frame.bgr, s.index):
                sx, sy = card_xy(s.index)
                drag_xy(frame, sx, sy, cx, cy, duration=0.30, end_pause=0.06)
                log(f"引导拖放作战卡 slot{s.index} -> ({cx:.0f},{cy:.0f})")
                sleep_work(0.9)
                return True
        for tidx in (0, 1):
            if tactical_ready(frame.bgr, tidx):
                tx, ty = tactical_xy(tidx)
                drag_xy(frame, tx, ty, cx, cy, duration=0.30, end_pause=0.06)
                log(f"引导拖放战术卡 {tidx} -> ({cx:.0f},{cy:.0f})")
                sleep_work(0.9)
                return True

    # 4. 局内角色提示气泡（含「鲨呀...没见过的尘灵？！」等无引导框的暂停气泡）。
    if has_bubble:
        click_xy(frame, 960, 540)
        log(f"点击局内角色气泡：{text[:40]}")
        sleep_work(0.7)
        return True
    if not reject_toast and (dimmed or not live_battle) and any(
        k in text for k in ("拖动", "升星", "召唤", "尝试", "继续", "点击")
    ):
        click_xy(frame, 960, 220)
        log(f"点击引导气泡：{text[:40]}")
        sleep_work(0.7)
        return True

    return False


def _detect_boss_ocr(lines: list[OcrLine]) -> tuple[bool, str, bool]:
    """从 OCR 文本核验当前是否为真实 Boss 战、Boss 类型（mech/shark）及是否出现终结技提示。"""
    text = joined_text(lines)
    boss_kind = ""
    is_boss = False
    for ln in lines:
        if ln.cy <= 220:
            if any(k in ln.text for k in ("黄金魔神", "魔神号", "邦王博士")):
                is_boss = True
                boss_kind = "mech"
                break
            if "巨大化" in ln.text:
                is_boss = True
                boss_kind = "shark"
                break
            if ln.cy <= 165 and "鲨牙布" in ln.text:
                is_boss = True
                boss_kind = "shark"
                break
    has_finisher_prompt = any(k in text for k in ("拖动鲨牙布", "最后一击", "施放"))
    if has_finisher_prompt and ("拖动鲨牙布" in text or "最后一击" in text):
        is_boss = True
        if not boss_kind:
            boss_kind = "mech"
    return is_boss, boss_kind, has_finisher_prompt


def _boss_finisher_candidates(hsv: np.ndarray) -> list[tuple[int, int]]:
    """生成 Boss 终结技落点候选列表：限幅质心 + 右侧有效棋盘格，避免死盯漂移坐标。"""
    return [
        detect_boss_pos(hsv),
        cell_xy(1, 6),
        cell_xy(2, 6),
        cell_xy(1, 5),
        cell_xy(2, 5),
    ]


def _try_boss_finisher(
    frame: Frame,
    tacticals: list[TacticalSlot],
    *,
    attempt: int = 0,
    ocr_confirmed: bool = False,
    echo: Callable[[str], None] | None = None,
) -> bool:
    """触发 3-4 黄金魔神号终结技：必须配合 OCR 终结技提示，按次轮换候选坐标并交替槽 1/0 防死锁。"""
    if not ocr_confirmed:
        return False
    finisher = next((t for t in tacticals if t.finisher), None)
    if finisher is not None:
        slot_order = (finisher.index, 1 - finisher.index)
    else:
        slot_order = (1, 0)
    slot_idx = slot_order[attempt % len(slot_order)]
    hsv = cv2.cvtColor(frame.bgr, cv2.COLOR_BGR2HSV)
    candidates = _boss_finisher_candidates(hsv)
    bx, by = candidates[attempt % len(candidates)]
    tx, ty = tactical_xy(slot_idx)
    drag_xy(frame, tx, ty, bx, by, duration=0.35, end_pause=0.08)
    if echo:
        echo(f"触发 Boss 终结技（第 {attempt + 1} 次）：拖动战术卡 {slot_idx} -> ({bx},{by})")
    sleep_work(0.8)
    return True


def _is_low_cost_tactical(tslot: TacticalSlot) -> bool:
    """是否为 20 费低费解场战术邦布（鲨牙布）。"""
    return tslot.unit == "sharkboo" or (tslot.unit == "unknown" and tslot.kind == "trap")


def _tactical_target_col(
    bgr: np.ndarray,
    hsv: np.ndarray,
    row: int,
    tslot: TacticalSlot,
    *,
    boss_active: bool,
) -> int:
    """计算战术邦布投放列：纸袋布为近战高伤斩击，投放前排敌群格（col 4~6，默认 col 5），绝不落在我方后排 col 2。"""
    if tslot.kind == "melee" or tslot.unit == "bagboo":
        return detect_front_enemy_col(bgr, hsv, row, cols=(4, 5, 6), default=5)
    if tslot.kind == "trap" or tslot.unit == "sharkboo":
        return detect_front_enemy_col(bgr, hsv, row, cols=(4, 5, 6), default=(5 if boss_active else 6))
    return detect_front_enemy_col(bgr, hsv, row, cols=(5, 6), default=(5 if boss_active else 6))


def _should_fire_tactical(
    tslot: TacticalSlot,
    *,
    plug0: int,
    dps2: int,
    dps3: int,
    has_col3: bool,
    need_col2_save: bool,
    need_col3_save: bool,
    boss_active: bool,
    has_recipes: bool,
    summons_4star: int,
    top_threat: float,
    since_last: float,
    dps2_2star: int | None = None,
    dps3_2star: int | None = None,
    need_core_t2_save: bool = False,
) -> bool:
    """判断战术邦布释放门槛：区分 20 费鲨牙布解前期冲锋怪，与中后期保护 100/120 费核心主力（含 2★ 成型）及 Boss 4★ 经济。"""
    if _is_low_cost_tactical(tslot):
        if plug0 < 1:
            return False
        # 开局前两路主力尚未站稳时立即放鲨牙布解前期冲锋怪。
        if dps2 < 2:
            return top_threat > 0.005 and since_last > 4.5
        # 中后期主力正在攒 100/120 费电力时停止频繁花 20 费抽干电条。
        if need_col2_save or need_col3_save or need_core_t2_save:
            return False
        if boss_active and has_recipes and summons_4star < 2:
            return top_threat > 0.04 and since_last > 8.0
        return top_threat > 0.015 and since_last > 6.5

    if boss_active:
        # 3-4 Boss 战核心 4★ 搭档成型或 4★ 召唤未满 2 次前，禁止高费战术卡抽干 60~120 电力。
        if has_recipes and summons_4star < 2:
            return False
        if plug0 < 3 or dps2 < 3 or (has_col3 and dps3 < 3):
            return False
        if need_col2_save or need_col3_save or need_core_t2_save:
            return False
        min_cd = 12.0 if tslot.unit == "penguinboo" else 7.5
        return top_threat > 0.008 and since_last > min_cd

    if plug0 < 3 or dps2 < 3 or (has_col3 and dps3 < 3):
        return False
    if need_col2_save or need_col3_save:
        return False

    # 80/120 费一次性高费战术卡绝不抢占主力列升 2★ 的电力（2-3 实机 18 次企鹅布烧掉 2,160 电导致 0/5 二星果核布）；
    # 仅在核心主力至少 3 路已升 2★ 且当前不缺升星电力，或出现极高危中场突破（top_threat>=0.14）应急救场时释放。
    eff_d2_2s = dps2 if dps2_2star is None else dps2_2star
    eff_d3_2s = dps3 if dps3_2star is None else dps3_2star
    core_2star_ready = eff_d2_2s >= 3 and (not has_col3 or eff_d3_2s >= 3)
    if not core_2star_ready or need_core_t2_save:
        return plug0 >= 4 and dps2 >= 4 and top_threat >= 0.14 and since_last > 9.0

    min_cd = 12.0 if tslot.unit == "penguinboo" else 7.5
    return top_threat > 0.008 and since_last > min_cd


def _verify_carried_board(
    initial_frame: Frame,
    carried_board: dict[tuple[int, int], tuple[int, int]],
    col_to_slot: dict[int, int],
    *,
    samples: int = 3,
) -> dict[tuple[int, int], tuple[int, int]]:
    """无尽模式新波次开始前多帧校验继承棋盘，清理阵亡格并降级漂移假星级。"""
    if not carried_board:
        return {}
    hsvs = [cv2.cvtColor(initial_frame.bgr, cv2.COLOR_BGR2HSV)]
    for _ in range(max(0, samples - 1)):
        sleep_work(0.10)
        hsvs.append(cv2.cvtColor(wait_for_frame(15.0).bgr, cv2.COLOR_BGR2HSV))

    cleaned: dict[tuple[int, int], tuple[int, int]] = {}
    for (r, c), (sid, cur_s) in carried_board.items():
        darks = sorted(cell_dark(h, r, c) for h in hsvs)
        stars = sorted(cell_stars(h, r, c) for h in hsvs)
        med_d = darks[len(darks) // 2]
        med_s = stars[len(stars) // 2]
        if med_d <= 0.06 and med_s == 0:
            continue
        if sid == 99 or cur_s >= 4:
            cleaned[(r, c)] = (99, 4)
            continue
        resolved_sid = col_to_slot[c] if (c in col_to_slot and c != 1) else sid
        if 1 <= med_s <= 3:
            cleaned[(r, c)] = (resolved_sid, med_s)
        else:
            cleaned[(r, c)] = (resolved_sid, min(cur_s, 2))
    return cleaned


def _battle_with_guide_visible(frame: Frame) -> bool:
    """HUD 被教学遮罩压暗时的战局兜底判定：复用 inspect_screen 的同一条件（卡槽底条压暗 + 青色引导格）。"""
    return (float(frame.bgr[1025:1060, 500:1400].mean()) < 75.0
            and bool(detect_cyan_guide_cells(frame.bgr)))


def run_battle(
    *,
    max_seconds: float = 360.0,
    endless: bool = False,
    prioritize_4star: bool = False,
    carried_board: dict[tuple[int, int], tuple[int, int]] | None = None,
    known_combat: list[str] | None = None,
    known_tactical: list[str] | None = None,
    known_pool: bool | None = None,
    allow_4star: bool | None = None,
    echo: Callable[[str], None] | None = None,
) -> BattleOutcome:
    """从备战选人或战斗中接管一局战斗，直到结算、下一波次（无尽模式）或剧情中断。"""
    log = echo or (lambda _m: None)
    started = work_clock()

    # 一、备战阶段：处理开场剧情/气泡、教学弹窗、自动选人并点「开始战斗」。
    picked_combat: list[str] | None = list(known_combat) if known_combat else None
    picked_tactical: list[str] | None = list(known_tactical) if known_tactical else None
    carried_pool: bool | None = known_pool
    loadout_underfull_retries = 0
    prep_steps = 0
    while prep_steps < 30 and work_clock() - started < max_seconds:
        prep_steps += 1
        frame = wait_for_frame(30.0)
        if in_battle(frame.bgr) or has_gold_4star_card(frame.bgr):
            break
        # 选完邦布/关闭教学弹窗后可能停在压暗的布阵引导画面：in_battle 因顶部按钮被遮罩压暗返回 False，
        # 旧逻辑会继续空转到 30 步后报 event。这里提前交给主循环走教学引导处理。
        if _battle_with_guide_visible(frame):
            break
        lines = ocr_frame(frame)
        text = joined_text(lines)

        if "重新挑战" in text or "挑战失败" in text:
            click_xy(frame, 1140, 842)
            sleep_work(2.2)
            continue
        if "选择作战邦布" in text:
            pc, pt = pick_loadout(
                frame,
                prefer_thumbs_up=not endless,
                allow_underfull=(loadout_underfull_retries >= 2),
                echo=echo,
            )
            if pc:
                picked_combat = pc
                picked_tactical = pt
                carried_pool = None
                loadout_underfull_retries = 0
            else:
                loadout_underfull_retries += 1
            continue
        start_btn = find_line(lines, "开始战斗", exact=True)
        if start_btn is not None:
            click_xy(frame, start_btn.cx, start_btn.cy)
            sleep_work(2.0)
            continue
        if "开始深潜" in text:
            click_xy(frame, 1610, 986)
            sleep_work(2.2)
            continue
        if handle_modal_or_banner(frame, lines, echo=echo) == "dismissed":
            continue
        # 战前/中场完整剧情对话/过场必须优先交由 skip_story 统一处理，绝不把过场画面当成局内圆环引导！
        if is_story_dialogue_active():
            story_state = skip_story(max_seconds=90.0, echo=echo)
            if story_state == "battle":
                break
            if story_state in ("epilogue_walk", "sms"):
                return BattleOutcome(status=story_state, elapsed=round(work_clock() - started, 1))
            prep_steps = max(0, prep_steps - 1)
            continue
        if detect_cyan_guide_cells(frame.bgr):
            if _handle_in_battle_guide(frame, [], echo=echo):
                continue
        # 开场敌人对话气泡（如「嚯呀，本大爷等你们等得好苦啊！」）。
        if lines and not any(k in text for k in ("深潜探索", "信号追踪", "乐园交响")):
            click_xy(frame, 960, 540)
            sleep_work(0.8)
            continue
        sleep_work(0.6)

    frame = wait_for_frame(30.0)
    # 若接管时刚好停在 4 星召唤卡待放置界面，优先放到引导圆环格或空闲格再识别常规底栏。
    if has_gold_4star_card(frame.bgr):
        ring_cells = detect_cyan_guide_cells(frame.bgr)
        if ring_cells:
            target_cell = ring_cells[0]
        else:
            hsv0 = cv2.cvtColor(frame.bgr, cv2.COLOR_BGR2HSV)
            target_cell = next(
                ((r, c) for c in (2, 3, 4, 1, 5) for r in (2, 1, 3, 0, 4) if cell_dark(hsv0, r, c) < 0.06),
                (2, 2),
            )
        tx, ty = cell_xy(*target_cell)
        drag_xy(frame, 960, 915, tx, ty, duration=0.35, end_pause=0.08)
        log(f"接管放置待放 4 星邦布 -> {target_cell}")
        sleep_work(0.8)
        frame = wait_for_frame(30.0)

    if not in_battle(frame.bgr) and not _battle_with_guide_visible(frame):
        return BattleOutcome(
            status="event",
            elapsed=round(work_clock() - started, 1),
            picked_combat=picked_combat,
            picked_tactical=picked_tactical,
            is_pool=carried_pool,
        )

    # 开启二倍速（橙色 = 已开启，白色 = 1x）。教学遮罩压暗时不盲点顶部按钮。
    if in_battle(frame.bgr) and not is_speed_2x(frame.bgr):
        click_xy(frame, 1854, 73)
        sleep_work(0.25)
        frame = wait_for_frame(20.0)

    slots = classify_combat_dock(frame.bgr)
    detected_pool = bool(slots and slots[0].unit == "floatie")
    is_pool_known = carried_pool if carried_pool is not None else detected_pool
    # 用编队/超时持久化清单修正教学暗幕或冷却变暗导致的卡槽漏认、重认（如双 booressure）或泳池误判成陆地。
    if picked_combat:
        prefix = ["floatie", "plugboo"] if is_pool_known else ["plugboo"]
        expected = tuple(prefix + list(picked_combat))
        if len(slots) == len(expected) and (
            {s.unit for s in slots} != set(expected)
            or (is_pool_known and slots[0].unit != "floatie")
        ):
            slots = classify_combat_dock(frame.bgr, known_units=expected)
        elif is_pool_known and len(slots) < len(expected):
            slots = [DockSlot(i, u, _unit_role(u)) for i, u in enumerate(expected)]
    elif carried_pool is True and slots and slots[0].unit != "floatie":
        fixed: list[DockSlot] = [DockSlot(0, "floatie", "floatie")]
        for s in slots:
            if s.index == 0:
                continue
            if s.index == 1:
                fixed.append(DockSlot(1, "plugboo", "plug"))
            else:
                fixed.append(s)
        slots = fixed

    float_slot, plug_slot, slot_to_col, recipes = _build_layout(slots)
    pool = float_slot >= 0
    col_to_slot = {col: idx for idx, col in slot_to_col.items()}
    if plug_slot >= 0:
        col_to_slot[0] = plug_slot
    slot_to_unit = {s.index: s.unit for s in slots}
    slot_to_role = {s.index: s.role for s in slots}
    resolved_combat = picked_combat or [s.unit for s in slots if s.role not in ("floatie", "plug")]

    init_tacticals = classify_tactical_dock(frame.bgr, known_units=picked_tactical)
    resolved_tactical = picked_tactical or [t.unit for t in init_tacticals if t.unit != "unknown"]

    log(
        f"进入战斗（{'泳池' if pool else '陆地'}），识别卡槽："
        + ", ".join(f"{s.index}:{s.unit}" for s in slots)
    )

    # 扫描开场已有单位（含 3-2 教学赠送单位 & 无尽模式第 2/3+ 波继承的阵容，多帧清洗漂移星级）。
    init_hsv = cv2.cvtColor(frame.bgr, cv2.COLOR_BGR2HSV)
    # 静态背景基线不包含离散纸箱，防止 2-2 开局纸箱被基线扣成 0。
    baseline_threats = (
        [0.0] * NUM_ROWS
        if pool
        else [min(0.025, x) for x in lane_threats(frame.bgr, init_hsv, include_crates=False)]
    )
    board: dict[tuple[int, int], tuple[int, int]] = (
        _verify_carried_board(frame, carried_board, col_to_slot)
        if (endless and carried_board)
        else {}
    )
    # 记录重启接续时落在第 1 列但未知种类的遗留中转单位，后续通过免费试合并清掉。
    orphan_stage: dict[int, int] = {}
    for r in range(NUM_ROWS):
        for c in range(6):
            d = cell_dark(init_hsv, r, c)
            st = cell_stars(init_hsv, r, c)
            if d <= 0.06 and st == 0:
                board.pop((r, c), None)
                continue
            if (r, c) in board:
                continue
            if c == 1:
                if 1 <= st <= 2:
                    orphan_stage[r] = st
                continue
            if endless and c in col_to_slot:
                board[(r, c)] = (col_to_slot[c], min(st, 2) if st >= 1 else 4)
            elif c in col_to_slot and st >= 1:
                # 首次开场单帧不直接授假 3 星（开局赠送单位最多 2 星或由连续帧确认）。
                board[(r, c)] = (col_to_slot[c], min(st, 2))
            elif c in col_to_slot and not (allow_4star if allow_4star is not None else bool(endless or prioritize_4star or pool)):
                board[(r, c)] = (col_to_slot[c], 1)
            else:
                board[(r, c)] = (99, 4)

    empty_streak: dict[tuple[int, int], int] = {}
    star3_streak: dict[tuple[int, int], int] = {}
    four_star_fails: dict[tuple[int, int, int, int], int] = {}
    fail_until: dict[tuple[int, int], float] = {}
    floatie_needed: set[tuple[int, int]] = set()
    floatie_placed_at: dict[tuple[int, int], float] = {}
    consec_rejects = 0
    non_battle_streak = 0
    non_battle_guide_hits = 0
    dimmed_guide_retries = 0
    last_tactical = -99.0
    last_boss_ocr = -99.0
    last_reject_ocr = -99.0
    last_speed_check = work_clock()
    summons_4star = 0
    phase_summons_4star = 0
    last_motion_time = work_clock()
    last_board_thumb: np.ndarray | None = None

    # Boss 核验与终结技防死锁状态。
    boss_confirmed = False
    boss_kind = ""
    boss_ocr_next = -99.0
    finisher_ocr_confirmed_until = 0.0
    finisher_attempts = 0
    finisher_next_try = -99.0

    # 仅在已解锁 4★ 的章节（第 3 章/泳池、Boss 战、无尽模式）或检测到 4★ 教学时执行 4★ 合成检查。
    four_star_enabled = (
        bool(allow_4star)
        if allow_4star is not None
        else bool(endless or prioritize_4star or pool)
    )

    # 战局诊断统计。
    unit_placements: dict[str, int] = {}
    tactical_counts: dict[str, int] = {}
    floatie_rejects = 0

    def _log_battle_summary(status: str) -> None:
        placed_str = ", ".join(f"{u}:{n}" for u, n in unit_placements.items()) or "无"
        tact_str = ", ".join(f"{k}:{n}" for k, n in tactical_counts.items()) or "无"
        stars_str = ", ".join(
            f"({r},{c})=s{sid}:{st}★" for (r, c), (sid, st) in sorted(board.items())
        ) or "空"
        log(
            f"战局摘要[{status}] 耗时={round(work_clock() - started, 1)}s 4星={summons_4star} "
            f"出兵=[{placed_str}] 战术=[{tact_str}] 泳圈拒放={floatie_rejects} 棋盘=[{stars_str}]"
        )

    def _make_outcome(
        status: str,
        *,
        endless_wave: int | None = None,
        include_board: bool = False,
    ) -> BattleOutcome:
        _log_battle_summary(status)
        return BattleOutcome(
            status=status,
            elapsed=round(work_clock() - started, 1),
            summons_4star=summons_4star,
            endless_wave=endless_wave,
            board=dict(board) if include_board else None,
            picked_combat=resolved_combat,
            picked_tactical=resolved_tactical,
            is_pool=pool,
        )

    def place_card(slot: int, r: int, c: int) -> tuple[bool, Frame]:
        sx, sy = card_xy(slot)
        tx, ty = cell_xy(r, c)
        drag_xy(frame, sx, sy, tx, ty, duration=0.22, end_pause=0.05)
        sleep_work(0.18)
        after = wait_for_frame(20.0)
        return (not card_ready(after.bgr, slot)), after

    while work_clock() - started < max_seconds:
        frame = wait_for_frame(30.0)
        now = work_clock()

        if not in_battle(frame.bgr):
            # 4 星召唤弹出居中的单卡托盘时，优先放到引导圆环格或空闲格（4 星无需泳圈）。
            if has_gold_4star_card(frame.bgr):
                four_star_enabled = True
                ring_cells = detect_cyan_guide_cells(frame.bgr)
                if ring_cells:
                    target_cell = ring_cells[0]
                else:
                    hsv_now = cv2.cvtColor(frame.bgr, cv2.COLOR_BGR2HSV)
                    target_cell = next(
                        ((r, c) for c in (2, 3, 4, 1, 5) for r in (2, 1, 3, 0, 4) if cell_dark(hsv_now, r, c) < 0.06),
                        (2, 2),
                    )
                tx, ty = cell_xy(*target_cell)
                drag_xy(frame, 960, 915, tx, ty, duration=0.35, end_pause=0.08)
                board[target_cell] = (99, 4)
                summons_4star += 1
                phase_summons_4star += 1
                log(f"放置 4 星召唤邦布 -> {target_cell}（本局累计 {summons_4star} 次）")
                sleep_work(0.65)
                non_battle_streak = 0
                dimmed_guide_retries = 0
                continue
            non_battle_streak += 1
            if non_battle_streak >= 4:
                lines = ocr_frame(frame)
                text = joined_text(lines)
                if any(k in text for k in ("4星", "四星", "合体")):
                    four_star_enabled = True
                res = handle_modal_or_banner(frame, lines, echo=echo)
                if res == "dismissed":
                    non_battle_streak = 0
                    dimmed_guide_retries = 0
                    continue
                if res == "briefing":
                    return _make_outcome(
                        "wave_briefing",
                        endless_wave=parse_endless_wave(lines),
                        include_board=True,
                    )
                if res in ("victory", "defeat"):
                    return _make_outcome(res)
                # 战斗中切入完整剧情对话/过场（如 3-4 巨大化·鲨牙布半血或战后艾莲过场）时，严禁把过场背景青色墙面误当局内圆环引导！
                story_active = is_story_dialogue_active()
                if not story_active and non_battle_guide_hits < 12 and _handle_in_battle_guide(frame, slots, echo=echo):
                    non_battle_streak = 0
                    non_battle_guide_hits += 1
                    dimmed_guide_retries = 0
                    continue
                # 1-2 等暗幕教学在场（底部卡槽仍在且非剧情对话）时，重试等待云游戏压缩帧恢复，不急于进 skip_story 退出教学局。
                dock_strip = frame.bgr[1025:1060, 500:1400]
                dock_alive = 15.0 < float(dock_strip.mean()) < 75.0 and float(dock_strip.std()) < 25.0
                if dock_alive and is_battle_dimmed(frame.bgr) and not story_active and dimmed_guide_retries < 5:
                    dimmed_guide_retries += 1
                    sleep_work(0.45)
                    continue
                # 战斗途中触发剧情转场（如 3-4 巨大化·鲨牙布半血过场 -> 二阶段落地 2 星）。
                story_state = skip_story(max_seconds=60.0, echo=echo)
                if story_state == "battle":
                    log("剧情过场结束，无缝接回战斗（同步棋盘状态）")
                    board.clear()
                    empty_streak.clear()
                    star3_streak.clear()
                    fail_until.clear()
                    floatie_needed.clear()
                    floatie_placed_at.clear()
                    phase_summons_4star = 0
                    boss_confirmed = False
                    boss_kind = ""
                    boss_ocr_next = -99.0
                    finisher_ocr_confirmed_until = 0.0
                    finisher_attempts = 0
                    finisher_next_try = -99.0
                    consec_rejects = 0
                    non_battle_streak = 0
                    non_battle_guide_hits = 0
                    dimmed_guide_retries = 0
                    continue
                if story_state in ("epilogue_walk", "sms"):
                    return _make_outcome(story_state)
                # 过场后再次检查是否落地到结算或波次选人。
                after_frame = wait_for_frame(20.0)
                after_lines = ocr_frame(after_frame)
                after_res = handle_modal_or_banner(after_frame, after_lines, echo=echo)
                if after_res == "briefing":
                    return _make_outcome(
                        "wave_briefing",
                        endless_wave=parse_endless_wave(after_lines),
                        include_board=True,
                    )
                return _make_outcome(after_res if after_res in ("victory", "defeat") else "story")
            sleep_work(0.32)
            continue
        non_battle_streak = 0
        non_battle_guide_hits = 0
        dimmed_guide_retries = 0

        # 定期复核二倍速（部分关卡开场教学弹窗刚关掉时会吞掉首次加速点击）。
        if now - last_speed_check >= 15.0:
            last_speed_check = now
            if not is_speed_2x(frame.bgr):
                click_xy(frame, 1854, 73)
                sleep_work(0.2)
                continue

        # 刚召唤出的 4 星金边卡立即放置（4 星无需泳圈）。
        if has_gold_4star_card(frame.bgr):
            four_star_enabled = True
            tx, ty = cell_xy(2, 2)
            drag_xy(frame, 960, 915, tx, ty, duration=0.30, end_pause=0.06)
            board[(2, 2)] = (99, 4)
            summons_4star += 1
            phase_summons_4star += 1
            log("放置 4 星召唤邦布 -> (2,2)")
            sleep_work(0.4)
            continue

        # 局内角色暂停气泡（如新敌人介绍、教学引导）或画面连续静止 > 4s 时主动处理教学引导。
        if has_battle_dialogue_bubble(frame.bgr):
            if _handle_in_battle_guide(frame, slots, echo=echo):
                last_motion_time = work_clock()
                last_board_thumb = None
                continue
        cur_thumb = cv2.resize(frame.bgr[180:800, 350:1880], (160, 64))
        if last_board_thumb is None or float(cv2.absdiff(cur_thumb, last_board_thumb).mean()) > 2.2:
            last_board_thumb = cur_thumb
            last_motion_time = now
        elif now - last_motion_time >= 4.0:
            if _handle_in_battle_guide(frame, slots, echo=echo):
                last_motion_time = work_clock()
                last_board_thumb = None
                continue
            last_motion_time = work_clock()

        # Boss 血条 + OCR 联动核验（彻底杜绝 2-1 普通关和巨大化·鲨牙布二阶段假终结技误触发与漂移死锁）。
        tacticals = classify_tactical_dock(frame.bgr, known_units=resolved_tactical)
        boss_bar_visible = has_boss_hp_bar(frame.bgr)
        if not boss_bar_visible:
            boss_active = False
        else:
            need_boss_ocr = (
                (not boss_confirmed and now >= boss_ocr_next)
                or (
                    boss_confirmed
                    and boss_kind != "shark"
                    and now >= finisher_ocr_confirmed_until
                    and (
                        (any(t.finisher for t in tacticals) and now - last_boss_ocr >= 2.5)
                        or (now - last_boss_ocr >= 6.0)
                    )
                )
            )
            if need_boss_ocr:
                last_boss_ocr = now
                boss_lines = ocr_frame(frame)
                is_boss_ocr, detected_kind, has_finisher_prompt = _detect_boss_ocr(boss_lines)
                if is_boss_ocr:
                    boss_confirmed = True
                    if detected_kind:
                        boss_kind = detected_kind
                    if allow_4star is not False:
                        four_star_enabled = True
                else:
                    boss_ocr_next = now + 10.0
                if has_finisher_prompt:
                    finisher_ocr_confirmed_until = now + 8.0
            boss_active = boss_confirmed

        if boss_active and now < finisher_ocr_confirmed_until and now >= finisher_next_try:
            if finisher_attempts >= 2 and finisher_attempts % 3 == 0:
                if _handle_in_battle_guide(frame, slots, echo=echo):
                    finisher_next_try = now + 1.5
                    continue
            if _try_boss_finisher(
                frame,
                tacticals,
                attempt=finisher_attempts,
                ocr_confirmed=True,
                echo=echo,
            ):
                finisher_attempts += 1
                finisher_next_try = now + (2.0 if finisher_attempts < 5 else 4.0)
                if finisher_attempts <= 3:
                    continue

        hsv = cv2.cvtColor(frame.bgr, cv2.COLOR_BGR2HSV)

        # 实时同步场上存活与星级（连续 5 帧全空才判阵亡；视觉晋升 3 星必须连续 >= 3 帧稳定检测到 3 颗合格星标）。
        for cell in list(board.keys()):
            d = cell_dark(hsv, *cell)
            st = cell_stars(hsv, *cell)
            if d < 0.04 and st == 0:
                star3_streak.pop(cell, None)
                empty_streak[cell] = empty_streak.get(cell, 0) + 1
                if empty_streak[cell] >= 5:
                    del board[cell]
                    empty_streak.pop(cell, None)
            else:
                empty_streak[cell] = 0
                slot_id, cur_s = board[cell]
                if slot_id != 99:
                    if st == 3:
                        star3_streak[cell] = star3_streak.get(cell, 0) + 1
                        if cur_s < 3 and star3_streak[cell] >= 3:
                            board[cell] = (slot_id, 3)
                    else:
                        star3_streak[cell] = 0
                        if st == 2 and cur_s < 2:
                            board[cell] = (slot_id, 2)

        raw_threats = lane_threats(frame.bgr, hsv)
        threats = [max(0.0, raw_threats[r] - baseline_threats[r]) for r in range(NUM_ROWS)]
        row_order = sorted(range(NUM_ROWS), key=lambda r: (-round(threats[r], 3), abs(r - 2)))
        ready = {s.index: card_ready(frame.bgr, s.index) for s in slots}

        def star_of(r: int, c: int, slot: int) -> int:
            entry = board.get((r, c))
            if not entry:
                return 0
            return entry[1] if entry[0] == slot else 99

        def can_try(r: int, c: int) -> bool:
            return now >= fail_until.get((r, c), 0.0)

        def ensure_floatie(r: int, c: int) -> str:
            """泳池地图检测并补铺泳圈：返回 'ready'(已有泳圈) / 'placed'(刚铺完需下帧刷新) / 'failed'。"""
            nonlocal consec_rejects, floatie_rejects
            if not pool:
                return "ready"
            if (r, c) in board and (r, c) not in floatie_needed:
                return "ready"
            if (r, c) not in floatie_needed and (
                cell_has_floatie(hsv, r, c) or (now - floatie_placed_at.get((r, c), -99.0) < 4.0)
            ):
                return "ready"
            if ready.get(float_slot, False) and can_try(r, c):
                ok, after = place_card(float_slot, r, c)
                if ok:
                    consec_rejects = 0
                    ready[float_slot] = False
                    floatie_needed.discard((r, c))
                    floatie_placed_at[(r, c)] = now
                    unit_placements["floatie"] = unit_placements.get("floatie", 0) + 1
                    return "placed"  # 结束本帧，下帧刷新 ready 后再放作战邦布
                if (r, c) not in floatie_needed and cell_has_floatie(cv2.cvtColor(after.bgr, cv2.COLOR_BGR2HSV), r, c):
                    return "ready"
                floatie_rejects += 1
                fail_until[(r, c)] = now + 5.0
            return "failed"

        def do_place(slot: int, r: int, c: int, target_s: int) -> bool:
            nonlocal consec_rejects, floatie_rejects, last_reject_ocr
            if not can_try(r, c):
                return False
            if pool and target_s == 1:
                fstate = ensure_floatie(r, c)
                if fstate == "placed":
                    return True  # 已执行铺泳圈动作，立即结束本帧刷新冷却状态
                if fstate != "ready":
                    return False
            ok, after = place_card(slot, r, c)
            if ok:
                consec_rejects = 0
                uname = slot_to_unit.get(slot, f"s{slot}")
                unit_placements[uname] = unit_placements.get(uname, 0) + 1
                ahsv = cv2.cvtColor(after.bgr, cv2.COLOR_BGR2HSV)
                live_s = cell_stars(ahsv, r, c)
                # 从底栏放卡最多合到 2 星，绝不因单帧噪声直接写成假 3 星。
                actual_s = min(2, max(min(2, target_s), min(2, live_s)))
                board[(r, c)] = (slot, actual_s)
                empty_streak[(r, c)] = 0
                star3_streak[(r, c)] = 0
                return True

            # 泳池拒放时检查 OCR 负反馈：若提示「需要先放置泳圈」，立即标记重铺并结束本帧刷新，不计入假引导拒放计数。
            if pool and target_s == 1 and now - last_reject_ocr >= 1.5:
                last_reject_ocr = now
                rej_text = joined_text(ocr_frame(after))
                if "需要先放置泳圈" in rej_text or "先放置泳圈" in rej_text:
                    floatie_needed.add((r, c))
                    floatie_placed_at.pop((r, c), None)
                    floatie_rejects += 1
                    fail_until.pop((r, c), None)
                    return True

            consec_rejects += 1
            fail_until[(r, c)] = now + 6.0
            ahsv = cv2.cvtColor(after.bgr, cv2.COLOR_BGR2HSV)
            d = cell_dark(ahsv, r, c)
            st = cell_stars(ahsv, r, c)
            if 1 <= st <= 3:
                cur_entry = board.get((r, c))
                # 仅以实时星标校准 1~2 星，避免单次拖偏把 1 星误标成 3 星导致锁死。
                if cur_entry is None or cur_entry[0] == slot:
                    capped_s = st if (cur_entry is not None and cur_entry[1] >= 3) else min(2, st)
                    board[(r, c)] = (slot, capped_s)
            elif d > 0.08 and (r, c) not in board:
                board[(r, c)] = (slot, 1)
            if consec_rejects >= 4:
                if _handle_in_battle_guide(after, slots, echo=echo):
                    consec_rejects = 0
                    fail_until.clear()
                    return True
                consec_rejects = 0
            return False

        # 1. 4 星召唤（零费用，仅在已解锁 4★ 章节/无尽/Boss/教学时执行）：允许同行或跨行合并一对 3 星搭档。
        merged = False
        if four_star_enabled:
            for sa, ca, sb, cb in recipes:
                a_rows = [r for r in row_order if board.get((r, ca)) == (sa, 3) and can_try(r, ca)]
                b_rows = [r for r in row_order if board.get((r, cb)) == (sb, 3) and can_try(r, cb)]
                if not a_rows or not b_rows:
                    continue
                ra = a_rows[0]
                rb = ra if ra in b_rows else b_rows[0]
                sa_st = cell_stars(hsv, ra, ca)
                sb_st = cell_stars(hsv, rb, cb)
                if sa_st < 3 or sb_st < 3:
                    # 二次采样防单帧弹道/粒子遮挡星标
                    sleep_work(0.15)
                    hsv2 = cv2.cvtColor(wait_for_frame(15.0).bgr, cv2.COLOR_BGR2HSV)
                    sa_st = max(sa_st, cell_stars(hsv2, ra, ca))
                    sb_st = max(sb_st, cell_stars(hsv2, rb, cb))
                if sa_st < 3 or sb_st < 3:
                    if 1 <= sa_st <= 2:
                        board[(ra, ca)] = (sa, sa_st)
                        star3_streak[(ra, ca)] = 0
                    if 1 <= sb_st <= 2:
                        board[(rb, cb)] = (sb, sb_st)
                        star3_streak[(rb, cb)] = 0
                    fail_until[(ra, ca)] = now + 5.0
                    fail_until[(rb, cb)] = now + 5.0
                    continue
                sx, sy = cell_xy(rb, cb)
                dx, dy = cell_xy(ra, ca)
                drag_xy(frame, sx, sy - 16, dx, dy - 16, duration=0.30, end_pause=0.08)
                sleep_work(2.1)
                cur = wait_for_frame(20.0)
                if has_gold_4star_card(cur.bgr):
                    drag_xy(cur, 960, 915, dx, dy, duration=0.30, end_pause=0.06)
                    sleep_work(0.35)
                    board[(ra, ca)] = (99, 4)
                    board.pop((rb, cb), None)
                    star3_streak.pop((ra, ca), None)
                    star3_streak.pop((rb, cb), None)
                    four_star_fails.pop((ra, ca, rb, cb), None)
                    summons_4star += 1
                    phase_summons_4star += 1
                    log(f"召唤 4 星邦布成功（本局累计 {summons_4star} 次）")
                    merged = True
                    break
                log(f"4 星合体未弹出金卡 ({rb},{cb})->({ra},{ca})")
                # 多帧重采样校验并降级假 3 星，恢复第 1 列造真 3 星的能力。
                samples_a = [cell_stars(cv2.cvtColor(cur.bgr, cv2.COLOR_BGR2HSV), ra, ca)]
                samples_b = [cell_stars(cv2.cvtColor(cur.bgr, cv2.COLOR_BGR2HSV), rb, cb)]
                for _ in range(2):
                    sleep_work(0.15)
                    shsv = cv2.cvtColor(wait_for_frame(15.0).bgr, cv2.COLOR_BGR2HSV)
                    samples_a.append(cell_stars(shsv, ra, ca))
                    samples_b.append(cell_stars(shsv, rb, cb))
                pair_key = (ra, ca, rb, cb)
                four_star_fails[pair_key] = four_star_fails.get(pair_key, 0) + 1
                med_a = sorted(samples_a)[1]
                med_b = sorted(samples_b)[1]
                downgraded = False
                if min(samples_a) < 3:
                    board[(ra, ca)] = (sa, max(1, min(2, med_a if med_a > 0 else min(samples_a))))
                    star3_streak[(ra, ca)] = 0
                    downgraded = True
                if min(samples_b) < 3:
                    board[(rb, cb)] = (sb, max(1, min(2, med_b if med_b > 0 else min(samples_b))))
                    star3_streak[(rb, cb)] = 0
                    downgraded = True
                if not downgraded and four_star_fails[pair_key] >= 2:
                    board[(ra, ca)] = (sa, 2)
                    board[(rb, cb)] = (sb, 2)
                    star3_streak[(ra, ca)] = 0
                    star3_streak[(rb, cb)] = 0
                fail_until[(ra, ca)] = now + 12.0
                fail_until[(rb, cb)] = now + 12.0
        if merged:
            continue

        # 2. 3 星合成（零费用）：把第 1 列安全中转格的 2 星拖到对应主列 2 星上（允许跨行合并）。
        merge_targets = [(plug_slot, 0)] if plug_slot >= 0 else []
        merge_targets.extend((sidx, col) for sidx, col in slot_to_col.items())
        for slot_id, col in merge_targets:
            stage_rows = [r for r in range(NUM_ROWS) if board.get((r, 1)) == (slot_id, 2) and can_try(r, 1)]
            dst_rows = [r for r in row_order if board.get((r, col)) == (slot_id, 2) and can_try(r, col)]
            if not stage_rows or not dst_rows:
                continue
            rs = stage_rows[0]
            rd = rs if rs in dst_rows else dst_rows[0]
            s_st = cell_stars(hsv, rs, 1)
            d_st = cell_stars(hsv, rd, col)
            if s_st < 2 or d_st < 2:
                if 1 <= s_st < 2:
                    board[(rs, 1)] = (slot_id, s_st)
                if 1 <= d_st < 2:
                    board[(rd, col)] = (slot_id, d_st)
                if s_st == 0 and cell_dark(hsv, rs, 1) < 0.06:
                    board.pop((rs, 1), None)
                fail_until[(rs, 1)] = now + 4.0
                fail_until[(rd, col)] = now + 4.0
                continue
            sx, sy = cell_xy(rs, 1)
            dx, dy = cell_xy(rd, col)
            drag_xy(frame, sx, sy - 16, dx, dy - 16, duration=0.30, end_pause=0.08)
            sleep_work(0.28)
            after = wait_for_frame(20.0)
            ahsv = cv2.cvtColor(after.bgr, cv2.COLOR_BGR2HSV)
            if cell_dark(ahsv, rs, 1) < 0.06 and cell_stars(ahsv, rs, 1) == 0:
                board[(rd, col)] = (slot_id, 3)
                board.pop((rs, 1), None)
                star3_streak[(rd, col)] = 3
                log(f"合成 3 星 slot{slot_id}: ({rs},1)->({rd},{col})")
            else:
                log(f"合成 3 星未生效 slot{slot_id}: ({rs},1)->({rd},{col}) dst_s={cell_stars(ahsv, rd, col)}")
                # 合并未生效时不凭单帧视觉噪声把目标格判成假 3 星。
                fail_until[(rs, 1)] = now + 6.0
                fail_until[(rd, col)] = now + 6.0
            merged = True
            break
        if merged:
            continue

        # 清理接续对局时遗留在第 1 列的 2 星中转单位（尝试拖向同行各 2 星主列免费合 3 星）。
        if orphan_stage:
            for rs, ost in list(orphan_stage.items()):
                if cell_dark(hsv, rs, 1) < 0.06:
                    orphan_stage.pop(rs, None)
                    continue
                if ost == 2 and can_try(rs, 1):
                    for col in (2, 3, 4, 5):
                        sid = col_to_slot.get(col, -1)
                        if sid >= 0 and board.get((rs, col)) == (sid, 2):
                            sx, sy = cell_xy(rs, 1)
                            dx, dy = cell_xy(rs, col)
                            drag_xy(frame, sx, sy - 16, dx, dy - 16, duration=0.30, end_pause=0.08)
                            sleep_work(0.28)
                            after = wait_for_frame(20.0)
                            ahsv = cv2.cvtColor(after.bgr, cv2.COLOR_BGR2HSV)
                            if cell_dark(ahsv, rs, 1) < 0.06 and cell_stars(ahsv, rs, 1) == 0:
                                board[(rs, col)] = (sid, 3)
                                star3_streak[(rs, col)] = 3
                                orphan_stage.pop(rs, None)
                                log(f"清理遗留中转合 3 星 slot{sid}: ({rs},1)->({rs},{col})")
                                merged = True
                                break
                    if not merged:
                        fail_until[(rs, 1)] = now + 10.0
                    break
            if merged:
                continue

        # 3. 战术邦布：20 费鲨牙布支持早期有威胁解场；高费战术卡保护第 2/3 列核心输出与 Boss 4★ 经济；
        # 纸袋布按近战高伤投放到前排敌群格（col 4~6，默认 col 5），绝不投到我方后排 col 2。
        plug0 = sum(1 for r in range(NUM_ROWS) if plug_slot >= 0 and star_of(r, 0, plug_slot) >= 1)
        dps_col2_slot = col_to_slot.get(2, -1)
        dps_col3_slot = col_to_slot.get(3, -1)
        dps2 = sum(1 for r in range(NUM_ROWS) if dps_col2_slot >= 0 and star_of(r, 2, dps_col2_slot) >= 1)
        dps3 = sum(1 for r in range(NUM_ROWS) if dps_col3_slot >= 0 and star_of(r, 3, dps_col3_slot) >= 1)
        dps2_2star = sum(1 for r in range(NUM_ROWS) if dps_col2_slot >= 0 and star_of(r, 2, dps_col2_slot) >= 2)
        dps3_2star = sum(1 for r in range(NUM_ROWS) if dps_col3_slot >= 0 and star_of(r, 3, dps_col3_slot) >= 2)
        col2_cost = COMBAT_COST.get(slot_to_unit.get(dps_col2_slot, ""), 80)
        need_col2_save = (
            dps_col2_slot >= 0
            and plug0 >= 3
            and any(star_of(r, 2, dps_col2_slot) == 0 and can_try(r, 2) for r in range(NUM_ROWS))
            and card_waiting_power(frame.bgr, dps_col2_slot)
        )
        need_col3_save = (
            dps_col3_slot >= 0
            and slot_to_role.get(dps_col3_slot) == "dps"
            and plug0 >= 3
            and any(star_of(r, 3, dps_col3_slot) == 0 and can_try(r, 3) for r in range(NUM_ROWS))
            and card_waiting_power(frame.bgr, dps_col3_slot)
        )
        need_core_t2_save = (
            plug0 >= 4
            and any(
                col_to_slot.get(col, -1) >= 0
                and slot_to_role.get(col_to_slot[col]) == "dps"
                and card_waiting_power(frame.bgr, col_to_slot[col])
                and any(star_of(r, col, col_to_slot[col]) < 2 and can_try(r, col) for r in range(NUM_ROWS))
                for col in (2, 3)
            )
        )
        tactical_fired = False
        if tacticals:
            for tslot in tacticals:
                if not tactical_ready(frame.bgr, tslot.index):
                    continue
                if _should_fire_tactical(
                    tslot,
                    plug0=plug0,
                    dps2=dps2,
                    dps3=dps3,
                    has_col3=(dps_col3_slot >= 0),
                    need_col2_save=need_col2_save,
                    need_col3_save=need_col3_save,
                    boss_active=boss_active,
                    has_recipes=(four_star_enabled and bool(recipes)),
                    summons_4star=phase_summons_4star,
                    top_threat=threats[row_order[0]],
                    since_last=(now - last_tactical),
                    dps2_2star=dps2_2star,
                    dps3_2star=dps3_2star,
                    need_core_t2_save=need_core_t2_save,
                ):
                    tr_row = row_order[0]
                    tcol = _tactical_target_col(frame.bgr, hsv, tr_row, tslot, boss_active=boss_active)
                    tx, ty = tactical_xy(tslot.index)
                    dx, dy = cell_xy(tr_row, tcol)
                    drag_xy(frame, tx, ty, dx, dy, duration=0.22, end_pause=0.05)
                    last_tactical = now
                    tkey = f"{tslot.unit if tslot.unit != 'unknown' else tslot.kind}@c{tcol}"
                    tactical_counts[tkey] = tactical_counts.get(tkey, 0) + 1
                    sleep_work(0.18)
                    tactical_fired = True
                    break
        if tactical_fired:
            continue

        def try_tier(slot: int, col: int, target_star: int, rows: list[int]) -> bool:
            if slot < 0 or not ready.get(slot, False):
                return False
            for r in rows:
                s_cur = star_of(r, col, slot)
                if s_cur < target_star and can_try(r, col):
                    return do_place(slot, r, col, s_cur + 1)
            return False

        center_rows = [2, 1, 3, 0, 4]

        # Tier 0：先铺 3 个插头布保证电力循环。
        if plug_slot >= 0 and plug0 < 3:
            if try_tier(plug_slot, 0, 1, center_rows):
                continue

        # Tier 1A：有威胁分路优先补第 2 列核心输出，再补第 3 列重火力（如 120 费格列佛 / 100 费果核布）。
        # 绝不让 80 费纸壳布/咔嚓仔抢电饿死 100/120 费主力；仅当无输出分路已遭高危逼近（threat>=0.08）且高费主力缺电时才先垫 1 只阻挡坦克。
        threat_rows = [r for r in row_order if threats[r] > 0.005]
        tank_cols = [c for c in (5, 4, 3) if c in col_to_slot and slot_to_role.get(col_to_slot[c]) == "tank"]
        if dps_col2_slot >= 0 and threat_rows:
            if try_tier(dps_col2_slot, 2, 1, threat_rows):
                continue
            undefended_c2 = [r for r in threat_rows if star_of(r, 2, dps_col2_slot) == 0 and can_try(r, 2)]
            if undefended_c2 and card_waiting_power(frame.bgr, dps_col2_slot):
                if col2_cost > 60:
                    critical_rows = [r for r in undefended_c2 if threats[r] >= 0.08]
                    if critical_rows:
                        emergency_placed = False
                        for tc in tank_cols:
                            if try_tier(col_to_slot[tc], tc, 1, critical_rows):
                                emergency_placed = True
                                break
                        if emergency_placed:
                            continue
                sleep_work(0.10)
                continue
            # 所有威胁路已部署第 2 列（或第 2 列正在冷却）时，优先在威胁路补第 3 列重火力输出并保护其攒电。
            if dps_col3_slot >= 0:
                if try_tier(dps_col3_slot, 3, 1, threat_rows):
                    continue
                if (
                    slot_to_role.get(dps_col3_slot) == "dps"
                    and any(star_of(r, 3, dps_col3_slot) == 0 and can_try(r, 3) for r in threat_rows)
                    and card_waiting_power(frame.bgr, dps_col3_slot)
                ):
                    sleep_work(0.10)
                    continue
            # 第 2/3 列均已建好或正处于冷却（并非缺电）时，高危威胁路可顺手垫前排阻挡。
            high_threats = [r for r in threat_rows if threats[r] >= 0.05]
            if high_threats:
                urgent_placed = False
                for tc in tank_cols:
                    if try_tier(col_to_slot[tc], tc, 1, high_threats):
                        urgent_placed = True
                        break
                if urgent_placed:
                    continue

        # Tier 1B：铺满第 0 列插头布与第 2 列 5 路核心输出（5 路齐全，不留边路漏洞）。
        boss_rush_4star = boss_active and four_star_enabled and bool(recipes) and phase_summons_4star < 2

        if plug_slot >= 0 and try_tier(plug_slot, 0, 1, center_rows):
            continue
        if dps_col2_slot >= 0 and try_tier(dps_col2_slot, 2, 1, row_order):
            continue
        if need_col2_save:
            sleep_work(0.10)
            continue

        # Tier 1C：先铺满第 3 列重火力（如 120 费格列佛 / 100 费果核布）并严格护电，绝不被 80 费辅助/坦克截胡。
        if dps_col3_slot >= 0 and try_tier(dps_col3_slot, 3, 1, row_order):
            continue
        if need_col3_save:
            sleep_work(0.10)
            continue

        # 第 1 列中转升 3 星辅助函数（允许借用任意空闲第 1 列格，并按搭档 3★ 数量均衡补齐，避免单边溢出）。
        def _stage_on_col1(slot_id: int, col: int) -> bool:
            if col == 0 or not ready.get(slot_id, False):
                return False
            if not any(board.get((r, col)) == (slot_id, 2) for r in range(NUM_ROWS)):
                return False
            # 优先升已有 1 星同种中转卡，其次占空闲第 1 列格。
            for r1 in range(NUM_ROWS):
                if board.get((r1, 1)) == (slot_id, 1) and can_try(r1, 1):
                    return do_place(slot_id, r1, 1, 2)
            for r1 in row_order:
                if board.get((r1, 1)) is None and can_try(r1, 1):
                    return do_place(slot_id, r1, 1, 1)
            return False

        def _stage_recipe_balanced(sa: int, ca: int, sb: int, cb: int) -> str:
            """均衡中转一对 4★ 搭档：优先补 3★ 较少的一侧；返回 'placed' | 'wait' | 'none'。"""
            a3 = sum(1 for r in range(NUM_ROWS) if board.get((r, ca)) == (sa, 3))
            b3 = sum(1 for r in range(NUM_ROWS) if board.get((r, cb)) == (sb, 3))
            ordered = sorted(((a3, sa, ca), (b3, sb, cb)), key=lambda it: (it[0], it[2]))
            for cnt3, sid, col in ordered:
                if col == 0:
                    continue
                if _stage_on_col1(sid, col):
                    return "placed"
                # 另一侧已有 3★、本侧还缺 3★ 且已有 2★ 底座但缺电时，短暂攒电合出对称 3★，不浪费电去叠多余单边 3★。
                other3 = b3 if sid == sa else a3
                if (
                    cnt3 == 0
                    and (other3 > 0 or boss_rush_4star)
                    and any(board.get((r, col)) == (sid, 2) for r in range(NUM_ROWS))
                    and card_waiting_power(frame.bgr, sid)
                ):
                    return "wait"
            return "none"

        # Boss 速 4★ 快车道（如 3-4 巨大化·鲨牙布）：不再苦等 5 路全部升 2★（会被 Boss 水浪反复打断重置）！
        # 只要 3 只插头布升 2★ 提速产电 + 至少 2 只治疗保活 + 搭档各有一只 2★ 底座，立刻在 col 1 速出 2 只 4★ 核心！
        if boss_rush_4star:
            plug2 = sum(1 for r in range(NUM_ROWS) if plug_slot >= 0 and star_of(r, 0, plug_slot) >= 2)
            if plug_slot >= 0 and plug2 < 3 and try_tier(plug_slot, 0, 2, center_rows):
                continue
            heal_col = next(
                (c for c in (4, 5) if c in col_to_slot and slot_to_role.get(col_to_slot[c]) == "heal"),
                -1,
            )
            if heal_col >= 0:
                h_slot = col_to_slot[heal_col]
                h_cnt = sum(1 for r in range(NUM_ROWS) if star_of(r, heal_col, h_slot) >= 1)
                if h_cnt < 2 and try_tier(h_slot, heal_col, 1, [2, 3, 1, 0, 4]):
                    continue
            primary_recipe = next(((sa, ca, sb, cb) for sa, ca, sb, cb in recipes if ca != 0 and cb != 0), None)
            if primary_recipe is not None:
                sa, ca, sb, cb = primary_recipe
                a_has_2plus = any(board.get((r, ca)) in ((sa, 2), (sa, 3)) for r in range(NUM_ROWS))
                b_has_2plus = any(board.get((r, cb)) in ((sb, 2), (sb, 3)) for r in range(NUM_ROWS))
                if not a_has_2plus:
                    if try_tier(sa, ca, 2, row_order):
                        continue
                    if card_waiting_power(frame.bgr, sa):
                        sleep_work(0.10)
                        continue
                elif not b_has_2plus:
                    if try_tier(sb, cb, 2, row_order):
                        continue
                    if card_waiting_power(frame.bgr, sb):
                        sleep_work(0.10)
                        continue
                else:
                    r_act = _stage_recipe_balanced(sa, ca, sb, cb)
                    if r_act == "placed":
                        continue
                    if r_act == "wait":
                        sleep_work(0.10)
                        continue

        # 非 Boss 速 4★ 模式下，先将插头布升 2★ 提速产电，或铺第 4 列纯输出（如第 3 章的格列佛），再补辅助/阻挡列。
        if not boss_rush_4star:
            s_col4 = col_to_slot.get(4, -1)
            if s_col4 >= 0 and slot_to_role.get(s_col4) == "dps":
                if try_tier(s_col4, 4, 1, row_order):
                    continue
                if (
                    any(star_of(r, 4, s_col4) == 0 and can_try(r, 4) for r in range(NUM_ROWS))
                    and card_waiting_power(frame.bgr, s_col4)
                ):
                    sleep_work(0.10)
                    continue
            if plug_slot >= 0 and try_tier(plug_slot, 0, 2, center_rows):
                continue
            placed_support = False
            for col in (5, 4):
                s_col = col_to_slot.get(col, -1)
                if s_col >= 0 and try_tier(s_col, col, 1, row_order):
                    placed_support = True
                    break
            if placed_support:
                continue

        # Tier 2：核心列（插头布 + 主输出列 2/3）先升至 2 星；核心输出缺电时优先攒电升 2 星，不被次要列截胡。
        if plug_slot >= 0 and not boss_rush_4star and try_tier(plug_slot, 0, 2, center_rows):
            continue
        placed_t2 = False
        for col in (2, 3):
            s_col = col_to_slot.get(col, -1)
            if s_col >= 0 and try_tier(s_col, col, 2, row_order):
                placed_t2 = True
                break
        if placed_t2:
            continue
        need_core_t2_power = (
            plug0 >= 4
            and any(
                col_to_slot.get(col, -1) >= 0
                and slot_to_role.get(col_to_slot[col]) == "dps"
                and card_waiting_power(frame.bgr, col_to_slot[col])
                and any(star_of(r, col, col_to_slot[col]) < 2 and can_try(r, col) for r in range(NUM_ROWS))
                for col in (2, 3)
            )
        )
        if need_core_t2_power:
            sleep_work(0.10)
            continue
        if not (prioritize_4star or boss_active):
            for col in (4, 5):
                s_col = col_to_slot.get(col, -1)
                if s_col >= 0 and try_tier(s_col, col, 2, row_order):
                    placed_t2 = True
                    break
            if placed_t2:
                continue

        # Tier 3：在第 1 列任意空闲中转格叠 2 星 -> 合成 3 星 -> 触发 4 星召唤！
        staged = False
        waiting_recipe = False
        if four_star_enabled:
            for sa, ca, sb, cb in recipes:
                r_act = _stage_recipe_balanced(sa, ca, sb, cb)
                if r_act == "placed":
                    staged = True
                    break
                if r_act == "wait":
                    waiting_recipe = True
                    break
        if waiting_recipe:
            sleep_work(0.10)
            continue

        if not staged and boss_rush_4star and any(
            card_waiting_power(frame.bgr, col_to_slot[c]) for c in (2, 3) if c in col_to_slot
        ):
            sleep_work(0.10)
            continue

        if not staged and (prioritize_4star or boss_active):
            for col in (4, 5):
                s_col = col_to_slot.get(col, -1)
                if s_col >= 0 and try_tier(s_col, col, 1 if boss_rush_4star else 2, row_order):
                    staged = True
                    break

        if not staged:
            for col in (2, 3, 4, 5):
                if _stage_on_col1(col_to_slot.get(col, -1), col):
                    staged = True
                    break
        if staged:
            continue

        # 若需要继续刷 4 星但第 2/3 列已摆满，也允许对尚为 2 星的插头布做第 1 列中转升 3 星。
        if prioritize_4star:
            sleep_work(0.08)
        else:
            sleep_work(0.12)

    return _make_outcome("timeout")


def settle_endless_run(*, echo: Callable[[str], None] | None = None) -> bool:
    """在无尽模式波次备战界面点击左上角返回 -> 放弃并结算 -> 退出关卡，返回深潜探索。"""
    log = echo or (lambda _m: None)
    for _ in range(15):
        frame = wait_for_frame(20.0)
        lines = ocr_frame(frame)
        text = joined_text(lines)

        if "深潜探索" in text:
            return True
        settle_btn = find_line(lines, "放弃并结算", exact=True, y_range=(580, 780))
        if settle_btn is not None:
            click_xy(frame, settle_btn.cx, settle_btn.cy)
            log("无尽模式：选择「放弃并结算」")
            sleep_work(1.8)
            continue
        exit_btn = find_line(lines, "退出关卡", "点击空白处关闭", "关闭")
        if exit_btn is not None:
            click_xy(frame, exit_btn.cx, exit_btn.cy)
            sleep_work(1.4)
            continue
        if "选择作战邦布" in text or "开始战斗" in text or "波次" in text:
            click_xy(frame, 82, 73)  # 左上角返回按钮
            sleep_work(1.0)
            continue
        sleep_work(0.6)
    return False
