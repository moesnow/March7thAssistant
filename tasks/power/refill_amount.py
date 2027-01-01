"""按已识别的数量输入框取用下一场所缺的资源，不使用最大值按钮。"""
import re
from hashlib import sha256
from time import monotonic

import cv2
import numpy as np

from module.automation import auto
from module.automation.automation import screenshot_retry_timeout
from module.automation.input_base import limit_input_deadline, observe_input_dispatch
from module.ocr import ocr
from module.screen import screen
from tasks.power.daily_refill import COST, RECEIPT
from tasks.power.policy import PowerError
from tasks.power.readout import read_number
from tasks.power.supplement import (
    AMOUNT_TITLE, CONFIRM, PC_MAX_BUTTONS, TITLE, _check_input, _find_text, _number,
    _prepare_exchange, _return_from_dialog,
)
from tasks.reward.receipt import ITEM_POPUP


def _amount_field(frame, source):
    """找数量行的长圆框。只在框内读取数字，避开库存、滑条端点和兑换比例。"""
    width, height = frame.size
    bottom = round(PC_MAX_BUTTONS[source][1] * height / 720)
    region = np.asarray(frame)[:bottom]
    edges = cv2.Canny(cv2.cvtColor(region, cv2.COLOR_RGB2GRAY), 36, 75)
    fields = []
    for contour in cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0]:
        x, y, w, h = cv2.boundingRect(contour)
        if (y < AMOUNT_TITLE[1] * height or not x < width / 2 < x + w
                or not 5 <= w / h <= 12 or not 0.12 <= w / width <= 0.4
                or cv2.contourArea(contour) < 0.85 * w * h):
            continue
        if not any(abs(a - x) + abs(b - y) < h / 2 for a, b, _, _ in fields):
            fields.append((x, y, x + w, y + h))
    if len(fields) != 1:
        raise PowerError("未识别到唯一的补充数量输入框")
    return fields[0]


def _rect(frame, area):
    x, y, w, h = area
    return (round(x * frame.width), round(y * frame.height),
            round((x + w) * frame.width), round((y + h) * frame.height))


def _point(ui, rect):
    a, b, c, d = rect
    return ui.calculate_text_position([(a, b), (c, b), (c, d), (a, d)], False)


def _text(frame, box):
    lines = ocr.recognize_multi_lines(frame.crop(box)) or []
    if not lines or any(score < .85 for _, (_, score) in lines):
        raise PowerError("补充方式无法辨认")
    return re.sub(r"\s+", "", "".join(text for _, (text, _) in lines))


def _confirm(ui, frame):
    left, top, right, bottom = _rect(frame, CONFIRM)
    words = ocr.recognize_multi_lines(frame.crop((left, top, right, bottom))) or []
    buttons = [box for box, (text, score) in words
               if text.strip() == "确认" and score >= 0.9]
    if len(buttons) != 1 or len(words) != 1:
        raise PowerError("未识别到唯一的确认按钮")
    box = buttons[0]
    return _point(ui, (left + box[0][0], top + box[0][1], left + box[2][0], top + box[2][1]))


def _method_matches(source, text):
    if source == "燃料":
        # 星琼与燃料的说明都包含“兑换60开拓力”，必须核对前面的消耗品和数量。
        return re.fullmatch(r"(?:消耗|使用)1[个份]?燃料(?:可以|可)?兑换60点?开拓力[。.]?", text) is not None
    return source == "后备开拓力" and text.rstrip("。.") == "取出等量后备开拓力"


def _read_amount(ui, source):
    frame, _, _ = ui.take_screenshot()
    title = _text(frame, _rect(frame, AMOUNT_TITLE))
    titles = {"燃料": ("燃料", "使用燃料"), "后备开拓力": ("后备开拓力", "取出后备开拓力")}
    if title not in titles.get(source, ()):
        raise PowerError("数量页补充来源不匹配")
    field = _amount_field(frame, source)
    digits = ocr.recognize_multi_lines(frame.crop(field)) or []
    if len(digits) != 1 or digits[0][1][1] < 0.9 or (value := _number(digits[0][1][0])) is None:
        raise PowerError("未确认补充数量")
    return value, _point(ui, field), _confirm(ui, frame)


