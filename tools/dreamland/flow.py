"""二相乐园游梦记（「嗯呢」乐园交响！）完整流程编排。

串联入口导航、限时奖励状态读取、剧情 10 关推进、狸狸情报网帖子、
主界面橙色气泡（基地趣闻）、无尽模式（第 3 波 + 4 星召唤）与奖励领取。
"""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Callable

from tools.dreamland.battle import (
    handle_modal_or_banner,
    parse_endless_wave,
    run_battle,
    settle_endless_run,
)
from tools.dreamland.entry import enter_dreamland, inspect_screen, reply_ellen_sms
from tools.dreamland.io import (
    EpilogueWalkRequired,
    Frame,
    OcrLine,
    click_xy,
    find_line,
    interact_hotkey,
    joined_text,
    ocr_frame,
    press_key,
    scroll_at,
    skip_story,
    sleep_work,
    wait_for_frame,
    work_clock,
)
from tools.dreamland.vision import (
    POST_GRID_X,
    POST_GRID_Y,
    chapter_cleared_checkmark,
    detect_cyan_guide_boxes,
    detect_endless_tab_active,
    detect_hub_orange_bubble,
    detect_unread_post_slots,
    has_tutorial_modal,
    parse_fraction,
)

REWARD_TABS: tuple[tuple[str, int, int], ...] = (
    ("深潜专家", 118, 148),
    ("嗯呢导师", 118, 250),
    ("冲浪高手", 118, 351),
)

# 深潜探索三大区域中心坐标（1920x1080）。
CHAPTER_REGIONS: tuple[tuple[str, tuple[str, ...], int, int, int], ...] = (
    ("二维市区", ("二维市区", "三维市区", "维市区"), 411, 640, 3),
    ("绘世学院", ("绘世学院", "世学院"), 987, 454, 3),
    ("千星沙滩", ("千星沙滩", "星沙滩"), 1522, 715, 4),
)


@dataclass
class RewardProgress:
    story_done: bool = False
    endless_wave3_done: bool = False
    four_star_remaining: int = 0
    tactical_remaining: int = 0
    star_up_remaining: int = 0
    posts_remaining: int = 0
    bubbles_remaining: int = 0
    total_done: int = 0
    total_count: int = 14
    has_claimable: bool = False

    @property
    def all_tasks_done(self) -> bool:
        return (
            self.story_done
            and self.endless_wave3_done
            and self.four_star_remaining <= 0
            and self.tactical_remaining <= 0
            and self.star_up_remaining <= 0
            and self.posts_remaining <= 0
            and self.bubbles_remaining <= 0
        )


def _row_status(lines: list[OcrLine], title_line: OcrLine) -> str:
    """读取奖励列表中与某任务标题同行右侧状态列（x>=1650）的文本（领取 / 进行中 / x/y；已领为对勾图标无文字）。"""
    right_lines = [
        ln
        for ln in lines
        if ln.cx >= 1650 and abs(ln.cy - title_line.cy) <= 45
    ]
    if not right_lines:
        return ""
    right_lines.sort(key=lambda ln: abs(ln.cy - title_line.cy))
    return right_lines[0].text


def _is_row_done(status: str) -> bool:
    """判断奖励行是否已完成（已领取时右侧显示对勾图标，OCR 文本为空）。"""
    if any(k in status for k in ("进行中", "未解锁", "前往")):
        return False
    frac = parse_fraction(status)
    if frac is not None:
        return frac[0] >= frac[1]
    return True


def _remaining_from_status(status: str, target: int) -> int:
    if any(k in status for k in ("领取", "完成")):
        return 0
    frac = parse_fraction(status)
    if frac is not None:
        return max(0, frac[1] - frac[0])
    if any(k in status for k in ("进行中", "未解锁", "前往")):
        return target
    return 0


