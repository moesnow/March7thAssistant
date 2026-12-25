"""二相乐园游梦记的入口导航：从大世界、活动札记、任务/地图或异容所进入「『嗯呢』乐园交响！」主界面。"""
from __future__ import annotations

from typing import Callable

from tools.dreamland.io import (
    EpilogueWalkRequired,
    Frame,
    OcrLine,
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


def inspect_screen(frame: Frame, lines: list[OcrLine]) -> str:
    """识别当前所处界面类型，供入口导航和主流程状态机共用。"""
    if in_battle(frame.bgr) or has_gold_4star_card(frame.bgr):
        return "battle"
    if float(frame.bgr[1025:1060, 500:1400].mean()) < 75.0 and detect_cyan_guide_cells(frame.bgr):
        return "battle"
    text = joined_text(lines)

    if "新消息通知" in text:
        return "sms_modal"
    if "查看艾莲的短信" in text:
        return "sms_prompt"
    if "应邀找到艾莲" in text or ("回旋" in text and ("前往任务目标" in text or "二相乐园-二维市" in text)):
        return "epilogue_walk"
    if "放弃并结算" in text and "保存并暂离" in text:
        return "endless_exit_modal"
    if "挑战失败" in text or "重新挑战" in text:
        return "defeat"
    if "挑战成功" in text or "退出关卡" in text:
        return "victory"
    if "选择作战邦布" in text or find_line(lines, "开始战斗", exact=True) is not None:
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
    if "二相乐园游梦记" in text and "乐园交响" in text:
        return "event_card"
    if find_line(lines, "旅情事记", x_range=(1200, 1900)) is not None and any(
        k in text for k in ("开拓等级", "均衡等级", "编队", "背包")
    ):
        return "phone_menu"
    if "活动札记" in text or find_line(lines, "旅情事记", x_range=(0, 500), y_range=(0, 180)) is not None:
        return "journal"
    if "秘密基地" in text and "传送" in text:
        return "map_teleport"
    if "导航" in text and ("传送" in text or "前往" in text):
        return "map_teleport"
    if "全部任务" in text and ("前往" in text or "追踪" in text):
        return "quest_page"
    if find_line(lines, "神秘的电脑", x_range=(900, 1700)) is not None:
        return "near_computer"
    if has_overworld_hud(lines):
        return "overworld"
    return "other"


def reply_ellen_sms(
    *,
    max_seconds: float = 35.0,
    echo: Callable[[str], None] | None = None,
    skip: bool | None = None,
) -> bool:
    """处理 3-4 战后「查看艾莲的短信」：开启跳过剧情时自动回复关闭，默认关闭时静默等待用户读完。"""
    log = echo or (lambda _m: None)
    do_skip = should_skip_story() if skip is None else bool(skip)
    started = work_clock()
    replied = False
    idle = 0
    notified_wait = False
    open_attempts = 0

    while work_clock() - started < max_seconds:
        frame = wait_for_frame(20.0)
        lines = ocr_frame(frame)
        text = joined_text(lines)

        if "应邀找到艾莲" in text:
            return True
        if not do_skip:
            if "查看艾莲的短信" in text or "新消息通知" in text:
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
        if find_line(lines, "短信", exact=True, x_range=(1200, 1900)) is not None and any(
            k in text for k in ("开拓等级", "均衡等级", "旅情事记")
        ):
            sms_tile = find_line(lines, "短信", exact=True, x_range=(1200, 1900))
            if sms_tile is not None:
                click_xy(frame, sms_tile.cx, sms_tile.cy)
                log("在手机菜单点击「短信」")
                sleep_work(1.2)
                continue
        if "查看艾莲的短信" in text and "新消息通知" not in text:
            # 优先使用已同步的玩家短信快捷键；未响应时回退 Esc 手机菜单点「短信」，避免受改绑影响。
            if open_attempts == 0:
                press_key(message_hotkey(), hold=0.2)
                log("打开艾莲短信")
            else:
                press_key("esc", hold=0.2)
                log("按 Esc 打开手机菜单查看艾莲短信")
            open_attempts += 1
            sleep_work(1.2)
            continue
        if "新消息通知" in text:
            # 存在待选回复时，底部白色横条选项贯穿 x∈[810,1590]（左端亮度 > 205），且文字居中在 x∈[1060,1360]。
            has_reply_bar = float(frame.bgr[695:825, 810:860].mean()) > 205.0
            reply_line = (
                next(
                    (
                        ln
                        for ln in lines
                        if 1060 <= ln.cx <= 1360
                        and 695 <= ln.cy <= 835
                        and len(ln.text) >= 2
                        and ln.text not in ("艾莲", "三月七", "穹", "星")
                    ),
                    None,
                )
                if has_reply_bar
                else None
            )
            if reply_line is not None:
                click_xy(frame, reply_line.cx, reply_line.cy)
                replied = True
                idle = 0
                log(f"回复艾莲短信：{reply_line.text}")
                sleep_work(2.2)
                continue
            idle += 1
            if idle >= 3:
                click_xy(frame, 1585, 224)  # 右上角关闭按钮 X
                log("关闭已结束的艾莲短信弹窗")
                sleep_work(1.4)
                continue
            sleep_work(0.8)
            continue
        if replied:
            return True
        sleep_work(0.6)
    return replied


def enter_dreamland(
    *,
    timeout: float = 90.0,
    echo: Callable[[str], None] | None = None,
) -> str:
    """将游戏导航到活动主界面（或直接确认已处于战斗/选人/深潜探索等活动内页）。

    若检测到主线已到尾声跑图任务「『嗯呢』乐园交响·回旋（应邀找到艾莲）」，抛出 EpilogueWalkRequired。
    """
    log = echo or (lambda _m: None)
    started = work_clock()
    scrolled_journal = 0
    approached_computer = False

    while work_clock() - started < timeout:
        frame = wait_for_frame(30.0)
        lines = ocr_frame(frame)
        kind = inspect_screen(frame, lines)
        text = joined_text(lines)

        if kind in ("hub", "deep_dive", "signal_trace", "forum", "briefing", "battle", "victory", "defeat"):
            return kind

        if kind == "sms_prompt" or kind == "sms_modal":
            reply_ellen_sms(echo=echo)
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

        if kind == "near_computer":
            press_key(interact_hotkey(), hold=0.2)
            log("与神秘的电脑交互进入活动主界面")
            sleep_work(1.6)
            continue

        if kind == "map_teleport":
            # 若地图停在「回旋 / 应邀找到艾莲」，不传送以免白跑，直接提示用户。
            if "应邀找到艾莲" in text or "回旋" in text:
                raise EpilogueWalkRequired(
                    "主线 10 关已完成，尾声任务「『嗯呢』乐园交响·回旋」（应邀找到艾莲）需要在「二相乐园-二维市」手动跑图。"
                    "请手动走完这段剧情对话后，再次运行本任务即可自动完成无尽模式、趣闻、帖子和领奖。"
                )
            confirm = find_line(lines, "确认", exact=True)
            if confirm is not None:
                click_xy(frame, confirm.cx, confirm.cy)
                sleep_work(3.0)
                continue
            tp = find_line(lines, "传送", "前往", x_range=(1400, 1900), y_range=(880, 1040))
            if tp is not None:
                click_xy(frame, tp.cx, tp.cy)
                log(f"地图点击「{tp.text}」前往秘密基地")
                approached_computer = False
                sleep_work(3.2)
                continue

        if kind == "quest_page":
            if "应邀找到艾莲" in text or "回旋" in text:
                raise EpilogueWalkRequired(
                    "主线 10 关已完成，尾声任务「『嗯呢』乐园交响·回旋」（应邀找到艾莲）需要在「二相乐园-二维市」手动跑图。"
                    "请手动走完这段剧情对话后，再次运行本任务即可自动完成无尽模式、趣闻、帖子和领奖。"
                )
            go = find_line(lines, "前往", x_range=(1450, 1900), y_range=(900, 1050))
            if go is not None:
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
        state = skip_story(max_seconds=25.0, echo=echo, allow_fmv_wait=False)
        if state == "epilogue_walk":
            raise EpilogueWalkRequired(
                "主线 10 关已完成，尾声任务「『嗯呢』乐园交响·回旋」（应邀找到艾莲）需要在「二相乐园-二维市」手动跑图。"
                "请手动走完这段剧情对话后，再次运行本任务即可自动完成无尽模式、趣闻、帖子和领奖。"
            )
        if state == "sms":
            reply_ellen_sms(echo=echo)
            continue
        sleep_work(0.6)

    raise RuntimeError("未能进入「二相乐园游梦记」活动界面，请确认已解锁「深潜探索」中的「二维市区」并停在大世界或活动内")
