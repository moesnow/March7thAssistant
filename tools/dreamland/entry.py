"""二相乐园游梦记的入口导航：从大世界、活动札记、任务/地图或异容所进入「『嗯呢』乐园交响！」主界面。"""
from __future__ import annotations

from typing import Callable

from tools.dreamland.io import (
    EpilogueWalkRequired,
    Frame,
    OcrLine,
    PrerequisiteRequired,
    click_xy,
    find_line,
    has_overworld_hud,
    interact_hotkey,
    joined_text,
    message_hotkey,
    ocr_frame,
    press_key,
    scroll_at,
    should_skip_story,
    skip_story,
    sleep_passive_story,
    sleep_work,
    wait_for_frame,
    work_clock,
)
from tools.dreamland.vision import detect_cyan_guide_cells, has_gold_4star_card, has_tutorial_modal, in_battle


def _prerequisite_error(detail: str = "") -> PrerequisiteRequired:
    suffix = f"（{detail}）" if detail else ""
    return PrerequisiteRequired(
        f"未能自动完成活动前置任务「『嗯呢』乐园交响·序奏」{suffix}，"
        "请先在游戏内手动完成前置任务「『嗯呢』乐园交响·序奏」并解锁「深潜探索-二维市区」后，再重新运行本任务。"
    )


def _is_march_sms_modal(lines: list[OcrLine], text: str) -> bool:
    """判断当前是否为三月七序奏短信弹窗（排除艾莲短信、大世界、任务页与剧情底部台词）。"""
    if "艾莲" in text:
        return False
    if "新消息通知" in text:
        return "三月七" in text or any(k in text for k in ("在吗在吗", "幻造种", "拍照", "已接取任务"))
    if any(
        k in text
        for k in (
            "查看三月七的短信",
            "为三月七拍照留念",
            "全部任务",
            "旅情事记",
            "活动札记",
            "深潜探索",
            "选择作战邦布",
            "敌人详情",
            "开始战斗",
            "调查奇怪的电视",
            "调查神秘的电脑",
            "开始拍摄",
            "请选择联系人",
            "是否传送",
            "导航",
        )
    ):
        return False
    if has_overworld_hud(lines):
        return False
    return any(
        200 <= ln.cy <= 850 and any(k in ln.text for k in ("今天也是三月七", "在吗在吗", "幻造种", "拍照", "照片"))
        for ln in lines
    )


def inspect_screen(frame: Frame, lines: list[OcrLine]) -> str:
    """识别当前所处界面类型，供入口导航和主流程状态机共用。"""
    if in_battle(frame.bgr) or has_gold_4star_card(frame.bgr):
        return "battle"
    if float(frame.bgr[1025:1060, 500:1400].mean()) < 75.0 and detect_cyan_guide_cells(frame.bgr):
        return "battle"
    text = joined_text(lines)

    if "新消息通知" in text and "艾莲" in text:
        return "sms_modal"
    if "请选择联系人" in text and "艾莲" in text:
        return "sms_modal"
    if "应邀找到艾莲" in text or ("回旋" in text and ("前往任务目标" in text or "二相乐园-二维市" in text)):
        return "epilogue_walk"
    if _is_march_sms_modal(lines, text):
        return "march_sms_modal"
    if "放弃并结算" in text and "保存并暂离" in text:
        return "endless_exit_modal"
    if "挑战失败" in text or "重新挑战" in text:
        return "defeat"
    if "挑战成功" in text or "退出关卡" in text:
        return "victory"
    if "选择作战邦布" in text or "敌人详情" in text or find_line(lines, "开始战斗", exact=True) is not None:
        return "briefing"
    if "限时奖励" in text and ("深潜专家" in text or "名誉传奇绳匠" in text):
        return "rewards"
    if "危机悬赏" in text and ("剧情模式" in text or "领取" in text):
        return "bounty"
    if "信号追踪" in text and "开始深潜" in text:
        return "signal_trace"
    if "深潜探索" in text and "狸狸情报网" in text and "危机悬赏" in text:
        return "hub"
    if "深潜探索" in text and "狸狸情报网" not in text and ("剧情模式" in text or "无尽模式" in text):
        return "deep_dive"
    if "狸狸情报网" in text and ("愿力危机特刊" in text or ("查看" in text and "▲" in text)):
        return "forum"
    # 实机 OCR 常将右侧大标题与侧栏艺术字首字「二」漏识为「相乐园游梦记」。
    if "乐园游梦记" in text and "乐园交响" in text:
        return "event_card"
    if find_line(lines, "旅情事记", x_range=(1200, 1900)) is not None and any(
        k in text for k in ("开拓等级", "均衡等级", "编队", "背包")
    ):
        return "phone_menu"
    if "活动札记" in text or find_line(lines, "旅情事记", x_range=(0, 500), y_range=(0, 180)) is not None:
        return "journal"
    if "是否传送" in text and ("确认" in text or "取消" in text):
        return "map_teleport"
    if "秘密基地" in text and "传送" in text:
        return "map_teleport"
    if "导航" in text and find_line(lines, "传送", "前往", x_range=(1400, 1900), y_range=(880, 1040)) is not None:
        # 大世界 HUD 同时有右下角「导航」键提示和左侧「前往任务目标」追踪，必须看到地图界面右下角的
        # 「传送/前往」按钮才算传送界面，否则会被误判成 map_teleport 而在大世界原地死循环。
        return "map_teleport"
    if "全部任务" in text and ("前往" in text or "追踪" in text):
        return "quest_page"
    if "界域定锚" in text and ("传送" in text or "前往" in text):
        return "map_teleport"
    if "查看艾莲的短信" in text:
        return "sms_prompt"
    if "查看三月七的短信" in text:
        return "march_sms_prompt"
    if find_line(lines, "神秘的电脑", x_range=(900, 1700)) is not None:
        return "near_computer"
    if find_line(lines, "电视机", x_range=(900, 1700)) is not None:
        return "near_tv"
    if "调查奇怪的电视" in text:
        return "tv_quest"
    if "调查神秘的电脑" in text:
        return "computer_quest"
    if "为三月七拍照留念" in text:
        return "photo_walk"
    if has_overworld_hud(lines):
        return "overworld"
    return "other"


