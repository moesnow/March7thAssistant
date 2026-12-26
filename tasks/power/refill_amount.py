"""按已识别的数量输入框取用下一场所缺的资源，不使用最大值按钮。"""
import re
from time import monotonic

import cv2
import numpy as np

from module.automation import auto
from module.automation.automation import screenshot_retry_timeout
from module.automation.input_base import limit_input_deadline, observe_input_dispatch
from module.ocr import ocr
from module.screen import screen
from tasks.power.daily_refill import COST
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
    if source not in title or any(key in title for key in ("星琼", "支付", "购买", "兑换次数", "充值")):
        raise PowerError("数量页补充来源不匹配")
    field = _amount_field(frame, source)
    digits = ocr.recognize_multi_lines(frame.crop(field)) or []
    if len(digits) != 1 or digits[0][1][1] < 0.9 or (value := _number(digits[0][1][0])) is None:
        raise PowerError("未确认补充数量")
    return value, _point(ui, field), _confirm(ui, frame)


class _Order:
    def __init__(self, guard, source, balance):
        self.guard, self.source, self.balance = guard, source, balance
        self.stock = self.count = self.remaining = None
        self.sent = self.verified = False

    def click(self, ui, point, *, confirm=False):
        def check_point():
            self.guard.check()
            x, y = ui.calculate_click_position(point)
            if (self.guard.api.gui.WindowFromPoint((x, y)) != self.guard.window.hwnd
                    or ui.screenshot_age is None or ui.screenshot_age >= 2):
                raise PowerError("补充窗口被遮挡或画面已失效")
            _check_input()

        def check(_):
            check_point()
            if confirm:
                if self.sent:
                    raise PowerError("本次补充已经发出")
                self.guard.before_confirm(self.source, self.balance, self.count, self.stock, check_point)
                self.sent = True

        if getattr(ui.input_handler, "reports_dispatch", False) is not True:
            raise PowerError("无法确认补充操作是否已发送")
        with observe_input_dispatch(check):
            if not ui.click_element_with_pos(point) or (confirm and not self.sent):
                raise PowerError("无法确认补充操作")

    def check_hidden(self, ui, directory, template):
        # 缺图本身不能证明耗尽，另核对同一帧上剩余卡片的居中布局。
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
                raise PowerError("补充后的库存与使用量不一致")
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
        for _ in range(2):
            frame, _, _ = ui.take_screenshot()
            top = _rect(frame, crop)[3]
            _, bottom, right, _ = _rect(frame, CONFIRM)
            line = _text(frame, (frame.width - right, top, right, bottom))
            if (_text(frame, _rect(frame, TITLE)) != "开拓力补充"
                    or not _method_matches(self.source, line)
                    or _number(_text(frame, _rect(frame, crop))) != stock):
                raise PowerError("未确认补充方式及库存")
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