def _ensure_hub(*, timeout: float = 120.0, echo: Callable[[str], None] | None = None) -> Frame:
    """回到「『嗯呢』乐园交响！」活动主界面，顺带处理中途弹出的教学/关键帖/剧情。"""
    started = work_clock()
    for _round in range(25):
        if _round > 0 and work_clock() - started >= timeout:
            break
        enter_t0 = work_clock()
        kind = enter_dreamland(timeout=max(20.0, timeout - (work_clock() - started)), echo=echo)
        if work_clock() - enter_t0 >= 15.0 and kind in ("hub", "forum", "deep_dive", "signal_trace", "battle", "briefing", "victory", "defeat"):
            # 前置剧情/短信/传送耗时较长，正常落地到已知活动界面后重新给后续界面切换留足预算。
            started = work_clock()
        frame = wait_for_frame(20.0)
        lines = ocr_frame(frame)
        text = joined_text(lines)

        if kind == "hub":
            if has_tutorial_modal(frame.bgr):
                if handle_modal_or_banner(frame, lines, echo=echo) == "dismissed":
                    continue
            # 活动主界面若有耀嘉音/邦布引导气泡（如演示深潜探索、无尽模式已开启），兼容跨行断词先点开深潜探索走完引导。
            compact_text = re.sub(r"[\s|｜]+", "", text)
            if (
                "危机告一段落" in text
                or "如何进行深潜探索" in text
                or "演示一下如何进行深潜探索" in compact_text
            ):
                click_xy(frame, 1404, 598)
                sleep_work(1.2)
                continue
            # 初次回到主界面时的强制「基地趣闻」气泡引导（「点击听听她们在聊什么。」及前置提示条）。
            if "听听" in text or "在聊什么" in text:
                bubble = detect_hub_orange_bubble(frame.bgr)
                if bubble is not None:
                    click_xy(frame, bubble[0], bubble[1])
                    if echo:
                        echo(f"点击主界面强制引导气泡 ({bubble[0]},{bubble[1]})")
                    sleep_work(1.2)
                    skip_story(max_seconds=45.0, echo=echo)
                else:
                    boxes = detect_cyan_guide_boxes(frame.bgr)
                    if boxes:
                        bx, by, bw, bh = boxes[0]
                        click_xy(frame, bx + bw / 2, by + bh / 2)
                        if echo:
                            echo(f"点击主界面青色引导框 ({bx + bw / 2:.0f},{by + bh / 2:.0f})")
                        sleep_work(1.2)
                        skip_story(max_seconds=45.0, echo=echo)
                    else:
                        click_xy(frame, 960, 540)
                        if echo:
                            echo("点击屏幕中央推进主界面趣闻前置对话")
                        sleep_work(1.0)
                continue
            return frame

        if kind == "forum":
            if _handle_forum_key_post(frame, lines, echo=echo):
                started = work_clock()
                continue
            click_xy(frame, 1858, 65)
            sleep_work(1.0)
            continue

        if kind in ("deep_dive", "signal_trace"):
            if "伊磨" in text and "空洞" in text:
                click_xy(frame, 411, 640)
                sleep_work(1.2)
                continue
            if "我们会在旅途中继续清除" in text:
                click_xy(frame, 960, 220)
                sleep_work(0.8)
                continue
            if handle_modal_or_banner(frame, lines, echo=echo) == "dismissed":
                continue
            click_xy(frame, 1858, 65)
            sleep_work(1.0)
            continue

        if kind in ("battle", "briefing"):
            # 若用户从局中启动任务，直接打完这一局再回主界面统筹剩余任务，局内耗时不计入回主界面超时。
            outcome = run_battle(endless="波次" in text, echo=echo)
            started = work_clock()
            if outcome.status == "epilogue_walk":
                raise EpilogueWalkRequired(
                    "主线 10 关已完成，尾声任务「『嗯呢』乐园交响·回旋」（应邀找到艾莲）需要在「二相乐园-二维市」手动跑图。"
                    "请手动走完这段剧情对话后，再次运行本任务即可自动完成无尽模式、趣闻、帖子和领奖。"
                )
            if outcome.status == "sms":
                reply_ellen_sms(echo=echo)
            if outcome.status == "wave_briefing":
                settle_endless_run(echo=echo)
            continue

        if kind == "victory":
            btn = find_line(lines, "退出关卡")
            click_xy(frame, btn.cx if btn else 960, btn.cy if btn else 842)
            sleep_work(1.6)
            skip_story(max_seconds=45.0, echo=echo)
            started = work_clock()
            continue

        if kind == "defeat":
            btn = find_line(lines, "退出关卡")
            click_xy(frame, btn.cx if btn else 781, btn.cy if btn else 842)
            sleep_work(1.5)
            continue

        sleep_work(0.6)
    raise RuntimeError("未能回到活动主界面")


def _open_limited_rewards(*, echo: Callable[[str], None] | None = None) -> Frame:
    """点击主界面「限时奖励」并轮询等待最多 4.5s（每 0.6s 校验一次），避免动画未完就调用 _ensure_hub 误关闭弹窗。"""
    for _ in range(3):
        hub = _ensure_hub(echo=echo)
        click_xy(hub, 111, 962)  # 限时奖励
        deadline = work_clock() + 4.5
        while True:
            sleep_work(0.6)
            check = wait_for_frame(20.0)
            check_text = joined_text(ocr_frame(check))
            if "深潜专家" in check_text or "名誉传奇绳匠" in check_text:
                return check
            if work_clock() >= deadline:
                break
    raise RuntimeError("未能打开「限时奖励」界面")


