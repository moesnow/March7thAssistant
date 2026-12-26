"""二相乐园游梦记（「嗯呢」乐园交响！）视觉识别、编排布局、入口与状态机单元测试。"""
from __future__ import annotations

import cv2
import numpy as np
from PIL import Image
import pytest

from tools.dreamland import battle, entry, flow, io as dream_io, vision


def _blank_bgr(color=(30, 30, 30)) -> np.ndarray:
    img = np.empty((1080, 1920, 3), dtype=np.uint8)
    img[:, :] = color
    return img


def _make_battle_hud(speed_2x: bool = True, boss_hp: bool = False) -> np.ndarray:
    bgr = _blank_bgr((130, 130, 90))
    # 底部深色卡槽底条
    bgr[1025:1060, 500:1400] = (40, 40, 40)
    # 左上角返回按钮与 i 详情按钮
    bgr[45:100, 50:120] = (40, 40, 40)
    bgr[62:82, 70:100] = (235, 235, 235)
    bgr[45:105, 160:220] = (40, 40, 40)
    bgr[60:90, 182:200] = (235, 235, 235)
    # 右上角二倍速按钮
    bgr[45:105, 1825:1885] = (40, 40, 40)
    bgr[58:90, 1840:1872] = (30, 130, 235) if speed_2x else (235, 235, 235)
    if boss_hp:
        bgr[92:112, 780:1180] = (35, 45, 225)
    return bgr


def _paint_card(bgr: np.ndarray, slot: int, *, ready: bool = True, unaffordable: bool = False,
                icon_bgr=(220, 100, 100), port_bgr=(80, 80, 80)) -> None:
    cx, _ = vision.card_xy(slot)
    bgr[840:1010, cx - 60:cx + 60] = (60, 60, 60)
    bgr[855:960, cx - 50:cx + 50] = port_bgr
    bgr[848:878, cx - 58:cx - 28] = icon_bgr
    if ready:
        bgr[968:1005, cx - 55:cx + 55] = (235, 235, 235)
    elif unaffordable:
        bgr[968:1005, cx - 55:cx + 55] = (235, 235, 235)
        bgr[976:998, cx - 25:cx + 25] = (30, 40, 220)  # 红字缺电
    else:
        bgr[968:1005, cx - 55:cx + 55] = (110, 110, 110)  # 冷却发暗


def test_grid_geometry_is_monotonic_and_within_1080p():
    for r in range(vision.NUM_ROWS):
        xs = [vision.cell_xy(r, c)[0] for c in range(vision.NUM_COLS)]
        assert xs == sorted(xs)
        assert xs[0] > 300 and xs[-1] < 1700
        # 透视梯形：越靠下（r 越大），列间距越宽。
        if r > 0:
            prev_pitch = vision.cell_xy(r - 1, 1)[0] - vision.cell_xy(r - 1, 0)[0]
            cur_pitch = xs[1] - xs[0]
            assert cur_pitch > prev_pitch


def test_in_battle_distinguishes_battle_boss_and_briefing():
    battle_img = _make_battle_hud(speed_2x=True, boss_hp=False)
    boss_img = _make_battle_hud(speed_2x=False, boss_hp=True)
    briefing_img = _blank_bgr((130, 130, 90))
    briefing_img[1025:1060, 500:1400] = (40, 40, 40)

    assert vision.in_battle(battle_img)
    assert vision.is_speed_2x(battle_img)
    assert not vision.has_boss_hp_bar(battle_img)

    assert vision.in_battle(boss_img)
    assert not vision.is_speed_2x(boss_img)
    assert vision.has_boss_hp_bar(boss_img)

    assert not vision.in_battle(briefing_img)