def reply_ellen_sms(
    *,
    max_seconds: float = 55.0,
    echo: Callable[[str], None] | None = None,
    skip: bool | None = None,
) -> bool:
    """处理 3-4 战后「查看艾莲的短信」：开启跳过剧情时自动回复关闭，默认关闭时静默等待用户读完。"""
    log = echo or (lambda _m: None)
    do_skip = should_skip_story() if skip is None else bool(skip)
    started = work_clock()
    replied = False
    closed_modal = False
    idle = 0
    notified_wait = False
    open_attempts = 0
    in_inbox_chat = False
    last_reply_text = ""
    same_reply_clicks = 0

    while work_clock() - started < max_seconds:
        frame = wait_for_frame(20.0)
        lines = ocr_frame(frame)
        text = joined_text(lines)

        if "应邀找到艾莲" in text and "新消息通知" not in text and not in_inbox_chat:
            return True
        if not do_skip:
            if "查看艾莲的短信" in text or "新消息通知" in text or ("请选择联系人" in text and "艾莲" in text):
                if not notified_wait:
                    log("检测到艾莲短信（未开启跳过剧情），等待查看并关闭后自动继续...")
                    notified_wait = True
                started = work_clock()
                sleep_passive_story(0.8)
                continue
            if notified_wait:
                return True
            sleep_work(0.6)
            continue

        is_ellen_modal = "新消息通知" in text and "艾莲" in text
        is_ellen_inbox = in_inbox_chat and ("艾莲" in text or "已接取任务" in text)
        if (
            closed_modal
            and not is_ellen_modal
            and not is_ellen_inbox
            and "查看艾莲的短信" not in text
            and "请选择联系人" not in text
            and "开拓等级" not in text
        ):
            return True

        if find_line(lines, "短信", exact=True, x_range=(1200, 1900)) is not None and any(
            k in text for k in ("开拓等级", "均衡等级", "旅情事记")
        ):
            sms_tile = find_line(lines, "短信", exact=True, x_range=(1200, 1900))
            if sms_tile is not None:
                click_xy(frame, sms_tile.cx, sms_tile.cy)
                log("在手机菜单点击「短信」")
                sleep_work(1.2)
                continue
        if "请选择联系人" in text:
            ellen_contact = find_line(lines, "艾莲", x_range=(120, 780), y_range=(160, 960))
            if ellen_contact is not None:
                click_xy(frame, ellen_contact.cx, ellen_contact.cy)
                in_inbox_chat = True
                idle = 0
                log("在短信联系人列表点击「艾莲」")
                sleep_work(1.2)
                continue
            scroll_at(frame, 460, 540, -4)
            sleep_work(0.8)
            continue
        if "查看艾莲的短信" in text and "新消息通知" not in text and not in_inbox_chat:
            # 优先按 V（「阅读短信」提示键），未响应时回退玩家短信快捷键，再回退 Esc 手机菜单点「短信 -> 艾莲」。
            if open_attempts == 0:
                press_key("v", hold=0.2)
                log("按 V 打开艾莲短信")
            elif open_attempts == 1 and message_hotkey().lower() != "v":
                hotkey = message_hotkey()
                press_key(hotkey, hold=0.2)
                log(f"回退按 {hotkey.upper()} 打开艾莲短信")
            else:
                press_key("esc", hold=0.2)
                log("按 Esc 打开手机菜单查看艾莲短信")
            open_attempts += 1
            sleep_work(1.2)
            continue
        if is_ellen_modal or is_ellen_inbox:
            is_right_story_modal = (
                "新消息通知" not in text
                and not in_inbox_chat
                and float(frame.bgr[200:260, 1700:1780].mean()) > 170.0
            )
            if "已接取任务" in text or "对话结束" in text:
                if in_inbox_chat and "新消息通知" not in text:
                    press_key("esc", hold=0.2)
                    in_inbox_chat = False
                elif is_right_story_modal:
                    click_xy(frame, 1740, 240)  # 剧情右侧短信弹窗 X
                else:
                    click_xy(frame, 1585, 224)  # 常规居中短信弹窗 X
                log("艾莲短信已结束，关闭短信弹窗并等待横幅淡出")
                closed_modal = True
                replied = True
                idle = 0
                sleep_work(3.5)
                continue
            # 常规居中短信/收件箱白条仅检 x∈[810,860]（x∈[1180,1240] 在居中弹窗是聊天底灰，不能混检，否则会反复误点对方最后一条气泡）；
            # 剧情右侧弹窗无「新消息通知」且非收件箱，白条在 x∈[1180,1240]。
            if "新消息通知" not in text and not in_inbox_chat:
                has_reply_bar = float(frame.bgr[695:825, 1180:1240].mean()) > 205.0
                reply_x_min, reply_x_max = 1220, 1680
            else:
                has_reply_bar = float(frame.bgr[695:825, 810:860].mean()) > 205.0
                reply_x_min, reply_x_max = 1000, 1650
            reply_line = (
                next(
                    (
                        ln
                        for ln in lines
                        if reply_x_min <= ln.cx <= reply_x_max
                        and 685 <= ln.cy <= 850
                        and len(ln.text) >= 2
                        and ln.text not in ("艾莲", "三月七", "穹", "星", "新消息通知", "已接取任务")
                    ),
                    None,
                )
                if has_reply_bar
                else None
            )
            if reply_line is not None:
                if reply_line.text == last_reply_text:
                    same_reply_clicks += 1
                else:
                    last_reply_text = reply_line.text
                    same_reply_clicks = 1
                if same_reply_clicks <= 2:
                    click_xy(frame, reply_line.cx, reply_line.cy)
                    replied = True
                    idle = 0
                    log(f"回复艾莲短信：{reply_line.text}")
                    sleep_work(2.2)
                    continue
            idle += 1
            # 艾莲连续发多条气泡约耗时 5~6s，至少等 7 轮无回复条再关闭，避免提前打断未完对话。
            if idle >= 7:
                if in_inbox_chat and "新消息通知" not in text:
                    press_key("esc", hold=0.2)
                    in_inbox_chat = False
                elif is_right_story_modal:
                    click_xy(frame, 1740, 240)
                else:
                    click_xy(frame, 1585, 224)  # 右上角关闭按钮 X
                closed_modal = True
                log("关闭已结束的艾莲短信弹窗")
                sleep_work(2.0)
                continue
            sleep_work(0.8)
            continue
        if "新消息通知" in text and "艾莲" not in text:
            # 非艾莲发来的短信（例如三月七序奏短信）不自动误回复，直接交还上层处理。
            return replied
        sleep_work(0.6)
    return replied


