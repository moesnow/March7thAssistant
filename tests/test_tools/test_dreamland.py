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


def test_bagboo_classification_and_frontline_target_never_col2():
    bgr = _make_battle_hud()
    # idx=1: 纸袋布（橙色角标 H≈14）; idx=0: 冷却变暗的共鸣布（角标无饱和像素）
    cx1, _ = vision.tactical_xy(1)
    bgr[845:990, cx1 - 65:cx1 + 65] = (95, 95, 100)
    bgr[845:882, cx1 - 68:cx1 - 30] = (30, 120, 235)  # 橙色角标 (BGR -> H≈14)
    bgr[963:990, cx1 - 20:cx1 + 20] = (230, 230, 230)

    cx0, _ = vision.tactical_xy(0)
    bgr[845:990, cx0 - 65:cx0 + 65] = (55, 55, 55)
    bgr[845:882, cx0 - 68:cx0 - 30] = (60, 60, 60)  # 冷却变暗
    bgr[963:990, cx0 - 20:cx0 + 20] = (195, 195, 195)

    # 无编队清单时，纸袋布归为 melee，绝不为 buff。
    raw_tacts = {t.index: t for t in vision.classify_tactical_dock(bgr)}
    assert raw_tacts[1].kind == "melee"
    assert raw_tacts[1].unit == "bagboo"
    assert raw_tacts[1].kind != "buff"

    # 带 picked_tactical 校验时，变暗的 idx=0 回退修正为 resonaboo (gather)，不被误判为 buff/trap。
    checked = {t.index: t for t in vision.classify_tactical_dock(bgr, known_units=["bagboo", "resonaboo"])}
    assert checked[1].unit == "bagboo" and checked[1].kind == "melee"
    assert checked[0].unit == "resonaboo" and checked[0].kind == "gather"

    # 纸袋布投放列默认落在 col 5，敌人推进到 col 4 时落在 col 4，绝不投到我方后排 col 2。
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    assert battle._tactical_target_col(bgr, hsv, 2, checked[1], boss_active=False) == 5
    ex, ey = vision.cell_xy(2, 4)
    bgr[ey - 25:ey + 25, ex - 25:ex + 25] = (25, 25, 230)  # col 4 敌方血条
    hsv_enemy = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    tcol = battle._tactical_target_col(bgr, hsv_enemy, 2, checked[1], boss_active=True)
    assert tcol == 4 and tcol != 2


def test_boss_hp_bar_geometry_finisher_glow_and_anti_deadlock(monkeypatch):
    # 1. 顶部红背景墙（向上下溢出 y=64..140）与零散红点不得误判为 Boss 血条。
    red_wall = _make_battle_hud(boss_hp=False)
    red_wall[60:145, 800:1150] = (30, 35, 225)
    assert not vision.has_boss_hp_bar(red_wall)

    scattered = _make_battle_hud(boss_hp=False)
    for x in range(770, 1200, 30):
        scattered[94:108, x:x + 12] = (30, 40, 225)
    assert not vision.has_boss_hp_bar(scattered)

    # 残血 Boss（左端短红条 + 右侧暗底槽）仍能识别。
    low_hp = _make_battle_hud(boss_hp=False)
    low_hp[92:110, 780:1160] = (35, 35, 35)
    low_hp[92:110, 780:825] = (30, 40, 225)
    assert vision.has_boss_hp_bar(low_hp)

    # 2. 鲨牙布卡面内部蓝青立绘（无外框光环）不得触发 tactical_has_finisher_glow。
    shark_portrait = _make_battle_hud(boss_hp=True)
    cx0, _ = vision.tactical_xy(0)
    shark_portrait[855:955, cx0 - 45:cx0 + 45] = (235, 225, 40)  # 内部青色立绘
    shark_portrait[963:990, cx0 - 20:cx0 + 20] = (230, 230, 230)
    assert not vision.tactical_has_finisher_glow(shark_portrait, 0)

    # 3. detect_boss_pos 对偏高/偏右漂移金色像素做限幅，落在 [1340..1460, 330..510]。
    drifted = _make_battle_hud(boss_hp=True)
    drifted[245:290, 1540:1620] = (20, 195, 240)  # 偏高且偏右的金色像素
    bx, by = vision.detect_boss_pos(cv2.cvtColor(drifted, cv2.COLOR_BGR2HSV))
    assert 1340 <= bx <= 1460 and 330 <= by <= 510

    # 4. _try_boss_finisher 必须 OCR 确认，且按 attempt 轮换 5 个落点并交替槽 1/0。
    frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=drifted, region=(0, 0, 1920, 1080), scale=1.0)
    tacts = [vision.TacticalSlot(1, "trap", True, "sharkboo"), vision.TacticalSlot(0, "gather", False, "resonaboo")]
    drags = []
    monkeypatch.setattr(battle, "drag_xy", lambda _f, x1, y1, x2, y2, **_kw: drags.append((x1, y1, x2, y2)) or True)
    monkeypatch.setattr(battle, "sleep_work", lambda _s: None)

    assert battle._try_boss_finisher(frame, tacts, attempt=0, ocr_confirmed=False) is False
    assert drags == []

    for i in range(5):
        assert battle._try_boss_finisher(frame, tacts, attempt=i, ocr_confirmed=True) is True
    assert len(drags) == 5
    # 槽位交替 1, 0, 1, 0, 1
    expected_sx = [vision.tactical_xy(1)[0], vision.tactical_xy(0)[0], vision.tactical_xy(1)[0], vision.tactical_xy(0)[0], vision.tactical_xy(1)[0]]
    assert [d[0] for d in drags] == expected_sx
    # 目标点依次覆盖 5 个候选点且互不死锁在单一点
    expected_dst = [
        (bx, by),
        vision.cell_xy(1, 6),
        vision.cell_xy(2, 6),
        vision.cell_xy(1, 5),
        vision.cell_xy(2, 5),
    ]
    assert [(d[2], d[3]) for d in drags] == expected_dst

    # 5. Boss OCR 识别区分黄金魔神号、巨大化·鲨牙布与 2-1 普通关。
    mech_lines = [
        dream_io.OcrLine("黄金魔神号", 0.99, 960, 72, (880, 58, 1040, 88)),
        dream_io.OcrLine("拖动鲨牙布给邦王博士最后一击吧！", 0.99, 960, 210, (700, 195, 1220, 225)),
    ]
    assert battle._detect_boss_ocr(mech_lines) == (True, "mech", True)
    shark_lines = [dream_io.OcrLine("巨大化·鲨牙布", 0.99, 960, 72, (870, 58, 1050, 88))]
    assert battle._detect_boss_ocr(shark_lines) == (True, "shark", False)
    normal_lines = [dream_io.OcrLine("1/2", 0.99, 960, 72, (940, 58, 980, 88))]
    assert battle._detect_boss_ocr(normal_lines) == (False, "", False)


def test_economy_gates_for_2_1_sharkboo_and_boss_4star_protection():
    shark = vision.TacticalSlot(0, "trap", False, "sharkboo")
    bag = vision.TacticalSlot(1, "melee", False, "bagboo")
    res = vision.TacticalSlot(0, "gather", False, "resonaboo")

    # 2-1 早期：plug0=1、dps2=0 时即允许投放 20 费鲨牙布解冲锋怪。
    assert battle._should_fire_tactical(
        shark,
        plug0=1, dps2=0, dps3=0, has_col3=True,
        need_col2_save=True, need_col3_save=True,
        boss_active=False, has_recipes=False, summons_4star=0,
        top_threat=0.012, since_last=5.0,
    ) is True
    # 中后期主力已落 2 只且正在为 100 费果核布 / 120 费格列佛攒电时，鲨牙布不再抢电。
    assert battle._should_fire_tactical(
        shark,
        plug0=4, dps2=3, dps3=1, has_col3=True,
        need_col2_save=False, need_col3_save=True,
        boss_active=False, has_recipes=False, summons_4star=0,
        top_threat=0.03, since_last=8.0,
    ) is False
    assert battle._should_fire_tactical(
        shark,
        plug0=0, dps2=0, dps3=0, has_col3=True,
        need_col2_save=False, need_col3_save=False,
        boss_active=False, has_recipes=False, summons_4star=0,
        top_threat=0.012, since_last=5.0,
    ) is False

    # 3-4 Boss 战：4★ 召唤次数 < 2 时严禁共鸣布/纸袋布抢电。
    peng = vision.TacticalSlot(0, "damage", False, "penguinboo")
    # 2-3 常规关：1★ 铺满但核心 2★ 尚未成型时，禁止 120 费企鹅布/80 费纸袋布抽干升星电力；
    # 仅在核心至少 3 路升 2★ 且不缺升星电，或高危突破（>=0.14）应急时才放行！
    for hi in (peng, bag):
        assert battle._should_fire_tactical(
            hi,
            plug0=5, dps2=5, dps3=5, has_col3=True,
            need_col2_save=False, need_col3_save=False,
            boss_active=False, has_recipes=False, summons_4star=0,
            top_threat=0.05, since_last=15.0,
            dps2_2star=1, dps3_2star=1, need_core_t2_save=False,
        ) is False
        assert battle._should_fire_tactical(
            hi,
            plug0=5, dps2=5, dps3=5, has_col3=True,
            need_col2_save=False, need_col3_save=False,
            boss_active=False, has_recipes=False, summons_4star=0,
            top_threat=0.16, since_last=10.0,
            dps2_2star=1, dps3_2star=1, need_core_t2_save=True,
        ) is True
        assert battle._should_fire_tactical(
            hi,
            plug0=5, dps2=5, dps3=5, has_col3=True,
            need_col2_save=False, need_col3_save=False,
            boss_active=False, has_recipes=False, summons_4star=0,
            top_threat=0.04, since_last=13.0,
            dps2_2star=3, dps3_2star=3, need_core_t2_save=False,
        ) is True

    for hi in (bag, res):
        assert battle._should_fire_tactical(
            hi,
            plug0=4, dps2=4, dps3=4, has_col3=True,
            need_col2_save=False, need_col3_save=False,
            boss_active=True, has_recipes=True, summons_4star=1,
            top_threat=0.05, since_last=12.0,
        ) is False
        # 4★ 已召满 2 次但 col3 核心仍在缺电或不足 3 只时继续护电。
        assert battle._should_fire_tactical(
            hi,
            plug0=4, dps2=4, dps3=2, has_col3=True,
            need_col2_save=False, need_col3_save=False,
            boss_active=True, has_recipes=True, summons_4star=2,
            top_threat=0.05, since_last=12.0,
        ) is False
        # 4★ 满 2 次且核心列均已成型、不缺电时放行。
        assert battle._should_fire_tactical(
            hi,
            plug0=4, dps2=4, dps3=3, has_col3=True,
            need_col2_save=False, need_col3_save=False,
            boss_active=True, has_recipes=True, summons_4star=2,
            top_threat=0.05, since_last=12.0,
        ) is True


def test_tier1a_high_cost_col2_places_paperboo_tank_instead_of_waiting(monkeypatch):
    # 模拟 2-1：slot0=plugboo(40), slot1=avocaboo(100, 缺电), slot2=paperboo(80, 就绪), slot3=gulliver(120, 缺电), slot4=snap(80, 冷却), slot5=空槽
    bgr = _make_battle_hud(speed_2x=True, boss_hp=False)
    bgr[840:1025, 250:1200] = (45, 45, 45)  # 底部卡槽背景
    _paint_card(bgr, 0, ready=False, unaffordable=False, icon_bgr=(30, 200, 230), port_bgr=(80, 90, 90))
    _paint_card(bgr, 1, ready=False, unaffordable=True, icon_bgr=(220, 90, 80), port_bgr=(40, 190, 80))
    _paint_card(bgr, 2, ready=True, icon_bgr=(215, 190, 40), port_bgr=(140, 140, 140))
    _paint_card(bgr, 3, ready=False, unaffordable=True, icon_bgr=(220, 90, 80), port_bgr=(90, 90, 120))
    _paint_card(bgr, 4, ready=False, unaffordable=False, icon_bgr=(30, 210, 235), port_bgr=(30, 35, 220))
    # 第 0 列先放 3 个插头布避免走 Tier 0，并在第 2 行右侧放一个来袭敌方血条制造威胁。
    for r in (1, 2, 3):
        px, py = vision.cell_xy(r, 0)
        bgr[py - 30:py + 10, px - 25:px + 25] = (20, 20, 20)
        cv2.rectangle(bgr, (px - 4, py - 88), (px + 4, py - 80), (20, 225, 245), -1)
    ex, ey = vision.cell_xy(2, 6)
    bgr[ey - 15:ey + 15, ex - 40:ex + 40] = (20, 20, 235)

    victory_bgr = _blank_bgr((30, 30, 30))
    battle_frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=bgr, region=(0, 0, 1920, 1080), scale=1.0)
    after_place_bgr = bgr.copy()
    _paint_card(after_place_bgr, 2, ready=False, unaffordable=False, icon_bgr=(215, 190, 40), port_bgr=(140, 140, 140))
    after_frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=after_place_bgr, region=(0, 0, 1920, 1080), scale=1.0)
    win_frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=victory_bgr, region=(0, 0, 1920, 1080), scale=1.0)

    drags = []
    placed_once = {"done": False}
    non_battle_calls = {"n": 0}

    def fake_wait(_t=30.0):
        if placed_once["done"]:
            non_battle_calls["n"] += 1
            return after_frame if non_battle_calls["n"] == 1 else win_frame
        return battle_frame

    def fake_drag(_f, x1, y1, x2, y2, **_kw):
        drags.append((x1, y1, x2, y2))
        placed_once["done"] = True
        return True

    monkeypatch.setattr(battle, "wait_for_frame", fake_wait)
    monkeypatch.setattr(battle, "drag_xy", fake_drag)
    monkeypatch.setattr(battle, "sleep_work", lambda _s: None)
    monkeypatch.setattr(
        battle,
        "ocr_frame",
        lambda _f: [dream_io.OcrLine("挑战成功", 0.99, 960, 260, (860, 240, 1060, 280))],
    )

    logs = []
    outcome = battle.run_battle(max_seconds=30.0, allow_4star=False, echo=logs.append)
    assert outcome.status == "victory"
    assert len(drags) == 1
    # 拖出的是 slot2 (paperboo)，而不是干等 100 费 avocaboo！
    assert drags[0][0] == vision.card_xy(2)[0]
    assert any("战局摘要[victory]" in m for m in logs)