def test_card_readiness_and_dock_classification():
    bgr = _make_battle_hud()
    # 泳池模式：slot0=泳圈, slot1=插头布, slot2=飞靶布(白+红), slot3=果核布(绿), slot4=咔嚓仔(黄标+红帽), slot5=阿饭(绿标)
    _paint_card(bgr, 0, ready=True, icon_bgr=(220, 120, 30), port_bgr=(220, 120, 30))
    _paint_card(bgr, 1, ready=True, icon_bgr=(30, 200, 230), port_bgr=(80, 90, 90))
    _paint_card(bgr, 2, ready=True, icon_bgr=(220, 90, 80), port_bgr=(230, 230, 230))
    # 飞靶布立绘补一点红心
    cx2, _ = vision.card_xy(2)
    bgr[890:925, cx2 - 20:cx2 + 20] = (30, 30, 225)
    _paint_card(bgr, 3, ready=False, unaffordable=True, icon_bgr=(220, 90, 80), port_bgr=(40, 190, 80))
    _paint_card(bgr, 4, ready=False, unaffordable=False, icon_bgr=(30, 210, 235), port_bgr=(30, 35, 220))
    _paint_card(bgr, 5, ready=True, icon_bgr=(60, 210, 80), port_bgr=(120, 120, 140))

    assert vision.card_ready(bgr, 0)
    assert vision.card_ready(bgr, 2)
    assert not vision.card_ready(bgr, 3)  # 红字电力不足
    assert not vision.card_ready(bgr, 4)  # 灰暗冷却中
    assert vision.card_ready(bgr, 5)

    slots = vision.classify_combat_dock(bgr)
    assert [s.unit for s in slots] == ["floatie", "plugboo", "dartboo", "avocaboo", "snap", "afans"]
    float_slot, plug_slot, slot_to_col, recipes = battle._build_layout(slots)
    assert float_slot == 0 and plug_slot == 1
    assert slot_to_col == {2: 2, 3: 3, 4: 4, 5: 5}
    # 两对 4 星合成配方均自动激活：飞靶+果核(左轮布)、咔嚓+阿饭(墨丘利)。
    assert (2, 2, 3, 3) in recipes
    assert (4, 4, 5, 5) in recipes


def test_tactical_ready_and_boss_finisher_glow():
    bgr = _make_battle_hud(boss_hp=True)
    # tidx=0 (1805, 共鸣布: 紫色角标), tidx=1 (1625, 鲨牙布: 红色角标 + 青色发光终结技)
    cx0, _ = vision.tactical_xy(0)
    bgr[845:990, cx0 - 65:cx0 + 65] = (90, 90, 95)
    bgr[845:882, cx0 - 68:cx0 - 30] = (200, 40, 180)  # 紫色聚怪角标
    bgr[963:990, cx0 - 20:cx0 + 20] = (230, 230, 230)

    cx1, _ = vision.tactical_xy(1)
    bgr[825:990, cx1 - 85:cx1 + 85] = (235, 225, 40)  # 外围青色终结技光环 (BGR -> H≈91)
    bgr[845:980, cx1 - 50:cx1 + 50] = (110, 110, 120)
    bgr[845:882, cx1 - 68:cx1 - 30] = (30, 30, 230)  # 红色陷阱角标
    bgr[963:990, cx1 - 20:cx1 + 20] = (230, 230, 230)

    assert vision.tactical_ready(bgr, 0)
    tacts = vision.classify_tactical_dock(bgr)
    by_idx = {t.index: t for t in tacts}
    assert by_idx[0].kind == "gather" and not by_idx[0].finisher
    assert by_idx[1].kind == "trap" and by_idx[1].finisher


def test_cell_stars_floatie_and_hub_orange_bubble():
    bgr = _blank_bgr((140, 140, 80))
    cx, cy = vision.cell_xy(2, 2)
    # 绘制蓝色泳圈
    cv2.circle(bgr, (cx, cy), 38, (220, 110, 30), 12)
    # 在头顶画两颗标准尺寸黄星（约 72px 面积）
    cv2.rectangle(bgr, (cx - 18, cy - 88), (cx - 10, cy - 80), (20, 225, 245), -1)
    cv2.rectangle(bgr, (cx + 2, cy - 88), (cx + 10, cy - 80), (20, 225, 245), -1)
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    assert vision.cell_has_floatie(hsv, 2, 2)
    assert vision.cell_stars(hsv, 2, 2) == 2
    assert not vision.cell_has_floatie(hsv, 0, 0)

    # 主界面橙色气泡（基地趣闻）：BGR=(40, 138, 244) -> HSV≈(14, 213, 244), 直径 62px
    hub = _blank_bgr((70, 60, 55))
    assert vision.detect_hub_orange_bubble(hub) is None
    cv2.circle(hub, (744, 372), 31, (40, 138, 244), -1)
    pos = vision.detect_hub_orange_bubble(hub)
    assert pos is not None and abs(pos[0] - 744) <= 3 and abs(pos[1] - 372) <= 3


