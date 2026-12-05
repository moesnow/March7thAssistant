"""主界面尚未解锁「谁人的陵寝」时的识别、多场景中止与防误报测试。"""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

from tasks.weekly import unknowable_ui as ui
from tests.test_tasks.test_unknowable import runtime


def _home_frame(image, *, stories=("消逝的帝国", "未来的预演"), tomb=False, collection_btn=False,
                rebuild=True, in_progress=False, extra=()):
    positions = {
        "消逝的帝国": (744, 201),
        "未来的预演": (1488, 280),
        "冰冷的技术": (770, 716),
        "知识的中心": (1010, 935),
    }
    labels = [ui.Label("不可知域", (153, 80))]
    if rebuild:
        labels.append(ui.Label("重整模型", (120, 1001)))
    for name in stories:
        labels.append(ui.Label(name, positions[name]))
    if tomb:
        labels.append(ui.Label("谁人的陵寝", (1180, 519)))
    if collection_btn:
        labels.append(ui.Label("庸众集>", (1821, 949)))
    if in_progress:
        labels.append(ui.Label("进行中", (780, 240)))
    labels.extend(extra)
    frame = ui.Frame(image, labels)
    frame.match = lambda *args, **kwargs: None
    return frame


@pytest.mark.parametrize("stories", [
    ("消逝的帝国",),
    ("消逝的帝国", "未来的预演"),
    ("消逝的帝国", "未来的预演", "冰冷的技术", "知识的中心"),
])
@pytest.mark.parametrize("rebuild", [True, False])
def test_locked_home_detected_with_or_without_rebuild_button(stories, rebuild):
    image = Image.new("RGB", (1920, 1080))
    frame = _home_frame(image, stories=stories, rebuild=rebuild)
    assert frame.page == "home"
    assert frame.home_mode == "分形档案"
    assert frame.tomb_missing_on_home is True


def test_tomb_missing_excludes_unlocked_collection_transition_and_story_required():
    image = Image.new("RGB", (1920, 1080))
    # 已解锁谁人的陵寝。
    assert _home_frame(image, tomb=True).tomb_missing_on_home is False
    # 庸众集切换回分形档案的过渡帧：右下角已有「庸众集」，中央关卡尚未淡入。
    transition = _home_frame(image, stories=(), tomb=False, collection_btn=True)
    assert transition.page == "home" and transition.home_mode == "分形档案"
    assert transition.tomb_missing_on_home is False
    # 仅有标题和重整模型（过渡帧或遮挡），未出现任何前置剧情关卡。
    minimal = _home_frame(image, stories=(), tomb=False, collection_btn=False, rebuild=True)
    assert minimal.page == "home" and minimal.tomb_missing_on_home is False
    # 庸众集主界面。
    collection = _home_frame(image, stories=(), extra=(ui.Label("分形档案>", (1800, 948)),))
    assert collection.page == "home" and collection.home_mode == "庸众集"
    assert collection.tomb_missing_on_home is False
    # 混沌涟漪仍优先识别为 story_required。
    ripple = _home_frame(image, extra=(ui.Label("混沌涟漪", (1192, 518)),))
    assert ripple.page == "story_required" and ripple.tomb_missing_on_home is False


def test_frame_read_rechecks_tomb_crop_before_marking_missing(monkeypatch):
    from module.ocr import ocr

    calls = []

    def recognize(pixels):
        calls.append(pixels.shape[:2])
        if len(calls) == 1:
            return [
                ([(103, 67), (204, 67), (204, 94), (103, 94)], ("不可知域", .99)),
                ([(676, 184), (810, 184), (810, 218), (676, 218)], ("消逝的帝国", .99)),
            ]
        return [([(74, 44), (206, 44), (206, 74), (74, 74)], ("谁人的陵寝", .98))]

    monkeypatch.setattr(ocr, "recognize_multi_lines", recognize)
    monkeypatch.setattr(ui.Frame, "match", lambda *args, **kwargs: None)
    frame = ui.Frame.read(Image.new("RGB", (1920, 1080)))
    assert calls == [(1080, 1920), (120, 320)]
    assert frame.page == "home" and frame.has("谁人的陵寝", area=(300, 150, 1700, 950))
    assert frame.tomb_missing_on_home is False