def test_stage2_saves_power_for_avocaboo_and_gulliver_instead_of_starving_on_paperboo_snap(monkeypatch):
    # 模拟 2-1/2-2：5 只插头布 + 5 只果核布已就位，格列佛(slot3, 120 费)缺电，纸壳布(slot2, 80 费)与咔嚓仔(slot4, 80 费)就绪。
    # 绝不能被 80 费纸壳布/咔嚓仔截胡，应等待攒电出格列佛！
    bgr = _make_battle_hud(speed_2x=True, boss_hp=False)
    bgr[840:1025, 250:1200] = (45, 45, 45)
    _paint_card(bgr, 0, ready=False, unaffordable=False, icon_bgr=(30, 200, 230), port_bgr=(80, 90, 90))
    _paint_card(bgr, 1, ready=False, unaffordable=False, icon_bgr=(220, 90, 80), port_bgr=(40, 190, 80))
    _paint_card(bgr, 2, ready=True, icon_bgr=(215, 190, 40), port_bgr=(140, 140, 140))   # paperboo(80) 就绪
    _paint_card(bgr, 3, ready=False, unaffordable=True, icon_bgr=(220, 90, 80), port_bgr=(90, 90, 120))  # gulliver(120) 缺电
    _paint_card(bgr, 4, ready=True, icon_bgr=(30, 210, 235), port_bgr=(30, 35, 220))    # snap(80) 就绪
    for r in range(5):
        for c in (0, 2):
            px, py = vision.cell_xy(r, c)
            bgr[py - 30:py + 10, px - 25:px + 25] = (20, 20, 20)
            cv2.rectangle(bgr, (px - 4, py - 88), (px + 4, py - 80), (20, 225, 245), -1)

    bgr_gulliver_ready = bgr.copy()
    _paint_card(bgr_gulliver_ready, 3, ready=True, icon_bgr=(220, 90, 80), port_bgr=(90, 90, 120))
    bgr_gulliver_done = bgr.copy()
    _paint_card(bgr_gulliver_done, 3, ready=False, unaffordable=False, icon_bgr=(220, 90, 80), port_bgr=(90, 90, 120))

    f_wait = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=bgr, region=(0, 0, 1920, 1080), scale=1.0)
    f_ready = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=bgr_gulliver_ready, region=(0, 0, 1920, 1080), scale=1.0)
    f_done = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=bgr_gulliver_done, region=(0, 0, 1920, 1080), scale=1.0)
    f_win = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=_blank_bgr((30, 30, 30)), region=(0, 0, 1920, 1080), scale=1.0)

    drags = []
    calls = {"n": 0}

    def fake_wait(_t=30.0):
        calls["n"] += 1
        if drags:
            return f_done if calls["n"] <= 6 else f_win
        return f_wait if calls["n"] <= 3 else f_ready

    monkeypatch.setattr(battle, "wait_for_frame", fake_wait)
    monkeypatch.setattr(battle, "drag_xy", lambda _f, *a, **_kw: drags.append(a) or True)
    monkeypatch.setattr(battle, "sleep_work", lambda _s: None)
    monkeypatch.setattr(
        battle,
        "ocr_frame",
        lambda _f: [dream_io.OcrLine("挑战成功", 0.99, 960, 260, (860, 240, 1060, 280))],
    )
    outcome = battle.run_battle(max_seconds=30.0, allow_4star=False)
    assert outcome.status == "victory"
    assert len(drags) >= 1
    # 前几帧攒电绝不花在 paperboo/snap 上，电力够后第一时间拖出 slot3 (gulliver) 到 col 3！
    assert drags[0][0] == vision.card_xy(3)[0]
    assert abs(drags[0][2] - vision.cell_xy(2, 3)[0]) <= 30


def test_tactical_present_detects_dimmed_high_cost_card():
    bgr = _blank_bgr((40, 40, 40))
    cx, _ = vision.tactical_xy(0)
    # 模拟低电力时 80 费纸袋布变暗的红字价格条（深色槽底 + max≈150 红字）仍能识别为已装备。
    bgr[968:986, cx - 18:cx + 18] = (50, 60, 148)
    assert vision.tactical_present(bgr, 0) is True
    assert vision.tactical_present(bgr, 1) is False
    # 均匀浅底（无深色价格条底）不得误报为已装备。
    flat_bg = _blank_bgr((130, 130, 90))
    assert vision.tactical_present(flat_bg, 0) is False


def test_classify_tactical_distinguishes_red_badge_penguinboo_from_sharkboo():
    bgr = _blank_bgr((40, 40, 40))
    # slot 0: 企鹅布（红角标 + 黄条纹立绘，无蓝青） -> 必须识别为 120 费 penguinboo/damage，绝不误判为 20 费 sharkboo！
    cx0, _ = vision.tactical_xy(0)
    bgr[968:986, cx0 - 20:cx0 + 20] = (230, 230, 230)
    bgr[850:875, cx0 - 62:cx0 - 36] = (20, 25, 235)   # 红色角标 (H=0)
    bgr[880:930, cx0 - 30:cx0 + 30] = (20, 210, 240)  # 黄色企鹅条纹/喙
    # slot 1: 鲨牙布（红角标 + 蓝青鲨鱼帽） -> 识别为 20 费 sharkboo/trap。
    cx1, _ = vision.tactical_xy(1)
    bgr[968:986, cx1 - 20:cx1 + 20] = (230, 230, 230)
    bgr[850:875, cx1 - 62:cx1 - 36] = (20, 25, 235)   # 红色角标 (H=0)
    bgr[880:930, cx1 - 30:cx1 + 30] = (220, 180, 40)  # 蓝青鲨鱼帽 (H≈98)

    tacts = {t.index: t for t in vision.classify_tactical_dock(bgr)}
    assert tacts[0].unit == "penguinboo" and tacts[0].kind == "damage"
    assert not battle._is_low_cost_tactical(tacts[0])
    assert tacts[1].unit == "sharkboo" and tacts[1].kind == "trap"
    assert battle._is_low_cost_tactical(tacts[1])


def test_cell_stars_filters_particles_and_verify_carried_board_cleans_fake_3star(monkeypatch):
    bgr = _blank_bgr((140, 140, 80))
    cx, cy = vision.cell_xy(2, 3)
    # 2 颗真实水平对齐星标（9x9）
    cv2.rectangle(bgr, (cx - 18, cy - 88), (cx - 10, cy - 80), (20, 225, 245), -1)
    cv2.rectangle(bgr, (cx + 2, cy - 88), (cx + 10, cy - 80), (20, 225, 245), -1)
    # 干扰 1：不同高度的 2 个粒子（Δy > 8）
    cv2.rectangle(bgr, (cx - 32, cy - 112), (cx - 24, cy - 104), (20, 225, 245), -1)
    cv2.rectangle(bgr, (cx + 24, cy - 112), (cx + 32, cy - 104), (20, 225, 245), -1)
    # 干扰 2：同一高度但细长的黄色弹道（20x4 -> 面积 80 但宽高比 5.0 > 1.5）
    cv2.rectangle(bgr, (cx + 16, cy - 86), (cx + 35, cy - 83), (20, 225, 245), -1)
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    assert vision.cell_stars(hsv, 2, 3) == 2

    # 极端情况：5 颗全部在同一水平带内的亮黄块，也绝不返回 > 3（杜绝 dst_s=4/5）。
    bgr5 = _blank_bgr((140, 140, 80))
    for dx in (-36, -20, -4, 12, 28):
        cv2.rectangle(bgr5, (cx + dx, cy - 88), (cx + dx + 8, cy - 80), (20, 225, 245), -1)
    assert vision.cell_stars(cv2.cvtColor(bgr5, cv2.COLOR_BGR2HSV), 2, 3) <= 3

    # 真实 1080p 四角星（✦ 外接框 14x14，占空比约 0.35）与 720p 云游戏缩放星标（6x6，面积 36）均必须准确检出！
    bgr_4pt = _blank_bgr((140, 140, 80))
    for dx in (-22, 0, 22):
        sx, sy = cx + dx, cy - 84
        pts = np.array([
            [sx, sy - 7], [sx + 2, sy - 2], [sx + 7, sy], [sx + 2, sy + 2],
            [sx, sy + 7], [sx - 2, sy + 2], [sx - 7, sy], [sx - 2, sy - 2],
        ], dtype=np.int32)
        cv2.fillPoly(bgr_4pt, [pts], (20, 225, 245))
    assert vision.cell_stars(cv2.cvtColor(bgr_4pt, cv2.COLOR_BGR2HSV), 2, 3) == 3

    bgr_720 = _blank_bgr((140, 140, 80))
    for dx in (-16, 4):
        cv2.rectangle(bgr_720, (cx + dx, cy - 88), (cx + dx + 5, cy - 83), (20, 225, 245), -1)
    assert vision.cell_stars(cv2.cvtColor(bgr_720, cv2.COLOR_BGR2HSV), 2, 3) == 2

    # 无尽模式波次继承清洗：真实为 2 星的格子若被上波污染成假 3 星，会被多帧校验降级回 2 星，阵亡格被清除。
    cv2.rectangle(bgr, (cx - 20, cy - 30), (cx + 20, cy + 10), (20, 20, 20), -1)
    frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=bgr, region=(0, 0, 1920, 1080), scale=1.0)
    monkeypatch.setattr(battle, "wait_for_frame", lambda _t=15.0: frame)
    monkeypatch.setattr(battle, "sleep_work", lambda _s: None)
    carried = {(2, 3): (2, 3), (0, 2): (1, 2)}  # (2,3) 假 3★ 实为 2★；(0,2) 已阵亡
    cleaned = battle._verify_carried_board(frame, carried, {2: 1, 3: 2})
    assert cleaned == {(2, 3): (2, 2)}


def test_pool_floatie_rejects_uniform_wave_and_live_battle_blocks_false_guide(monkeypatch):
    # 1. 正常泳圈（含下半部局部阴影）仍应识别为 True。
    bgr_ring = _blank_bgr((210, 185, 35))  # 浅青色泳池水面 (H≈88)
    cx, cy = vision.cell_xy(2, 2)
    cv2.circle(bgr_ring, (cx, cy), 38, (220, 110, 30), 12)  # 钴蓝泳圈 (H≈108)
    bgr_ring[cy + 12:cy + 46, cx - 20:cx + 20] = (95, 65, 25)  # 局部阴影
    assert vision.cell_has_floatie(cv2.cvtColor(bgr_ring, cv2.COLOR_BGR2HSV), 2, 2)

    # 2. 巨大化·鲨牙布整格蓝浪覆盖（无环形对比）必须返回 False。
    bgr_wave = _blank_bgr((220, 110, 30))
    assert not vision.cell_has_floatie(cv2.cvtColor(bgr_wave, cv2.COLOR_BGR2HSV), 2, 2)

    # 3. 正常高速泳池实战（未压暗、无角色气泡、OCR 含「巨大化·鲨牙布」「需要先放置泳圈」）中，
    # 即使屏幕上有两块高亮青色特效，_handle_in_battle_guide 也绝不触发双框引导乱拖！
    live_pool = _make_battle_hud(speed_2x=True, boss_hp=True)
    live_pool[180:780, 380:1620] = (180, 165, 95)  # 正常亮泳池棋盘 (med_v > 105)
    live_pool[260:360, 620:720] = (235, 220, 35)   # 假青色特效块 1
    live_pool[830:920, 1650:1750] = (235, 220, 35) # 假青色特效块 2
    frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=live_pool, region=(0, 0, 1920, 1080), scale=1.0)
    drags = []
    clicks = []
    monkeypatch.setattr(battle, "drag_xy", lambda *a, **kw: drags.append(a) or True)
    monkeypatch.setattr(battle, "click_xy", lambda *a, **kw: clicks.append(a) or True)
    monkeypatch.setattr(
        battle,
        "ocr_frame",
        lambda _f: [
            dream_io.OcrLine("巨大化·鲨牙布", 0.99, 960, 70, (870, 55, 1050, 85)),
            dream_io.OcrLine("放置作战邦布前，需要先放置泳圈", 0.99, 960, 260, (740, 245, 1180, 275)),
        ],
    )
    assert battle._handle_in_battle_guide(frame, []) is False
    assert drags == [] and clicks == []