def test_unread_posts_and_gold_4star_card_and_endless_tab():
    bgr = _blank_bgr((36, 36, 36))
    # 第一张卡明亮有图纹（未读），第二张卡发暗（已读）
    x0, y0 = vision.POST_GRID_X[0], vision.POST_GRID_Y[0]
    bgr[y0 - 90:y0 + 70, x0 - 100:x0 + 100] = (180, 160, 140)
    bgr[y0 - 50:y0 + 10, x0 - 50:x0 + 50] = (60, 220, 230)
    x1, y1 = vision.POST_GRID_X[1], vision.POST_GRID_Y[0]
    bgr[y1 - 90:y1 + 70, x1 - 100:x1 + 100] = (75, 75, 75)
    assert vision.detect_unread_post_slots(bgr) == [(x0, y0)]

    # 4 星居中单卡托盘与无尽模式黄色切换条（常规底栏仍有卡时不得误判为 4 星单卡）
    assert not vision.has_gold_4star_card(bgr)
    four_star = _blank_bgr((140, 140, 140))
    four_star[920:980, 440:760] = (50, 50, 50)
    four_star[920:980, 1160:1480] = (50, 50, 50)
    four_star[840:1010, 895:1025] = (180, 180, 190)
    four_star[870:940, 920:990] = (30, 40, 45)
    four_star[965:998, 910:1010] = (200, 60, 180)  # 4 颗紫金星标
    assert vision.has_gold_4star_card(four_star)
    # 模拟常规底栏（左侧不再是空白深灰）时必须返回 False
    four_star[920:980, 440:760] = (190, 190, 190)
    assert not vision.has_gold_4star_card(four_star)

    assert not vision.detect_endless_tab_active(bgr)
    bgr[108:150, 1030:1250] = (20, 215, 235)
    assert vision.detect_endless_tab_active(bgr)


def test_canonical_resize_from_720p_pil():
    img = Image.new("RGB", (1280, 720), (10, 20, 30))
    bgr = vision.to_canonical_bgr(img)
    assert bgr.shape == (1080, 1920, 3)
    assert tuple(int(v) for v in bgr[0, 0]) == (30, 20, 10)


def test_screen_classification_and_epilogue_walk_detection():
    blank = _blank_bgr()
    frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=blank, region=(0, 0, 1920, 1080), scale=1.0)

    def _lines(*texts):
        return [dream_io.OcrLine(t, 0.99, 500, 300, (450, 280, 550, 320)) for t in texts]

    assert entry.inspect_screen(frame, _lines("「嗯呢」乐园交响·回旋", "应邀找到艾莲", "前往任务目标")) == "epilogue_walk"
    assert entry.inspect_screen(frame, _lines("「嗯呢」乐园交响·回旋", "查看艾莲的短信", "阅读短信")) == "sms_prompt"
    assert entry.inspect_screen(frame, _lines("深潜探索", "狸狸情报网", "危机悬赏", "限时奖励")) == "hub"
    # 主界面含「无尽模式已开启」与右上角「规则说明」按钮时仍必须判为 hub，不得误判为 deep_dive 或教学弹窗。
    hub_lines = [
        dream_io.OcrLine("规则说明", 0.99, 1714, 65, (1664, 51, 1765, 81)),
        dream_io.OcrLine("无尽模式已开启", 0.99, 1593, 408, (1505, 395, 1681, 422)),
        dream_io.OcrLine("深潜探索", 0.99, 1404, 598, (1335, 578, 1474, 618)),
        dream_io.OcrLine("狸狸情报网", 0.99, 1420, 753, (1337, 737, 1504, 770)),
        dream_io.OcrLine("危机悬赏", 0.99, 1786, 969, (1727, 953, 1846, 986)),
    ]
    assert entry.inspect_screen(frame, hub_lines) == "hub"
    assert battle.handle_modal_or_banner(frame, hub_lines) == "other"
    assert entry.inspect_screen(frame, _lines("二相乐园游梦记", "「嗯呢」乐园交响！")) == "event_card"
    assert entry.inspect_screen(frame, _lines("「秘密基地」", "传送")) == "map_teleport"
    assert entry.inspect_screen(frame, _lines("信号追踪", "开始深潜")) == "signal_trace"
    assert entry.inspect_screen(frame, _lines("放弃并结算", "保存并暂离")) == "endless_exit_modal"


