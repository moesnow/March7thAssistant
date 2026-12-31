"""触屏 720p 每日实训查询和领取。"""
import time

from PIL import Image

from module.automation import auto
from module.automation.automation import screenshot_retry_timeout
from module.config import cfg
from module.config.platform import get_control_backend
from module.game.adb_transport import AdbError
from module.overview.plan import support_query_enabled
from module.localization import tr
from module.logger import log
from module.ocr import ocr
from module.screen import screen
from tasks.base.list_drag import changed_ratio, drag_list
from tasks.base.task_steps import FATAL_GAME_ERRORS, optional_reward
from tasks.daily.tasks import Tasks
from tasks.daily.training import (
    TARGET_ACTIVITY, MATERIAL_TASK, SUPPORT_TASK, DailyTrainingError, TrainingCards,
    can_collect, can_complete, claimable_milestones, confirm_full_activity, needs_action, record_progress,
)
from tasks.power.policy import SupportDemand
from tasks.reward.receipt import notify_reward


IMAGE_ROOT = "./assets/touch_720/images/daily"
MAX_ACTIVITY = TARGET_ACTIVITY
ACTIVITY_STEP = 100
ACTIVITY_CROP = (213 / 1920, 311 / 1080, 90 / 1920, 50 / 1080)
CARDS_CROP = (179 / 1920, 386 / 1080, 1573 / 1920, 549 / 1080)
CARD_BUTTONS_CROP = (179 / 1920, 822 / 1080, 1573 / 1920, 89 / 1080)
MILESTONE_POINTS = range(ACTIVITY_STEP, MAX_ACTIVITY + 1, ACTIVITY_STEP)
MILESTONES = (551 / 1920, 237 / 1080, 1193 / 1920, 84 / 1080)
RECEIVE_CARD = f"{IMAGE_ROOT}/receive_activity.png"
RECEIVE_MILESTONE = f"{IMAGE_ROOT}/milestone_ready.png"
REWARD_POPUP = "./assets/touch_720/images/screen/item_reward.png"
REWARD_POPUP_CROP = (895 / 1920, 75 / 1080, 130 / 1920, 132 / 1080)
REWARD_CLOSE_CROP = (960 / 1920, 854 / 1080, 0, 0)
REWARD_REPORT_CROP = (173 / 1920, 220 / 1080, 1580 / 1920, 717 / 1080)
DRAG_LEFT = (405 / 1920, 590 / 1080)
DRAG_RIGHT = (1410 / 1920, 590 / 1080)
MAX_CARD_CLAIMS = 12
MAX_TASK_SWIPES = 5


def parse_activity(lines):
    """从活跃度徽标的 OCR 结果读取当前积分。"""
    if lines and len(lines) == 1:
        value = lines[0][1][0].strip()
        if len(value) <= 3 and value.isdecimal():
            activity = int(value)
            if activity == 0 or activity in MILESTONE_POINTS:
                return activity
    return None


def read_activity(*, minimum=0):
    for _ in range(8):
        frame, _, _ = auto.take_screenshot(crop=ACTIVITY_CROP)
        enlarged = frame.resize((frame.width * 2, frame.height * 2), Image.Resampling.BICUBIC)
        activity = parse_activity(ocr.recognize_multi_lines(enlarged))
        if activity is not None and activity >= minimum:
            return activity
        time.sleep(0.25)
    if minimum:
        raise DailyTrainingError("点击任务卡片的领取按钮后，活跃度未确认增加")
    raise DailyTrainingError("未识别到左上角徽标中的当前活跃度")


def _collect_cards():
    """刚打开实训页时可领取卡片都在最左侧，持续点击领取按钮直到没有可领取卡片。"""
    claimed = 0
    failed_clicks = 0
    for _ in range(MAX_CARD_CLAIMS):
        button = auto.find_element(RECEIVE_CARD, "image", 0.9, max_retries=2, crop=CARD_BUTTONS_CROP, retry_delay=0.3)
        if not button:
            break
        if auto.click_element_with_pos(button):
            claimed += 1
            failed_clicks = 0
            time.sleep(0.5)
        else:
            failed_clicks += 1
            if failed_clicks >= 3:
                log.warning("任务卡片的领取按钮连续点击失败，跳过剩余卡片领取")
                break
            time.sleep(0.3)
    if claimed:
        log.info(f"已点击领取 {claimed} 次实训任务卡片")
    return claimed