def test_cutscene_dialogue_does_not_loop_in_battle_guide_on_cyan_wall(monkeypatch):
    # 模拟 3-4 巨大化·鲨牙布半血/战后切入艾莲剧情对话（深蓝青背景墙被 detect_cyan_guide_cells 误命中 (0,6)/(1,6)）：
    # is_story_dialogue_active() 为 True 时必须直接进 skip_story()，严禁陷入双圆环引导拖拽死循环！
    battle_bgr = _make_battle_hud(speed_2x=True, boss_hp=True)
    battle_bgr[840:1025, 250:1200] = (45, 45, 45)
    _paint_card(battle_bgr, 0, ready=False, icon_bgr=(220, 120, 30), port_bgr=(220, 120, 30))
    _paint_card(battle_bgr, 1, ready=False, icon_bgr=(30, 200, 230), port_bgr=(80, 90, 90))
    cutscene_bgr = _blank_bgr((35, 35, 35))
    for cell in ((0, 6), (1, 6)):
        rx, ry = vision.cell_xy(*cell)
        cv2.circle(cutscene_bgr, (rx, ry - 6), 86, (215, 205, 45), 6)

    f_battle = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=battle_bgr, region=(0, 0, 1920, 1080), scale=1.0)
    f_cut = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=cutscene_bgr, region=(0, 0, 1920, 1080), scale=1.0)

    calls = {"n": 0}
    drags = []
    skipped = []

    def fake_wait(_t=30.0):
        calls["n"] += 1
        return f_battle if calls["n"] <= 2 else f_cut

    monkeypatch.setattr(battle, "wait_for_frame", fake_wait)
    monkeypatch.setattr(battle, "drag_xy", lambda _f, *a, **_kw: drags.append(a) or True)
    monkeypatch.setattr(battle, "sleep_work", lambda _s: None)
    monkeypatch.setattr(battle, "is_story_dialogue_active", lambda: True)
    monkeypatch.setattr(battle, "skip_story", lambda **kw: skipped.append(kw) or "sms")
    monkeypatch.setattr(battle, "ocr_frame", lambda _f: [dream_io.OcrLine("艾莲", 0.99, 960, 880, (920, 865, 1000, 895))])

    outcome = battle.run_battle(max_seconds=30.0, allow_4star=True)
    assert outcome.status == "sms"
    assert drags == []
    assert len(skipped) == 1


def test_open_limited_rewards_polls_without_closing_animating_modal(monkeypatch):
    blank = _blank_bgr()
    frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=blank, region=(0, 0, 1920, 1080), scale=1.0)
    hub_calls = {"n": 0}
    clicks = []
    clock = [0.0]
    ocr_seq = [
        [dream_io.OcrLine("深潜探索", 0.99, 1404, 598, (1335, 578, 1474, 618))],
        [dream_io.OcrLine("深潜探索", 0.99, 1404, 598, (1335, 578, 1474, 618))],
        [dream_io.OcrLine("深潜专家", 0.99, 118, 148, (70, 130, 165, 165))],
    ]
    poll_idx = {"i": 0}

    def fake_ensure_hub(**_kw):
        hub_calls["n"] += 1
        return frame

    def fake_sleep(sec):
        clock[0] += sec

    def fake_ocr(_f):
        i = min(poll_idx["i"], len(ocr_seq) - 1)
        poll_idx["i"] += 1
        return ocr_seq[i]

    monkeypatch.setattr(flow, "_ensure_hub", fake_ensure_hub)
    monkeypatch.setattr(flow, "click_xy", lambda _f, x, y: clicks.append((x, y)) or True)
    monkeypatch.setattr(flow, "work_clock", lambda: clock[0])
    monkeypatch.setattr(flow, "sleep_work", fake_sleep)
    monkeypatch.setattr(flow, "wait_for_frame", lambda _t=20.0: frame)
    monkeypatch.setattr(flow, "ocr_frame", fake_ocr)

    flow._open_limited_rewards()
    # 只调用一次 _ensure_hub 和一次点击限时奖励，绝不在动画 1.8s 未完时误关闭弹窗重试。
    assert hub_calls["n"] == 1
    assert clicks == [(111, 962)]
    assert poll_idx["i"] == 3


def test_webcloud_overworld_hud_without_ms():
    # 6F0H-J629 观景车厢（网页云游戏无 XXms）
    parlor = [
        dream_io.OcrLine("观景车厢", 0.99, 135, 42, (80, 28, 190, 56)),
        dream_io.OcrLine("信使", 0.99, 1120, 480, (1095, 468, 1145, 492)),
        dream_io.OcrLine("Enter", 0.98, 112, 1020, (82, 1005, 142, 1035)),
    ]
    assert dream_io.has_overworld_hud(parlor) is True

    # 78FT-8N77 朝露公馆（网页云游戏无 XXms）
    dewlight = [
        dream_io.OcrLine("朝露公馆", 0.99, 135, 42, (80, 28, 190, 56)),
        dream_io.OcrLine("开拓等级 65", 0.99, 240, 960, (180, 945, 300, 975)),
        dream_io.OcrLine("Enter", 0.98, 112, 1020, (82, 1005, 142, 1035)),
    ]
    assert dream_io.has_overworld_hud(dewlight) is True

    # 左侧跨星球任务追踪「请前往...」
    cross_planet = [
        dream_io.OcrLine("请前往匹诺康尼", 0.99, 210, 310, (110, 295, 310, 325)),
    ]
    assert dream_io.has_overworld_hud(cross_planet) is True

    # 手机菜单与限时奖励页面不得误判为大世界。
    phone = [
        dream_io.OcrLine("开拓等级 70", 0.99, 1340, 260, (1280, 245, 1410, 275)),
        dream_io.OcrLine("旅情事记", 0.99, 1350, 530, (1290, 515, 1410, 545)),
        dream_io.OcrLine("Enter", 0.98, 112, 1020, (82, 1005, 142, 1035)),
    ]
    assert dream_io.has_overworld_hud(phone) is False


def test_hub_guide_crossline_and_pre_dialogue_bubble(monkeypatch):
    blank = _blank_bgr((70, 60, 55))
    frame_plain = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=blank, region=(0, 0, 1920, 1080), scale=1.0)

    # 1. 跨行断词「我来演示 | 待探明 | 一下如何进行深潜探索。」必须点击深潜探索 (1404, 598)。
    # 2. 前置气泡「耀嘉音和鲨牙布在聊什么呢？」无橙色气泡与小青色框时，先点中央 (960, 540) 推进。
    # 3. 下一帧回到干净主界面退出。
    ocr_seq = [
        [
            dream_io.OcrLine("哇哒嗯呐！出发前，我来演示", 0.99, 960, 200, (700, 185, 1220, 215)),
            dream_io.OcrLine("待探明", 0.99, 410, 540, (370, 525, 450, 555)),
            dream_io.OcrLine("一下如何进行深潜探索。", 0.99, 960, 235, (760, 220, 1160, 250)),
            dream_io.OcrLine("深潜探索", 0.99, 1404, 598, (1335, 578, 1474, 618)),
            dream_io.OcrLine("狸狸情报网", 0.99, 1420, 753, (1337, 737, 1504, 770)),
            dream_io.OcrLine("危机悬赏", 0.99, 1786, 969, (1727, 953, 1846, 986)),
        ],
        [
            dream_io.OcrLine("嗯呢呢？耀嘉音和鲨牙布在聊什么呢？", 0.99, 960, 210, (700, 195, 1220, 225)),
            dream_io.OcrLine("深潜探索", 0.99, 1404, 598, (1335, 578, 1474, 618)),
            dream_io.OcrLine("狸狸情报网", 0.99, 1420, 753, (1337, 737, 1504, 770)),
            dream_io.OcrLine("危机悬赏", 0.99, 1786, 969, (1727, 953, 1846, 986)),
        ],
        [
            dream_io.OcrLine("深潜探索", 0.99, 1404, 598, (1335, 578, 1474, 618)),
            dream_io.OcrLine("狸狸情报网", 0.99, 1420, 753, (1337, 737, 1504, 770)),
            dream_io.OcrLine("危机悬赏", 0.99, 1786, 969, (1727, 953, 1846, 986)),
        ],
    ]
    step = {"i": 0}
    clicks = []
    monkeypatch.setattr(flow, "enter_dreamland", lambda **_kw: "hub")
    monkeypatch.setattr(flow, "wait_for_frame", lambda _t=20.0: frame_plain)
    monkeypatch.setattr(flow, "ocr_frame", lambda _f: ocr_seq[min(step["i"], len(ocr_seq) - 1)])
    monkeypatch.setattr(flow, "click_xy", lambda _f, x, y: clicks.append((x, y)) or True)
    monkeypatch.setattr(flow, "sleep_work", lambda _s: step.__setitem__("i", step["i"] + 1))

    flow._ensure_hub(timeout=20.0)
    assert clicks == [(1404, 598), (960, 540)]


def test_pick_loadout_waits_for_fade_in_and_timeout_persists_pool_dock(monkeypatch):
    def _picker_frame(avail_combat: list[str], avail_tact: list[str], selected: set[str] | None = None) -> dream_io.Frame:
        bgr = _blank_bgr((40, 40, 40))
        sel = selected or set()
        for u in avail_combat:
            px, py = vision.COMBAT_PICKER[u]
            bgr[py + 50:py + 82, px - 55:px + 55] = (200, 200, 200)
            if u in sel:
                bgr[py - 90:py - 62, px + 52:px + 80] = (240, 240, 240)
        for u in avail_tact:
            px, py = vision.TACTICAL_PICKER[u]
            bgr[py + 50:py + 82, px - 55:px + 55] = (200, 200, 200)
            if u in sel:
                bgr[py - 90:py - 62, px + 52:px + 80] = (240, 240, 240)
        return dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=bgr, region=(0, 0, 1920, 1080), scale=1.0)

    # 1. 淡入竞态：第 0 帧 0 张、第 1 帧 3 张、第 2~3 帧 7 张稳定 -> 选出最佳 4★ 搭档并点开始战斗。
    all_combat = list(vision.COMBAT_PICKER.keys())
    all_tact = ["bagboo", "resonaboo"]
    frames = [
        _picker_frame([], []),
        _picker_frame(["booressure", "paperboo", "afans"], []),
        _picker_frame(all_combat, all_tact),
        _picker_frame(all_combat, all_tact),
    ]
    idx = {"i": 0}
    clock = [0.0]
    clicks = []

    def fake_wait(_t=20.0):
        idx["i"] = min(idx["i"] + 1, len(frames) - 1)
        return frames[idx["i"]]

    monkeypatch.setattr(battle, "wait_for_frame", fake_wait)
    monkeypatch.setattr(battle, "work_clock", lambda: clock[0])
    monkeypatch.setattr(battle, "sleep_work", lambda s: clock.__setitem__(0, clock[0] + s))
    monkeypatch.setattr(battle, "click_xy", lambda _f, x, y: clicks.append((x, y)) or True)

    pc, pt = battle.pick_loadout(frames[0], prefer_thumbs_up=False)
    assert pc == ["dartboo", "avocaboo", "snap", "afans"]
    assert pt == ["bagboo", "resonaboo"]
    assert clicks[-1] == (1815, 759)

    # 2. 若 3.0s 内始终不足 4 张，绝不点选残缺阵容或盲点「开始战斗」。
    underfull = _picker_frame(["booressure", "paperboo", "afans"], [])
    clicks2 = []
    clock2 = [0.0]
    monkeypatch.setattr(battle, "wait_for_frame", lambda _t=20.0: underfull)
    monkeypatch.setattr(battle, "work_clock", lambda: clock2[0])
    monkeypatch.setattr(battle, "sleep_work", lambda s: clock2.__setitem__(0, clock2[0] + s))
    monkeypatch.setattr(battle, "click_xy", lambda _f, x, y: clicks2.append((x, y)) or True)
    pc2, pt2 = battle.pick_loadout(underfull)
    assert pc2 == [] and pt2 == []
    assert clicks2 == []

    # 3. 420s 超时重入透传 known_pool=True 与 known_combat：即使 0 号泳圈冷却变暗，也保持泳池与完整卡槽。
    dark_pool = _make_battle_hud(speed_2x=True, boss_hp=False)
    # 仅画 slot1..5，故意让 slot0(泳圈) 暗到不满足蓝色或 card_present
    for s in range(1, 6):
        _paint_card(dark_pool, s, ready=False, unaffordable=False, icon_bgr=(90, 90, 90), port_bgr=(80, 80, 80))
    frame_dark = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=dark_pool, region=(0, 0, 1920, 1080), scale=1.0)
    t_now = [0.0]

    def fake_clock_to():
        t_now[0] += 10.0
        return t_now[0]

    monkeypatch.setattr(battle, "wait_for_frame", lambda _t=30.0: frame_dark)
    monkeypatch.setattr(battle, "work_clock", fake_clock_to)
    monkeypatch.setattr(battle, "sleep_work", lambda _s: None)
    logs = []
    outcome = battle.run_battle(
        max_seconds=5.0,
        known_combat=["dartboo", "avocaboo", "gulliver", "paperboo"],
        known_tactical=["bagboo", "resonaboo"],
        known_pool=True,
        echo=logs.append,
    )
    assert outcome.status == "timeout"
    assert outcome.is_pool is True
    assert outcome.picked_combat == ["dartboo", "avocaboo", "gulliver", "paperboo"]
    assert outcome.picked_tactical == ["bagboo", "resonaboo"]
    assert any("进入战斗（泳池）" in m and "0:floatie" in m and "5:paperboo" in m for m in logs)