def test_limited_reward_row_status_handles_claimed_checkmark_and_ignores_credit_count():
    # 已领取行在 x≈1594 有信用点数量「40000」，右侧 x≈1760 只有对勾图标（无 OCR 文本）。
    title_story = dream_io.OcrLine("在剧情模式中完成10个关卡", 0.99, 646, 456, (499, 443, 793, 470))
    credit_40k = dream_io.OcrLine("40000", 0.99, 1593, 483, (1564, 472, 1623, 495))
    title_endless = dream_io.OcrLine("在无尽模式中的任意地区击退第3波敌人", 0.99, 710, 594, (499, 581, 922, 607))
    in_progress = dream_io.OcrLine("进行中", 0.99, 1760, 594, (1720, 580, 1800, 608))
    title_4star = dream_io.OcrLine("召唤4星作战邦布10次", 0.99, 650, 731, (499, 719, 800, 744))
    frac_7_10 = dream_io.OcrLine("7/10", 0.99, 1760, 731, (1730, 719, 1790, 744))

    lines = [title_story, credit_40k, title_endless, in_progress, title_4star, frac_7_10]
    assert flow._row_status(lines, title_story) == ""
    assert flow._is_row_done(flow._row_status(lines, title_story)) is True
    assert flow._row_status(lines, title_endless) == "进行中"
    assert flow._is_row_done(flow._row_status(lines, title_endless)) is False
    assert flow._remaining_from_status(flow._row_status(lines, title_4star), 10) == 3
    assert flow._remaining_from_status("", 10) == 0
    assert flow._is_row_done("领取") is True
    assert flow._is_row_done("3/10") is False
    assert flow._is_row_done("10/10") is True


def test_endless_wave_and_chapter_picker_parsing():
    lines = [
        dream_io.OcrLine("3", 0.98, 384, 92, (365, 80, 403, 104)),
        dream_io.OcrLine("波次", 0.99, 384, 125, (358, 110, 411, 140)),
    ]
    assert battle.parse_endless_wave(lines) == 3

    ch_lines = [
        dream_io.OcrLine("3/3", 0.99, 411, 583, (380, 570, 440, 596)),
        dream_io.OcrLine("1/3", 0.99, 987, 398, (960, 385, 1015, 410)),
        dream_io.OcrLine("0/4", 0.99, 1522, 658, (1490, 645, 1550, 670)),
    ]
    picked = flow._pick_next_story_chapter(ch_lines)
    assert picked is not None and picked[0] == "绘世学院"

    all_done_lines = [
        dream_io.OcrLine("3/3", 0.99, 411, 583, (380, 570, 440, 596)),
        dream_io.OcrLine("3/3", 0.99, 987, 398, (960, 385, 1015, 410)),
        dream_io.OcrLine("4/4", 0.99, 1522, 658, (1490, 645, 1550, 670)),
    ]
    assert flow._pick_next_story_chapter(all_done_lines) is None


def test_special_model_displays_epilogue_walk_as_paused_warning():
    from app.content.special_model import PAUSED, REASONS

    assert "dreamland_epilogue_walk" in REASONS
    assert "dreamland_epilogue_walk" in PAUSED
    assert "回旋" in REASONS["dreamland_epilogue_walk"]