def reply_march_sms(
    *,
    max_seconds: float = 55.0,
    echo: Callable[[str], None] | None = None,
    skip: bool | None = None,
) -> bool:
    """处理序奏「查看三月七的短信」：开启跳过剧情时自动回复并关闭，默认关闭时静默等待用户读完。"""
    log = echo or (lambda _m: None)
    do_skip = should_skip_story() if skip is None else bool(skip)
    started = work_clock()
    replied = False
    closed_modal = False
    idle = 0
    notified_wait = False
    open_attempts = 0
    in_inbox_chat = False
    last_reply_text = ""
    same_reply_clicks = 0

    while work_clock() - started < max_seconds:
        frame = wait_for_frame(20.0)
        lines = ocr_frame(frame)
        text = joined_text(lines)

        if "为三月七拍照留念" in text and "新消息通知" not in text and not in_inbox_chat:
            return True

        is_march_modal = _is_march_sms_modal(lines, text)
        is_march_inbox = (
            in_inbox_chat
            and "艾莲" not in text
            and (
                "三月七" in text
                or any(k in text for k in ("在吗在吗", "幻造种", "拍照", "已接取任务"))
            )
        )

        if not do_skip:
            is_march_sms = (
                "查看三月七的短信" in text
                or is_march_modal
                or ("请选择联系人" in text and "三月七" in text)
            )
            if is_march_sms:
                if not notified_wait:
                    log("检测到三月七短信（未开启跳过剧情），等待查看并关闭后自动继续...")
                    notified_wait = True
                started = work_clock()
                sleep_passive_story(0.8)
                continue
            if notified_wait:
                return True
            sleep_work(0.6)
            continue

        if closed_modal and not is_march_modal and not is_march_inbox:
            return True

        if find_line(lines, "短信", exact=True, x_range=(1200, 1900)) is not None and any(
            k in text for k in ("开拓等级", "均衡等级", "旅情事记")
        ):
            sms_tile = find_line(lines, "短信", exact=True, x_range=(1200, 1900))
            if sms_tile is not None:
                click_xy(frame, sms_tile.cx, sms_tile.cy)
                log("在手机菜单点击「短信」")
                sleep_work(1.2)
                continue

        if "请选择联系人" in text:
            march_contact = find_line(lines, "三月七", x_range=(120, 780), y_range=(160, 960))
            if march_contact is not None:
                click_xy(frame, march_contact.cx, march_contact.cy)
                in_inbox_chat = True
                idle = 0
                log("在短信联系人列表点击「三月七」")
                sleep_work(1.2)
                continue
            scroll_at(frame, 460, 540, -4)
            sleep_work(0.8)
            continue

        if "查看三月七的短信" in text and not is_march_modal and not in_inbox_chat:
            # 优先按 V（「阅读短信」提示键），未打开则回退玩家短信快捷键，再回退 Esc 手机菜单点「短信 → 三月七」。
            if open_attempts == 0:
                press_key("v", hold=0.2)
                log("按 V 打开三月七短信")
            elif open_attempts == 1 and message_hotkey().lower() != "v":
                hotkey = message_hotkey()
                press_key(hotkey, hold=0.2)
                log(f"回退按 {hotkey.upper()} 打开三月七短信")
            else:
                press_key("esc", hold=0.2)
                log("按 Esc 打开手机菜单查看三月七短信")
            open_attempts += 1
            sleep_work(1.2)
            continue

        if is_march_modal or is_march_inbox:
            is_right_story_modal = (
                "新消息通知" not in text
                and not in_inbox_chat
                and float(frame.bgr[200:260, 1700:1780].mean()) > 170.0
            )
            if "已接取任务" in text or "对话结束" in text:
                if in_inbox_chat and "新消息通知" not in text:
                    press_key("esc", hold=0.2)
                    in_inbox_chat = False
                elif is_right_story_modal:
                    click_xy(frame, 1740, 240)  # 剧情右侧短信弹窗右上角 X
                else:
                    click_xy(frame, 1585, 224)  # 常规居中短信弹窗右上角 X
                log("三月七短信已结束，关闭短信弹窗并等待横幅淡出")
                closed_modal = True
                replied = True
                idle = 0
                sleep_work(3.5)
                continue

            # 常规居中短信/收件箱仅检 x∈[810,860]；剧情右侧短信弹窗（无「新消息通知」且非收件箱）白条检 x∈[1180,1240]（避免居中弹窗底灰误触发）。
            if "新消息通知" not in text and not in_inbox_chat:
                has_reply_bar = float(frame.bgr[695:825, 1180:1240].mean()) > 205.0
                reply_x_min, reply_x_max = 1220, 1680
            else:
                has_reply_bar = (
                    float(frame.bgr[695:825, 810:860].mean()) > 205.0
                    or float(frame.bgr[740:845, 810:860].mean()) > 205.0
                )
                reply_x_min, reply_x_max = 1000, 1650
            reply_line = (
                next(
                    (
                        ln
                        for ln in lines
                        if reply_x_min <= ln.cx <= reply_x_max
                        and 685 <= ln.cy <= 850
                        and len(ln.text) >= 2
                        and ln.text not in ("艾莲", "三月七", "穹", "星", "新消息通知", "已接取任务")
                    ),
                    None,
                )
                if has_reply_bar
                else None
            )
            if reply_line is not None:
                if reply_line.text == last_reply_text:
                    same_reply_clicks += 1
                else:
                    last_reply_text = reply_line.text
                    same_reply_clicks = 1
                if same_reply_clicks <= 2:
                    click_xy(frame, reply_line.cx, reply_line.cy)
                    replied = True
                    idle = 0
                    log(f"回复三月七短信：{reply_line.text}")
                    sleep_work(2.2)
                    continue

            idle += 1
            if idle >= 3:
                if in_inbox_chat and "新消息通知" not in text:
                    press_key("esc", hold=0.2)
                    in_inbox_chat = False
                elif is_right_story_modal:
                    click_xy(frame, 1740, 240)
                else:
                    click_xy(frame, 1585, 224)  # 右上角关闭按钮 X
                log("关闭已结束的三月七短信弹窗并等待横幅淡出")
                closed_modal = True
                replied = True
                idle = 0
                sleep_work(3.5)
                continue
            sleep_work(0.8)
            continue

        if "新消息通知" in text and "艾莲" in text:
            return replied
        if replied:
            return True
        sleep_work(0.6)
    return replied


