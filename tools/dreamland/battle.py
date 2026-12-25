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
    COMBAT_PICKER,
    FOUR_STAR_RECIPES,
    NUM_ROWS,
    TACTICAL_PICKER,
    DockSlot,
    TacticalSlot,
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
    has_battle_dialogue_bubble,
    has_boss_hp_bar,
    has_gold_4star_card,
    has_tutorial_modal,
    in_battle,
    is_speed_2x,
    lane_threats,
    picker_available,
    picker_has_thumbs_up,
    picker_selected,
    tactical_ready,
    tactical_xy,
)

# 推荐 4 星组合顺序：优先低费强输出（左轮布）+ 穿甲护盾坦克（骑士布）+ 控场治疗（墨丘利）+ 闪避激光（比克布利克）。
PREFERRED_COMBAT_PAIRS: tuple[tuple[str, ...], ...] = (
    ("dartboo", "avocaboo"),
    ("gulliver", "paperboo"),
    ("snap", "afans"),
    ("booressure",),
)
FALLBACK_COMBAT_ORDER: tuple[str, ...] = (
    "dartboo",
    "avocaboo",
    "gulliver",
    "paperboo",
    "snap",
    "afans",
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
    echo: Callable[[str], None] | None = None,
) -> tuple[list[str], list[str]]:
    """在「选择作战邦布 / 选择战术邦布」界面自动勾选最佳 4 星搭档组合并点击开始战斗。

    遵守关卡预锁定的「教学 / 剧情」卡与禁用（⊘）卡，不误取消已选卡片。
    """
    log = echo or (lambda _m: None)
    cur = frame

    avail_combat = [u for u, (px, py) in COMBAT_PICKER.items() if picker_available(cur.bgr, px, py)]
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

    # 3. 检测高亮引导框与棋盘圆环（点击查看能力 / 双格升星合体 / 单格拖放）。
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

    if len(boxes) >= 2:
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
    if has_battle_dialogue_bubble(frame.bgr):
        click_xy(frame, 960, 540)
        log(f"点击局内角色气泡：{text[:40]}")
        sleep_work(0.7)
        return True
    if "无法放置在当前位置" not in text and any(
        k in text for k in ("拖动", "升星", "召唤", "尝试", "继续", "点击", "鲨牙布", "泳圈", "邦布")
    ):
        click_xy(frame, 960, 220)
        log(f"点击引导气泡：{text[:40]}")
        sleep_work(0.7)
        return True

    return False


def _try_boss_finisher(
    frame: Frame,
    tacticals: list[TacticalSlot],
    *,
    echo: Callable[[str], None] | None = None,
) -> bool:
    """检测并触发 3-4 黄金魔神号「拖动鲨牙布给邦王博士最后一击吧！」终结技。"""
    finisher = next((t for t in tacticals if t.finisher), None)
    if finisher is None:
        return False
    hsv = cv2.cvtColor(frame.bgr, cv2.COLOR_BGR2HSV)
    bx, by = detect_boss_pos(hsv)
    tx, ty = tactical_xy(finisher.index)
    drag_xy(frame, tx, ty, bx, by, duration=0.35, end_pause=0.08)
    if echo:
        echo(f"触发 Boss 终结技：拖动战术卡 {finisher.index} -> ({bx},{by})")
    sleep_work(1.2)
    return True