def test_card_waiting_power_and_empty_tactical_slot():
    bgr = _make_battle_hud()
    # slot 1: 缺电（红字、无白色冷却数字）-> card_waiting_power = True
    _paint_card(bgr, 1, ready=False, unaffordable=True, icon_bgr=(220, 90, 80), port_bgr=(40, 190, 80))
    # slot 2: 冷却中且同时缺电（立绘中央有白色倒计时数字）-> card_waiting_power = False
    _paint_card(bgr, 2, ready=False, unaffordable=True, icon_bgr=(220, 90, 80), port_bgr=(40, 190, 80))
    cx2, _ = vision.card_xy(2)
    bgr[906:934, cx2 - 12:cx2 + 12] = (240, 240, 240)
    # slot 3: 已就绪 -> card_waiting_power = False
    _paint_card(bgr, 3, ready=True, icon_bgr=(220, 90, 80), port_bgr=(40, 190, 80))

    assert vision.card_waiting_power(bgr, 1)
    assert not vision.card_waiting_power(bgr, 2)
    assert not vision.card_waiting_power(bgr, 3)

    # 空战术槽（无邦布头像，仅底部亮条/空白背景）不得判为 tactical_present 或 tactical_ready。
    empty_tact = _make_battle_hud()
    assert not vision.tactical_present(empty_tact, 1)
    assert not vision.tactical_ready(empty_tact, 1)


def test_detect_cyan_guide_cells_overlapping_rings_and_pool_waterproof():
    # 模拟 1-2 升星暗幕教学：两个相邻格 (1, 2) 与 (1, 3) 同时画重叠青色圆环。
    dimmed = _blank_bgr((45, 45, 45))
    for cell in ((1, 2), (1, 3)):
        cx, cy = vision.cell_xy(*cell)
        cv2.circle(dimmed, (cx, cy - 6), 84, (220, 200, 30), 6)  # BGR -> H≈87, S≈220, V≈220
    assert vision.detect_cyan_guide_cells(dimmed) == [(1, 2), (1, 3)]

    # 模拟第 3 章千星沙滩大片青蓝泳池水面：必须被防误报过滤为空列表。
    pool = _blank_bgr((210, 185, 35))
    assert vision.detect_cyan_guide_cells(pool) == []


def test_tutorial_modal_battle_dialogue_bubble_and_dimmed_4star_tray():
    # 通用星铁图文教学弹窗：两侧纯深灰平整底板 + 顶部青色书本徽标 + 青色标题。
    modal = _blank_bgr((28, 28, 28))
    modal[155:185, 945:975] = (230, 210, 35)
    modal[215:238, 880:1040] = (230, 210, 35)
    assert vision.has_tutorial_modal(modal)

    # 异容所暗色电视墙背景（两侧有明显纹理方差 std >= 12）：不得误判为教学弹窗。
    tv_wall = modal.copy()
    tv_wall[250:750, 150:320:2] = (5, 5, 5)
    tv_wall[250:750, 151:320:2] = (45, 45, 45)
    assert not vision.has_tutorial_modal(tv_wall)

    # 局内角色暂停提示气泡：上方深色气泡 + 宽青色横框（>=320px）。
    bubble = _make_battle_hud()
    bubble[180:270, 620:1220] = (25, 28, 32)
    bubble[180:184, 620:1220] = (230, 215, 30)
    assert vision.has_battle_dialogue_bubble(bubble)
    assert not vision.has_battle_dialogue_bubble(_make_battle_hud())

    # 3-2 暗幕 4 星单卡托盘（右侧空白区均值为 ~30，仍应识别）。
    dim_4star = _blank_bgr((30, 30, 30))
    dim_4star[920:980, 440:760] = (30, 30, 30)
    dim_4star[920:980, 1160:1480] = (30, 30, 30)
    dim_4star[840:1010, 895:1025] = (180, 180, 190)
    dim_4star[870:940, 920:990] = (30, 40, 45)
    dim_4star[965:998, 910:1010] = (200, 60, 180)
    assert vision.has_gold_4star_card(dim_4star)