@pytest.mark.parametrize("resume", [False, True])
@pytest.mark.parametrize("preserve", [False, True])
@pytest.mark.parametrize("in_progress", [False, True])
def test_locked_home_stops_both_entry_modes_with_clear_guidance_and_no_restart(
        runtime, monkeypatch, tmp_path, resume, preserve, in_progress):
    from utils import paths

    module, clock, _, _, auto = runtime
    monkeypatch.setattr(paths, "error_screenshots_dir", lambda: tmp_path)
    locked = _home_frame(auto.screenshot, in_progress=in_progress)
    monkeypatch.setattr(ui.Frame, "read", lambda *args, **kwargs: locked)
    task = module.UnknowableDomain(preserve_run=preserve)
    task.held = {"w"}
    task._restart = Mock()
    with pytest.raises(module.UnknowableTombLocked) as raised:
        task.start(resume=resume)
    error = raised.value
    assert error.reason == "unknowable_tomb_locked" and error.preserve_game
    assert "谁人的陵寝" in str(error) and "尚未解锁" in str(error)
    assert "消逝的帝国" in str(error) and "中途接管" in str(error)
    if in_progress:
        assert "进行中" in str(error)
    assert "谁人的陵寝" in error.notification_message
    assert error.screenshot and (tmp_path / "unknowable_100.png").is_file()
    assert task.completed == task.restarts == 0 and not task.held
    assert clock.now < 105  # 约 1 秒确认即停，不空等 15 秒步骤超时。
    task._restart.assert_not_called()
    auto.click_element_with_pos.assert_not_called()
    auto.press_key.assert_not_called()
    auto.input_handler.press_key_up.assert_called_once_with("w")
    module.publish_progress.assert_called_once_with(
        phase="interrupted", unknowable_completed=0, unknowable_restarts=0,
        interruption_reason="unknowable_tomb_locked")


@pytest.mark.parametrize("resume", [False, True])
def test_collection_mode_stops_cleanly_when_tomb_not_unlocked(runtime, monkeypatch, tmp_path, resume):
    from utils import paths

    module, _, config, _, auto = runtime
    config["unknowable_mode"] = "庸众集"
    monkeypatch.setattr(paths, "error_screenshots_dir", lambda: tmp_path)
    locked = _home_frame(auto.screenshot)
    monkeypatch.setattr(ui.Frame, "read", lambda *args, **kwargs: locked)
    task = module.UnknowableDomain(preserve_run=False)
    task._restart = Mock()
    with pytest.raises(module.UnknowableTombLocked) as raised:
        task.start(resume=resume)
    error = raised.value
    assert error.reason == "unknowable_tomb_locked"
    assert "谁人的陵寝" in str(error) and "庸众集" in str(error) and "混沌涟漪" in str(error)
    assert error.screenshot and (tmp_path / "unknowable_100.png").is_file()
    assert task.completed == task.restarts == 0
    task._restart.assert_not_called()
    auto.click_element_with_pos.assert_not_called()


def test_expansion_to_locked_home_waits_through_blank_home_then_stops(runtime, monkeypatch, tmp_path):
    from utils import paths

    module, _, _, _, auto = runtime
    monkeypatch.setattr(paths, "error_screenshots_dir", lambda: tmp_path)
    expansion = ui.Frame(auto.screenshot, [ui.Label("扩展装置", (126, 65)), ui.Label("不可知域", (920, 560))])
    expansion.match = lambda *args, **kwargs: None
    blank_home = _home_frame(auto.screenshot, stories=(), tomb=False, rebuild=True)
    locked = _home_frame(auto.screenshot, stories=("消逝的帝国", "未来的预演"), tomb=False, rebuild=False)
    state = {"step": 0}
    clicked = []

    def read(*args, **kwargs):
        if not clicked:
            return expansion
        state["step"] += 1
        return blank_home if state["step"] == 1 else locked

    auto.click_element_with_pos.side_effect = lambda box: clicked.append(box[0]) or True
    monkeypatch.setattr(ui.Frame, "read", read)
    task = module.UnknowableDomain(preserve_run=False)
    task._restart = Mock()
    with pytest.raises(module.UnknowableTombLocked):
        task.start()
    assert clicked == [(1270, 570)]
    task._restart.assert_not_called()