def _walk_bridge_to_march(
    *,
    max_segments: int = 9,
    hold_seconds: float = 2.5,
    echo: Callable[[str], None] | None = None,
) -> bool:
    """校准传送落位后保持视角不动，分段按住 W 笔直过桥直到自动触发剧情。"""
    log = echo or (lambda _m: None)
    for seg in range(1, max_segments + 1):
        press_key("w", hold=hold_seconds)
        log(f"笔直过桥前往三月七拍照点（第 {seg}/{max_segments} 段）")
        sleep_work(0.35)
        frame = wait_for_frame(20.0)
        lines = ocr_frame(frame)
        kind = inspect_screen(frame, lines)
        text = joined_text(lines)
        if "开始拍摄" in text or kind not in ("photo_walk", "overworld"):
            log("过桥成功，已脱离大世界进入序奏剧情")
            return True
    return False


def _approach_and_interact_hideout(
    *,
    quest_keyword: str,
    prompt_keyword: str,
    hold_seconds: float,
    max_walks: int = 3,
    echo: Callable[[str], None] | None = None,
) -> bool:
    """在异容所笔直按住 W 靠近目标（「电视机」/「神秘的电脑」），交互并推进序奏剧情。"""
    log = echo or (lambda _m: None)
    found_prompt = max_walks <= 0
    for step in range(1, max_walks + 1):
        press_key("w", hold=hold_seconds)
        log(f"在异容所向「{prompt_keyword}」直行（第 {step}/{max_walks} 步）")
        sleep_work(0.45)
        frame = wait_for_frame(20.0)
        lines = ocr_frame(frame)
        if find_line(lines, prompt_keyword, x_range=(900, 1700)) is not None:
            found_prompt = True
            break
        kind = inspect_screen(frame, lines)
        if kind in ("hub", "deep_dive", "signal_trace", "forum", "briefing", "battle"):
            return True
        if kind in ("computer_quest", "near_computer") and quest_keyword != "调查神秘的电脑":
            return True
        if kind == "other":
            if find_line(lines, "开始深潜", x_range=(1100, 1750), y_range=(600, 860)) is None:
                skip_story(max_seconds=90.0, echo=echo, allow_fmv_wait=True)
            return True

    press_key(interact_hotkey(), hold=0.2)
    log(f"与异容所「{prompt_keyword}」交互" + ("" if found_prompt else "（兜底尝试）"))
    sleep_work(1.5)

    after = wait_for_frame(20.0)
    after_lines = ocr_frame(after)
    after_kind = inspect_screen(after, after_lines)
    after_text = joined_text(after_lines)
    if after_kind in ("hub", "deep_dive", "signal_trace", "forum", "briefing", "battle"):
        return True
    if find_line(after_lines, "开始深潜", x_range=(1100, 1750), y_range=(600, 860)) is not None:
        return True
    if after_kind == "other":
        skip_story(max_seconds=90.0, echo=echo, allow_fmv_wait=True)
        post = wait_for_frame(20.0)
        post_lines = ocr_frame(post)
        post_kind = inspect_screen(post, post_lines)
        if quest_keyword in joined_text(post_lines) and post_kind in (
            "tv_quest",
            "near_tv",
            "computer_quest",
            "near_computer",
            "overworld",
        ):
            return False
        return True
    if after_kind not in ("tv_quest", "near_tv", "computer_quest", "near_computer", "overworld"):
        return True
    if quest_keyword not in after_text and find_line(after_lines, prompt_keyword, x_range=(900, 1700)) is None:
        return True
    return False