def test_crate_threats_1_2_compressed_rings_teleport_confirm_and_ellen_sms(monkeypatch):
    # 1. 2-2 纸箱威胁检测：右侧敌方区(col 6~7)离散棕色纸箱产出威胁，我方 col 5 纸壳布与均匀棕色地板不误报，
    # include_crates=False 不扣纸箱基线；中场(col 3~5)未受伤亮黄敌人也能被 lane_threats 立即检出。
    cafeteria = _blank_bgr((140, 140, 140))
    cx, cy = vision.cell_xy(1, 6)
    cafeteria[cy - 35:cy + 35, cx - 35:cx + 35] = (55, 115, 175)  # 敌方棕色纸箱 (H≈15, S≈175, V≈175)
    p5x, p5y = vision.cell_xy(0, 5)
    cafeteria[p5y - 35:p5y + 35, p5x - 35:p5x + 35] = (55, 115, 175)  # 我方 col 5 纸壳布不得误报为敌方纸箱
    hsv_caf = cv2.cvtColor(cafeteria, cv2.COLOR_BGR2HSV)
    with_crates = vision.lane_threats(cafeteria, hsv_caf, include_crates=True)
    without_crates = vision.lane_threats(cafeteria, hsv_caf, include_crates=False)
    assert with_crates[1] >= 0.035
    assert without_crates[1] < 0.005
    assert vision.detect_crate_lanes(cafeteria, hsv_caf)[0] == 0.0

    # 中场 col 4 未受伤果冻尘灵（亮橙黄）必须触发显著威胁。
    mid_board = _blank_bgr((130, 130, 130))
    mx, my = vision.cell_xy(2, 4)
    mid_board[my - 28:my + 28, mx - 28:mx + 28] = (110, 185, 245)  # HSV≈(17, 140, 245)
    assert vision.lane_threats(mid_board, cv2.cvtColor(mid_board, cv2.COLOR_BGR2HSV))[2] >= 0.02

    flat_brown = _blank_bgr((55, 115, 175))
    assert vision.detect_crate_lanes(flat_brown, cv2.cvtColor(flat_brown, cv2.COLOR_BGR2HSV)) == [0.0] * 5

    # 2. 1-2 云游戏压缩暗幕双圆环（低饱和、6/8 扇区可见）仍可检出；实心青色剧情背景墙不得误报为圆环。
    dim_cloud = _blank_bgr((40, 40, 40))
    for cell in ((2, 2), (3, 1)):
        rx, ry = vision.cell_xy(*cell)
        # BGR=(142, 138, 108) -> HSV≈(86, 61, 142) 模拟云游戏低饱和青环，并遮掉一小段弧。
        cv2.circle(dim_cloud, (rx, ry - 6), 86, (142, 138, 108), 5)
        dim_cloud[ry - 105:ry - 70, rx - 30:rx + 30] = (40, 40, 40)
    assert sorted(vision.detect_cyan_guide_cells(dim_cloud)) == [(2, 2), (3, 1)]

    solid_wall = _blank_bgr((40, 40, 40))
    wx, wy = vision.cell_xy(0, 6)
    cv2.rectangle(solid_wall, (wx - 110, wy - 110), (wx + 110, wy + 110), (160, 155, 100), -1)
    assert vision.detect_cyan_guide_cells(solid_wall) == []

    # 3. 传送确认弹窗与短信发信人校验。
    blank = _blank_bgr()
    frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=blank, region=(0, 0, 1920, 1080), scale=1.0)
    tp_lines = [
        dream_io.OcrLine("提示", 0.99, 960, 390, (920, 375, 1000, 405)),
        dream_io.OcrLine("是否传送至附近？", 0.99, 960, 500, (840, 485, 1080, 515)),
        dream_io.OcrLine("取消", 0.99, 760, 670, (720, 655, 800, 685)),
        dream_io.OcrLine("确认", 0.99, 1160, 670, (1120, 655, 1200, 685)),
    ]
    assert entry.inspect_screen(frame, tp_lines) == "map_teleport"

    march7_sms = [
        dream_io.OcrLine("新消息通知", 0.99, 960, 200, (880, 185, 1040, 215)),
        dream_io.OcrLine("三月七", 0.99, 960, 260, (920, 245, 1000, 275)),
    ]
    assert entry.inspect_screen(frame, march7_sms) != "sms_modal"

    ellen_contacts = [
        dream_io.OcrLine("请选择联系人", 0.99, 1120, 520, (1020, 505, 1220, 535)),
        dream_io.OcrLine("艾莲", 0.99, 360, 310, (320, 295, 400, 325)),
    ]
    assert entry.inspect_screen(frame, ellen_contacts) == "sms_modal"

    # 4. reply_ellen_sms 在「请选择联系人」页自动点左侧「艾莲」，并完成后续回复。
    reply_bgr = _blank_bgr()
    reply_bgr[695:825, 810:860] = (235, 235, 235)
    reply_frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=reply_bgr, region=(0, 0, 1920, 1080), scale=1.0)
    sms_frames = [
        (frame, ellen_contacts),
        (
            reply_frame,
            [
                dream_io.OcrLine("艾莲", 0.99, 920, 220, (880, 205, 960, 235)),
                dream_io.OcrLine("马上就到！", 0.99, 1180, 760, (1100, 745, 1260, 775)),
            ],
        ),
        (frame, [dream_io.OcrLine("应邀找到艾莲", 0.99, 200, 300, (100, 285, 300, 315))]),
    ]
    s_i = {"i": 0}
    sms_clicks = []
    monkeypatch.setattr(entry, "wait_for_frame", lambda _t=20.0: sms_frames[min(s_i["i"], len(sms_frames) - 1)][0])
    monkeypatch.setattr(entry, "ocr_frame", lambda _f: sms_frames[min(s_i["i"], len(sms_frames) - 1)][1])
    monkeypatch.setattr(entry, "click_xy", lambda _f, x, y: sms_clicks.append((x, y)) or True)
    monkeypatch.setattr(entry, "sleep_work", lambda _s: s_i.__setitem__("i", s_i["i"] + 1))

    assert entry.reply_ellen_sms(skip=True) is True
    assert sms_clicks == [(360, 310), (1180, 760)]


def test_main_dreamland_tracks_desktop_telemetry(monkeypatch):
    import ast
    from contextlib import nullcontext
    from pathlib import Path
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    import tools.dreamland as dreamland_pkg

    source = Path(__file__).resolve().parents[2] / "main.py"
    tree = ast.parse(source.read_text(encoding="utf-8-sig"))
    run_action_fn = next(
        node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "_run_action"
    )
    started_calls = []
    completed_calls = []
    clock = [100.0]

    scope = {
        "cfg": MagicMock(),
        "get_ui_profile": lambda _cfg: SimpleNamespace(name="pc_1080"),
        "get_control_backend": lambda _cfg: "local",
        "first_run": lambda: None,
        "ensure_exclusive_run": lambda: None,
        "EXCLUSIVE_ACTIONS": {"dreamland"},
        "pause_ctl": SimpleNamespace(start=lambda: None),
        "telemetry": SimpleNamespace(
            track_startup=lambda _b: None,
            track_task_start=lambda act: started_calls.append(act),
            track_task_complete=lambda act, ok, dur: completed_calls.append((act, ok, dur >= 0)),
        ),
        "game": SimpleNamespace(start=lambda **_kw: None),
        "log": MagicMock(),
        "run_session": SimpleNamespace(note=lambda **_kw: None),
        "time": SimpleNamespace(time=lambda: clock[0]),
    }
    exec(compile(ast.Module(body=[run_action_fn], type_ignores=[]), str(source), "exec"), scope)
    run_action = scope["_run_action"]

    monkeypatch.setattr(dreamland_pkg, "fast_input", lambda: nullcontext())
    monkeypatch.setattr(dreamland_pkg, "enter_dreamland", lambda **_kw: "hub")

    # 1. 成功路径
    monkeypatch.setattr(dreamland_pkg, "run_flow", lambda **_kw: True)
    assert run_action("dreamland") is True
    assert started_calls == ["dreamland"]
    assert completed_calls == [("dreamland", True, True)]

    # 2. 未全部清完路径
    monkeypatch.setattr(dreamland_pkg, "run_flow", lambda **_kw: False)
    assert run_action("dreamland") is False
    assert completed_calls[-1] == ("dreamland", False, True)

    # 3. 尾声跑图中断路径
    noted = []
    scope["run_session"] = SimpleNamespace(note=lambda **kw: noted.append(kw))

    def raise_walk(**_kw):
        raise dreamland_pkg.EpilogueWalkRequired("need walk")

    monkeypatch.setattr(dreamland_pkg, "run_flow", raise_walk)
    assert run_action("dreamland") is False
    assert completed_calls[-1] == ("dreamland", False, True)
    assert noted[-1] == {"reason": "dreamland_epilogue_walk", "error": "need walk"}

    # 3b. 前置任务失败中断路径
    def raise_prereq(**_kw):
        raise dreamland_pkg.PrerequisiteRequired("need prereq")

    monkeypatch.setattr(dreamland_pkg, "enter_dreamland", raise_prereq)
    assert run_action("dreamland") is False
    assert completed_calls[-1] == ("dreamland", False, True)
    assert noted[-1] == {"reason": "dreamland_prerequisite_failed", "error": "need prereq"}
    monkeypatch.setattr(dreamland_pkg, "enter_dreamland", lambda **_kw: "hub")

    # 4. 异常路径
    def raise_err(**_kw):
        raise RuntimeError("boom")

    monkeypatch.setattr(dreamland_pkg, "run_flow", raise_err)
    with pytest.raises(RuntimeError, match="boom"):
        run_action("dreamland")
    assert completed_calls[-1] == ("dreamland", False, True)


def test_run_battle_no_single_frame_fake_3star_and_4star_failed_downgrade(monkeypatch):
    # 模拟第 3 章泳池对局（含 4★ 配方）：验证单帧噪声不晋升 3★，且 4★ 失败时多帧重采样把假 3★ 降回 2★。
    bgr = _make_battle_hud(speed_2x=True, boss_hp=False)
    bgr[840:1025, 250:1200] = (45, 45, 45)
    _paint_card(bgr, 0, ready=False, icon_bgr=(220, 120, 30), port_bgr=(220, 120, 30))   # floatie
    _paint_card(bgr, 1, ready=False, icon_bgr=(30, 200, 230), port_bgr=(80, 90, 90))    # plugboo
    _paint_card(bgr, 2, ready=False, icon_bgr=(220, 90, 80), port_bgr=(230, 230, 230))  # dartboo
    cx2, _ = vision.card_xy(2)
    bgr[890:925, cx2 - 20:cx2 + 20] = (30, 30, 225)
    _paint_card(bgr, 3, ready=False, icon_bgr=(220, 90, 80), port_bgr=(40, 190, 80))    # avocaboo

    # (2,2) 放真 3★、(2,3) 放实为 2★ 的单位（但在 carried_board 被设成假 3★ 来触发 4★ 失败回退）。
    for col, stars in ((2, 3), (3, 2)):
        ux, uy = vision.cell_xy(2, col)
        bgr[uy - 30:uy + 10, ux - 25:ux + 25] = (20, 20, 20)
        xs = (-24, -4, 16) if stars == 3 else (-16, 4)
        for dx in xs:
            cv2.rectangle(bgr, (ux + dx, uy - 88), (ux + dx + 8, uy - 80), (20, 225, 245), -1)

    battle_frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=bgr, region=(0, 0, 1920, 1080), scale=1.0)
    win_frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=_blank_bgr((30, 30, 30)), region=(0, 0, 1920, 1080), scale=1.0)

    # 模拟：前几帧处于战斗，4★ 拖拽未弹出金卡并完成多帧重采样，随后切到胜利界面。
    drags = []
    star_calls = {"n": 0}
    step = {"i": 0}
    real_cell_stars = vision.cell_stars

    def fake_stars(hsv, r, c):
        # 拖放合体前返回瞬时误报 3★，触发 4★ 拖拽；合体未出金卡后的 3 帧重采样返回真实 2★，验证自动降级。
        if (r, c) == (2, 3):
            star_calls["n"] += 1
            if not drags:
                return 3
            return 2
        return real_cell_stars(hsv, r, c)

    def fake_wait(_t=30.0):
        step["i"] += 1
        return battle_frame if step["i"] <= 14 else win_frame

    monkeypatch.setattr(battle, "wait_for_frame", fake_wait)
    monkeypatch.setattr(battle, "cell_stars", fake_stars)
    monkeypatch.setattr(battle, "drag_xy", lambda _f, *a, **_kw: drags.append(a) or True)
    monkeypatch.setattr(battle, "sleep_work", lambda _s: None)
    monkeypatch.setattr(
        battle,
        "ocr_frame",
        lambda _f: [dream_io.OcrLine("挑战成功", 0.99, 960, 260, (860, 240, 1060, 280))],
    )

    logs = []
    outcome = battle.run_battle(
        max_seconds=30.0,
        endless=True,
        carried_board={(2, 2): (2, 3), (2, 3): (3, 3)},
        allow_4star=True,
        echo=logs.append,
    )
    assert outcome.status == "victory"
    assert any("4 星合体未弹出金卡" in m for m in logs)
    # 战局摘要中 (2,3) 已被降级回 2★，而非永远卡在假 3★！
    assert any("(2,3)=s3:2★" in m for m in logs)