@pytest.mark.parametrize("tomb_unlocked", [False, True])
@pytest.mark.parametrize("page_kind", ["setup", "resume"])
def test_story_chapter_setup_or_resume_returns_to_home_first(runtime, monkeypatch, tmp_path, tomb_unlocked, page_kind):
    from utils import paths

    module, _, _, _, auto = runtime
    monkeypatch.setattr(paths, "error_screenshots_dir", lambda: tmp_path)
    story_page = ui.Frame(auto.screenshot, [
        ui.Label("不可知域", (144, 52)),
        ui.Label("消逝的帝国", (165, 79)),
        ui.Label("启动「模拟宇宙」" if page_kind == "setup" else "继续进度", (1677, 969)),
    ])
    story_page.match = lambda *args, **kwargs: None
    home = _home_frame(auto.screenshot, tomb=tomb_unlocked, in_progress=(page_kind == "resume"))
    tomb_resume = ui.Frame(auto.screenshot, [
        ui.Label("谁人的陵寝", (164, 79)),
        ui.Label("继续进度", (1693, 969)),
    ])
    tomb_resume.match = lambda *args, **kwargs: None
    field = ui.Frame(auto.screenshot, [ui.Label("(1/4)第一位面-区域-战斗", (168, 28))])
    field.match = lambda *args, **kwargs: None
    state = {"page": "story"}

    def read(*args, **kwargs):
        return {"story": story_page, "home": home, "tomb_resume": tomb_resume, "field": field}[state["page"]]

    auto.press_key.side_effect = lambda key, **kwargs: state.update(page="home") if key == "esc" else None
    auto.click_element_with_pos.side_effect = lambda box: state.update(
        page="tomb_resume" if state["page"] == "home" else "field") or True
    monkeypatch.setattr(ui.Frame, "read", read)
    task = module.UnknowableDomain(preserve_run=False)
    task._run_one = Mock()
    task._restart = Mock()
    if tomb_unlocked:
        assert task.start() is True
        task._run_one.assert_called_once()
        auto.press_key.assert_called_once_with("esc", wait_time=.12)
    else:
        with pytest.raises(module.UnknowableTombLocked) as raised:
            task.start()
        assert "谁人的陵寝" in str(raised.value)
        auto.press_key.assert_called_once_with("esc", wait_time=.12)
        auto.click_element_with_pos.assert_not_called()
        task._restart.assert_not_called()