def run_battle(
    *,
    max_seconds: float = 360.0,
    endless: bool = False,
    prioritize_4star: bool = False,
    carried_board: dict[tuple[int, int], tuple[int, int]] | None = None,
    echo: Callable[[str], None] | None = None,
) -> BattleOutcome:
    """从备战选人或战斗中接管一局战斗，直到结算、下一波次（无尽模式）或剧情中断。"""
    log = echo or (lambda _m: None)
    started = work_clock()

    # 一、备战阶段：处理开场剧情/气泡、教学弹窗、自动选人并点「开始战斗」。
    picked_combat: list[str] | None = None
    prep_steps = 0
    while prep_steps < 30:
        prep_steps += 1
        frame = wait_for_frame(30.0)
        if in_battle(frame.bgr) or has_gold_4star_card(frame.bgr):
            break
        lines = ocr_frame(frame)
        text = joined_text(lines)

        if "重新挑战" in text or "挑战失败" in text:
            click_xy(frame, 1140, 842)
            sleep_work(2.2)
            continue
        if "选择作战邦布" in text:
            picked_combat, _ = pick_loadout(frame, prefer_thumbs_up=not endless, echo=echo)
            continue
        if find_line(lines, "开始战斗", exact=True) is not None:
            click_xy(frame, 1815, 759)
            sleep_work(2.0)
            continue
        if "开始深潜" in text:
            click_xy(frame, 1610, 986)
            sleep_work(2.2)
            continue
        if handle_modal_or_banner(frame, lines, echo=echo) == "dismissed":
            continue
        if detect_cyan_guide_cells(frame.bgr):
            if _handle_in_battle_guide(frame, [], echo=echo):
                continue
        # 战前完整剧情对话/过场交由 skip_story 统一处理（关闭「跳过剧情」时静默等待，不误点跳过）。
        if is_story_dialogue_active():
            story_state = skip_story(max_seconds=90.0, echo=echo)
            if story_state == "battle":
                break
            if story_state in ("epilogue_walk", "sms"):
                return BattleOutcome(status=story_state, elapsed=round(work_clock() - started, 1))
            prep_steps = max(0, prep_steps - 1)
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

    if not in_battle(frame.bgr):
        lines = ocr_frame(frame)
        return BattleOutcome(status="event", elapsed=round(work_clock() - started, 1))

    # 开启二倍速（橙色 = 已开启，白色 = 1x）。
    if not is_speed_2x(frame.bgr):
        click_xy(frame, 1854, 73)
        sleep_work(0.25)
        frame = wait_for_frame(20.0)

    slots = classify_combat_dock(frame.bgr)
    # 仅在教学暗幕/高光导致视觉识别漏认或重认（集合不一致）时，用编队结果回退修正，避免覆盖无尽续波的真实卡槽顺序。
    if picked_combat:
        prefix = ["floatie", "plugboo"] if (slots and slots[0].unit == "floatie") else ["plugboo"]
        expected = tuple(prefix + list(picked_combat))
        if len(slots) == len(expected) and {s.unit for s in slots} != set(expected):
            slots = classify_combat_dock(frame.bgr, known_units=expected)
    float_slot, plug_slot, slot_to_col, recipes = _build_layout(slots)
    pool = float_slot >= 0
    col_to_slot = {col: idx for idx, col in slot_to_col.items()}
    if plug_slot >= 0:
        col_to_slot[0] = plug_slot

    log(
        f"进入战斗（{'泳池' if pool else '陆地'}），识别卡槽："
        + ", ".join(f"{s.index}:{s.unit}" for s in slots)
    )

    # 扫描开场已有单位（含 3-2 教学赠送单位 & 无尽模式第 2/3+ 波继承的阵容）。
    init_hsv = cv2.cvtColor(frame.bgr, cv2.COLOR_BGR2HSV)
    baseline_threats = [0.0] * NUM_ROWS if pool else [min(0.03, x) for x in lane_threats(frame.bgr, init_hsv)]
    board: dict[tuple[int, int], tuple[int, int]] = dict(carried_board) if (endless and carried_board) else {}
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
                sid, cur_s = board[(r, c)]
                if sid != 99 and 1 <= st <= 3:
                    board[(r, c)] = (sid, max(cur_s, st))
                continue
            if c == 1:
                if 1 <= st <= 2:
                    orphan_stage[r] = st
                continue
            if endless and c in col_to_slot:
                board[(r, c)] = (col_to_slot[c], st if st >= 1 else 4)
            elif c in col_to_slot and st >= 1:
                board[(r, c)] = (col_to_slot[c], st)
            else:
                board[(r, c)] = (99, 4)

    empty_streak: dict[tuple[int, int], int] = {}
    fail_until: dict[tuple[int, int], float] = {}
    consec_rejects = 0
    non_battle_streak = 0
    last_tactical = 0.0
    last_boss_ocr = 0.0
    last_speed_check = work_clock()
    summons_4star = 0
    last_motion_time = work_clock()
    last_board_thumb: np.ndarray | None = None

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
                log(f"放置 4 星召唤邦布 -> {target_cell}（本局累计 {summons_4star} 次）")
                sleep_work(0.65)
                non_battle_streak = 0
                continue
            non_battle_streak += 1
            if non_battle_streak >= 4:
                lines = ocr_frame(frame)
                text = joined_text(lines)
                res = handle_modal_or_banner(frame, lines, echo=echo)
                if res == "dismissed":
                    non_battle_streak = 0
                    continue
                if res == "briefing":
                    wave = parse_endless_wave(lines)
                    return BattleOutcome(
                        status="wave_briefing",
                        elapsed=round(now - started, 1),
                        summons_4star=summons_4star,
                        endless_wave=wave,
                        board=dict(board),
                    )
                if res in ("victory", "defeat"):
                    return BattleOutcome(
                        status=res,
                        elapsed=round(now - started, 1),
                        summons_4star=summons_4star,
                    )
                # 局内暗幕拖放/点击教学会压暗右上角二倍速按钮导致 in_battle 暂时为 False，先按局内引导处理。
                if _handle_in_battle_guide(frame, slots, echo=echo):
                    non_battle_streak = 0
                    continue
                # 战斗途中触发剧情转场（如 3-4 巨大化·鲨牙布半血过场 -> 二阶段落地 2 星）。
                story_state = skip_story(max_seconds=60.0, echo=echo)
                if story_state == "battle":
                    log("剧情过场结束，无缝接回战斗（同步棋盘状态）")
                    board.clear()
                    empty_streak.clear()
                    fail_until.clear()
                    consec_rejects = 0
                    non_battle_streak = 0
                    continue
                if story_state in ("epilogue_walk", "sms"):
                    return BattleOutcome(
                        status=story_state,
                        elapsed=round(now - started, 1),
                        summons_4star=summons_4star,
                    )
                # 过场后再次检查是否落地到结算或波次选人。
                after_lines = ocr_frame(wait_for_frame(20.0))
                after_res = handle_modal_or_banner(wait_for_frame(20.0), after_lines, echo=echo)
                if after_res == "briefing":
                    return BattleOutcome(
                        status="wave_briefing",
                        elapsed=round(now - started, 1),
                        summons_4star=summons_4star,
                        endless_wave=parse_endless_wave(after_lines),
                        board=dict(board),
                    )
                return BattleOutcome(
                    status=after_res if after_res in ("victory", "defeat") else "story",
                    elapsed=round(now - started, 1),
                    summons_4star=summons_4star,
                )
            sleep_work(0.32)
            continue
        non_battle_streak = 0

        # 定期复核二倍速（部分关卡开场教学弹窗刚关掉时会吞掉首次加速点击）。
        if now - last_speed_check >= 15.0:
            last_speed_check = now
            if not is_speed_2x(frame.bgr):
                click_xy(frame, 1854, 73)
                sleep_work(0.2)
                continue

        # 刚召唤出的 4 星金边卡立即放置（4 星无需泳圈）。
        if has_gold_4star_card(frame.bgr):
            tx, ty = cell_xy(2, 2)
            drag_xy(frame, 960, 915, tx, ty, duration=0.30, end_pause=0.06)
            board[(2, 2)] = (99, 4)
            summons_4star += 1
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

        # 检测 Boss 战 0 费终结技（如 3-4 拖动鲨牙布给邦王博士最后一击，仅 Boss 血条存在时触发以免误触 2-1 教学蓝框）。
        tacticals = classify_tactical_dock(frame.bgr)
        if has_boss_hp_bar(frame.bgr) and _try_boss_finisher(frame, tacticals, echo=echo):
            continue
        if has_boss_hp_bar(frame.bgr) and now - last_boss_ocr >= 6.0:
            last_boss_ocr = now
            boss_lines = ocr_frame(frame)
            boss_text = joined_text(boss_lines)
            if "拖动鲨牙布" in boss_text or "最后一击" in boss_text:
                hsv_now = cv2.cvtColor(frame.bgr, cv2.COLOR_BGR2HSV)
                bx, by = detect_boss_pos(hsv_now)
                for tidx in (1, 0):
                    tx, ty = tactical_xy(tidx)
                    drag_xy(frame, tx, ty, bx, by, duration=0.35, end_pause=0.08)
                    sleep_work(0.5)
                continue

        hsv = cv2.cvtColor(frame.bgr, cv2.COLOR_BGR2HSV)

        # 实时同步场上存活与星级（连续 5 帧全空才判阵亡，防止动画晃动误判）。
        for cell in list(board.keys()):
            d = cell_dark(hsv, *cell)
            st = cell_stars(hsv, *cell)
            if d < 0.04 and st == 0:
                empty_streak[cell] = empty_streak.get(cell, 0) + 1
                if empty_streak[cell] >= 5:
                    del board[cell]
                    empty_streak.pop(cell, None)
            else:
                empty_streak[cell] = 0
                slot_id, cur_s = board[cell]
                if slot_id != 99 and 1 <= st <= 3 and st > cur_s:
                    board[cell] = (slot_id, st)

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

        def ensure_floatie(r: int, c: int) -> bool:
            """泳池地图实时检测泳圈，没有则先铺泳圈并立即结束本帧刷新冷却。"""
            nonlocal consec_rejects
            if not pool:
                return True
            if cell_has_floatie(hsv, r, c):
                return True
            if ready.get(float_slot, False) and can_try(r, c):
                ok, after = place_card(float_slot, r, c)
                if ok:
                    consec_rejects = 0
                    ready[float_slot] = False
                    return False  # 下帧再放作战邦布，避免使用过期 ready 状态
                if cell_has_floatie(cv2.cvtColor(after.bgr, cv2.COLOR_BGR2HSV), r, c):
                    return True
                fail_until[(r, c)] = now + 5.0
            return False

        def do_place(slot: int, r: int, c: int, target_s: int) -> bool:
            nonlocal consec_rejects
            if not can_try(r, c):
                return False
            if pool and target_s == 1 and not ensure_floatie(r, c):
                return False
            ok, after = place_card(slot, r, c)
            if ok:
                consec_rejects = 0
                ahsv = cv2.cvtColor(after.bgr, cv2.COLOR_BGR2HSV)
                live_s = cell_stars(ahsv, r, c)
                actual_s = min(3, max(target_s, live_s))
                board[(r, c)] = (slot, actual_s)
                empty_streak[(r, c)] = 0
                return True
            consec_rejects += 1
            fail_until[(r, c)] = now + 6.0
            ahsv = cv2.cvtColor(after.bgr, cv2.COLOR_BGR2HSV)
            d = cell_dark(ahsv, r, c)
            st = cell_stars(ahsv, r, c)
            if 1 <= st <= 3:
                cur_entry = board.get((r, c))
                # 仅以实时星标校准星级，避免单次拖偏把 1 星误标成 2 星导致永远跳过升 2 星。
                if cur_entry is None or cur_entry[0] == slot:
                    board[(r, c)] = (slot, st)
            elif d > 0.08 and (r, c) not in board:
                board[(r, c)] = (slot, 1)
            if consec_rejects >= 4:
                if _handle_in_battle_guide(after, slots, echo=echo):
                    consec_rejects = 0
                    fail_until.clear()
                    return True
            return False

        # 1. 4 星召唤（零费用）：允许同行或跨行将任意一对 3 星搭档合并，将中央金卡拖回原位。
        merged = False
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
                if 1 <= sb_st <= 2:
                    board[(rb, cb)] = (sb, sb_st)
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
                summons_4star += 1
                log(f"召唤 4 星邦布成功（本局累计 {summons_4star} 次）")
                merged = True
                break
            log(f"4 星合体未弹出金卡 ({rb},{cb})->({ra},{ca})")
            chsv = cv2.cvtColor(cur.bgr, cv2.COLOR_BGR2HSV)
            cur_sa = cell_stars(chsv, ra, ca)
            cur_sb = cell_stars(chsv, rb, cb)
            if 1 <= cur_sa <= 2:
                board[(ra, ca)] = (sa, cur_sa)
            if 1 <= cur_sb <= 2:
                board[(rb, cb)] = (sb, cur_sb)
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
                log(f"合成 3 星 slot{slot_id}: ({rs},1)->({rd},{col})")
            else:
                log(f"合成 3 星未生效 slot{slot_id}: ({rs},1)->({rd},{col}) dst_s={cell_stars(ahsv, rd, col)}")
                if cell_stars(ahsv, rd, col) >= 3:
                    board[(rd, col)] = (slot_id, 3)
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
                                orphan_stage.pop(rs, None)
                                log(f"清理遗留中转合 3 星 slot{sid}: ({rs},1)->({rs},{col})")
                                merged = True
                                break
                    if not merged:
                        fail_until[(rs, 1)] = now + 10.0
                    break
            if merged:
                continue

        # 3. 战术邦布（经济与核心输出全 5 路成型后释放：增益类给第 2 列输出，陷阱/聚怪/伤害类给第 6 列敌群，不占第 5 列）。
        plug0 = sum(1 for r in range(NUM_ROWS) if plug_slot >= 0 and star_of(r, 0, plug_slot) >= 1)
        dps_col2_slot = col_to_slot.get(2, -1)
        dps2 = sum(1 for r in range(NUM_ROWS) if dps_col2_slot >= 0 and star_of(r, 2, dps_col2_slot) >= 1)
        need_col2_save = (
            dps_col2_slot >= 0
            and plug0 >= 3
            and any(star_of(r, 2, dps_col2_slot) == 0 and can_try(r, 2) for r in range(NUM_ROWS))
            and card_waiting_power(frame.bgr, dps_col2_slot)
        )
        if (
            tacticals
            and (plug0 >= 3 or has_boss_hp_bar(frame.bgr))
            and dps2 >= (1 if has_boss_hp_bar(frame.bgr) else 3)
            and not need_col2_save
            and now - last_tactical > 5.0
            and threats[row_order[0]] > 0.008
        ):
            for tslot in tacticals:
                if tactical_ready(frame.bgr, tslot.index):
                    tr_row = row_order[0]
                    tcol = 2 if tslot.kind == "buff" else (5 if has_boss_hp_bar(frame.bgr) else 6)
                    tx, ty = tactical_xy(tslot.index)
                    dx, dy = cell_xy(tr_row, tcol)
                    drag_xy(frame, tx, ty, dx, dy, duration=0.22, end_pause=0.05)
                    last_tactical = now
                    sleep_work(0.18)
                    break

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

        # Tier 1A：有威胁的分路优先补第 2 列核心远程输出；若第 2 列已转好仅缺电则短暂攒电；
        # 若第 2 列在冷却中，则立即用第 3/4/5 列补防受威胁分路，绝不放空路被敌人直穿！
        threat_rows = [r for r in row_order if threats[r] > 0.005]
        if dps_col2_slot >= 0 and threat_rows:
            if try_tier(dps_col2_slot, 2, 1, threat_rows):
                continue
            if any(star_of(r, 2, dps_col2_slot) == 0 and can_try(r, 2) for r in threat_rows) and card_waiting_power(frame.bgr, dps_col2_slot):
                sleep_work(0.10)
                continue
            urgent_placed = False
            for col in (3, 4, 5):
                s_col = col_to_slot.get(col, -1)
                if s_col >= 0 and try_tier(s_col, col, 1, threat_rows):
                    urgent_placed = True
                    break
            if urgent_placed:
                continue

        # Tier 1B：铺满第 0 列插头布与第 2 列 5 路核心输出（5 路齐全，不留边路漏洞）。
        boss_rush_4star = has_boss_hp_bar(frame.bgr) and bool(recipes) and summons_4star < 2

        if plug_slot >= 0 and try_tier(plug_slot, 0, 1, center_rows):
            continue
        if dps_col2_slot >= 0 and try_tier(dps_col2_slot, 2, 1, row_order):
            continue
        if need_col2_save:
            sleep_work(0.10)
            continue

        # Tier 1C：补齐全 5 路第 3~5 列基础 1 星防线（防止边路漏怪）。
        placed_base = False
        for col in (3, 4, 5):
            s_col = col_to_slot.get(col, -1)
            if s_col >= 0 and try_tier(s_col, col, 1, row_order):
                placed_base = True
                break
        if placed_base:
            continue

        # 仅在核心第 2/3 列有空位且卡已冷却完毕「只差电力」时才短暂攒电；若卡正在冷却中且电力充裕，绝不阻塞后续升星/合体/补防！
        need_core_dps_power = any(
            col_to_slot.get(col, -1) >= 0
            and card_waiting_power(frame.bgr, col_to_slot[col])
            and any(star_of(r, col, col_to_slot[col]) == 0 and can_try(r, col) for r in range(NUM_ROWS))
            for col in (2, 3)
        )
        if need_core_dps_power:
            sleep_work(0.10)
            continue

        # Tier 2：核心列（插头布 + 主输出列 2/3）先升至 2 星；在 Boss 战或刷 4 星模式下优先走 Tier 3 速出 4 星核心。
        if plug_slot >= 0 and not boss_rush_4star and try_tier(plug_slot, 0, 2, center_rows):
            continue
        placed_t2 = False
        core_t2_cols = (2, 3) if (prioritize_4star or has_boss_hp_bar(frame.bgr)) else (2, 3, 4, 5)
        for col in core_t2_cols:
            s_col = col_to_slot.get(col, -1)
            if s_col >= 0 and try_tier(s_col, col, 2, row_order):
                placed_t2 = True
                break
        if placed_t2:
            continue

        # Tier 3：在第 1 列任意空闲中转格叠 2 星 -> 合成 3 星 -> 触发 4 星召唤！
        # 按 4 星搭档逐行补齐（允许借用其他行的空闲第 1 列格，彻底避免某行第 1 列被占而卡住）。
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

        staged = False
        for sa, ca, sb, cb in recipes:
            for slot_id, col in ((sa, ca), (sb, cb)):
                if _stage_on_col1(slot_id, col):
                    staged = True
                    break
            if staged:
                break

        if not staged and boss_rush_4star and any(
            card_waiting_power(frame.bgr, col_to_slot[c]) for c in (2, 3) if c in col_to_slot
        ):
            sleep_work(0.10)
            continue

        if not staged and core_t2_cols == (2, 3):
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

    return BattleOutcome(
        status="timeout",
        elapsed=round(work_clock() - started, 1),
        summons_4star=summons_4star,
    )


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