def enter_dreamland(
    *,
    timeout: float = 90.0,
    echo: Callable[[str], None] | None = None,
) -> str:
    """将游戏导航到活动主界面（或直接确认已处于战斗/选人/深潜探索等活动内页）。

    支持自动推进首次前置任务「『嗯呢』乐园交响·序奏」（三月七短信、天桥校准传送与过桥、异容所电视/电脑交互）；
    若前置自动推进失败，抛出 PrerequisiteRequired 提示用户手动完成。
    若检测到主线已到尾声跑图任务「『嗯呢』乐园交响·回旋（应邀找到艾莲）」，抛出 EpilogueWalkRequired。
    """
    log = echo or (lambda _m: None)
    started = work_clock()
    overall_started = started
    max_total_timeout = max(timeout * 4.0, 480.0)
    scrolled_journal = 0
    approached_computer = False
    fresh_bridge_tp = False
    calibrating_bridge_tp = False
    bridge_walk_failures = 0
    bridge_tp_esc_attempts = 0
    march_sms_attempts = 0
    tp_refreshes = 0
    story_skip_rounds = 0
    in_prerequisite_story = False

    while work_clock() - started < timeout and work_clock() - overall_started < max_total_timeout:
        frame = wait_for_frame(30.0)
        lines = ocr_frame(frame)
        kind = inspect_screen(frame, lines)
        text = joined_text(lines)

        if kind in ("hub", "deep_dive", "signal_trace", "forum", "briefing", "battle", "victory", "defeat"):
            return kind

        if kind != "other":
            in_prerequisite_story = False

        if kind == "sms_prompt" or kind == "sms_modal":
            if reply_ellen_sms(echo=echo):
                started = work_clock()
            continue

        if kind == "march_sms_prompt" or kind == "march_sms_modal":
            march_sms_attempts += 1
            if march_sms_attempts > 3:
                raise _prerequisite_error("未能自动完成三月七短信对话")
            if reply_march_sms(echo=echo):
                started = work_clock()
            continue

        if kind == "epilogue_walk":
            raise EpilogueWalkRequired(
                "主线 10 关已完成，尾声任务「『嗯呢』乐园交响·回旋」（应邀找到艾莲）需要在「二相乐园-二维市」手动跑图。"
                "请手动走完这段剧情对话后，再次运行本任务即可自动完成无尽模式、趣闻、帖子和领奖。"
            )

        if kind == "endless_exit_modal":
            btn = find_line(lines, "放弃并结算", exact=True, y_range=(580, 780))
            click_xy(frame, btn.cx if btn else 752, btn.cy if btn else 671)
            log("确认无尽模式放弃并结算")
            sleep_work(1.8)
            continue

        if kind == "rewards":
            click_xy(frame, 1858, 65)
            sleep_work(0.9)
            continue
        if kind == "bounty":
            click_xy(frame, 1589, 327)
            sleep_work(0.9)
            continue

        if kind == "tv_quest" or kind == "near_tv":
            ok = _approach_and_interact_hideout(
                quest_keyword="调查奇怪的电视",
                prompt_keyword="电视机",
                hold_seconds=2.4,
                max_walks=0 if kind == "near_tv" else 3,
                echo=echo,
            )
            if not ok:
                raise _prerequisite_error("未能自动交互异容所「奇怪的电视」")
            started = work_clock()
            continue

        if kind == "computer_quest" or (kind == "near_computer" and "调查神秘的电脑" in text):
            ok = _approach_and_interact_hideout(
                quest_keyword="调查神秘的电脑",
                prompt_keyword="神秘的电脑",
                hold_seconds=2.1,
                max_walks=0 if kind == "near_computer" else 3,
                echo=echo,
            )
            if not ok:
                raise _prerequisite_error("未能自动交互异容所「神秘的电脑」")
            started = work_clock()
            continue

        if kind == "near_computer":
            press_key(interact_hotkey(), hold=0.2)
            log("与神秘的电脑交互进入活动主界面")
            sleep_work(1.6)
            continue

        if kind == "photo_walk":
            if not fresh_bridge_tp:
                bridge_tp_esc_attempts += 1
                if bridge_tp_esc_attempts > 3:
                    raise _prerequisite_error("未能完成天桥界域定锚校准传送")
                calibrating_bridge_tp = True
                started = work_clock()
                press_key("esc", hold=0.2)
                log("处于「为三月七拍照留念」，按 Esc 走地图校准传送至天桥界域定锚")
                sleep_work(1.5)
                continue
            fresh_bridge_tp = False
            bridge_tp_esc_attempts = 0
            started = work_clock()
            if _walk_bridge_to_march(echo=echo):
                in_prerequisite_story = True
                started = work_clock()
                continue
            bridge_walk_failures += 1
            if bridge_walk_failures >= 2:
                raise _prerequisite_error("直行过桥未能触发序奏剧情")
            log("首次直行过桥未触发剧情，重新执行一次地图校准传送重试")
            calibrating_bridge_tp = True
            bridge_tp_esc_attempts = 1
            started = work_clock()
            press_key("esc", hold=0.2)
            sleep_work(1.5)
            continue

        if kind == "map_teleport":
            # 若地图停在「回旋 / 应邀找到艾莲」，不传送以免白跑，直接提示用户。
            if "应邀找到艾莲" in text or "回旋" in text:
                raise EpilogueWalkRequired(
                    "主线 10 关已完成，尾声任务「『嗯呢』乐园交响·回旋」（应邀找到艾莲）需要在「二相乐园-二维市」手动跑图。"
                    "请手动走完这段剧情对话后，再次运行本任务即可自动完成无尽模式、趣闻、帖子和领奖。"
                )
            confirm = find_line(lines, "确认", exact=True) or find_line(lines, "确认", y_range=(550, 840))
            if confirm is not None:
                click_xy(frame, confirm.cx, confirm.cy)
                log("确认地图传送弹窗")
                if calibrating_bridge_tp or "是否传送" in text:
                    fresh_bridge_tp = True
                    calibrating_bridge_tp = False
                    bridge_tp_esc_attempts = 0
                if tp_refreshes < 6:
                    tp_refreshes += 1
                    started = work_clock()
                sleep_work(3.2)
                continue
            tp = find_line(lines, "传送", "前往", x_range=(1400, 1900), y_range=(880, 1040))
            if tp is not None:
                click_xy(frame, tp.cx, tp.cy)
                log(f"地图点击「{tp.text}」")
                approached_computer = False
                if "传送" in tp.text and calibrating_bridge_tp:
                    fresh_bridge_tp = True
                    calibrating_bridge_tp = False
                    bridge_tp_esc_attempts = 0
                if tp_refreshes < 6:
                    tp_refreshes += 1
                    started = work_clock()
                sleep_work(1.6 if "前往" in tp.text else 3.2)
                continue

        if kind == "quest_page":
            if "应邀找到艾莲" in text or ("回旋" in text and "查看艾莲的短信" not in text):
                raise EpilogueWalkRequired(
                    "主线 10 关已完成，尾声任务「『嗯呢』乐园交响·回旋」（应邀找到艾莲）需要在「二相乐园-二维市」手动跑图。"
                    "请手动走完这段剧情对话后，再次运行本任务即可自动完成无尽模式、趣闻、帖子和领奖。"
                )
            go = find_line(lines, "前往", x_range=(1450, 1900), y_range=(900, 1050))
            if go is not None:
                if "为三月七拍照留念" in text:
                    calibrating_bridge_tp = True
                click_xy(frame, go.cx, go.cy)
                log("任务页点击「前往」")
                sleep_work(1.5)
                continue

        if kind == "event_card":
            btn = find_line(lines, "乐园交响", y_range=(850, 1020))
            if btn is not None:
                click_xy(frame, btn.cx, btn.cy)
            else:
                click_xy(frame, 1639, 936)
            log("点击「『嗯呢』乐园交响！」进入活动")
            sleep_work(1.6)
            continue

        if kind == "phone_menu":
            act = find_line(lines, "旅情事记", x_range=(1200, 1900))
            if act is not None:
                click_xy(frame, act.cx, act.cy)
                log("在手机菜单点击「旅情事记」")
                sleep_work(1.5)
                continue

        if kind == "journal":
            # 侧栏「二相乐园游梦记」首字「二」可能被角标遮挡，OCR 常识别为「相乐园游梦记」。
            tab = find_line(lines, "乐园游梦记", x_range=(30, 320))
            if tab is not None:
                click_xy(frame, tab.cx, tab.cy)
                log("在活动札记选中「二相乐园游梦记」")
                sleep_work(1.2)
                continue
            if scrolled_journal < 6:
                scroll_at(frame, 140, 560, -5)
                scrolled_journal += 1
                sleep_work(0.6)
                continue
            # 没在限时列表里找到，尝试切换到「常时传略」。
            perm = find_line(lines, "常时传略")
            if perm is not None:
                click_xy(frame, perm.cx, perm.cy)
                scrolled_journal = 0
                sleep_work(1.0)
                continue

        if kind == "overworld":
            # 若刚传送到异容所（左上角地图名命中），先轻按 W 靠前一步看是否出现「神秘的电脑」交互键。
            if find_line(lines, "异容所", x_range=(0, 420), y_range=(0, 80)) is not None and not approached_computer:
                press_key("w", hold=0.55)
                approached_computer = True
                sleep_work(0.7)
                continue
            # 与项目 screens.json 一致：走 Esc 手机菜单点「旅情事记」，不依赖可能被改绑的 F1 快捷键。
            press_key("esc", hold=0.2)
            log("按 Esc 打开手机菜单进入旅情事记")
            sleep_work(1.5)
            continue

        # 处理剧情对话（含电脑前「开始深潜！」对话选项）、图文教学弹窗或未识别转场。
        dive_opt = find_line(lines, "开始深潜", x_range=(1100, 1750), y_range=(600, 860))
        if dive_opt is not None:
            click_xy(frame, dive_opt.cx, dive_opt.cy)
            log("点击电脑对话选项「开始深潜！」")
            sleep_work(2.0)
            continue
        close_btn = find_line(lines, "点击空白处关闭", "关闭", exact=True)
        if close_btn is not None:
            click_xy(frame, close_btn.cx, close_btn.cy)
            sleep_work(0.8)
            continue
        if has_tutorial_modal(frame.bgr):
            click_xy(frame, 1845, 505)
            log("翻页活动图文教学弹窗")
            sleep_work(0.6)
            continue
        state = skip_story(
            max_seconds=90.0 if in_prerequisite_story else 25.0,
            echo=echo,
            allow_fmv_wait=in_prerequisite_story,
        )
        if state == "epilogue_walk":
            raise EpilogueWalkRequired(
                "主线 10 关已完成，尾声任务「『嗯呢』乐园交响·回旋」（应邀找到艾莲）需要在「二相乐园-二维市」手动跑图。"
                "请手动走完这段剧情对话后，再次运行本任务即可自动完成无尽模式、趣闻、帖子和领奖。"
            )
        if state == "sms":
            reply_ellen_sms(echo=echo)
            continue
        if state == "march_sms":
            march_sms_attempts += 1
            if march_sms_attempts > 3:
                raise _prerequisite_error("未能自动完成三月七短信对话")
            if reply_march_sms(echo=echo):
                started = work_clock()
            continue
        if state != "timeout" and story_skip_rounds < 8:
            story_skip_rounds += 1
            started = work_clock()
        sleep_work(0.6)

    raise RuntimeError("未能进入「二相乐园游梦记」活动界面，请确认已解锁「深潜探索」中的「二维市区」并停在大世界或活动内")