@pytest.mark.parametrize("caller", ["event_battle", "portal", "battle_recheck", "unexpected_home", "collection_takeover"])
def test_leave_reentry_to_locked_home_stops_immediately_and_preserves_progress(
        runtime, monkeypatch, tmp_path, caller):
    from utils import paths

    module, _, config, _, auto = runtime
    monkeypatch.setattr(paths, "error_screenshots_dir", lambda: tmp_path)
    if caller == "collection_takeover":
        config["unknowable_mode"] = "庸众集"
    task = module.UnknowableDomain(preserve_run=False)
    task._restart = Mock()
    stage = (ui.Stage(1, 2, "事件") if caller == "event_battle"
             else ui.Stage(1, 1, "战斗") if caller in ("portal", "battle_recheck", "collection_takeover")
             else ui.Stage(1, 2, "战斗"))
    field_text = f"({stage.area}/{stage.total})第一位面-区域-{stage.kind}"
    frames = {
        "field": ui.Frame(auto.screenshot, [ui.Label(field_text, (168, 28))]),
        "exit": ui.Frame(auto.screenshot, [ui.Label("暂离", (1350, 897)), ui.Label("结束并结算", (1300, 981))]),
        "office": ui.Frame(auto.screenshot, [ui.Label("黑塔的办公室", (123, 28))]),
        "expansion": ui.Frame(auto.screenshot, [ui.Label("扩展装置", (126, 65)), ui.Label("不可知域", (920, 560))]),
        "home": _home_frame(auto.screenshot, stories=("消逝的帝国", "未来的预演"), tomb=False, in_progress=True),
    }
    for current in frames.values():
        current.match = lambda *args, **kwargs: None
    state = {"page": "home" if caller == "unexpected_home" else "field", "clicks": []}
    if caller == "event_battle":
        task.stage = stage
        task.event_battle_finished = stage.key
    elif caller == "portal":
        task.stage = stage
        task.finished_stage = stage.key
        task._navigate_portal = Mock(side_effect=module.UnknowableError("未找到下一区域交互点"))
    elif caller == "battle_recheck":
        task.stage = stage
        task._engage_battle = Mock(return_value=(frames["field"], True))
    elif caller == "unexpected_home":
        task.stage = stage

    def read(*args, **kwargs):
        return frames[state["page"]]

    def press(key, **kwargs):
        if key == "esc" and state["page"] == "field":
            state["page"] = "exit"

    def click(box):
        state["clicks"].append((state["page"], box[0]))
        if state["page"] == "exit":
            state["page"] = "office"
        elif state["page"] == "expansion":
            state["page"] = "home"
        return True

    auto.press_key.side_effect = press
    auto.click_element_with_pos.side_effect = click
    monkeypatch.setattr(ui.Frame, "read", read)
    monkeypatch.setattr(module, "screen", SimpleNamespace(
        change_to=Mock(side_effect=lambda target: state.update(page="expansion"))))

    with pytest.raises(module.UnknowableTombLocked) as raised:
        task.start(resume=True)
    message = str(raised.value)
    assert "暂离后回到不可知域主界面" in message and "谁人的陵寝" in message
    assert "继续进度" in message and "中途接管" in message
    if caller == "collection_takeover":
        assert "庸众集" in message
    assert task.restarts == 0 and task.completed == 0
    task._restart.assert_not_called()
    # 主界面上不误点任何剧情关卡或结算按钮。
    assert all(page != "home" for page, _ in state["clicks"])


@pytest.mark.parametrize("retry_defeat", [False, True])
def test_defeat_return_to_locked_home_honors_retry_setting(runtime, monkeypatch, tmp_path, retry_defeat):
    from utils import paths

    module, _, config, _, auto = runtime
    config["unknowable_retry_defeat"] = retry_defeat
    monkeypatch.setattr(paths, "error_screenshots_dir", lambda: tmp_path)
    defeat = ui.Frame(auto.screenshot, [ui.Label("战斗失败", (960, 300)), ui.Label("终止战斗并结算", (680, 985))])
    result = ui.Frame(auto.screenshot, [ui.Label("返回主界面", (960, 975))])
    locked = _home_frame(auto.screenshot)
    for current in (defeat, result):
        current.match = lambda *args, **kwargs: None
        current.light_button = lambda area: True
    state = {"page": "defeat"}
    monkeypatch.setattr(ui.Frame, "read", lambda *args, **kwargs: {"defeat": defeat, "result": result, "home": locked}[state["page"]])
    auto.click_element_with_pos.side_effect = lambda box: state.update(
        page="result" if state["page"] == "defeat" else "home") or True
    task = module.UnknowableDomain(preserve_run=False)
    task._restart = Mock()
    if not retry_defeat:
        assert task.start(resume=True) is True
        assert task.defeats == 1 and task.completed == 0
    else:
        with pytest.raises(module.UnknowableTombLocked):
            task.start(resume=True)
        assert task.defeats == 1 and task.restarts == 0
        task._restart.assert_not_called()


@pytest.mark.parametrize("count", [1, 2])
def test_victory_return_to_locked_home_completes_current_run_before_next_entry(runtime, monkeypatch, tmp_path, count):
    from utils import paths

    module, _, config, _, auto = runtime
    config["unknowable_count"] = count
    monkeypatch.setattr(paths, "error_screenshots_dir", lambda: tmp_path)
    locked = _home_frame(auto.screenshot)
    monkeypatch.setattr(ui.Frame, "read", lambda *args, **kwargs: locked)
    task = module.UnknowableDomain(preserve_run=False)
    task.final_won = True
    task._restart = Mock()
    if count == 1:
        assert task.start(resume=True) is True
        assert task.completed == 1
    else:
        with pytest.raises(module.UnknowableTombLocked):
            task.start(resume=True)
        assert task.completed == 1 and task.restarts == 0
        task._restart.assert_not_called()