def _parse_cards(tasks, frame):
    lines = ocr.recognize_multi_lines(frame) or []
    for _ in range(2):
        if lines:
            break
        time.sleep(0.25)
        frame, _, _ = auto.take_screenshot(crop=CARDS_CROP)
        lines = ocr.recognize_multi_lines(frame) or []
    # 视口边缘的半张卡片可能只有名称，保留前一页已读到的任务状态。
    x_gap = round(100 * frame.width / (CARDS_CROP[2] * 1920))
    return frame, tasks.parse_ocr(lines, x_gap=x_gap, require_status=True)


def scan_cards(activity, collect, *, read_tasks=True):
    """先在最左侧持续领取卡片，仅在需要补做或查询任务时向左滑动查看右侧卡片。"""
    if activity == MAX_ACTIVITY:
        return activity, False, 0, TrainingCards({})

    claimed = _collect_cards() if collect else 0
    available = bool(claimed)
    if claimed:
        try:
            activity = read_activity()
        except DailyTrainingError:
            if confirm_full_activity(auto, ocr.recognize_multi_lines, CARDS_CROP):
                return MAX_ACTIVITY, available, claimed, TrainingCards({})
            return activity, available, claimed, TrainingCards({})
    elif not collect:
        available = bool(auto.find_element(RECEIVE_CARD, "image", 0.9, crop=CARD_BUTTONS_CROP))

    if activity == MAX_ACTIVITY:
        return activity, available, claimed, TrainingCards({})
    if not read_tasks:
        if claimed and confirm_full_activity(auto, ocr.recognize_multi_lines, CARDS_CROP):
            return MAX_ACTIVITY, available, claimed, TrainingCards({})
        return activity, available, claimed, TrainingCards({})

    tasks = Tasks("./assets/config/task_mappings.json")
    tasks.task_mappings["助燃券"] = "使用1次「助燃券」或「深度沉浸器」"
    frame, _, _ = auto.take_screenshot(crop=CARDS_CROP)
    frame, has_pending_room = _parse_cards(tasks, frame)
    if not has_pending_room:
        return MAX_ACTIVITY, available, claimed, TrainingCards({})

    # 刚打开实训页时卡片已在最左侧，只需向左滑动查看右侧卡片。
    drag_options = {"crop": CARDS_CROP, "duration": 0.5, "end_pause": 0.2, "settle": 0.5}
    for _ in range(MAX_TASK_SWIPES):
        before = frame.copy()
        dragged = drag_list(auto, DRAG_RIGHT, DRAG_LEFT, **drag_options)
        frame = auto.screenshot
        if changed_ratio(before, frame) <= 0.01:
            if dragged:
                break
            continue
        frame, has_pending_room = _parse_cards(tasks, frame)
        if not has_pending_room:
            return MAX_ACTIVITY, available, claimed, TrainingCards({})

    if not tasks.daily_tasks:
        raise DailyTrainingError("未识别到每日实训任务卡片的名称和进度")
    for name, pending in tasks.daily_tasks.items():
        log.info(f"{name}：{'待完成' if pending else '已完成'}")
    return activity, available, claimed, TrainingCards(tasks.daily_tasks, sum(tasks.claimable.values()))


def item_reward_visible(automation, *, max_retries=1, retry_delay=0.25):
    if get_control_backend(cfg) != "netease":
        return automation.find_element(REWARD_POPUP, "image", 0.9, crop=REWARD_POPUP_CROP,
                                       max_retries=max_retries, retry_delay=retry_delay)
    # 网易视频压缩会损失图标的细线。与导航、收起弹窗共用同帧的标题和关闭提示核对。
    for attempt in range(max_retries):
        if screen.check_screen("item_reward"):
            return True
        if attempt + 1 < max_retries:
            time.sleep(retry_delay)
    return False