def test_pool_missing_floatie_ocr_triggers_immediate_refloatie(monkeypatch):
    # 模拟泳池：cell_has_floatie 首次误报 True，拖放 plugboo 被拒且 OCR 提示「需要先放置泳圈」，下帧立即补铺泳圈。
    bgr = _make_battle_hud(speed_2x=True, boss_hp=False)
    bgr[840:1025, 250:1200] = (45, 45, 45)
    _paint_card(bgr, 0, ready=True, icon_bgr=(220, 120, 30), port_bgr=(220, 120, 30))   # floatie 就绪
    _paint_card(bgr, 1, ready=True, icon_bgr=(30, 200, 230), port_bgr=(80, 90, 90))     # plugboo 就绪
    _paint_card(bgr, 2, ready=False, icon_bgr=(220, 90, 80), port_bgr=(230, 230, 230))  # dartboo

    bgr_float_done = bgr.copy()
    _paint_card(bgr_float_done, 0, ready=False, icon_bgr=(220, 120, 30), port_bgr=(220, 120, 30))

    f_battle = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=bgr, region=(0, 0, 1920, 1080), scale=1.0)
    f_after_float = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=bgr_float_done, region=(0, 0, 1920, 1080), scale=1.0)
    f_win = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=_blank_bgr((30, 30, 30)), region=(0, 0, 1920, 1080), scale=1.0)

    drags = []
    state = {"phase": 0}

    def fake_drag(_f, x1, y1, x2, y2, **_kw):
        drags.append((x1, y1, x2, y2))
        if x1 == vision.card_xy(0)[0]:
            state["phase"] = 2  # 补泳圈成功
        else:
            state["phase"] = 1  # plugboo 被拒
        return True

    win_cnt = {"n": 0}

    def fake_wait(_t=30.0):
        if state["phase"] == 2:
            win_cnt["n"] += 1
            return f_after_float if win_cnt["n"] == 1 else f_win
        return f_battle

    def fake_ocr(frame):
        if frame is f_win:
            return [dream_io.OcrLine("挑战成功", 0.99, 960, 260, (860, 240, 1060, 280))]
        return [dream_io.OcrLine("放置作战邦布前，需要先放置泳圈", 0.99, 960, 260, (740, 245, 1180, 275))]

    monkeypatch.setattr(battle, "wait_for_frame", fake_wait)
    monkeypatch.setattr(battle, "cell_has_floatie", lambda _hsv, _r, _c: True)  # 强制模拟视觉假阳性
    monkeypatch.setattr(battle, "drag_xy", fake_drag)
    monkeypatch.setattr(battle, "sleep_work", lambda _s: None)
    monkeypatch.setattr(battle, "ocr_frame", fake_ocr)

    logs = []
    outcome = battle.run_battle(max_seconds=30.0, echo=logs.append)
    assert outcome.status == "victory"
    # 第 1 次拖 slot1(plugboo) 被拒并触发 OCR 负反馈，第 2 次立即拖 slot0(floatie) 补泳圈！
    assert len(drags) == 2
    assert drags[0][0] == vision.card_xy(1)[0]
    assert drags[1][0] == vision.card_xy(0)[0]
    assert (drags[0][2], drags[0][3]) == (drags[1][2], drags[1][3])
    assert any("泳圈拒放=1" in m for m in logs)


def test_event_card_missing_first_char_and_prologue_screen_classification():
    blank = _blank_bgr()
    frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=blank, region=(0, 0, 1920, 1080), scale=1.0)

    def _line(text, cx=500, cy=300):
        return dream_io.OcrLine(text, 0.99, cx, cy, (cx - 50, cy - 15, cx + 50, cy + 15))

    # 活动卡片右侧大标题/侧栏首字「二」被艺术字漏识为「相乐园游梦记」时仍能识别为 event_card。
    assert entry.inspect_screen(frame, [_line("相乐园游梦记", 140, 410), _line("「嗯呢」乐园交响！", 1640, 936)]) == "event_card"
    # 三月七短信弹窗不误判为艾莲 sms_modal，而是 march_sms_modal；正文关键词无「新消息通知」头也能识别。
    assert entry.inspect_screen(frame, [_line("新消息通知", 960, 200), _line("三月七", 960, 260)]) == "march_sms_modal"
    assert entry.inspect_screen(frame, [_line("三月七", 960, 260), _line("在吗在吗？发现一个幻造种", 1120, 420)]) == "march_sms_modal"
    # 剧情底部台词（y > 850）含「拍照」「幻造种」不得误判为短信弹窗。
    assert entry.inspect_screen(frame, [_line("三月七", 960, 880), _line("我们来给幻造种拍照吧", 960, 930)]) == "other"
    # 大世界「查看三月七的短信」与「为三月七拍照留念」分属不同状态，且不得误判为短信弹窗。
    assert entry.inspect_screen(frame, [_line("「嗯呢」乐园交响·序奏", 200, 260), _line("查看三月七的短信", 200, 310)]) == "march_sms_prompt"
    assert entry.inspect_screen(frame, [_line("二维市", 110, 28), _line("为三月七拍照留念", 200, 310), _line("24ms", 1855, 125)]) == "photo_walk"
    # 全部任务页含「为三月七拍照留念」或「查看艾莲的短信」时优先判为 quest_page，而非大世界/短信提示。
    assert entry.inspect_screen(
        frame,
        [_line("全部任务", 180, 60), _line("为三月七拍照留念", 500, 320), _line("前往", 1680, 960)],
    ) == "quest_page"
    assert entry.inspect_screen(
        frame,
        [_line("全部任务", 180, 60), _line("「嗯呢」乐园交响·回旋", 500, 260), _line("查看艾莲的短信", 500, 320), _line("前往", 1680, 960)],
    ) == "quest_page"
    # 异容所电视与电脑任务、交互提示、以及首场教学战「敌人详情」备战页。
    assert entry.inspect_screen(frame, [_line("异容所", 120, 40), _line("调查奇怪的电视", 200, 310)]) == "tv_quest"
    assert entry.inspect_screen(frame, [_line("异容所", 120, 40), _line("调查奇怪的电视", 200, 310), _line("电视机", 1260, 540)]) == "near_tv"
    assert entry.inspect_screen(frame, [_line("异容所", 120, 40), _line("调查神秘的电脑", 200, 310)]) == "computer_quest"
    assert entry.inspect_screen(frame, [_line("敌人详情", 260, 120), _line("开始战斗", 1720, 940)]) == "briefing"


def test_reply_march_sms_skip_fallback_and_passive_wait(monkeypatch):
    blank = _blank_bgr()
    plain_frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=blank, region=(0, 0, 1920, 1080), scale=1.0)
    reply_bgr = _blank_bgr()
    reply_bgr[695:825, 810:860] = (235, 235, 235)
    reply_frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=reply_bgr, region=(0, 0, 1920, 1080), scale=1.0)

    def _line(text, cx, cy):
        return dream_io.OcrLine(text, 0.99, cx, cy, (cx - 50, cy - 15, cx + 50, cy + 15))

    # 1. skip=True：大世界按 V -> 回退 message_hotkey('p') -> 回退 Esc -> 短信 -> 三月七 -> 3 轮回复 -> 已接取任务关闭等待 3.5s。
    seq = [
        (plain_frame, [_line("查看三月七的短信", 200, 300)]),
        (plain_frame, [_line("查看三月七的短信", 200, 300)]),
        (plain_frame, [_line("查看三月七的短信", 200, 300)]),
        (plain_frame, [_line("开拓等级 7", 1340, 260), _line("短信", 1500, 520)]),
        (plain_frame, [_line("请选择联系人", 1120, 520), _line("三月七", 360, 310)]),
        (reply_frame, [_line("三月七", 920, 220), _line("在吗在吗", 980, 420), _line("怎么了？", 1180, 740)]),
        (reply_frame, [_line("三月七", 920, 220), _line("拍个照嘛", 980, 460), _line("好的这就来", 1220, 780)]),
        (reply_frame, [_line("三月七", 920, 220), _line("我在桥那边", 980, 500), _line("马上出发", 1260, 820)]),
        (plain_frame, [_line("三月七", 920, 220), _line("已接取任务", 1150, 760)]),
        (plain_frame, [_line("为三月七拍照留念", 200, 300)]),
    ]
    idx = {"i": 0}
    keys = []
    clicks = []
    sleeps = []
    monkeypatch.setattr(entry, "wait_for_frame", lambda _t=20.0: seq[min(idx["i"], len(seq) - 1)][0])
    monkeypatch.setattr(entry, "ocr_frame", lambda _f: seq[min(idx["i"], len(seq) - 1)][1])
    monkeypatch.setattr(entry, "message_hotkey", lambda: "p")
    monkeypatch.setattr(entry, "press_key", lambda k, **kw: keys.append(k) or True)
    monkeypatch.setattr(entry, "click_xy", lambda _f, x, y: clicks.append((x, y)) or True)
    monkeypatch.setattr(entry, "sleep_work", lambda s: sleeps.append(s) or idx.__setitem__("i", idx["i"] + 1))

    assert entry.reply_march_sms(skip=True) is True
    assert keys == ["v", "p", "esc", "esc"]
    assert clicks == [(1500, 520), (360, 310), (1180, 740), (1220, 780), (1260, 820)]
    assert 3.5 in sleeps

    # 2. skip=True 弹窗模式：直接弹出「新消息通知 + 三月七」，3 轮回复后连续 3 帧无回复条，点右上角 X (1585, 224) 关闭并等 3.5s。
    modal_seq = [
        (reply_frame, [_line("新消息通知", 960, 200), _line("三月七", 960, 260), _line("怎么啦", 1200, 750)]),
        (plain_frame, [_line("新消息通知", 960, 200), _line("三月七", 960, 260)]),
        (plain_frame, [_line("新消息通知", 960, 200), _line("三月七", 960, 260)]),
        (plain_frame, [_line("新消息通知", 960, 200), _line("三月七", 960, 260)]),
        (plain_frame, [_line("「嗯呢」乐园交响·序奏", 960, 420), _line("开始", 960, 480)]),
    ]
    m_i = {"i": 0}
    m_clicks = []
    m_sleeps = []
    monkeypatch.setattr(entry, "wait_for_frame", lambda _t=20.0: modal_seq[min(m_i["i"], len(modal_seq) - 1)][0])
    monkeypatch.setattr(entry, "ocr_frame", lambda _f: modal_seq[min(m_i["i"], len(modal_seq) - 1)][1])
    monkeypatch.setattr(entry, "click_xy", lambda _f, x, y: m_clicks.append((x, y)) or True)
    monkeypatch.setattr(entry, "sleep_work", lambda s: m_sleeps.append(s) or m_i.__setitem__("i", m_i["i"] + 1))

    assert entry.reply_march_sms(skip=True) is True
    assert m_clicks == [(1200, 750), (1585, 224)]
    assert 3.5 in m_sleeps

    # 2b. skip=True 剧情右侧短信弹窗（白条位于 x∈[1180,1756]、选项 cx≈1450）也能准确点击回复。
    right_bgr = _blank_bgr()
    right_bgr[695:825, 1180:1240] = (230, 230, 230)
    right_frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=right_bgr, region=(0, 0, 1920, 1080), scale=1.0)
    right_seq = [
        (right_frame, [_line("三月七", 1180, 220), _line("在吗在吗", 1320, 320), _line("收到收到", 1450, 725)]),
        (plain_frame, [_line("任务完成", 960, 420)]),
    ]
    r_i = {"i": 0}
    r_clicks = []
    monkeypatch.setattr(entry, "wait_for_frame", lambda _t=20.0: right_seq[min(r_i["i"], len(right_seq) - 1)][0])
    monkeypatch.setattr(entry, "ocr_frame", lambda _f: right_seq[min(r_i["i"], len(right_seq) - 1)][1])
    monkeypatch.setattr(entry, "click_xy", lambda _f, x, y: r_clicks.append((x, y)) or True)
    monkeypatch.setattr(entry, "sleep_work", lambda _s: r_i.__setitem__("i", r_i["i"] + 1))
    assert entry.reply_march_sms(skip=True) is True
    assert r_clicks == [(1450, 725)]

    # 3. skip=False：静默等待用户读完并关闭，走 sleep_passive_story 且不发送任何键鼠输入。
    wait_seq = [
        [_line("查看三月七的短信", 200, 300)],
        [_line("新消息通知", 960, 200), _line("三月七", 960, 260)],
        [_line("为三月七拍照留念", 200, 300)],
    ]
    w_i = {"i": 0}
    w_keys = []
    w_clicks = []
    passive_calls = []
    monkeypatch.setattr(entry, "wait_for_frame", lambda _t=20.0: plain_frame)
    monkeypatch.setattr(entry, "ocr_frame", lambda _f: wait_seq[min(w_i["i"], len(wait_seq) - 1)])
    monkeypatch.setattr(entry, "press_key", lambda k, **kw: w_keys.append(k) or True)
    monkeypatch.setattr(entry, "click_xy", lambda _f, x, y: w_clicks.append((x, y)) or True)
    monkeypatch.setattr(
        entry,
        "sleep_passive_story",
        lambda s: passive_calls.append(s) or w_i.__setitem__("i", w_i["i"] + 1),
    )

    assert entry.reply_march_sms(skip=False) is True
    assert w_keys == [] and w_clicks == []
    assert len(passive_calls) == 2