def test_chapter_checkmark_and_no_fraction_story_picker():
    bgr = _blank_bgr((30, 30, 30))
    (_, _, x0, y0, _), (_, _, x1, y1, _), (_, _, x2, y2, _) = flow.CHAPTER_REGIONS
    # 二维市区已打通：在 ry-184 附近画亮绿色对勾圆标。
    cv2.circle(bgr, (x0, y0 - 184), 16, (50, 215, 70), -1)
    assert vision.chapter_cleared_checkmark(bgr, x0, y0)
    assert not vision.chapter_cleared_checkmark(bgr, x1, y1)

    # 实机深潜探索无 x/y 进度文本：二维市区绿勾已通，绘世学院已解锁未通，千星沙滩显示「未探明」。
    dd_lines = [
        dream_io.OcrLine("二维市区", 0.99, x0, y0 - 50, (x0 - 50, y0 - 68, x0 + 50, y0 - 32)),
        dream_io.OcrLine("绘世学院", 0.99, x1, y1 - 50, (x1 - 50, y1 - 68, x1 + 50, y1 - 32)),
        dream_io.OcrLine("未探明", 0.99, x2, y2 - 50, (x2 - 42, y2 - 68, x2 + 42, y2 - 32)),
    ]
    picked = flow._pick_next_story_chapter(dd_lines, bgr)
    assert picked is not None and picked[0] == "绘世学院"

    # 三个区域全部带绿勾时返回 None。
    cv2.circle(bgr, (x1, y1 - 184), 16, (50, 215, 70), -1)
    cv2.circle(bgr, (x2, y2 - 184), 16, (50, 215, 70), -1)
    all_open = [
        dream_io.OcrLine("二维市区", 0.99, x0, y0 - 50, (x0 - 50, y0 - 68, x0 + 50, y0 - 32)),
        dream_io.OcrLine("绘世学院", 0.99, x1, y1 - 50, (x1 - 50, y1 - 68, x1 + 50, y1 - 32)),
        dream_io.OcrLine("千星沙滩", 0.99, x2, y2 - 50, (x2 - 50, y2 - 68, x2 + 50, y2 - 32)),
    ]
    assert flow._pick_next_story_chapter(all_open, bgr) is None


def test_defeat_tip_phone_menu_and_generic_overworld_hud():
    blank = _blank_bgr()
    frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=blank, region=(0, 0, 1920, 1080), scale=1.0)

    # 3-2 战败提示语含「开始战斗前请确保…」，必须优先判为 defeat 而非 briefing。
    defeat_lines = [
        dream_io.OcrLine("挑战失败", 0.99, 960, 250, (860, 220, 1060, 280)),
        dream_io.OcrLine("开始战斗前请确保搭配合理的邦布", 0.99, 960, 520, (740, 505, 1180, 535)),
        dream_io.OcrLine("重新挑战", 0.99, 1150, 860, (1080, 840, 1220, 880)),
    ]
    assert entry.inspect_screen(frame, defeat_lines) == "defeat"

    # 手机菜单（右侧出现「旅情事记」且含「开拓等级」）与旅情事记活动札记页（左上角）区分开。
    phone_lines = [
        dream_io.OcrLine("开拓等级 7", 0.99, 1340, 260, (1280, 245, 1410, 275)),
        dream_io.OcrLine("旅情事记", 0.99, 1350, 530, (1290, 515, 1410, 545)),
        dream_io.OcrLine("编队", 0.99, 1590, 660, (1560, 645, 1620, 675)),
    ]
    assert entry.inspect_screen(frame, phone_lines) == "phone_menu"

    journal_lines = [
        dream_io.OcrLine("旅情事记", 0.99, 135, 52, (95, 38, 175, 66)),
        dream_io.OcrLine("活动札记", 0.99, 145, 82, (95, 68, 195, 96)),
    ]
    assert entry.inspect_screen(frame, journal_lines) == "journal"

    # 任意大世界地图（无「异容所」「状态效果」，但右上角有网络延迟 24ms）均应识别为 overworld。
    overworld_lines = [
        dream_io.OcrLine("二维市", 0.99, 110, 28, (75, 15, 145, 42)),
        dream_io.OcrLine("24ms", 0.99, 1855, 125, (1825, 112, 1885, 138)),
    ]
    assert dream_io.has_overworld_hud(overworld_lines)
    assert entry.inspect_screen(frame, overworld_lines) == "overworld"