def click_milestone(button):
    if not auto.click_element_with_pos(button):
        raise DailyTrainingError("实训档位礼盒无法点击")
    if not item_reward_visible(auto, max_retries=8, retry_delay=0.3):
        raise DailyTrainingError("点击实训档位礼盒后，未找到「获得物品」弹窗")
    log.info("已领取实训档位奖励")
    with optional_reward("实训档位奖励到账后的弹窗收尾"):
        if not auto.click_element(REWARD_CLOSE_CROP, "crop"):
            log.warning("已确认实训档位奖励到账，获得物品弹窗仍未关闭")
            return False
        time.sleep(0.6)
        screen.wait_for_screen_change("guide2", max_recursion=0)
        return True
    return False


def needs_support():
    with screenshot_retry_timeout(5), optional_reward("支援实训查询"):
        screen.change_to("guide2", max_recursion=1)
        activity, _, _, tasks = scan_cards(read_activity(), collect=False)
        return needs_action(activity, tasks) and tasks.get(SUPPORT_TASK, False)
    return False


def support_demand(*, full_run=False):
    pending = support_query_enabled(cfg, full_run=full_run) and needs_support()
    return SupportDemand(pending)


def run(*, complete_training=False, on_summary=None, full_run=False):
    collect = can_collect(cfg)
    complete = complete_training and can_complete(cfg, full_run=full_run)
    if not (collect or complete):
        log.info("本轮无需补做或领取，跳过每日实训")
        return True
    activity = None
    received = 0
    success = True
    action_failed = False
    cards_checked = False
    read_tasks = complete and cfg.daily_material_enable
    log.hr("开始触屏每日实训", 1)
    with screenshot_retry_timeout(5):
        with optional_reward("实训任务卡片检查"):
            screen.change_to("guide2", max_recursion=1)
            try:
                activity = read_activity()
            except Exception as error:
                if isinstance(error, FATAL_GAME_ERRORS) and not (
                    getattr(error, "frame_only", False)
                    or (isinstance(error, AdbError) and error.code in ("frame_timeout", "frame_clock_unavailable"))
                ):
                    raise
                if collect:
                    received += _collect_cards()
                raise
            log.info(f"当前活跃度 {activity}/{MAX_ACTIVITY}")
            activity, card_available, received, tasks = scan_cards(activity, collect, read_tasks=read_tasks)
            if read_tasks and needs_action(activity, tasks) and tasks.get(MATERIAL_TASK):
                from tasks.touch import synthesis

                synthesized = False
                with optional_reward("实训材料合成"):
                    synthesized = synthesis.material()
                action_failed = not synthesized
                if collect:
                    screen.change_to("guide2", max_recursion=1)
                    # 结果弹窗可能迟到或漏读，仍回到实训页领取已完成卡片，不重发合成。
                    activity, card_available, extra_claims, tasks = scan_cards(read_activity(), collect, read_tasks=False)
                    received += extra_claims
            cards_checked = True
        if not cards_checked:
            success = False

        if activity is not None:
            record_progress(cfg, activity)

        if collect:
            with optional_reward("实训档位奖励"):
                if not cards_checked:
                    screen.change_to("guide2", max_recursion=1)
                for button in claimable_milestones(auto, RECEIVE_MILESTONE, MILESTONES):
                    closed = click_milestone(button)
                    received += 1
                    if not closed:
                        break
            if received:
                with optional_reward("实训奖励通知"):
                    message = "已领取实训奖励"
                    if activity == MAX_ACTIVITY:
                        message = cfg.notify_template["DailyPracticeCompleted"]
                    elif activity is not None:
                        message = f"已领取实训奖励，活跃度 {activity}/{MAX_ACTIVITY}"
                    notify_reward(auto, message, crop=REWARD_REPORT_CROP)
        elif success:
            log.info(f"任务卡片：{'有可领取活跃度' if card_available else '无可领取活跃度'}，每日实训领奖未开启")

    if on_summary is not None and activity is not None:
        on_summary(tr("每日实训活跃度 {activity}/{maximum}").format(activity=activity, maximum=MAX_ACTIVITY))
    return success and not (action_failed and needs_action(activity, tasks))