def test_skip_story_clicks_shoot_option_and_exits_on_enemy_details(monkeypatch):
    from utils.autoplot_detector import SceneDetector

    blank = _blank_bgr()
    frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=blank, region=(0, 0, 1920, 1080), scale=1.0)
    seq = [
        [dream_io.OcrLine("（开始拍摄）", 0.99, 1320, 720, (1240, 705, 1400, 735))],
        [dream_io.OcrLine("敌人详情", 0.99, 260, 120, (200, 105, 320, 135)),
         dream_io.OcrLine("开始战斗", 0.99, 1720, 940, (1660, 925, 1780, 955))],
    ]
    idx = {"i": 0}
    clicks = []
    monkeypatch.setattr(dream_io, "wait_for_frame", lambda _t=30.0: frame)
    monkeypatch.setattr(dream_io, "ocr_frame", lambda _f: seq[min(idx["i"], len(seq) - 1)])
    monkeypatch.setattr(dream_io, "click_xy", lambda _f, x, y: clicks.append((x, y)) or True)
    monkeypatch.setattr(dream_io, "sleep_work", lambda _s: idx.__setitem__("i", idx["i"] + 1))
    monkeypatch.setattr(SceneDetector, "detect_skip_button", staticmethod(lambda: False))
    monkeypatch.setattr(SceneDetector, "has_dialog_options", staticmethod(lambda: False))
    monkeypatch.setattr(SceneDetector, "is_dialog_scene", staticmethod(lambda: False))

    assert dream_io.skip_story(max_seconds=10.0, skip=True) == "event"
    assert clicks == [(1320, 720)]

    # 未开启跳过剧情时：在「（开始拍摄）」静默等待不点击，进入「敌人详情」直接返回 event。
    idx["i"] = 0
    clicks.clear()
    passive = []
    monkeypatch.setattr(dream_io, "is_story_dialogue_active", lambda: False)
    monkeypatch.setattr(
        dream_io,
        "sleep_passive_story",
        lambda s: passive.append(s) or idx.__setitem__("i", idx["i"] + 1),
    )
    assert dream_io.skip_story(max_seconds=10.0, skip=False) == "event"
    assert clicks == []
    assert len(passive) == 1


def test_enter_dreamland_bridge_calibration_teleport_and_walk_success(monkeypatch):
    blank = _blank_bgr()
    frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=blank, region=(0, 0, 1920, 1080), scale=1.0)

    def _line(text, cx, cy):
        return dream_io.OcrLine(text, 0.99, cx, cy, (cx - 50, cy - 15, cx + 50, cy + 15))

    photo_world = [_line("二维市", 110, 28), _line("为三月七拍照留念", 200, 300), _line("24ms", 1855, 125)]
    # 完整流程：处于「为三月七拍照留念」尚未校准传送 -> Esc -> 旅情事记 -> 侧栏相乐园游梦记 -> 活动卡(漏首字) -> 全部任务前往
    # -> 地图导航前往 -> 是否传送至附近？确认 -> 落位桥头 -> 笔直按住 W 走 6 段进入「（开始拍摄）」剧情 -> skip_story -> 首场教学战。
    screens = [
        photo_world,
        [_line("开拓等级 7", 1340, 260), _line("旅情事记", 1350, 530)],
        [_line("旅情事记", 135, 52), _line("活动札记", 145, 82), _line("相乐园游梦记", 140, 410)],
        [_line("相乐园游梦记", 140, 410), _line("「嗯呢」乐园交响！", 1640, 936)],
        [_line("全部任务", 180, 60), _line("为三月七拍照留念", 500, 300), _line("前往", 1680, 960)],
        [_line("导航", 1500, 120), _line("前往", 1680, 960)],
        [_line("是否传送至附近？", 960, 500), _line("取消", 760, 670), _line("确认", 1160, 670)],
        photo_world,  # 校准落位后触发 _walk_bridge_to_march
        photo_world,  # W 第 1 段后仍在桥上
        photo_world,  # W 第 2 段后仍在桥上
        photo_world,  # W 第 3 段后仍在桥上
        photo_world,  # W 第 4 段后仍在桥上
        photo_world,  # W 第 5 段后仍在桥上
        [_line("（开始拍摄）", 1320, 720)],  # W 第 6 段后脱离大世界进入序奏剧情
        [_line("（开始拍摄）", 1320, 720)],  # 回到 enter_dreamland 交由 skip_story 推进
        [_line("敌人详情", 260, 120), _line("开始战斗", 1720, 940)],
    ]
    idx = {"i": 0}
    clock = [0.0]
    keys = []
    clicks = []
    skip_calls = []

    def next_ocr(_f):
        out = screens[min(idx["i"], len(screens) - 1)]
        idx["i"] += 1
        return out

    def fake_sleep(sec):
        # 故意放慢每步消耗以验证正常推进前置里程碑时会刷新局部计时，不误触 90s 超时。
        clock[0] += max(sec, 10.0)

    def fake_skip(**kw):
        skip_calls.append(kw)
        clock[0] += 30.0
        return "event"

    monkeypatch.setattr(entry, "wait_for_frame", lambda _t=30.0: frame)
    monkeypatch.setattr(entry, "ocr_frame", next_ocr)
    monkeypatch.setattr(entry, "work_clock", lambda: clock[0])
    monkeypatch.setattr(entry, "sleep_work", fake_sleep)
    monkeypatch.setattr(entry, "press_key", lambda k, **kw: keys.append((k, kw.get("hold"))) or True)
    monkeypatch.setattr(entry, "click_xy", lambda _f, x, y: clicks.append((x, y)) or True)
    monkeypatch.setattr(entry, "skip_story", fake_skip)

    assert entry.enter_dreamland(timeout=90.0) == "briefing"
    # 总耗时已超过 90s，但因前置里程碑持续推进并刷新局部计时，绝不误报超时。
    assert clock[0] > 90.0
    # 首次进入 photo_walk 先按 Esc 校准传送，落位后再连续 6 段 W(2.5s)，全程无任何转向操作。
    assert keys[0] == ("esc", 0.2)
    assert keys[1:] == [("w", 2.5)] * 6
    assert clicks == [(1350, 530), (140, 410), (1640, 936), (1680, 960), (1680, 960), (1160, 670)]
    assert len(skip_calls) == 1 and skip_calls[0]["allow_fmv_wait"] is True


def test_enter_dreamland_bridge_walk_failure_retries_once_then_raises_prerequisite(monkeypatch):
    blank = _blank_bgr()
    frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=blank, region=(0, 0, 1920, 1080), scale=1.0)

    def _line(text, cx, cy):
        return dream_io.OcrLine(text, 0.99, cx, cy, (cx - 50, cy - 15, cx + 50, cy + 15))

    photo_world = [_line("二维市", 110, 28), _line("为三月七拍照留念", 200, 300), _line("24ms", 1855, 125)]
    tp_chain = [
        [_line("开拓等级 7", 1340, 260), _line("旅情事记", 1350, 530)],
        [_line("相乐园游梦记", 140, 410), _line("「嗯呢」乐园交响！", 1640, 936)],
        [_line("全部任务", 180, 60), _line("为三月七拍照留念", 500, 300), _line("前往", 1680, 960)],
        [_line("导航", 1500, 120), _line("前往", 1680, 960)],
        [_line("是否传送至附近？", 960, 500), _line("确认", 1160, 670)],
    ]
    # 首次校准传送 -> 9 段 W 均失败 -> 允许重走一次校准传送 -> 再次 9 段 W 均失败 -> 抛出 PrerequisiteRequired。
    screens = [photo_world, *tp_chain, photo_world, *([photo_world] * 9), *tp_chain, photo_world, *([photo_world] * 9)]
    idx = {"i": 0}
    keys = []
    confirm_clicks = []

    def next_ocr(_f):
        out = screens[min(idx["i"], len(screens) - 1)]
        idx["i"] += 1
        return out

    def fake_click(_f, x, y):
        if (x, y) == (1160, 670):
            confirm_clicks.append((x, y))
        return True

    monkeypatch.setattr(entry, "wait_for_frame", lambda _t=30.0: frame)
    monkeypatch.setattr(entry, "ocr_frame", next_ocr)
    monkeypatch.setattr(entry, "sleep_work", lambda _s: None)
    monkeypatch.setattr(entry, "press_key", lambda k, **kw: keys.append((k, kw.get("hold"))) or True)
    monkeypatch.setattr(entry, "click_xy", fake_click)

    with pytest.raises(dream_io.PrerequisiteRequired) as exc_info:
        entry.enter_dreamland(timeout=90.0)

    assert exc_info.value.reason == "dreamland_prerequisite_failed"
    assert "序奏" in str(exc_info.value) and "深潜探索-二维市区" in str(exc_info.value)
    assert len(confirm_clicks) == 2
    assert keys.count(("w", 2.5)) == 18


def test_enter_dreamland_hideout_tv_and_computer_walk_and_failure(monkeypatch):
    blank = _blank_bgr()
    frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=blank, region=(0, 0, 1920, 1080), scale=1.0)

    def _line(text, cx, cy):
        return dream_io.OcrLine(text, 0.99, cx, cy, (cx - 50, cy - 15, cx + 50, cy + 15))

    tv_world = [_line("异容所", 120, 40), _line("调查奇怪的电视", 200, 300)]
    near_tv = [_line("异容所", 120, 40), _line("调查奇怪的电视", 200, 300), _line("电视机", 1260, 540)]
    comp_world = [_line("异容所", 120, 40), _line("调查神秘的电脑", 200, 300)]
    near_comp = [_line("异容所", 120, 40), _line("调查神秘的电脑", 200, 300), _line("神秘的电脑", 1260, 540)]
    cutscene = [_line("电视里传出了奇怪的声音", 960, 920)]
    forum_key_post = [_line("狸狸情报网", 240, 80), _line("▲", 1500, 280), _line("查看", 1560, 280)]

    # 1. 成功路径：电视直走 2 步命中「电视机」-> 按 F -> skip_story -> 电脑直走 1 步命中「神秘的电脑」-> 按 F -> skip_story -> 狸狸情报网关键帖。
    screens = [
        tv_world,      # enter_dreamland 识别 tv_quest
        tv_world,      # TV walk 第 1 步
        near_tv,       # TV walk 第 2 步出现「电视机」-> 停止直走并按 F
        cutscene,      # 按 F 后进入剧情 -> 调用 skip_story
        comp_world,    # skip_story 结束后核验已切到「调查神秘的电脑」
        comp_world,    # enter_dreamland 识别 computer_quest
        near_comp,     # Computer walk 第 1 步出现「神秘的电脑」-> 停止直走并按 F
        cutscene,      # 按 F 后进入剧情 -> 调用 skip_story
        forum_key_post,  # skip_story 结束后直达狸狸情报网关键帖
        forum_key_post,  # enter_dreamland 返回 forum
    ]
    idx = {"i": 0}
    keys = []
    skip_cnt = {"n": 0}

    def next_ocr(_f):
        out = screens[min(idx["i"], len(screens) - 1)]
        idx["i"] += 1
        return out

    monkeypatch.setattr(entry, "wait_for_frame", lambda _t=30.0: frame)
    monkeypatch.setattr(entry, "ocr_frame", next_ocr)
    monkeypatch.setattr(entry, "sleep_work", lambda _s: None)
    monkeypatch.setattr(entry, "interact_hotkey", lambda: "f")
    monkeypatch.setattr(entry, "press_key", lambda k, **kw: keys.append((k, kw.get("hold"))) or True)
    monkeypatch.setattr(entry, "skip_story", lambda **_kw: skip_cnt.__setitem__("n", skip_cnt["n"] + 1) or "overworld")

    assert entry.enter_dreamland(timeout=90.0) == "forum"
    assert keys == [("w", 2.4), ("w", 2.4), ("f", 0.2), ("w", 2.1), ("f", 0.2)]
    assert skip_cnt["n"] == 2

    # 2. 失败路径：电视走满 3 步 + 兜底按 F 仍停在「调查奇怪的电视」-> 抛 PrerequisiteRequired。
    fail_keys = []
    monkeypatch.setattr(entry, "ocr_frame", lambda _f: tv_world)
    monkeypatch.setattr(entry, "press_key", lambda k, **kw: fail_keys.append((k, kw.get("hold"))) or True)
    with pytest.raises(dream_io.PrerequisiteRequired) as exc_tv:
        entry.enter_dreamland(timeout=90.0)
    assert exc_tv.value.reason == "dreamland_prerequisite_failed"
    assert fail_keys == [("w", 2.4), ("w", 2.4), ("w", 2.4), ("f", 0.2)]

    # 3. 失败路径：电脑走满 3 步 + 兜底按 F 仍停在「调查神秘的电脑」-> 抛 PrerequisiteRequired。
    comp_fail_keys = []
    monkeypatch.setattr(entry, "ocr_frame", lambda _f: comp_world)
    monkeypatch.setattr(entry, "press_key", lambda k, **kw: comp_fail_keys.append((k, kw.get("hold"))) or True)
    with pytest.raises(dream_io.PrerequisiteRequired) as exc_comp:
        entry.enter_dreamland(timeout=90.0)
    assert exc_comp.value.reason == "dreamland_prerequisite_failed"
    assert comp_fail_keys == [("w", 2.1), ("w", 2.1), ("w", 2.1), ("f", 0.2)]