def test_skip_story_passive_wait_when_disabled_and_sms_wait(monkeypatch):
    blank = _blank_bgr()
    frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=blank, region=(0, 0, 1920, 1080), scale=1.0)
    clicks = []
    logs = []
    # 模拟 2 帧剧情对话（其中第 2 帧台词故意含「狸狸情报网」），第 3 帧回到主界面。
    seq = [
        (True, [dream_io.OcrLine("艾莲：先听我说完", 0.99, 960, 920, (800, 900, 1120, 940))]),
        (True, [dream_io.OcrLine("待会再去狸狸情报网看看", 0.99, 960, 920, (780, 900, 1140, 940))]),
        (False, [dream_io.OcrLine("深潜探索", 0.99, 1404, 598, (1335, 578, 1474, 618))]),
    ]
    idx = {"i": 0}

    def fake_wait(_timeout=30.0):
        return frame

    def fake_ocr(_frame):
        return seq[min(idx["i"], len(seq) - 1)][1]

    def fake_story_active():
        return seq[min(idx["i"], len(seq) - 1)][0]

    def fake_passive_sleep(_sec):
        idx["i"] += 1

    monkeypatch.setattr(dream_io, "wait_for_frame", fake_wait)
    monkeypatch.setattr(dream_io, "ocr_frame", fake_ocr)
    monkeypatch.setattr(dream_io, "is_story_dialogue_active", fake_story_active)
    monkeypatch.setattr(dream_io, "sleep_passive_story", fake_passive_sleep)
    monkeypatch.setattr(dream_io, "click_xy", lambda *_a, **_kw: clicks.append(_a) or True)

    result = dream_io.skip_story(max_seconds=10.0, echo=logs.append, skip=False)
    assert result == "event"
    assert idx["i"] == 2
    assert clicks == []
    assert any("未开启跳过剧情" in msg for msg in logs)

    # 艾莲短信在不跳过剧情时也只静默等待，绝不自动按 V 或点回复。
    sms_seq = [
        [dream_io.OcrLine("查看艾莲的短信", 0.99, 200, 300, (100, 280, 300, 320))],
        [dream_io.OcrLine("新消息通知", 0.99, 960, 200, (880, 180, 1040, 220))],
        [dream_io.OcrLine("应邀找到艾莲", 0.99, 200, 300, (100, 280, 300, 320))],
    ]
    s_idx = {"i": 0}
    keys = []
    monkeypatch.setattr(entry, "wait_for_frame", lambda _t=20.0: frame)
    monkeypatch.setattr(entry, "ocr_frame", lambda _f: sms_seq[min(s_idx["i"], len(sms_seq) - 1)])
    monkeypatch.setattr(entry, "sleep_passive_story", lambda _s: s_idx.__setitem__("i", s_idx["i"] + 1))
    monkeypatch.setattr(entry, "press_key", lambda *a, **kw: keys.append(a) or True)
    monkeypatch.setattr(entry, "click_xy", lambda *a, **kw: clicks.append(a) or True)

    assert entry.reply_ellen_sms(skip=False) is True
    assert keys == [] and clicks == []


def test_slow_phone_ocr_does_not_use_up_the_step_time(monkeypatch):
    """手机识别一次整屏要几秒，只按电脑上的常见用时计入时限。"""
    import sys
    from types import SimpleNamespace

    import module.ocr

    clock = [100.0]
    monkeypatch.setattr(dream_io, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=lambda _s: None))
    monkeypatch.setattr(dream_io, "_paused_total", 0.0)
    monkeypatch.setattr(dream_io, "wait_out_pause", lambda: False)

    def recognize(_image, seconds):
        clock[0] += seconds
        return []

    frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=_blank_bgr(), region=(0, 0, 1920, 1080), scale=1)

    def spent(platform, seconds):
        monkeypatch.setattr(sys, "platform", platform)
        monkeypatch.setattr(module.ocr.ocr, "recognize_multi_lines", lambda image: recognize(image, seconds))
        before = dream_io.work_clock()
        dream_io.ocr_frame(frame)
        return dream_io.work_clock() - before

    assert spent("android", 4.0) == pytest.approx(dream_io.ANDROID_OCR_BUDGET)
    assert spent("android", 0.2) == pytest.approx(0.2)
    assert spent("win32", 4.0) == pytest.approx(4.0)