def _card_row(width, left, right, middle=None):
    """记录同一行卡片的实际宽度与中心。三卡时燃料须独占中央位置。"""
    boxes = [left, right] if middle is None else [left, right, middle]
    widths = [b[0] - a[0] for a, b in boxes]
    centers = [(a[0] + b[0]) // 2 for a, b in boxes]
    rows = [(a[1] + b[1]) // 2 for a, b in boxes]
    tolerance = min(widths) / 10
    if (min(widths) <= 0 or max(widths) > 1.2 * min(widths) or max(rows) - min(rows) > tolerance
            or not left[1][0] < width / 2 < right[0][0] or abs(centers[0] + centers[1] - width) > 2 * tolerance):
        raise PowerError("补充资源卡片不在同一排或未居中")
    if middle is not None and (not left[1][0] < middle[0][0] < width / 2 < middle[1][0] < right[0][0]
                               or abs(centers[2] - width / 2) > tolerance):
        raise PowerError("未确认燃料独占两张卡片之间的中央位置")
    return {"centers": centers, "rows": rows, "widths": widths, "width": width}


def _recentered(before, after):
    """三卡变两卡时，两侧各移半个槽距。中央空隙应小于半张卡，不能再容下一张。"""
    if (not before.get("widths") or before["width"] != after["width"]
            or len(before["widths"]) != 3 or len(after["widths"]) != 2):
        return False
    old_width = min(before["widths"])
    tolerance = old_width / 10
    left, right = after["centers"]
    gap = right - left - sum(after["widths"]) / 2
    if not 0 < gap < old_width / 2:
        return False
    middle = before["centers"][2]
    for i in range(2):
        old, new = before["centers"][i], after["centers"][i]
        if (abs(old - new) < old_width / 2 or abs(new - (old + middle) / 2) > tolerance
                or abs(before["rows"][i] - after["rows"][i]) > tolerance
                or abs(before["widths"][i] - after["widths"][i]) > tolerance):
            return False
    return True


def _neighbors(ui, frame, guard, *, consumed):
    """末瓶与后备余量并存时，只对比同一排的后备、星琼和居中布局。"""
    def card(name):
        return ui.find_element(f"./assets/images/share/power/trailblaze_power/{name}.png", "image", 0.9,
                               relative=True, take_screenshot=False, scale_range=(0.9, 1.1))

    left = card("reserved_trailblaze_power")
    if not left:
        return None
    right = card("stellar_jade")
    middle = None if consumed else card("fuel")
    if not right or (not consumed and not middle):
        raise PowerError("未确认后备和星琼卡片的相对位置")
    pair = _card_row(frame.width, left, right, middle)
    counts = []
    for (x, y), (r, b) in (left, right):
        if not y < 327 * frame.height / 720 < b:
            raise PowerError("补充卡片不在同一行")
        cx = (x + r) // 2
        rect = (cx - round(36 * frame.width / 1280), round(362 * frame.height / 720),
                cx + round(36 * frame.width / 1280), round(391 * frame.height / 720))
        for area in ((x, y, r, b), rect):
            point = ui.calculate_click_position(_point(ui, area))
            if guard.api.gui.WindowFromPoint(point) != guard.window.hwnd:
                raise PowerError("补充资源卡片被遮挡")
        count = _number(_text(frame, rect))
        if count is None:
            raise PowerError("未确认剩余资源数量")
        counts.append(count)
    if not counts[0]:
        raise PowerError("后备余量或卡片布局不匹配")
    if consumed:
        _, bottom, edge, _ = _rect(frame, CONFIRM)
        text = _text(frame, (frame.width - edge, rect[3], edge, bottom))
        if not _method_matches("后备开拓力", text):
            raise PowerError("末瓶使用后未确认后备页面")
    guard.check()
    gap = (left[1][0], left[0][1], right[0][0], left[1][1])
    if guard.api.gui.WindowFromPoint(ui.calculate_click_position(_point(ui, gap))) != guard.window.hwnd:
        raise PowerError("燃料卡片位置被遮挡")
    pair["counts"] = sha256(str(counts).encode()).hexdigest()
    return pair


class InventoryMismatch(PowerError):
    """已读到库存，但与上次的预期余量不符。"""


class _Order:
    def __init__(self, guard, source, balance):
        self.guard, self.source, self.balance = guard, source, balance
        self.stock = self.count = self.remaining = None
        self.sent = self.verified = False
        self.neighbors = None

    def click(self, ui, point, *, confirm=False):
        def check_point():
            # checkpoint 可能一直等到恢复，窗口和帧时效必须在其返回后再核对。
            _check_input()
            self.guard.check()
            x, y = ui.calculate_click_position(point)
            if (self.guard.api.gui.WindowFromPoint((x, y)) != self.guard.window.hwnd
                    or ui.screenshot_age is None or ui.screenshot_age >= 2):
                raise PowerError("补充窗口被遮挡或画面已失效")

        def recheck_amount():
            # 落账可能跨过弹窗变化。重新读取同一来源、准确数量和原确认点。
            check_point()
            seq = ui._screenshot_seq
            actual, _, button = _read_amount(ui, self.source)
            if (type(seq) is not int or type(ui._screenshot_seq) is not int or ui._screenshot_seq <= seq
                    or actual != self.count or ui.calculate_click_position(button) != target):
                raise PowerError("补充数量或确认位置已变化，取消本次操作")
            check_point()

        def check(_):
            check_point()
            if confirm:
                if self.sent:
                    raise PowerError("本次补充已经发出")
                self.guard.before_confirm(self.source, self.balance, self.count, self.stock, recheck_amount,
                                          neighbors=self.neighbors)
                self.sent = True

        if getattr(ui.input_handler, "reports_dispatch", False) is not True:
            raise PowerError("无法确认补充操作是否已发送")
        if confirm:
            target = ui.calculate_click_position(point)
        with observe_input_dispatch(check):
            if not ui.click_element_with_pos(point) or (confirm and not self.sent):
                raise PowerError("无法确认补充操作")

    def check_hidden(self, ui, directory, template):
        # 缺图本身不能证明耗尽，另核对同一帧上剩余卡片的居中布局。
        previous, previous_seq = None, None
        for _ in range(2):
            frame, _, _ = ui.take_screenshot()

            def card(name):
                return ui.find_element(f"{directory}/{name}.png", "image", 0.9, relative=True,
                                       take_screenshot=False, scale_range=(0.9, 1.1))

            if _text(frame, _rect(frame, TITLE)) != "开拓力补充" or card(template):
                raise PowerError("补充卡片识别不稳定")
            jade = card("stellar_jade")
            if not jade:
                raise PowerError("未确认剩余补充卡片")
            if self.sent and self.source == "燃料" and self.remaining == 0 and self.neighbors is not None:
                pair = _neighbors(ui, frame, self.guard, consumed=True)
                old = self.neighbors
                if (not pair or pair["counts"] != old["counts"] or not _recentered(old, pair)
                        or previous is not None and (previous != pair or ui._screenshot_seq <= previous_seq)):
                    raise PowerError("燃料消失后剩余两卡的布局或库存不一致")
                previous, previous_seq = pair, ui._screenshot_seq
                continue
            if self.sent and self.remaining == 0 and jade[0][0] < frame.width / 2 < jade[1][0]:
                other = "fuel" if self.source == "后备开拓力" else "reserved_trailblaze_power"
                if card(other):
                    raise PowerError("补充卡片与库存不一致")
                continue
            if self.source == "后备开拓力":
                fuel = card("fuel")
                if not fuel or not fuel[1][0] < frame.width / 2 < jade[0][0]:
                    raise PowerError("未确认后备开拓力已耗尽")
            else:
                raise PowerError("未确认燃料库存")
        self._stock(0)

    def _stock(self, stock):
        if self.sent:
            if self.remaining != stock:
                raise InventoryMismatch("补充后的库存与使用量不一致")
            self.verified = True
            return False
        # 不够下一场的零头无法省下一份燃料，留在后备中。
        needed = 1 if self.source == "燃料" else COST - self.balance
        if stock < needed:
            return False
        self.stock = stock
        self.count = needed
        self.remaining = stock - self.count
        return True

    def select(self, ui, crop, stock):
        if stock != read_number(ui, crop, _number, "未能再次确认库存", retries=1):
            raise PowerError("补充库存读数不一致")
        if not self._stock(stock):
            return None
        previous_seq = None
        for index in range(2):
            frame, _, _ = ui.take_screenshot()
            top = _rect(frame, crop)[3]
            _, bottom, right, _ = _rect(frame, CONFIRM)
            line = _text(frame, (frame.width - right, top, right, bottom))
            if (_text(frame, _rect(frame, TITLE)) != "开拓力补充"
                    or not _method_matches(self.source, line)
                    or _number(_text(frame, _rect(frame, crop))) != stock):
                raise PowerError("未确认补充方式及库存")
            if self.source == "燃料" and stock == 1:
                pair = _neighbors(ui, frame, self.guard, consumed=False)
                if index and (self.neighbors != pair or pair and ui._screenshot_seq <= previous_seq):
                    raise PowerError("末瓶使用前剩余资源有变")
                self.neighbors, previous_seq = pair, ui._screenshot_seq
            button = _confirm(ui, frame)
        return button

    def amount_button(self, ui):
        value, field, _ = _read_amount(ui, self.source)
        if self.source == "后备开拓力" and value != self.count:
            if not 1 <= value <= self.stock:
                raise PowerError("后备开拓力取出数量无效")
            self.click(ui, field)
            for key in ["end", *(["backspace"] * len(str(value))), *str(self.count)]:
                self.guard.check()
                _check_input()
                if not ui.press_key(key, wait_time=0.05):
                    raise PowerError("无法设置后备开拓力数量")
        for _ in range(2):
            value, _, confirm = _read_amount(ui, self.source)
            if value != self.count:
                raise PowerError("补充数量与下一场所需不符")
        return confirm


def _visit(guard, order, *, verify=False):
    from tasks.power.power import MAP_POWER

    def locate():
        return auto.find_element("./assets/images/share/power/trailblaze_power/trailblaze_power.png",
                                 "image", 0.9, crop=MAP_POWER)

    try:
        with limit_input_deadline(monotonic() + 25):
            confirm = _prepare_exchange(auto, screen, guard.config, locate, "map", True, order=order)
            if confirm:
                if verify or order.sent:
                    raise PowerError("库存复核期间出现新的确认按钮")
                order.click(auto, confirm, confirm=True)
                _find_text(auto, "获得物品", ITEM_POPUP, retries=8)
    finally:
        guard.check()
        with limit_input_deadline(monotonic() + 10):
            _return_from_dialog(auto, screen, "map", exchange_sent=order.sent and not verify, desktop=True, order=order)


def verify_stock(guard, source, balance, stock, count):
    order = _Order(guard, source, balance)
    order.sent = True
    order.remaining = stock - count
    if source == "燃料" and stock == count == 1:
        receipt = guard.pending or guard.session.record.get(RECEIPT)
        if (not receipt or receipt.get("state") != "pending" or receipt.get("source") != source
                or receipt.get("balance") != balance or receipt.get("stock") != 1 or receipt.get("count") != 1):
            raise PowerError("缺少末瓶的原始操作记录")
        order.neighbors = receipt.get("neighbors")
    with screenshot_retry_timeout(5):
        _visit(guard, order, verify=True)
        if not order.verified:
            raise PowerError("未核实补充后的库存")


def withdraw(guard, power, source, balance):
    order = _Order(guard, source, balance)
    with screenshot_retry_timeout(5):
        _visit(guard, order)
        if not order.sent:
            return 0
        amount = 60 if source == "燃料" else order.count
        if power.get() not in (balance + amount, balance + amount + 1):
            raise PowerError("补充后开拓力未到账，保留原记录")
        verify_stock(guard, source, balance, order.stock, order.count)
        return amount