def read_limited_rewards(*, echo: Callable[[str], None] | None = None) -> RewardProgress:
    """打开「限时奖励」读取 3 个分页的任务进度，读取完毕后退回活动主界面。"""
    log = echo or (lambda _m: None)
    _open_limited_rewards(echo=echo)

    progress = RewardProgress()

    for tab_name, tx, ty in REWARD_TABS:
        cur = wait_for_frame(20.0)
        click_xy(cur, tx, ty)
        sleep_work(0.75)
        frame = wait_for_frame(20.0)
        lines = ocr_frame(frame)

        # 读取底部总进度（如 8/14）。
        for ln in lines:
            if ln.cy >= 930 and 1440 <= ln.cx <= 1620:
                frac = parse_fraction(ln.text)
                if frac is not None:
                    progress.total_done, progress.total_count = frac
            if ln.cx >= 1650 and ln.text == "领取":
                progress.has_claimable = True

        for ln in lines:
            if not (420 <= ln.cx <= 1250 and 120 <= ln.cy <= 820):
                continue
            status = _row_status(lines, ln)
            if "完成10个关卡" in ln.text:
                progress.story_done = _is_row_done(status)
            elif "无尽模式" in ln.text and "第3波" in ln.text:
                progress.endless_wave3_done = _is_row_done(status)
            elif "4星作战邦布" in ln.text:
                progress.four_star_remaining = _remaining_from_status(status, 10)
            elif "战术邦布15次" in ln.text:
                progress.tactical_remaining = _remaining_from_status(status, 15)
            elif "升星作战邦布30次" in ln.text:
                progress.star_up_remaining = _remaining_from_status(status, 30)
            elif "6篇狸狸情报网" in ln.text:
                progress.posts_remaining = _remaining_from_status(status, 6)
            elif "4则基地趣闻" in ln.text:
                progress.bubbles_remaining = _remaining_from_status(status, 4)

    if progress.total_count > 0 and progress.total_done >= progress.total_count:
        progress.story_done = True
        progress.endless_wave3_done = True
        progress.four_star_remaining = 0
        progress.tactical_remaining = 0
        progress.star_up_remaining = 0
        progress.posts_remaining = 0
        progress.bubbles_remaining = 0

    click_xy(wait_for_frame(15.0), 1858, 65)
    sleep_work(1.0)
    log(
        f"当前限时奖励进度 {progress.total_done}/{progress.total_count}："
        f"剧情={'完成' if progress.story_done else '未完'}，"
        f"无尽3波={'完成' if progress.endless_wave3_done else '未完'}，"
        f"4星还缺 {progress.four_star_remaining}，帖子还缺 {progress.posts_remaining}，"
        f"基地趣闻还缺 {progress.bubbles_remaining}"
    )
    return progress


def _handle_forum_key_post(
    frame: Frame,
    lines: list[OcrLine],
    *,
    echo: Callable[[str], None] | None = None,
) -> bool:
    """处理章节切换时狸狸情报网自动弹出的顶栏关键帖（「▲ 查看」-> 回复按钮 -> 剧情）。"""
    log = echo or (lambda _m: None)
    view_btn = find_line(lines, "查看", y_range=(200, 380), x_range=(1400, 1780))
    if view_btn is None:
        return False
    click_xy(frame, view_btn.cx, view_btn.cy)
    log("打开狸狸情报网关键剧情帖")
    sleep_work(1.2)
    cur = wait_for_frame(20.0)
    click_xy(cur, 1306, 793)  # 关键帖回复按钮
    sleep_work(1.2)
    skip_story(max_seconds=60.0, echo=echo)
    return True


def read_forum_posts(*, needed: int, echo: Callable[[str], None] | None = None) -> int:
    """打开「狸狸情报网」依次点开未读帖子（满 6 篇任务要求），返回本次打开篇数。"""
    log = echo or (lambda _m: None)
    hub = _ensure_hub(echo=echo)
    click_xy(hub, 1420, 753)  # 狸狸情报网
    sleep_work(1.8)

    opened = 0
    for scroll_round in range(3):
        frame = wait_for_frame(20.0)
        lines = ocr_frame(frame)
        if _handle_forum_key_post(frame, lines, echo=echo):
            return opened
        unread = detect_unread_post_slots(frame.bgr)
        if not unread and scroll_round == 0:
            # 兜底：若网格配色偏暗导致未命中，按前两行网格顺序点开。
            unread = [(cx, cy) for cy in POST_GRID_Y for cx in POST_GRID_X]
        for cx, cy in unread:
            if opened >= max(needed, 1):
                break
            cur = wait_for_frame(20.0)
            click_xy(cur, cx, cy)
            sleep_work(0.9)
            # 关闭帖子详情弹窗（右上角红叉或 ESC）。
            click_xy(wait_for_frame(15.0), 1615, 325)
            opened += 1
            log(f"已阅读狸狸情报网帖子（本次第 {opened} 篇）")
            sleep_work(0.75)
        if opened >= max(needed, 1):
            break
        scroll_at(wait_for_frame(20.0), 1090, 540, -6)
        sleep_work(0.8)

    click_xy(wait_for_frame(15.0), 1858, 65)
    sleep_work(1.0)
    return opened