def test_reply_ellen_sms_ignores_centered_chat_background_bubble(monkeypatch):
    # 实机复现（Asia 3-4 战后艾莲居中短信）：左侧栏灰黑、聊天区背景浅灰（x∈[1180,1240] mean≈214），
    # 无待选回复条（x∈[810,860] mean≈168），艾莲最后一条气泡「你快点来吧」正好落在 (1004, 782)。
    # 绝不能把居中弹窗聊天底灰误判成右侧回复白条而死循环点气泡，应等待 7 轮后点 X (1585, 224) 正常关闭！
    bgr = _blank_bgr((168, 168, 168))
    bgr[695:825, 1180:1240] = (214, 214, 214)  # 居中弹窗聊天区浅灰底
    frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=bgr, region=(0, 0, 1920, 1080), scale=1.0)

    def _line(text, cx, cy):
        return dream_io.OcrLine(text, 0.99, cx, cy, (cx - 50, cy - 15, cx + 50, cy + 15))

    modal_lines = [
        _line("新消息通知", 386, 235),
        _line("艾莲", 828, 206),
        _line("艾莲", 941, 731),
        _line("你快点来吧", 1004, 782),
    ]
    after_lines = [
        _line("异容所", 120, 40),
        _line("应邀找到艾莲", 200, 320),
    ]
    clicks = []
    closed = {"flag": False}

    def fake_click(_f, x, y):
        clicks.append((x, y))
        if (x, y) == (1585, 224):
            closed["flag"] = True
        return True

    monkeypatch.setattr(entry, "wait_for_frame", lambda _t=20.0: frame)
    monkeypatch.setattr(entry, "ocr_frame", lambda _f: after_lines if closed["flag"] else modal_lines)
    monkeypatch.setattr(entry, "click_xy", fake_click)
    monkeypatch.setattr(entry, "sleep_work", lambda _s: None)

    assert entry.reply_ellen_sms(max_seconds=30.0, skip=True) is True
    assert clicks == [(1585, 224)]


def test_reply_march_sms_right_story_modal_and_stale_guard(monkeypatch):
    # 右侧剧情短信弹窗（无「新消息通知」，右上角 X (1740,240) 亮底，白条位于 x∈[1180,1240]）：
    # 1. 真实回复白条可正常点击，看到「对话结束」后点 (1740, 240) 关闭。
    bgr = _blank_bgr((60, 60, 60))
    bgr[200:260, 1700:1780] = (225, 225, 225)
    bgr[695:825, 1180:1240] = (240, 240, 240)
    frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=bgr, region=(0, 0, 1920, 1080), scale=1.0)

    def _line(text, cx, cy):
        return dream_io.OcrLine(text, 0.99, cx, cy, (cx - 60, cy - 15, cx + 60, cy + 15))

    screens = [
        [_line("今天也是三月七", 1320, 220), _line("这是个很长的故事", 1450, 760)],
        [_line("今天也是三月七", 1320, 220), _line("对话结束", 1450, 860)],
        [_line("二维市", 120, 40)],
    ]
    idx = {"i": 0}
    clicks = []

    def next_ocr(_f):
        out = screens[min(idx["i"], len(screens) - 1)]
        idx["i"] += 1
        return out

    monkeypatch.setattr(entry, "wait_for_frame", lambda _t=20.0: frame)
    monkeypatch.setattr(entry, "ocr_frame", next_ocr)
    monkeypatch.setattr(entry, "click_xy", lambda _f, x, y: clicks.append((x, y)) or True)
    monkeypatch.setattr(entry, "sleep_work", lambda _s: None)

    assert entry.reply_march_sms(max_seconds=30.0, skip=True) is True
    assert clicks == [(1450, 760), (1740, 240)]


def test_ensure_hub_resets_budget_after_long_entry_chain(monkeypatch):
    # 实机复现（Asia 尾声对话 + 3 轮三月七短信 + 传送进电脑耗时 97s 落地到无尽教学弹窗）：
    # enter_dreamland 耗时超过初始预算后正常落地到已知界面时，_ensure_hub 必须重置后续预算完成弹窗关闭并返回主界面。
    blank = _blank_bgr((70, 60, 55))
    frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=blank, region=(0, 0, 1920, 1080), scale=1.0)
    clock = [0.0]
    enter_calls = {"n": 0}
    dismissed = {"n": 0}

    def fake_enter(timeout=90.0, echo=None):
        enter_calls["n"] += 1
        if enter_calls["n"] == 1:
            clock[0] += 97.0  # 模拟尾声剧情+短信+传送耗时 97s
            return "hub"
        clock[0] += 1.0
        return "hub"

    monkeypatch.setattr(flow, "work_clock", lambda: clock[0])
    monkeypatch.setattr(flow, "enter_dreamland", fake_enter)
    monkeypatch.setattr(flow, "wait_for_frame", lambda _t=20.0: frame)
    monkeypatch.setattr(flow, "ocr_frame", lambda _f: [dream_io.OcrLine("深潜探索", 0.99, 1404, 598, (1335, 578, 1474, 618))])
    monkeypatch.setattr(flow, "has_tutorial_modal", lambda _bgr: dismissed["n"] == 0)
    monkeypatch.setattr(
        flow,
        "handle_modal_or_banner",
        lambda _f, _ls, echo=None: dismissed.__setitem__("n", dismissed["n"] + 1) or "dismissed",
    )

    out = flow._ensure_hub(timeout=75.0)
    assert out is frame
    assert enter_calls["n"] == 2
    assert dismissed["n"] == 1


def test_run_story_chapters_switches_from_endless_tab_via_ocr_fallback(monkeypatch):
    # 复现 #1715 日志现场：深潜探索页落在了「无尽模式」分页（OCR 含「暂无记录」），
    # 即使黄色胶囊未命中 detect_endless_tab_active，也必须识别并点「剧情模式」切回；切回后三区带绿勾即正常返回 True。
    endless_bgr = _blank_bgr((40, 40, 40))
    story_cleared_bgr = _blank_bgr((40, 40, 40))
    for _name, _al, rx, ry, _tot in flow.CHAPTER_REGIONS:
        cv2.circle(story_cleared_bgr, (rx, ry - 184), 16, (50, 215, 70), -1)

    hub_frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=_blank_bgr(), region=(0, 0, 1920, 1080), scale=1.0)
    endless_frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=endless_bgr, region=(0, 0, 1920, 1080), scale=1.0)
    story_frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=story_cleared_bgr, region=(0, 0, 1920, 1080), scale=1.0)

    def _line(text, cx, cy):
        return dream_io.OcrLine(text, 0.99, cx, cy, (cx - 50, cy - 15, cx + 50, cy + 15))

    endless_lines = [
        _line("深潜探索", 120, 40),
        _line("剧情模式", 802, 130),
        _line("无尽模式", 1120, 130),
        _line("二维市区", 411, 640),
        _line("暂无记录", 411, 690),
        _line("千星沙滩", 1522, 715),
    ]
    story_lines = [
        _line("深潜探索", 120, 40),
        _line("剧情模式", 802, 130),
        _line("无尽模式", 1120, 130),
        _line("二维市区", 411, 640),
        _line("绘世学院", 987, 454),
        _line("千星沙滩", 1522, 715),
    ]

    state = {"tab": "endless"}
    clicks = []

    def fake_click(_f, x, y):
        clicks.append((round(x), round(y)))
        if (round(x), round(y)) == (802, 130):
            state["tab"] = "story"
        return True

    monkeypatch.setattr(flow, "_ensure_hub", lambda **_kw: hub_frame)
    monkeypatch.setattr(flow, "click_xy", fake_click)
    monkeypatch.setattr(flow, "sleep_work", lambda _s: None)
    monkeypatch.setattr(flow, "wait_for_frame", lambda _t=20.0: endless_frame if state["tab"] == "endless" else story_frame)
    monkeypatch.setattr(flow, "ocr_frame", lambda f: endless_lines if f is endless_frame else story_lines)

    assert flow.run_story_chapters(max_stages=5) is True
    assert clicks == [(1404, 598), (802, 130), (1858, 65)]


def test_run_story_chapters_stays_in_list_and_skips_unenterable_chapter(monkeypatch):
    # 复现 #1715：前两区已绿勾、点击「千星沙滩」后仍停留在「深潜探索」列表页时：
    # 1. 不误点右上角返回键退回主页，也不反复进出主页；
    # 2. 限次重试（第 2 次改点 OCR 标签）仍进不去后跳过该区域，最后退出深潜探索返回 False（不误称全通）。
    dd_bgr = _blank_bgr((40, 40, 40))
    for name, _al, rx, ry, _tot in flow.CHAPTER_REGIONS:
        if name != "千星沙滩":
            cv2.circle(dd_bgr, (rx, ry - 184), 16, (50, 215, 70), -1)

    hub_frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=_blank_bgr(), region=(0, 0, 1920, 1080), scale=1.0)
    dd_frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=dd_bgr, region=(0, 0, 1920, 1080), scale=1.0)

    def _line(text, cx, cy):
        return dream_io.OcrLine(text, 0.99, cx, cy, (cx - 50, cy - 15, cx + 50, cy + 15))

    dd_lines = [
        _line("深潜探索", 120, 40),
        _line("剧情模式", 802, 130),
        _line("无尽模式", 1120, 130),
        _line("二维市区", 411, 640),
        _line("绘世学院", 987, 454),
        _line("千星沙滩", 1510, 742),
    ]

    hub_calls = {"n": 0}
    clicks = []
    logs = []

    def fake_hub(**_kw):
        hub_calls["n"] += 1
        return hub_frame

    monkeypatch.setattr(flow, "_ensure_hub", fake_hub)
    monkeypatch.setattr(flow, "click_xy", lambda _f, x, y: clicks.append((round(x), round(y))) or True)
    monkeypatch.setattr(flow, "sleep_work", lambda _s: None)
    monkeypatch.setattr(flow, "wait_for_frame", lambda _t=20.0: dd_frame)
    monkeypatch.setattr(flow, "ocr_frame", lambda _f: dd_lines)

    assert flow.run_story_chapters(max_stages=14, echo=logs.append) is False
    # 只进过一次活动主页 -> 深潜探索，中间未误点返回退主页，仅在跳过千星沙滩结束时点一次 (1858, 65) 退出。
    assert hub_calls["n"] == 1
    assert clicks == [(1404, 598), (1522, 715), (1510, 742), (1858, 65)]
    assert not any("已全部通关" in m for m in logs)
    assert any("跳过该区域" in m for m in logs)


def test_run_story_chapters_skips_detail_page_without_start_button(monkeypatch):
    # 已真正进入「信号追踪」详情页但没有「开始深潜」按钮时，按区域限制重试 2 次后跳过并退出，不陷入 28 次死循环。
    dd_bgr = _blank_bgr((40, 40, 40))
    for name, _al, rx, ry, _tot in flow.CHAPTER_REGIONS:
        if name != "千星沙滩":
            cv2.circle(dd_bgr, (rx, ry - 184), 16, (50, 215, 70), -1)

    hub_frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=_blank_bgr(), region=(0, 0, 1920, 1080), scale=1.0)
    dd_frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=dd_bgr, region=(0, 0, 1920, 1080), scale=1.0)
    sig_frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=_blank_bgr((30, 30, 30)), region=(0, 0, 1920, 1080), scale=1.0)

    def _line(text, cx, cy):
        return dream_io.OcrLine(text, 0.99, cx, cy, (cx - 50, cy - 15, cx + 50, cy + 15))

    dd_lines = [
        _line("深潜探索", 120, 40),
        _line("剧情模式", 802, 130),
        _line("无尽模式", 1120, 130),
        _line("千星沙滩", 1522, 715),
    ]
    sig_lines = [_line("信号追踪", 120, 40), _line("千星沙滩", 320, 120)]

    screen = {"cur": "dd"}
    hub_calls = {"n": 0}
    clicks = []

    def fake_hub(**_kw):
        hub_calls["n"] += 1
        return hub_frame

    def fake_click(_f, x, y):
        pt = (round(x), round(y))
        clicks.append(pt)
        if pt == (1404, 598):
            screen["cur"] = "dd"
        elif pt == (1522, 715):
            screen["cur"] = "sig"
        elif pt == (1858, 65):
            screen["cur"] = "dd" if screen["cur"] == "sig" else "hub"
        return True

    monkeypatch.setattr(flow, "_ensure_hub", fake_hub)
    monkeypatch.setattr(flow, "click_xy", fake_click)
    monkeypatch.setattr(flow, "sleep_work", lambda _s: None)
    monkeypatch.setattr(flow, "wait_for_frame", lambda _t=20.0: sig_frame if screen["cur"] == "sig" else dd_frame)
    monkeypatch.setattr(flow, "ocr_frame", lambda f: sig_lines if f is sig_frame else dd_lines)

    assert flow.run_story_chapters(max_stages=14) is False
    assert hub_calls["n"] == 1
    assert clicks == [(1404, 598), (1522, 715), (1858, 65), (1522, 715), (1858, 65), (1858, 65)]