def test_production_restart_returning_to_locked_home_stops_without_extra_restarts(runtime, monkeypatch, tmp_path):
    from utils import paths

    module, _, _, _, auto = runtime
    monkeypatch.setattr(paths, "error_screenshots_dir", lambda: tmp_path)
    locked = _home_frame(auto.screenshot)
    monkeypatch.setattr(ui.Frame, "read", lambda *args, **kwargs: locked)
    task = module.UnknowableDomain(preserve_run=False)
    task._run_one = Mock(side_effect=module.UnknowableError("临时失败"))
    with pytest.raises(module.UnknowableTombLocked) as raised:
        task.start(resume=True)
    assert raised.value.reason == "unknowable_tomb_locked"
    assert task.restarts == 0
    assert module.log.error.call_count == 1  # 只经由一次 _terminal 落日志和截图。


@pytest.mark.parametrize("scenario", ["collection_transition", "transient_miss"])
def test_unlocked_home_recovers_from_animation_or_transient_ocr_miss(runtime, monkeypatch, scenario):
    module, _, _, _, auto = runtime
    if scenario == "collection_transition":
        frames = [
            _home_frame(auto.screenshot, stories=(), tomb=False, collection_btn=True),
            _home_frame(auto.screenshot, stories=(), tomb=False, collection_btn=True),
            _home_frame(auto.screenshot, stories=(), tomb=False, collection_btn=True),
            _home_frame(auto.screenshot, tomb=True, collection_btn=True),
        ]
    else:
        frames = [
            _home_frame(auto.screenshot, tomb=False),
            _home_frame(auto.screenshot, tomb=False),
            _home_frame(auto.screenshot, tomb=True),
        ]
    resume = ui.Frame(auto.screenshot, [ui.Label("谁人的陵寝", (164, 79)), ui.Label("继续进度", (1693, 969))])
    resume.match = lambda *args, **kwargs: None
    field = ui.Frame(auto.screenshot, [ui.Label("(1/4)第一位面-区域-战斗", (168, 28))])
    field.match = lambda *args, **kwargs: None
    seq = iter(frames)
    state = {"page": "home"}

    def read(*args, **kwargs):
        if state["page"] == "home":
            return next(seq, frames[-1])
        return resume if state["page"] == "resume" else field

    auto.click_element_with_pos.side_effect = lambda box: state.update(
        page="resume" if state["page"] == "home" else "field") or True
    monkeypatch.setattr(ui.Frame, "read", read)
    task = module.UnknowableDomain(preserve_run=True)
    assert task._enter().page == "field"


@pytest.mark.parametrize("fault", ["capture_once", "stop", "deadline"])
def test_tomb_check_honors_capture_retry_stop_and_deadline(runtime, monkeypatch, tmp_path, fault):
    from utils import paths
    from utils.pause import RunStopRequested

    module, clock, _, control, auto = runtime
    monkeypatch.setattr(paths, "error_screenshots_dir", lambda: tmp_path)
    locked = _home_frame(auto.screenshot)
    monkeypatch.setattr(ui.Frame, "read", lambda *args, **kwargs: locked)
    task = module.UnknowableDomain()
    calls = {"n": 0}

    def capture():
        calls["n"] += 1
        if fault == "capture_once" and calls["n"] == 2:
            raise RuntimeError("截图短暂不可用")
        if fault == "stop" and calls["n"] == 2:
            control.checkpoint.side_effect = RunStopRequested()
        if fault == "deadline" and calls["n"] == 2:
            clock.now = task.deadline

    auto.take_screenshot.side_effect = capture
    expected = {"stop": RunStopRequested, "deadline": module.UnknowableTimeout}.get(fault, module.UnknowableTombLocked)
    with pytest.raises(expected):
        task.start()
    auto.click_element_with_pos.assert_not_called()