def collect_hub_bubbles(*, needed: int, echo: Callable[[str], None] | None = None) -> int:
    """在活动主界面点击角色头顶橙色气泡查看「基地趣闻」，通过退出再进电脑刷新角色直到达标。"""
    log = echo or (lambda _m: None)
    collected = 0
    max_attempts = max(8, needed * 3 + 2)

    for attempt in range(max_attempts):
        if collected >= needed:
            break
        frame = _ensure_hub(echo=echo)
        bubble = detect_hub_orange_bubble(frame.bgr)
        if bubble is not None:
            bx, by = bubble
            click_xy(frame, bx, by)
            log(f"点击主界面基地趣闻气泡 ({bx},{by})")
            sleep_work(1.2)
            skip_story(max_seconds=40.0, echo=echo)
            collected += 1
            log(f"已完成 1 则基地趣闻（本次累计 {collected}/{needed}）")
            if collected >= needed:
                break

        # 退出活动主界面回到「异容所」，直接按交互键重新进电脑刷新角色与橙色气泡。
        log(f"退出并重进秘密基地电脑刷新角色（第 {attempt + 1} 次）")
        click_xy(frame, 1858, 65)
        sleep_work(1.5)
        out = wait_for_frame(20.0)
        out_text = joined_text(ocr_frame(out))
        if "神秘的电脑" in out_text or "异容所" in out_text:
            press_key(interact_hotkey(), hold=0.2)
            sleep_work(1.6)
        else:
            enter_dreamland(timeout=45.0, echo=echo)

    return collected


def _is_deep_dive_list(frame: Frame, lines: list[OcrLine]) -> bool:
    """判断当前是否仍停留在「深潜探索」区域列表页（尚未进入具体区域的「信号追踪」详情页）。"""
    if inspect_screen(frame, lines) == "deep_dive":
        return True
    text = joined_text(lines)
    return (
        "剧情模式" in text
        and "无尽模式" in text
        and "开始深潜" not in text
        and "信号追踪" not in text
        and "狸狸情报网" not in text
    )


def _is_endless_tab_shown(frame: Frame, lines: list[OcrLine]) -> bool:
    """判断「深潜探索」当前是否停留在「无尽模式」分页（视觉黄标 + OCR 兜底）。"""
    if detect_endless_tab_active(frame.bgr):
        return True
    text = joined_text(lines)
    return any(k in text for k in ("暂无记录", "最佳波次", "最高波次", "历史最高"))


def _pick_next_story_chapter(
    lines: list[OcrLine],
    bgr=None,
    *,
    skip_chapters: set[str] | None = None,
) -> tuple[str, int, int] | None:
    """从「深潜探索 -> 剧情模式」界面找出下一个尚未打满（无绿勾、已解锁且未被跳过）的区域。"""
    unlocked: list[tuple[str, int, int]] = []
    skipped = skip_chapters or set()
    all_cleared = True

    for name, aliases, rx, ry, total in CHAPTER_REGIONS:
        if name in skipped:
            continue
        if bgr is not None and chapter_cleared_checkmark(bgr, rx, ry):
            continue
        is_locked = any(
            "未探明" in ln.text and abs(ln.cx - rx) <= 150 and ry - 120 <= ln.cy <= ry + 40
            for ln in lines
        )
        if is_locked:
            all_cleared = False
            continue

        # 1. 若界面直接显示进度分数（如 1/3、2/4），优先按分数判断。
        near_frac = None
        for ln in lines:
            if abs(ln.cx - rx) <= 180 and ry - 120 <= ln.cy <= ry + 40:
                frac = parse_fraction(ln.text)
                if frac is not None:
                    near_frac = frac
                    break
        if near_frac is not None:
            if near_frac[0] < near_frac[1]:
                return name, rx, ry
            continue

        all_cleared = False
        unlocked.append((name, rx, ry))

        # 2. 若区域标有「新」，直接进入。
        has_new = any(
            ln.text == "新" and abs(ln.cx - rx) <= 220 and ry - 260 <= ln.cy <= ry
            for ln in lines
        )
        if has_new:
            return name, rx, ry

    if all_cleared:
        return None
    # 实机深潜探索页用绿勾/邦布头像表示进度（无 x/y 文本），三区按顺序解锁，取最新解锁且无绿勾的区域。
    return unlocked[-1] if unlocked else None


