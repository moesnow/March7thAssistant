"""结算正文和按钮同含“确认”时，沿实际任务入口重开并保留故障边界。"""
from unittest.mock import Mock

import pytest

from tasks.weekly import unknowable_ui as ui
from tests.test_tasks.test_unknowable import EventHandoffStop, runtime


def restart_world(runtime, monkeypatch, *, fault=None, button="确认", task_class=None):
    from utils.pause import RunStopRequested

    module, clock, config, control, auto = runtime
    config.update(unknowable_max_restarts=1, unknowable_time_limit=1)
    task = (task_class or module.UnknowableDomain)(preserve_run=False)
    task.stage = ui.Stage(3, 3, "遭遇")
    state = dict(page="field", pending=0, inputs=[], faulted=False, captures=0, entries=0)
    labels = {
        "field": [ui.Label("(3/6)第三位面-区域-遭遇", (170, 28))],
        "exit": [ui.Label("暂离", (640, 970)), ui.Label("结束并结算", (1300, 970))],
        "confirm": [ui.Label("提示", (960, 300)),
                    ui.Label("结束「模拟宇宙：不可知域」将进行结算并重置进度", (960, 425)),
                    ui.Label("您确认结束进程吗？", (960, 480)),
                    ui.Label("确认", (1800, 180)),  # 弹窗外的同名文字不能作为目标。
                    ui.Label("结束并结算", (1300, 970)),  # 背景菜单不能盖过弹窗按钮。
                    ui.Label("取消", (720, 745)), ui.Label(button, (1200, 745))],
        "result": [ui.Label("返回主界面", (960, 970))],
        "home": [ui.Label("谁人的陵寝", (1180, 519))],
    }

    def capture():
        state["captures"] += 1
        clock.sleep(.02)
        if state["pending"] and clock.now >= state["pending"]:
            state.update(page="result", pending=0)
        if state["page"] == "confirm":
            if fault == "unavailable" or fault == "capture_once" and not state["faulted"]:
                state["faulted"] = True
                raise RuntimeError("结算画面截图暂不可用")

    def read(image):
        if state["page"] == "confirm":
            if fault == "ocr_once" and not state["faulted"]:
                state["faulted"] = True
                raise RuntimeError("结算文字短暂漏读")
            if fault == "stop":
                control.checkpoint.side_effect = RunStopRequested()
            elif fault == "deadline":
                clock.now = task.deadline
        frame = ui.Frame(image, labels.get(state["page"], []))
        frame.match = lambda *args, **kwargs: None
        return frame

    def click(box):
        page, point = state["page"], box[0]
        state["inputs"].append((page, point))
        if page == "confirm":
            if point == (1200, 745) and not state["pending"]:
                if fault == "late_receipt":
                    state["pending"] = clock.now+3
                else:
                    state["page"] = "result"
        else:
            state["page"] = {"exit": "confirm", "result": "home"}[page]

    def key(name, **kwargs):
        assert name == "esc" and state["page"] == "field"
        state["inputs"].append(("field", name))
        state["page"] = "exit"

    def enter():
        assert state["page"] == "home"
        state["entries"] += 1
        state["page"] = "new_match"

    def run_one():
        if state["entries"]:
            raise EventHandoffStop("new_match")
        raise module.UnknowableError("画框丢失，需要结算重开")

    auto.take_screenshot.side_effect = capture
    auto.click_element_with_pos.side_effect = click
    auto.press_key.side_effect = key
    task._enter = Mock(side_effect=enter)
    task._run_one = Mock(side_effect=run_one)
    monkeypatch.setattr(ui.Frame, "read", read)
    return task, state


@pytest.mark.parametrize("fault", [None, "capture_once", "ocr_once", "late_receipt", "unavailable", "stop", "deadline"])
@pytest.mark.parametrize("button", ["确认", "确定"])
def test_restart_targets_the_modal_button_and_preserves_fault_bounds(runtime, monkeypatch, tmp_path, fault, button):
    from utils import paths
    from utils.pause import RunStopRequested

    module, _, _, _, _ = runtime
    monkeypatch.setattr(paths, "error_screenshots_dir", lambda: tmp_path)
    task, state = restart_world(runtime, monkeypatch, fault=fault, button=button)
    expected = {"unavailable": module.UnknowableUnavailable, "stop": RunStopRequested,
                "deadline": module.UnknowableTimeout}.get(fault, EventHandoffStop)
    with pytest.raises(expected):
        task.start(resume=True)
    confirms = [point for page, point in state["inputs"] if page == "confirm"]
    assert all(point == (1200, 745) for point in confirms)
    succeeded = expected is EventHandoffStop
    assert state["entries"] == task.restarts == int(succeeded)
    assert task.completed == task.defeats == 0 and not task.final_won and not task.held
    assert state["captures"] < 50
    if succeeded:
        assert confirms and len(confirms) <= (3 if fault == "late_receipt" else 1)
        assert state["page"] == "new_match" and task.stage is None
    else:
        assert not confirms and state["page"] == "confirm"