def test_run_story_chapters_recovers_delayed_signal_trace_without_stale_click(monkeypatch):
    # 慢端/云游戏转场延迟场景：点击「千星沙滩」1.6s 后抓到的第一帧仍是「深潜探索」列表页，
    # 但下一轮重抓实时帧时页面已切进「信号追踪」并露出「开始深潜」；必须直接点击「开始深潜」开战，绝不拿旧帧坐标盲点列表。
    dd_bgr = _blank_bgr((40, 40, 40))
    cleared_bgr = _blank_bgr((40, 40, 40))
    for name, _al, rx, ry, _tot in flow.CHAPTER_REGIONS:
        cv2.circle(cleared_bgr, (rx, ry - 184), 16, (50, 215, 70), -1)
        if name != "千星沙滩":
            cv2.circle(dd_bgr, (rx, ry - 184), 16, (50, 215, 70), -1)

    hub_frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=_blank_bgr(), region=(0, 0, 1920, 1080), scale=1.0)
    dd_frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=dd_bgr, region=(0, 0, 1920, 1080), scale=1.0)
    cleared_frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=cleared_bgr, region=(0, 0, 1920, 1080), scale=1.0)
    sig_frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=_blank_bgr((30, 30, 30)), region=(0, 0, 1920, 1080), scale=1.0)

    def _line(text, cx, cy):
        return dream_io.OcrLine(text, 0.99, cx, cy, (cx - 50, cy - 15, cx + 50, cy + 15))

    dd_lines = [
        _line("深潜探索", 120, 40),
        _line("剧情模式", 802, 130),
        _line("无尽模式", 1120, 130),
        _line("千星沙滩", 1510, 742),
    ]
    sig_lines = [_line("信号追踪", 120, 40), _line("开始深潜", 1600, 920)]

    frames_seq = [
        (dd_frame, dd_lines),       # 1) 初次进深潜探索
        (dd_frame, dd_lines),       # 2) 点完千星沙滩 1.6s 后抓到的转场前旧帧
        (sig_frame, sig_lines),     # 3) 下一轮重抓实时帧：已切进信号追踪并露出开始深潜！
        (hub_frame, [_line("深潜探索", 1404, 598), _line("狸狸情报网", 1420, 753), _line("危机悬赏", 1786, 969)]),  # 4) 战后退出核对
        (hub_frame, [_line("深潜探索", 1404, 598), _line("狸狸情报网", 1420, 753), _line("危机悬赏", 1786, 969)]),  # 5) 战后 after_kind
        (cleared_frame, dd_lines),  # 6) 再次进深潜探索已三区全绿勾
        (cleared_frame, dd_lines),  # 7) 二次确认
    ]
    idx = {"i": 0}
    clicks = []
    battles = []

    def next_frame(_t=20.0):
        f = frames_seq[min(idx["i"], len(frames_seq) - 1)][0]
        idx["i"] += 1
        return f

    def ocr_of(f):
        pos = max(0, min(idx["i"] - 1, len(frames_seq) - 1))
        return frames_seq[pos][1]

    monkeypatch.setattr(flow, "_ensure_hub", lambda **_kw: hub_frame)
    monkeypatch.setattr(flow, "click_xy", lambda _f, x, y: clicks.append((round(x), round(y))) or True)
    monkeypatch.setattr(flow, "sleep_work", lambda _s: None)
    monkeypatch.setattr(flow, "wait_for_frame", next_frame)
    monkeypatch.setattr(flow, "ocr_frame", ocr_of)
    monkeypatch.setattr(
        flow,
        "run_battle",
        lambda **kw: battles.append(kw["allow_4star"]) or battle.BattleOutcome(status="victory", elapsed=10.0),
    )
    monkeypatch.setattr(flow, "skip_story", lambda **_kw: "event")

    assert flow.run_story_chapters(max_stages=5) is True
    assert battles == [True]
    # 点千星沙滩一次 -> 重抓实时帧直接命中「开始深潜」(1600, 920)，绝不出现对旧帧 (1510, 742) 的盲点！
    assert (1510, 742) not in clicks
    assert (1600, 920) in clicks


def test_capture_frame_supports_macos_webkit_cloud_session_without_selenium_driver(monkeypatch):
    import http.client
    import io
    import sys
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from module import config, game
    from module.automation import automation, screenshot
    from module.game.cloud import CloudGameController, CloudGamePaidTimeExhaustedError
    from module.game.cloud_webkit import WebKitCloudSession

    settings = SimpleNamespace(
        script_path=None,
        control_backend="cloud",
        ui_profile="pc_1080",
        game_title_name="星穹铁道",
        browser_type="webkit",
        browser_headless_enable=True,
        browser_persistent_enable=True,
        cloud_game_use_paid_time=False,
    )
    settings.get_value = lambda key, default=None: getattr(settings, key, default)
    monkeypatch.setattr(config, "cfg", settings)
    monkeypatch.setattr(screenshot, "cfg", settings)
    monkeypatch.setattr(dream_io.sys, "platform", "darwin")

    ctrl = CloudGameController(cfg=settings, logger=MagicMock())
    session = WebKitCloudSession(ctrl)
    ctrl._webkit_session = session

    buf = io.BytesIO()
    Image.new("RGB", (1920, 1080), (20, 40, 60)).save(buf, format="JPEG", quality=90)
    jpeg_bytes = buf.getvalue()

    fake_client = MagicMock()
    fake_client.pid = None
    fake_client.port = 19001
    fake_client.token = "tok-dreamland"
    fake_client.request_json.return_value = {"ok": True, "result": {"ok": True, "sent": False}, "renderGone": False}
    fake_client.request_binary.return_value = (
        jpeg_bytes,
        {"x-m7a-source-width": "1920", "x-m7a-source-height": "1080"},
        None,
    )
    session.client = fake_client

    assert ctrl.driver is None
    monkeypatch.setattr(game, "get_game_controller", lambda backend=None: ctrl)
    fake_auto = object.__new__(automation.Automation)
    fake_auto.screenshot = None
    fake_auto.screenshot_pos = None
    fake_auto.screenshot_scale_factor = 1
    monkeypatch.setitem(sys.modules, "module.automation", SimpleNamespace(auto=fake_auto))

    frame = dream_io.capture_frame()
    assert frame.bgr.shape == (1080, 1920, 3)
    assert frame.region == (0, 0, 1920, 1080)
    assert fake_auto.screenshot is frame.image

    # 瞬时 HTTP 协议异常转为 GameUnavailable，允许 wait_for_frame 重试恢复。
    fake_client.request_binary.side_effect = http.client.BadStatusLine("truncated")
    with pytest.raises(dream_io.GameUnavailable, match="截图暂时不可用"):
        dream_io.capture_frame()

    # 付费时长耗尽异常不能被吞为普通截图不可用。
    fake_client.request_binary.side_effect = CloudGamePaidTimeExhaustedError("paid_time_exhausted")
    with pytest.raises(CloudGamePaidTimeExhaustedError):
        dream_io.capture_frame()

    # WebKit 会话断开后，给出明确未连接提示且不再调用抓帧。
    fake_client.request_binary.reset_mock()
    fake_client.request_binary.side_effect = None
    session.client = None
    with pytest.raises(dream_io.GameUnavailable, match="尚未连接"):
        dream_io.capture_frame()
    fake_client.request_binary.assert_not_called()








def test_run_battle_enters_guide_battle_instead_of_returning_event(monkeypatch):
    # 复刻选完邦布/关闭教学弹窗后的压暗布阵引导画面：顶部 HUD 按钮被遮罩压暗导致 in_battle=False，
    # 但卡槽底条压暗 + 青色引导格仍在。旧逻辑空转 30 步后返回 event；修复后应进入主循环处理教学引导。
    bgr = _blank_bgr((35, 35, 35))
    for cell in ((0, 6), (1, 6)):
        rx, ry = vision.cell_xy(*cell)
        cv2.circle(bgr, (rx, ry - 6), 86, (215, 205, 45), 6)
    frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=bgr, region=(0, 0, 1920, 1080), scale=1.0)
    assert not vision.in_battle(bgr)
    assert battle._battle_with_guide_visible(frame)

    clock = {"now": 0.0}
    drags, logs = [], []
    lines = [dream_io.OcrLine("按住并拖动邦布到高亮位置", 0.99, 960, 260, (700, 245, 1220, 275))]
    monkeypatch.setattr(battle, "work_clock", lambda: clock["now"])
    monkeypatch.setattr(battle, "sleep_work", lambda sec: clock.__setitem__("now", clock["now"] + sec))
    monkeypatch.setattr(battle, "wait_for_frame", lambda _t=30.0: frame)
    monkeypatch.setattr(battle, "ocr_frame", lambda _f: lines)
    monkeypatch.setattr(battle, "drag_xy", lambda _f, *a, **_kw: drags.append(a) or True)
    monkeypatch.setattr(battle, "click_xy", lambda *_a, **_kw: True)
    monkeypatch.setattr(battle, "is_story_dialogue_active", lambda: False)

    outcome = battle.run_battle(max_seconds=3.0, allow_4star=True, echo=logs.append)
    assert outcome.status == "timeout"
    assert drags
    assert any("执行双圆环引导拖拽" in msg for msg in logs)


def _story_flow_fixture(monkeypatch):
    dd_bgr = _blank_bgr((40, 40, 40))
    for name, _al, rx, ry, _tot in flow.CHAPTER_REGIONS:
        if name != "绘世学院":
            cv2.circle(dd_bgr, (rx, ry - 184), 16, (50, 215, 70), -1)
    dd_frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=dd_bgr, region=(0, 0, 1920, 1080), scale=1.0)
    sig_frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=_blank_bgr((30, 30, 30)), region=(0, 0, 1920, 1080), scale=1.0)

    def _line(text, cx, cy):
        return dream_io.OcrLine(text, 0.99, cx, cy, (cx - 50, cy - 15, cx + 50, cy + 15))

    dd_lines = [
        _line("深潜探索", 120, 40),
        _line("剧情模式", 802, 130),
        _line("无尽模式", 1120, 130),
        _line("二维市区", 411, 640),
        _line("绘世学院", 987, 454),
        _line("千星沙滩", 1510, 742),
    ]
    sig_lines = [_line("信号追踪", 120, 40), _line("绘世学院", 320, 120), _line("开始深潜", 1600, 920)]
    state = {"screen": "dd"}
    clicks = []

    def fake_click(_f, x, y):
        pt = (round(x), round(y))
        clicks.append(pt)
        if pt == (987, 454):
            state["screen"] = "sig"
        return True

    monkeypatch.setattr(flow, "_ensure_hub", lambda **_kw: dd_frame if state["screen"] == "dd" else sig_frame)
    monkeypatch.setattr(flow, "click_xy", fake_click)
    monkeypatch.setattr(flow, "sleep_work", lambda _s: None)
    monkeypatch.setattr(flow, "wait_for_frame", lambda _t=20.0: sig_frame if state["screen"] == "sig" else dd_frame)
    monkeypatch.setattr(flow, "ocr_frame", lambda f: sig_lines if f is sig_frame else dd_lines)
    monkeypatch.setattr(flow, "skip_story", lambda **_kw: "event")
    return clicks, dd_frame, sig_frame


def test_run_story_chapters_stops_after_repeated_event_outcomes(monkeypatch):
    # 复刻「绘世学院」剧情战每轮约 58s 后返回 event、外层反复重进区域的空转：
    # 连续 3 次 event 必须抛出明确错误停止，而不是继续循环约 50 分钟。
    _clicks, _dd, _sig = _story_flow_fixture(monkeypatch)
    battles, logs = [], []
    monkeypatch.setattr(flow, "inspect_screen", lambda _f, _l: "other")
    monkeypatch.setattr(
        flow,
        "run_battle",
        lambda **kw: battles.append(kw) or battle.BattleOutcome(status="event", elapsed=57.8),
    )
    with pytest.raises(RuntimeError, match="连续 3 次未进入战斗就返回 event"):
        flow.run_story_chapters(max_stages=14, echo=logs.append)
    assert len(battles) == 3


def test_run_story_chapters_keeps_loadout_when_event_stays_in_briefing(monkeypatch):
    # event 后仍停在选人/布阵界面：沿用刚识别的编队继续同一关，而不是清空编队回外层重进。
    _clicks, _dd, _sig = _story_flow_fixture(monkeypatch)
    calls = []

    def fake_battle(**kw):
        calls.append(kw)
        if len(calls) == 1:
            return battle.BattleOutcome(
                status="event",
                elapsed=1.0,
                picked_combat=["dartboo", "avocaboo"],
                picked_tactical=["bagboo", "resonaboo"],
                is_pool=True,
            )
        raise StopIteration("captured")

    monkeypatch.setattr(flow, "run_battle", fake_battle)
    monkeypatch.setattr(flow, "inspect_screen", lambda _f, _l: "briefing")
    with pytest.raises(StopIteration):
        flow.run_story_chapters(max_stages=5)
    assert len(calls) == 2
    assert calls[1]["known_combat"] == ["dartboo", "avocaboo"]
    assert calls[1]["known_tactical"] == ["bagboo", "resonaboo"]
    assert calls[1]["known_pool"] is True


def test_overworld_hud_with_nav_hint_and_quest_tracking_is_not_map_teleport():
    # 实机大世界：右下角「导航」键提示 + 左侧「前往任务目标」曾被误判为 map_teleport，导致 enter_dreamland 原地死循环到超时。
    frame = dream_io.Frame(image=Image.new("RGB", (1920, 1080)), bgr=_blank_bgr(), region=(0, 0, 1920, 1080), scale=1.0)
    lines = [
        dream_io.OcrLine("异容所", 0.99, 91, 28, (60, 15, 122, 41)),
        dream_io.OcrLine("前往任务目标", 0.99, 182, 370, (120, 355, 244, 385)),
        dream_io.OcrLine("神秘的电脑", 0.99, 1278, 614, (1160, 599, 1396, 629)),
        dream_io.OcrLine("导航", 0.99, 1466, 1054, (1430, 1040, 1502, 1068)),
    ]
    assert entry.inspect_screen(frame, lines) == "near_computer"
    tp_lines = lines + [dream_io.OcrLine("前往", 0.99, 1680, 960, (1640, 945, 1720, 975))]
    assert entry.inspect_screen(frame, tp_lines) == "map_teleport"


def test_in_battle_accepts_pool_dark_dock_strip():
    # 实机千星沙滩泳池关：卡槽底条三通道均值约 21（旧下限 25 导致 in_battle 恒为 False，选完邦布后空转到 event）。
    bgr = _make_battle_hud(speed_2x=True, boss_hp=False)
    bgr[1025:1060, 500:1400] = (21, 21, 21)
    assert vision.in_battle(bgr)
    # 纯黑转场仍需排除。
    assert not vision.in_battle(np.zeros_like(bgr))