def run_story_chapters(*, max_stages: int = 14, echo: Callable[[str], None] | None = None) -> bool:
    """按顺序推进剧情模式全部未通关关卡，直到 10 关打完（遇到尾声回旋跑图则抛出 EpilogueWalkRequired）。"""
    log = echo or (lambda _m: None)
    retries = 0
    event_streak = 0
    streak_chapter = ""
    skip_chapters: set[str] = set()
    chapter_fails: dict[str, int] = {}
    stay_in_deep_dive = False
    last_ch_name = ""

    for _ in range(max_stages * 2):
        dd: Frame | None = None
        dd_lines: list[OcrLine] = []
        sig: Frame | None = None
        sig_lines: list[OcrLine] = []
        ch_name = ""

        if stay_in_deep_dive:
            stay_in_deep_dive = False
            fresh = wait_for_frame(20.0)
            fresh_lines = ocr_frame(fresh)
            if _is_deep_dive_list(fresh, fresh_lines):
                dd, dd_lines = fresh, fresh_lines
            elif find_line(fresh_lines, "开始深潜") is not None or "信号追踪" in joined_text(fresh_lines):
                # 慢端/云游戏转场延迟：上一拍截到的是列表页旧帧，但 OCR 期间游戏已切进「信号追踪」，直接衔接不盲点旧坐标。
                sig, sig_lines = fresh, fresh_lines
                ch_name = last_ch_name

        if sig is None:
            if dd is None:
                hub = _ensure_hub(echo=echo)
                click_xy(hub, 1404, 598)  # 深潜探索
                sleep_work(2.2)  # 等待新区域解锁动画（绘世学院 / 千星沙滩）播完
                dd = wait_for_frame(20.0)
                dd_lines = ocr_frame(dd)

            if handle_modal_or_banner(dd, dd_lines, echo=echo) == "dismissed":
                dd = wait_for_frame(20.0)
                dd_lines = ocr_frame(dd)
            if "我们会在旅途中继续清除" in joined_text(dd_lines):
                click_xy(dd, 960, 220)
                sleep_work(0.8)
                dd = wait_for_frame(20.0)
                dd_lines = ocr_frame(dd)

            # 切换到「剧情模式」分页（视觉黄标 + OCR 兜底，避免停留在无尽模式分页误选区域）。
            for _ in range(2):
                if not _is_endless_tab_shown(dd, dd_lines):
                    break
                story_tab = find_line(dd_lines, "剧情模式", y_range=(60, 220))
                tx, ty = (story_tab.cx, story_tab.cy) if story_tab is not None else (796, 131)
                click_xy(dd, tx, ty)
                sleep_work(0.9)
                dd = wait_for_frame(20.0)
                dd_lines = ocr_frame(dd)

            target = _pick_next_story_chapter(dd_lines, dd.bgr, skip_chapters=skip_chapters)
            if target is None and not skip_chapters:
                # 再等 1.5s 二次确认，防止章节解锁动画尚未播完。
                sleep_work(1.5)
                dd = wait_for_frame(20.0)
                dd_lines = ocr_frame(dd)
                target = _pick_next_story_chapter(dd_lines, dd.bgr, skip_chapters=skip_chapters)
            if target is None:
                if skip_chapters:
                    log(
                        f"剧情模式剩余区域（{'、'.join(sorted(skip_chapters))}）未能进入详情或未找到「开始深潜」，"
                        "退出深潜探索继续后续步骤"
                    )
                else:
                    log("剧情模式三大区域已全部通关")
                click_xy(dd, 1858, 65)
                sleep_work(0.9)
                return not skip_chapters

            ch_name, rx, ry = target
            if ch_name != streak_chapter:
                event_streak = 0
                streak_chapter = ch_name
            last_ch_name = ch_name
            click_x, click_y = float(rx), float(ry)
            if chapter_fails.get(ch_name, 0) > 0:
                aliases = next((al for n, al, _x, _y, _t in CHAPTER_REGIONS if n == ch_name), (ch_name,))
                label = find_line(dd_lines, ch_name, *aliases, y_range=(220, 960))
                if label is not None:
                    click_x, click_y = label.cx, label.cy
            log(f"进入剧情区域「{ch_name}」")
            click_xy(dd, click_x, click_y)
            sleep_work(1.6)

            # 校验是否已真正离开「深潜探索」列表页；若仍停留在列表页则不点返回键（避免误退活动主页），按区域限次重试并跳过。
            sig = wait_for_frame(20.0)
            sig_lines = ocr_frame(sig)
            if _is_deep_dive_list(sig, sig_lines):
                fails = chapter_fails.get(ch_name, 0) + 1
                chapter_fails[ch_name] = fails
                if fails >= 2:
                    skip_chapters.add(ch_name)
                    log(f"点击「{ch_name}」后仍停留在深潜探索列表页（第 {fails} 次），跳过该区域")
                else:
                    log(f"点击「{ch_name}」后仍停留在深潜探索列表页（第 {fails} 次），留在列表页重试")
                stay_in_deep_dive = True
                continue

        # 在「信号追踪」界面点击未通关关卡的「开始深潜」。
        start_btn = find_line(sig_lines, "开始深潜")
        if start_btn is None:
            new_badge = find_line(sig_lines, "新", exact=True, x_range=(50, 1250))
            if new_badge is not None:
                click_xy(sig, new_badge.cx - 35, new_badge.cy + 40)
                sleep_work(0.9)
                sig = wait_for_frame(20.0)
                sig_lines = ocr_frame(sig)
                start_btn = find_line(sig_lines, "开始深潜")
        if start_btn is None:
            if ch_name:
                fails = chapter_fails.get(ch_name, 0) + 1
                chapter_fails[ch_name] = fails
                if fails >= 2:
                    skip_chapters.add(ch_name)
                    log(f"「{ch_name}」详情页仍未找到「开始深潜」（第 {fails} 次），返回深潜探索并跳过该区域")
                else:
                    log(f"「{ch_name}」内未找到「开始深潜」（第 {fails} 次），返回深潜探索重新检查")
            click_xy(sig, 1858, 65)
            sleep_work(1.0)
            stay_in_deep_dive = True
            continue

        skip_chapters.clear()
        chapter_fails.clear()
        last_ch_name = ""
        click_xy(sig, start_btn.cx, start_btn.cy)
        sleep_work(2.2)

        # 连续推进当前关卡（含 3-3 -> 剧情 -> 3-4 -> 剧情 -> 巨大化鲨牙布二阶段直连，以及 420s 超时重入透传卡槽）。
        carry_combat: list[str] | None = None
        carry_tactical: list[str] | None = None
        carry_pool: bool | None = None
        while True:
            outcome = run_battle(
                max_seconds=420.0,
                endless=False,
                known_combat=carry_combat,
                known_tactical=carry_tactical,
                known_pool=carry_pool,
                allow_4star=(ch_name == "千星沙滩"),
                echo=echo,
            )
            log(f"剧情战斗结束：{outcome.status}（耗时 {outcome.elapsed}s，4星召唤 {outcome.summons_4star} 次）")
            if outcome.status == "event":
                event_streak += 1
                if event_streak >= 3:
                    raise RuntimeError(
                        f"剧情关卡「{ch_name or last_ch_name or '当前关卡'}」连续 {event_streak} 次未进入战斗就返回 event，"
                        "已停止空转；请确认游戏停在选人/布阵/教学引导界面后重试"
                    )
                # run_battle 在选人/布阵/战斗教学阶段退出时关卡还没结束：先原地确认当前界面，
                # 仍在布阵/战斗就沿用刚才识别的编队继续，退回信号追踪页就直接点「开始深潜」重进，
                # 不再回外层重走 _ensure_hub -> 深潜探索 -> 选区，避免每轮静默空转约 1 分钟。
                cur = wait_for_frame(20.0)
                cur_lines = ocr_frame(cur)
                kind = inspect_screen(cur, cur_lines)
                if kind in ("briefing", "battle"):
                    carry_combat = outcome.picked_combat
                    carry_tactical = outcome.picked_tactical
                    carry_pool = outcome.is_pool
                    continue
                start_btn = find_line(cur_lines, "开始深潜")
                if start_btn is not None:
                    click_xy(cur, start_btn.cx, start_btn.cy)
                    sleep_work(2.2)
                    continue
                # 其它界面（结算/剧情/主界面）沿用原有战后流程处理。
            else:
                event_streak = 0
            if outcome.status == "timeout":
                after_to = wait_for_frame(20.0)
                if inspect_screen(after_to, ocr_frame(after_to)) == "battle":
                    carry_combat = outcome.picked_combat
                    carry_tactical = outcome.picked_tactical
                    carry_pool = outcome.is_pool
                    continue
            carry_combat = None
            carry_tactical = None
            carry_pool = None
            if outcome.status == "epilogue_walk":
                raise EpilogueWalkRequired(
                    "主线 10 关已完成，尾声任务「『嗯呢』乐园交响·回旋」（应邀找到艾莲）需要在「二相乐园-二维市」手动跑图。"
                    "请手动走完这段剧情对话后，再次运行本任务即可自动完成无尽模式、趣闻、帖子和领奖。"
                )
            if outcome.status == "sms":
                reply_ellen_sms(echo=echo)
                enter_dreamland(timeout=45.0, echo=echo)
                break
            if outcome.status == "defeat":
                retries += 1
                if retries > 4:
                    raise RuntimeError("剧情关卡连续挑战失败超过 4 次，已停止")
                log(f"挑战失败，自动点击重新挑战（第 {retries} 次重试）")
                click_xy(wait_for_frame(20.0), 1140, 842)
                sleep_work(2.2)
                continue
            retries = 0
            # 处理胜利退出与战后剧情。
            cur = wait_for_frame(20.0)
            cur_lines = ocr_frame(cur)
            exit_btn = find_line(cur_lines, "退出关卡")
            if exit_btn is not None:
                click_xy(cur, exit_btn.cx, exit_btn.cy)
                sleep_work(2.0)
            post = skip_story(max_seconds=90.0, echo=echo)
            if post == "epilogue_walk":
                raise EpilogueWalkRequired(
                    "主线 10 关已完成，尾声任务「『嗯呢』乐园交响·回旋」（应邀找到艾莲）需要在「二相乐园-二维市」手动跑图。"
                    "请手动走完这段剧情对话后，再次运行本任务即可自动完成无尽模式、趣闻、帖子和领奖。"
                )
            if post == "sms":
                reply_ellen_sms(echo=echo)
                enter_dreamland(timeout=45.0, echo=echo)
                break
            # 若战后剧情直接连到下一场 Boss 战（如 3-3 -> 3-4 或 3-4 一阶段 -> 巨大化鲨牙布），继续打！
            after = wait_for_frame(20.0)
            after_kind = inspect_screen(after, ocr_frame(after))
            if after_kind in ("briefing", "battle"):
                continue
            if after_kind == "signal_trace":
                # 仍在信号追踪且右侧有下一关「开始深潜」，先回外层核实进度或继续。
                break
            break

    return False