def test_work_clock_subtracts_global_pause_seconds(monkeypatch):
    """底层直接触发 pause_ctl.checkpoint() 产生的暂停时长也应从 work_clock 中扣除。"""
    from types import SimpleNamespace
    import utils.pause as pause_mod

    clock = [100.0]
    ctl = SimpleNamespace(_paused_total=0.0)
    monkeypatch.setattr(dream_io, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=lambda _s: None))
    monkeypatch.setattr(dream_io, "_paused_total", 0.0)
    monkeypatch.setattr(pause_mod, "pause_ctl", type("StubCtl", (), {
        "paused_seconds": property(lambda self: ctl._paused_total),
        "check_stop": lambda self: None,
        "is_paused": lambda self: False,
        "checkpoint": lambda self: None,
    })())

    started = dream_io.work_clock()
    clock[0] += 30.0  # 正常运行 30s
    clock[0] += 2000.0  # 底层直接 pause_ctl.checkpoint() 阻塞 2000s
    ctl._paused_total += 2000.0

    assert dream_io.paused_seconds() == pytest.approx(2000.0)
    assert dream_io.work_clock() - started == pytest.approx(30.0)


def test_wait_out_pause_does_not_double_count_pause_seconds(monkeypatch):
    """经 wait_out_pause() 触发暂停时，暂停时长只由 pause_ctl 统计一次，不应双算。"""
    from types import SimpleNamespace
    import utils.pause as pause_mod

    clock = [100.0]

    class StubCtl:
        def __init__(self):
            self._paused_total = 0.0

        @property
        def paused_seconds(self):
            return self._paused_total

        def check_stop(self):
            pass

        def is_paused(self):
            return True

        def checkpoint(self):
            clock[0] += 15.0
            self._paused_total += 15.0

    ctl = StubCtl()
    monkeypatch.setattr(dream_io, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=lambda _s: None))
    monkeypatch.setattr(dream_io, "_paused_total", 0.0)
    monkeypatch.setattr(pause_mod, "pause_ctl", ctl)

    started = dream_io.work_clock()
    assert dream_io.wait_out_pause() is True
    assert dream_io.paused_seconds() == pytest.approx(15.0)
    assert dream_io.work_clock() - started == pytest.approx(0.0)


def test_enter_dreamland_uses_esc_phone_menu_instead_of_f1(monkeypatch):
    blank = _blank_bgr()
    frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=blank, region=(0, 0, 1920, 1080), scale=1.0)
    seq = [
        [dream_io.OcrLine("二维市", 0.99, 110, 28, (75, 15, 145, 42)),
         dream_io.OcrLine("24ms", 0.99, 1855, 125, (1825, 112, 1885, 138))],
        [dream_io.OcrLine("开拓等级 7", 0.99, 1340, 260, (1280, 245, 1410, 275)),
         dream_io.OcrLine("旅情事记", 0.99, 1350, 530, (1290, 515, 1410, 545))],
        [dream_io.OcrLine("旅情事记", 0.99, 135, 52, (95, 38, 175, 66)),
         dream_io.OcrLine("活动札记", 0.99, 145, 82, (95, 68, 195, 96)),
         dream_io.OcrLine("相乐园游梦记", 0.99, 140, 410, (60, 390, 220, 430))],
        [dream_io.OcrLine("深潜探索", 0.99, 1404, 598, (1335, 578, 1474, 618)),
         dream_io.OcrLine("狸狸情报网", 0.99, 1420, 753, (1337, 737, 1504, 770)),
         dream_io.OcrLine("危机悬赏", 0.99, 1786, 969, (1727, 953, 1846, 986))],
    ]
    step = {"i": 0}
    keys = []
    clicks = []

    monkeypatch.setattr(entry, "wait_for_frame", lambda _t=30.0: frame)
    monkeypatch.setattr(entry, "ocr_frame", lambda _f: seq[min(step["i"], len(seq) - 1)])
    monkeypatch.setattr(entry, "press_key", lambda k, **kw: keys.append(k) or True)
    monkeypatch.setattr(entry, "click_xy", lambda _f, x, y: clicks.append((x, y)) or True)
    monkeypatch.setattr(entry, "sleep_work", lambda _s: step.__setitem__("i", step["i"] + 1))

    assert entry.enter_dreamland(timeout=15.0) == "hub"
    assert keys == ["esc"]
    assert "f1" not in keys
    assert clicks == [(1350, 530), (140, 410)]