def run_endless_for_targets(
    *,
    need_wave3: bool,
    need_4star: int,
    max_runs: int = 3,
    echo: Callable[[str], None] | None = None,
) -> tuple[bool, int]:
    """在「无尽模式 -> 二维市区」（纯陆地最省心）打通第 3 波并顺带刷满 4 星召唤次数。"""
    log = echo or (lambda _m: None)
    wave3_cleared = not need_wave3
    total_4star = 0

    for run_idx in range(1, max_runs + 1):
        if wave3_cleared and total_4star >= need_4star:
            break
        hub = _ensure_hub(echo=echo)
        click_xy(hub, 1404, 598)  # 深潜探索
        sleep_work(1.2)

        dd = wait_for_frame(20.0)
        dd_lines = ocr_frame(dd)
        if handle_modal_or_banner(dd, dd_lines, echo=echo) == "dismissed":
            dd = wait_for_frame(20.0)
            dd_lines = ocr_frame(dd)
        if "我们会在旅途中继续清除" in joined_text(dd_lines):
            click_xy(dd, 960, 220)
            sleep_work(0.8)
            dd = wait_for_frame(20.0)
            dd_lines = ocr_frame(dd)

        if not _is_endless_tab_shown(dd, dd_lines):
            endless_tab = find_line(dd_lines, "无尽模式", y_range=(60, 220))
            ex, ey = (endless_tab.cx, endless_tab.cy) if endless_tab is not None else (1137, 131)
            click_xy(dd, ex, ey)  # 无尽模式
            sleep_work(0.9)
            dd = wait_for_frame(20.0)

        log(f"进入无尽模式「二维市区」（第 {run_idx} 轮，目标：第3波={not wave3_cleared}，4星还需 {max(0, need_4star - total_4star)}）")
        click_xy(dd, 411, 640)  # 二维市区
        sleep_work(2.4)

        current_wave = 1
        carried_board: dict[tuple[int, int], tuple[int, int]] | None = None
        carry_combat: list[str] | None = None
        carry_tactical: list[str] | None = None
        carry_pool: bool | None = None
        while current_wave <= 6:
            frame = wait_for_frame(25.0)
            lines = ocr_frame(frame)
            parsed = parse_endless_wave(lines)
            if parsed is not None:
                current_wave = parsed

            # 到达第 4 波备战即表示第 3 波已击退！若 4 星次数也已满足，直接放弃并结算。
            if current_wave >= 4:
                wave3_cleared = True
                if total_4star >= need_4star:
                    log(f"无尽模式已击退第 {current_wave - 1} 波且 4 星召唤达标，执行结算退出")
                    settle_endless_run(echo=echo)
                    break

            log(f"无尽模式：开始第 {current_wave} 波")
            outcome = run_battle(
                max_seconds=260.0,
                endless=True,
                prioritize_4star=(total_4star < need_4star),
                carried_board=carried_board,
                known_combat=carry_combat,
                known_tactical=carry_tactical,
                known_pool=carry_pool,
                allow_4star=True,
                echo=echo,
            )
            total_4star += outcome.summons_4star
            carried_board = outcome.board
            carry_combat = outcome.picked_combat
            carry_tactical = outcome.picked_tactical
            carry_pool = outcome.is_pool
            log(
                f"无尽第 {current_wave} 波结束：{outcome.status}，"
                f"本波召唤 4 星 {outcome.summons_4star} 次（累计 {total_4star}）"
            )

            if outcome.status == "wave_briefing":
                next_w = outcome.endless_wave or (current_wave + 1)
                if next_w >= 4:
                    wave3_cleared = True
                current_wave = next_w
                if wave3_cleared and total_4star >= need_4star:
                    settle_endless_run(echo=echo)
                    break
                continue

            if outcome.status in ("defeat", "victory"):
                if current_wave >= 4:
                    wave3_cleared = True
                cur = wait_for_frame(20.0)
                exit_btn = find_line(ocr_frame(cur), "退出关卡")
                if exit_btn is not None:
                    click_xy(cur, exit_btn.cx, exit_btn.cy)
                    sleep_work(1.8)
                break

            settle_endless_run(echo=echo)
            break

    return wave3_cleared, total_4star


def claim_all_rewards(*, echo: Callable[[str], None] | None = None) -> int:
    """领取「限时奖励」（3 个分页 + 底部名誉传奇绳匠）与「危机悬赏」全部可领奖励。"""
    log = echo or (lambda _m: None)
    claimed = 0

    def _dismiss_item_popups() -> None:
        for _ in range(4):
            cur = wait_for_frame(15.0)
            cur_lines = ocr_frame(cur)
            close = find_line(cur_lines, "点击空白处关闭", "关闭")
            if close is not None or "获得物品" in joined_text(cur_lines):
                click_xy(cur, close.cx if close else 960, close.cy if close else 900)
                sleep_work(0.75)
                continue
            break

    # 1. 限时奖励
    _open_limited_rewards(echo=echo)

    for tab_name, tx, ty in REWARD_TABS:
        click_xy(wait_for_frame(15.0), tx, ty)
        sleep_work(0.7)
        for _ in range(8):
            cur = wait_for_frame(15.0)
            btn = find_line(ocr_frame(cur), "领取", exact=True, x_range=(1600, 1880), y_range=(110, 820))
            if btn is None:
                break
            click_xy(cur, btn.cx, btn.cy)
            claimed += 1
            log(f"领取限时奖励（{tab_name}）")
            sleep_work(0.85)
            _dismiss_item_popups()

    # 底部「名誉传奇绳匠」最终奖励。
    cur = wait_for_frame(15.0)
    final_btn = find_line(ocr_frame(cur), "领取", exact=True, x_range=(1580, 1880), y_range=(890, 1020))
    if final_btn is not None:
        click_xy(cur, final_btn.cx, final_btn.cy)
        claimed += 1
        log("领取最终限时奖励「名誉传奇绳匠」")
        sleep_work(0.9)
        _dismiss_item_popups()

    click_xy(wait_for_frame(15.0), 1858, 65)
    sleep_work(1.0)

    # 2. 危机悬赏
    hub = _ensure_hub(echo=echo)
    click_xy(hub, 1786, 969)
    sleep_work(1.0)

    for scroll_round in range(2):
        for _ in range(8):
            cur = wait_for_frame(15.0)
            btn = find_line(ocr_frame(cur), "领取", exact=True, x_range=(1260, 1540), y_range=(320, 880))
            if btn is None:
                break
            click_xy(cur, btn.cx, btn.cy)
            claimed += 1
            log("领取危机悬赏奖励")
            sleep_work(0.85)
            _dismiss_item_popups()
        if scroll_round == 0:
            scroll_at(wait_for_frame(15.0), 960, 620, -6)
            sleep_work(0.7)

    click_xy(wait_for_frame(15.0), 1589, 327)
    sleep_work(0.9)
    log(f"奖励领取完成，本次共领取 {claimed} 项")
    return claimed


def run_flow(*, max_minutes: int = 90, echo: Callable[[str], None] | None = None) -> bool:
    """运行「二相乐园游梦记」完整自动化流程，返回是否全部完成。"""
    log = echo or (lambda _m: None)
    deadline = work_clock() + max(5, max_minutes) * 60.0

    for cycle in range(3):
        if work_clock() >= deadline:
            raise RuntimeError("二相乐园游梦记运行超过设定时限")

        progress = read_limited_rewards(echo=echo)

        # 阶段 1：推进主线剧情 10 关（到尾声回旋跑图时会抛出 EpilogueWalkRequired，由入口记录明确原因）。
        if not progress.story_done:
            run_story_chapters(echo=echo)
            progress = read_limited_rewards(echo=echo)

        # 阶段 2：阅读狸狸情报网帖子至 6 篇。
        if progress.posts_remaining > 0:
            read_forum_posts(needed=progress.posts_remaining, echo=echo)

        # 阶段 3：主界面橙色气泡（基地趣闻）至 4 则。
        if progress.bubbles_remaining > 0:
            collect_hub_bubbles(needed=progress.bubbles_remaining, echo=echo)

        # 阶段 4：无尽模式击退第 3 波 + 补齐 4 星召唤 / 战术 / 升星次数。
        need_combat_grind = (
            not progress.endless_wave3_done
            or progress.four_star_remaining > 0
            or progress.tactical_remaining > 0
            or progress.star_up_remaining > 0
        )
        if need_combat_grind:
            run_endless_for_targets(
                need_wave3=not progress.endless_wave3_done,
                need_4star=max(progress.four_star_remaining, 1 if progress.star_up_remaining > 0 else 0),
                echo=echo,
            )

        # 阶段 5：领取全部限时奖励与危机悬赏。
        claim_all_rewards(echo=echo)

        # 复查是否全部清完。
        final_progress = read_limited_rewards(echo=echo)
        if final_progress.all_tasks_done and not final_progress.has_claimable:
            log("「二相乐园游梦记」限时奖励与危机悬赏已全部完成并领取！")
            return True
        if cycle >= 2:
            log("仍有未自动清完的限时项，请检查活动内「限时奖励」进度")
            return False

    return False
