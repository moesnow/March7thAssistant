from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

from tasks.weekly import unknowable_ui as ui


@pytest.mark.parametrize("text,expected", [
    ("·(1/4)第一位面-区域-战斗", (1, 1, "战斗")),
    ("（4 / 8）第二位面-区域-精英", (2, 4, "精英")),
    ("(5/6)第三位面-区域-休整", (3, 5, "休整")),
    ("(6/6)第三位面-区域-首领", (3, 6, "首领")),
    ("(6/8）第二位面-区域-事件", (2, 6, "事件")),
    ("(3/4)第一位面-区域-奖励", (1, 3, "奖励")),
    ("4/4）第一位面-区域-首领", (1, 4, "首领")),
    ("（4/8第二位面-区域-精英", (2, 4, "精英")),
    ("6/6第三位面-区域-首领", (3, 6, "首领")),
    ("·（4/4）第一位面-区域-装置", (1, 4, "首领")),
    ("（4/4）第—位面-区域-首领", (1, 4, "首领")),
    ("(4/8)第二位面-区域-装置", (2, 4, "精英")),
    ("(5/6)第三位面-区域-装置", (3, 5, "休整")),
    ("(2/4)第一位面-区域-装置", None),
    ("(4/4)第一位面", None),
    ("(8/4)第一位面-区域-战斗", None),
    ("(1/8)第一位面-区域-战斗", None),
    ("(1/6)第四位面-区域-战斗", None),
    ("(1/1)第四位面-区域-谬误", (4, 1, "谬误")),
    ("第四位面-区域-谬误", (4, 1, "谬误")),
])
def test_stage(text, expected):
    result = ui.parse_stage(text)
    assert result == (ui.Stage(*expected) if expected else None)


def expansion_frame(image, index, *, hide_selected=False):
    from tasks.base.universe_expansion import EXPANSIONS

    labels = [ui.Label("扩展装置", (150, 66))]
    if not hide_selected:
        labels.append(ui.Label(EXPANSIONS[index], (890, 560)))
    if index:
        labels.append(ui.Label(EXPANSIONS[index-1], (910, 222)))
    if index < 2:
        labels.append(ui.Label(EXPANSIONS[index+1], (910, 942)))
    return ui.Frame(image, labels)


@pytest.mark.parametrize("initial", range(3))
@pytest.mark.parametrize("target", range(3))
def test_all_expansion_modes_share_bidirectional_selection(initial, target):
    from tasks.base.universe_expansion import EXPANSIONS, select_expansion, selected_expansion

    image = Image.new("RGB", (1920, 1080))
    state = dict(index=initial)
    directions = []
    def swipe(start, end):
        delta = 1 if end[1] < start[1] else -1
        directions.append(delta)
        state['index'] += delta
    observe = lambda: expansion_frame(image, state['index'])
    result = select_expansion(observe(), EXPANSIONS[target], observe=observe, swipe=swipe, sleep=Mock(), check=Mock())
    assert selected_expansion(result) == EXPANSIONS[target]
    assert directions == [1 if target > initial else -1] * abs(target-initial)


def test_expansion_selection_ignores_adjacent_titles_and_other_pages():
    from tasks.base.universe_expansion import selected_expansion

    image = Image.new("RGB", (1920, 1080))
    assert selected_expansion(expansion_frame(image, 1, hide_selected=True)) is None
    assert selected_expansion(ui.Frame(image, [ui.Label("不可知域", (890, 560))])) is None


def expansion_entry_world(runtime, monkeypatch, *, initial=0, fault="normal", task_class=None):
    """从实际任务入口经过导航、截图/OCR、滑动和进入回执；不运行对局。"""
    from utils.pause import RunStopRequested

    module, clock, _, control, auto = runtime
    task = (task_class or module.UnknowableDomain)(preserve_run=True)
    task._run_one = Mock()
    task._configure_difficulty = task._configure_tendency = task._choose_team = lambda frame: frame
    state = dict(index=initial, page="office" if fault == "navigation" else "expansion",
                 captures=0, reads=0, actions=[], pending=None, swipes=0)

    def capture():
        state['captures'] += 1
        clock.sleep(.05)
        if fault == "stop_before_send" and state['captures'] == 1:
            control.checkpoint.side_effect = RunStopRequested()
        if fault == "lookup_deadline" and state['captures'] == 1:
            clock.sleep(1)
        if fault == "step_deadline" and state['captures'] == 2:
            clock.sleep(34.4)
        if fault == "persistent_capture" or fault == "capture" and state['captures'] == 2:
            raise RuntimeError("截图暂不可用")
        if state['pending'] and clock.now >= state['pending'][0]:
            _, key, value = state['pending']
            state[key] = value
            state['pending'] = None

    def read(image, **kwargs):
        state['reads'] += 1
        if fault == "ocr" and state['reads'] == 2:
            raise RuntimeError("OCR 暂不可用")
        if state['page'] == "expansion":
            hide = fault == "unreadable" or fault == "missed_title" and state['reads'] <= 3
            if fault == "transition" and state['pending']:
                return ui.Frame(image)
            return expansion_frame(image, state['index'], hide_selected=hide)
        labels = {
            "office": [ui.Label("黑塔的办公室", (123, 28))],
            "home": [ui.Label("不可知域", (153, 80)), ui.Label("重整模型", (120, 1001)),
                     ui.Label("谁人的陵寝", (1180, 518))],
            "setup": [ui.Label("启动「模拟宇宙」", (1676, 969))],
            "field": [ui.Label("(1/4)第一位面-区域-战斗", (168, 28))],
            "wrong_home": [],
        }[state['page']]
        return ui.Frame(image, labels)

    def swipe(start, end, **kwargs):
        assert kwargs == dict(duration=.8, take_screenshot=False)
        assert state['page'] == "expansion"
        state['swipes'] += 1
        state['actions'].append(("swipe", state['index'], clock.now))
        if fault in ("window_lost", "input_interrupted"):
            raise (module.GameWindowLost if fault == "window_lost" else module.InputInterrupted)("输入已中止")
        if fault == "rejected" and state['swipes'] == 1 or fault == "persistent_input":
            return False
        if fault == "ignored" and state['swipes'] == 1:
            return True
        index = state['index'] + (1 if end[1] < start[1] else -1)
        assert 0 <= index <= 2
        if fault in ("late", "transition"):
            state['pending'] = (clock.now+2, "index", index)
        else:
            state['index'] = index
        if fault == "stop":
            control.checkpoint.side_effect = RunStopRequested()
        if fault == "deadline":
            clock.sleep(1)
        if fault == "receipt_false":
            return False
        if fault == "receipt_error":
            raise RuntimeError("输入已发出但回执丢失")
        return True

    def click(points, **kwargs):
        point = points[0]
        state['actions'].append(("click", state['index'], point))
        if state['page'] == "expansion":
            if point[0] < 1100:  # 兼容基线点击相邻玩法文字的路径。
                state['index'] = 2
            elif state['index'] != 2:
                state['page'] = "wrong_home"
            elif fault == "late_entry":
                state['pending'] = (clock.now+2, "page", "home")
            else:
                state['page'] = "home"
        else:
            state['page'] = {"home": "setup", "setup": "field"}[state['page']]

    auto.take_screenshot.side_effect = capture
    auto.click_element_with_pos.side_effect = click
    auto.drag_mouse = Mock(side_effect=swipe)
    monkeypatch.setattr(ui.Frame, "read", read)
    monkeypatch.setattr(ui.Frame, "match", lambda *args, **kwargs: None)
    monkeypatch.setattr(module, "screen", SimpleNamespace(
        change_to=Mock(side_effect=lambda target: state.update(page="expansion"))))
    if fault in ("deadline", "lookup_deadline"):
        # start() 开始后由同一真实检查层读取此预算。
        task._start_match_timer = lambda: setattr(task, "deadline", clock.now+.5)
    return task, state


@pytest.mark.parametrize("initial", range(3))
def test_task_entry_finds_unknowable_from_every_expansion(runtime, monkeypatch, initial):
    task, state = expansion_entry_world(runtime, monkeypatch, initial=initial)
    assert task.start() is True
    assert task.completed == 1 and state['page'] == "field"
    assert state['swipes'] == 2-initial
    assert all(action[1] == 2 for action in state['actions'] if action[0] == "click")
    task._run_one.assert_called_once()


@pytest.mark.parametrize("fault", [
    "navigation", "capture", "ocr", "missed_title", "late", "transition", "ignored",
    "rejected", "receipt_false", "receipt_error", "late_entry",
])
def test_expansion_entry_recovers_local_faults_without_entering_other_modes(runtime, monkeypatch, fault):
    task, state = expansion_entry_world(runtime, monkeypatch, fault=fault)
    assert task.start() is True
    assert state['page'] == "field" and task.restarts == 0
    assert all(action[1] == 2 for action in state['actions'] if action[0] == "click")
    assert state['swipes'] == (3 if fault in ("ignored", "rejected") else 2)
    if fault == "late_entry":
        assert len([action for action in state['actions'] if action[0] == "click"]) == 3


@pytest.mark.parametrize("fault", [
    "persistent_capture", "unreadable", "persistent_input", "stop", "stop_before_send", "deadline", "lookup_deadline",
    "step_deadline", "window_lost", "input_interrupted",
])
def test_expansion_entry_has_bounded_failures_and_preserves_stop(runtime, monkeypatch, fault):
    from utils.pause import RunStopRequested

    module, clock, _, _, _ = runtime
    task, state = expansion_entry_world(runtime, monkeypatch, fault=fault)
    error = (module.GameWindowLost if fault == "window_lost" else module.InputInterrupted if fault == "input_interrupted"
             else RunStopRequested if fault in ("stop", "stop_before_send") else module.UnknowableTimeout
             if fault in ("deadline", "lookup_deadline") else module.UnknowableReviewRequired)
    with pytest.raises(error):
        task.start()
    assert task.completed == task.restarts == 0
    assert not [action for action in state['actions'] if action[0] == "click"]
    assert state['swipes'] <= 6 and clock.now < 136
    assert state['swipes'] == (1 if fault in ("stop", "deadline", "step_deadline", "window_lost", "input_interrupted")
                               else 6 if fault == "persistent_input" else 0)
    task._run_one.assert_not_called()


def test_unknown_frame_rechecks_top_left_title_on_the_same_image(monkeypatch):
    from module.ocr import ocr

    sizes = []
    def recognize(pixels):
        sizes.append(pixels.shape[:2])
        if len(sizes) == 1:
            return []
        return [([(40, 10), (305, 10), (305, 30), (40, 30)], ("4/4）第一位面-区域-首领", .99))]
    monkeypatch.setattr(ocr, "recognize_multi_lines", recognize)
    monkeypatch.setattr(ui.Frame, "match", lambda *args, **kwargs: None)
    frame = ui.Frame.read(Image.new("RGB", (1920, 1080)))
    assert frame.page == "field" and frame.stage == ui.Stage(1, 4, "首领")
    assert sizes == [(1080, 1920), (55, 700)]


def test_choice_priority_is_lexicographic():
    base = ui.Choice(0, (490, 470), "选项")
    candidates = [replace(base, catalog=True), replace(base, tendency=2, green=2, synthesis=True)]
    assert ui.choose_option(candidates, "scepter") is candidates[0]
    candidates = [replace(base, tendency=1), replace(base, green=2, synthesis=True)]
    assert ui.choose_option(candidates, "scepter") is candidates[0]
    candidates = [replace(base, green=1), replace(base, synthesis=True)]
    assert ui.choose_option(candidates, "component") is candidates[0]
    candidates = [base, replace(base, index=1, synthesis=True)]
    assert ui.choose_option(candidates, "component") is candidates[1]


@pytest.mark.parametrize("count,index", [(2, 0), (3, 1)])
def test_choice_ties(count, index):
    choices = [ui.Choice(i, (0, 0), str(i)) for i in range(count)]
    assert ui.choose_option(choices, "scepter").index == index
    choices[0] = replace(choices[0], green=2, tendency=2, synthesis=True)
    assert ui.choose_option(choices, "curio").index == index


def test_synthesis_extra_reward_is_a_component_selection(monkeypatch):
    frame = ui.Frame(Image.new("RGB", (1920, 1080)), [ui.Label("组件合成完毕，获得额外组件", (960, 146))])
    monkeypatch.setattr(frame, "match", lambda *args, **kwargs: None)
    assert frame.page == "component"


class Clock:
    now = 100.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


@pytest.fixture
def runtime(monkeypatch):
    from tasks.weekly import unknowable as module
    clock = Clock()
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=clock.monotonic, sleep=clock.sleep, time_ns=lambda: 100))
    monkeypatch.setattr(module, "publish_progress", Mock())
    monkeypatch.setattr(module, "log", Mock())
    from tasks.weekly import unknowable_workbench
    monkeypatch.setattr(unknowable_workbench, "log", Mock())
    monkeypatch.setattr(module, "SessionContext", SimpleNamespace(from_environment=lambda: None))
    control = SimpleNamespace(checkpoint=Mock(), register_input=Mock())
    monkeypatch.setattr(module, "pause_ctl", control)
    defaults = dict(unknowable_tendency="终结技", unknowable_count=1, unknowable_time_limit=120,
                    unknowable_max_restarts=2, unknowable_debug=False)
    config = SimpleNamespace(get_value=lambda key, default=None: defaults.get(key, default),
                             get_game_hotkey=lambda key, default: default)
    monkeypatch.setattr(module, "cfg", config)
    monkeypatch.setattr(module, "get_control_backend", lambda config: "local")
    monkeypatch.setattr(module, "get_ui_profile", lambda config: SimpleNamespace(name="pc_1080"))
    auto = SimpleNamespace(screenshot=Image.new("RGB", (1920, 1080)), screenshot_pos=(0, 0, 1920, 1080),
                           screenshot_scale_factor=1, input_handler=SimpleNamespace(press_key_up=Mock()),
                           press_key=Mock(), press_key_down=Mock(), press_mouse=Mock(),
                           click_element_with_pos=Mock(), take_screenshot=Mock(), find_element=Mock())
    monkeypatch.setattr(module, "auto", auto)
    return module, clock, defaults, control, auto


def test_development_failure_keeps_match(runtime, monkeypatch):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain(preserve_run=True)
    task._observe = Mock(return_value=SimpleNamespace(page="field"))
    task._run_one = Mock(side_effect=RuntimeError("识别失败"))
    task._restart = Mock()
    with pytest.raises(module.UnknowableReviewRequired, match="识别失败"):
        task.start(resume=True)
    task._restart.assert_not_called()
    auto.press_key.assert_not_called()


@pytest.mark.parametrize("resume", [False, True])
@pytest.mark.parametrize("preserve", [False, True])
@pytest.mark.parametrize("labels", [
    [ui.Label("不可知域", (153, 80)), ui.Label("混沌涟漪", (1192, 518)),
     ui.Label("重整模型", (120, 1001))],
    [ui.Label("混沌涟漪", (1160, 134)), ui.Label("启动「模拟宇宙」", (1676, 969))],
    [ui.Label("混沌涟漪", (1160, 134)), ui.Label("继续进度", (1676, 969))],
])
def test_story_detection_stops_both_entry_modes_without_inputs_or_restarts(
        runtime, monkeypatch, tmp_path, resume, preserve, labels):
    from utils import paths

    module, _, _, _, auto = runtime
    monkeypatch.setattr(paths, "error_screenshots_dir", lambda: tmp_path)
    frame = ui.Frame(auto.screenshot, labels)
    monkeypatch.setattr(ui.Frame, "read", lambda *args, **kwargs: frame)
    task = module.UnknowableDomain(preserve_run=preserve)
    task.held = {"w", "shift"}
    task._restart = Mock()
    with pytest.raises(module.UnknowableStoryRequired) as raised:
        task.start(resume=resume)
    error = raised.value
    assert error.reason == "unknowable_story_required" and error.preserve_game
    assert "尚未适配" in str(error) and "自行完成" in str(error)
    assert "中途接管" in str(error) and "未预期的问题" in str(error)
    assert error.notification_message == "不可知域已停止：请手动完成「混沌涟漪」后再运行。"
    assert error.screenshot and (tmp_path / "unknowable_100.png").is_file()
    assert task.completed == task.restarts == 0 and not task.held
    task._restart.assert_not_called()
    auto.take_screenshot.assert_called_once()
    auto.click_element_with_pos.assert_not_called()
    auto.press_key.assert_not_called()
    auto.press_key_down.assert_not_called()
    auto.press_mouse.assert_not_called()
    assert {call.args[0] for call in auto.input_handler.press_key_up.call_args_list} == {"w", "shift"}
    module.publish_progress.assert_called_once_with(
        phase="interrupted", unknowable_completed=0, unknowable_restarts=0,
        interruption_reason="unknowable_story_required")


@pytest.mark.parametrize("fault", ["capture", "ocr", "late_title", "stop", "deadline"])
def test_story_detection_recovers_local_read_faults_and_honors_stop_and_deadline(
        runtime, monkeypatch, tmp_path, fault):
    from utils import paths
    from utils.pause import RunStopRequested

    module, clock, _, control, auto = runtime
    monkeypatch.setattr(paths, "error_screenshots_dir", lambda: tmp_path)
    task = module.UnknowableDomain()
    task._restart = Mock()
    frame = ui.Frame(auto.screenshot, [ui.Label("混沌涟漪", (1192, 518))])
    read = Mock(return_value=frame)
    monkeypatch.setattr(ui.Frame, "read", read)
    if fault == "capture":
        auto.take_screenshot.side_effect = [RuntimeError("首帧截图丢失"), True]
    elif fault == "ocr":
        read.side_effect = [RuntimeError("首帧 OCR 失败"), frame]
    elif fault == "late_title":
        read.side_effect = [SimpleNamespace(page="unknown"), frame]
    elif fault == "stop":
        control.checkpoint.side_effect = RunStopRequested()
    elif fault == "deadline":
        auto.take_screenshot.side_effect = lambda: setattr(clock, "now", task.deadline)
    expected = RunStopRequested if fault == "stop" else (
        module.UnknowableTimeout if fault == "deadline" else module.UnknowableStoryRequired)
    with pytest.raises(expected):
        task.start(resume=True)
    assert task.completed == task.restarts == 0
    task._restart.assert_not_called()
    auto.click_element_with_pos.assert_not_called()
    auto.press_key.assert_not_called()
    auto.press_mouse.assert_not_called()
    if fault in ("capture", "ocr", "late_title"):
        assert auto.take_screenshot.call_count == 2


def test_story_detected_after_opening_regular_chapter_stops_before_setup(runtime, monkeypatch, tmp_path):
    from utils import paths

    module, _, _, _, auto = runtime
    monkeypatch.setattr(paths, "error_screenshots_dir", lambda: tmp_path)
    home = ui.Frame(auto.screenshot, [ui.Label("谁人的陵寝", (1192, 518))])
    setup = ui.Frame(auto.screenshot, [ui.Label("混沌涟漪", (1160, 134)),
                                      ui.Label("启动「模拟宇宙」", (1676, 969))])
    monkeypatch.setattr(ui.Frame, "read", Mock(side_effect=[home, home, setup]))
    task = module.UnknowableDomain()
    task._restart = Mock()
    task._configure_difficulty = Mock()
    task._choose_team = Mock()
    with pytest.raises(module.UnknowableStoryRequired):
        task.start()
    auto.click_element_with_pos.assert_called_once_with(((1192, 518), (1192, 518)))
    auto.press_key.assert_not_called()
    task._configure_difficulty.assert_not_called()
    task._choose_team.assert_not_called()
    task._restart.assert_not_called()
    assert task.completed == task.restarts == 0


def test_story_detection_takes_priority_over_background_buttons_and_popups():
    frame = ui.Frame(Image.new("RGB", (1920, 1080)), [
        ui.Label("混沌涟漪", (1160, 134)), ui.Label("谁人的陵寝", (1192, 518)),
        ui.Label("点击空白处关闭", (960, 790)), ui.Label("继续进度", (1676, 969))])
    assert frame.page == "story_required"


def test_production_restart_renews_budget_after_settling_the_old_match(runtime):
    module, clock, _, _, _ = runtime
    task = module.UnknowableDomain()
    error = RuntimeError("无法前进")
    task._run_one = Mock(side_effect=[error, True])
    deadlines = []
    def restart():
        deadlines.append(task.deadline)
        clock.now += 30
        task._reset_match()
    task._restart = Mock(side_effect=restart)
    assert task.start(resume=True)
    assert task.completed == 1 and task.restarts == 1
    assert deadlines == [task.deadline-30]


def test_restart_limit_does_not_claim_success(runtime):
    module, _, _, _, _ = runtime
    task = module.UnknowableDomain()
    task._run_one = Mock(side_effect=RuntimeError("持续不可用"))
    task._restart = Mock()
    with pytest.raises(module.UnknowableUnavailable, match="已用完 2 次重开"):
        task.start(resume=True)
    assert task.completed == 0
    assert task._restart.call_count == 2


@pytest.mark.parametrize("from_battle", [False, True])
def test_actual_restart_settles_confirms_closes_rewards_and_enters_new_match(runtime, from_battle):
    module, clock, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.deadline = clock.now+120
    task.stage = ui.Stage(2, 5, "战斗")
    task.finished_stage = (2, 5)
    task.reward_finished = True
    state = {"page": "battle" if from_battle else "field", "selected": False, "tendency": "击破"}
    clicked = []
    labels = {
        "field": [ui.Label("(5/8)第二位面-区域-战斗", (170, 28))],
        "battle": [],
        "retreat": [ui.Label("撤退", (1300, 970))],
        "battle_confirm": [ui.Label("是否撤退？", (960, 480)), ui.Label("确认", (1200, 700))],
        "exit": [ui.Label("结束并结算", (1300, 970)), ui.Label("暂离", (640, 970))],
        "confirm": [ui.Label("是否结束本次探索？", (960, 480)), ui.Label("确认", (1200, 700))],
        "result": [ui.Label("返回主界面", (960, 970))],
        "close": [ui.Label("点击空白处关闭", (960, 790))],
        "unlock": [ui.Label("权限解锁", (960, 150)), ui.Label("确认", (960, 997))],
        "home": [ui.Label("谁人的陵寝", (1180, 519))],
        "setup": [ui.Label("启动「模拟宇宙」", (1700, 970)), ui.Label("难题等级0", (710, 153))],
        "tendency": [ui.Label("请选择倾向", (960, 200)), ui.Label("终结技", (720, 705)), ui.Label("确认", (960, 980))],
        "scepter": [ui.Label("选择权杖", (960, 145))],
    }
    def observe():
        current_labels = list(labels[state['page']])
        if state['page'] == 'setup':
            current_labels.append(ui.Label(state['tendency'], (1300, 845)))
        elif state['page'] == 'tendency':
            current_labels.append(ui.Label('适合以'+state['tendency']+'为主的队伍', (960, 885)))
        frame = ui.Frame(auto.screenshot, current_labels)
        def match(path, *args, **kwargs):
            if state['page'] == "battle" and path.endswith("battle_speed.png"):
                return 1600, 50
            if state['page'] == "retreat" and path.endswith("retreat.png"):
                return 1300, 970
            return None
        frame.match = match
        return frame
    transitions = dict(retreat="battle_confirm", battle_confirm="field", exit="confirm", confirm="result", result="close", close="unlock", unlock="home", home="setup")
    def click(box, **kwargs):
        page = state['page']
        clicked.append(page)
        if page in transitions:
            state['page'] = transitions[page]
        elif page == "setup":
            state['page'] = "scepter" if state['selected'] else "tendency"
        elif page == "tendency":
            if box[0][1] > 900:
                state.update(page="setup", selected=True)
            else:
                assert box[0] == (720, 560)
                state['tendency'] = '终结技'
        return True
    def key(key, **kwargs):
        assert key == "esc"
        state['page'] = "retreat" if state['page'] == "battle" else "exit"
    auto.click_element_with_pos.side_effect = click
    auto.press_key.side_effect = key
    task._observe = observe
    task._restart()
    assert state['page'] == "scepter"
    assert task.stage is task.finished_stage is None
    assert not task.reward_finished and not task.final_won
    assert clicked == (["retreat", "battle_confirm"] if from_battle else [])+[
        "exit", "confirm", "result", "close", "unlock", "home", "setup", "tendency", "tendency", "setup"]


def test_stop_is_never_retried(runtime):
    module, _, _, control, auto = runtime
    from utils.pause import RunStopRequested
    task = module.UnknowableDomain()
    task._restart = Mock()
    control.checkpoint.side_effect = RunStopRequested()
    with pytest.raises(RunStopRequested):
        task.start(resume=True)
    task._restart.assert_not_called()
    auto.press_key.assert_not_called()


def test_timeout_reached_during_recognition_prevents_input(runtime):
    module, clock, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.deadline = clock.now+1
    def slow_capture():
        clock.now += 2
    auto.take_screenshot.side_effect = slow_capture
    with pytest.raises(module.UnknowableTimeout):
        task._observe()
    auto.click_element_with_pos.assert_not_called()
    auto.press_key.assert_not_called()


def test_held_keys_release_even_if_one_release_fails(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.held = {"w", "shift"}
    auto.input_handler.press_key_up.side_effect = RuntimeError("回执丢失")
    task._release()
    assert auto.input_handler.press_key_up.call_count == 2
    assert not task.held


def test_event_second_miss_requires_review_and_does_not_restart(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain(preserve_run=True)
    task._detect_event = Mock(side_effect=[None, None])
    task._restart = Mock()
    with pytest.raises(module.UnknowableReviewRequired, match="前进 2 秒"):
        task._event(SimpleNamespace())
    assert task._detect_event.call_count == 2
    assert auto.press_key_down.call_args.args == ("w",)
    assert auto.input_handler.press_key_up.call_args.args == ("w",)
    task._restart.assert_not_called()


@pytest.mark.parametrize("persistent", [False, True])
def test_event_reacquires_after_local_loss_without_using_stale_position(runtime, persistent):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    field = ui.Frame(auto.screenshot, [ui.Label("(2/4)第一位面-区域-遭遇", (170, 28))])
    prompt = ui.Frame(auto.screenshot, [*field.labels, ui.Label("事件", (1270, 612))])
    event_page = SimpleNamespace(page="event")
    task._prompt = lambda frame: frame is prompt
    box = ((800, 300), (1120, 700))
    task._detect_event = Mock(side_effect=[box, None, None if persistent else box])
    task._observe = Mock(side_effect=[field, field, prompt, event_page])
    task._process_event = Mock(return_value=event_page)
    if persistent:
        with pytest.raises(module.UnknowableError, match="停止沿旧位置移动"):
            task._event(field)
        assert auto.press_key_down.call_count == 1
        auto.press_key.assert_not_called()
    else:
        assert task._event(field) is event_page
        assert auto.press_key_down.call_count == 2
        auto.press_key.assert_called_once_with("f", wait_time=.12)
        task._process_event.assert_called_once()


def event_obstacle_world(runtime, monkeypatch, *, scenario='blocked', fault=None, task_class=None, through_main=False):
    module, clock, _, control, auto = runtime
    task = (task_class or module.UnknowableDomain)(preserve_run=True)
    task.stage = ui.Stage(2, 2, '遭遇')
    task.finished_stage = (2, 1)
    task.deadline = clock.now+40
    state = dict(steps=0, strafes=0, attacks=0, cleared=scenario in ('progress', 'turning'),
                 cleared_at=0, page='field', completed=False, missing=False, capture_failed=False, actions=[])
    header = ui.Label('(2/8)第二位面-区域-遭遇', (170, 28))
    def read(*args, **kwargs):
        if state['page'] != 'field':
            return SimpleNamespace(page=state['page'])
        label = header if scenario != 'scene_change' or not state['attacks'] else ui.Label('(3/8)第二位面-区域-战斗', (170, 28))
        labels = [label]
        ready = ((scenario == 'prompt' and state['steps'] >= 6)
                 or state['cleared'] and state['steps']-state['cleared_at'] >= (8 if scenario in ('progress', 'turning') else 2))
        if ready:
            labels.append(ui.Label('事件', (1270, 612)))
        elif scenario == 'other_prompt':
            labels.append(ui.Label('复活装置', (1270, 612)))
        frame = ui.Frame(auto.screenshot, labels)
        frame.match = lambda *args, **kwargs: None
        return frame
    def detect(**kwargs):
        if state['completed']:
            return None
        if fault == 'lost_after_attack' and state['attacks'] and not state['missing']:
            state['missing'] = True
            return None
        if fault == 'before_attack_deadline' and clock.now >= 102:
            clock.now = task.deadline
        scale = 1+.12*max(0, state['steps']-state['cleared_at']) if state['cleared'] else 1
        if scenario == 'jitter' and not state['cleared']:
            scale = 1+.01*(state['steps']%2)
        x = 1200 if scenario == 'turning' and state['strafes'] < 12 else 960
        return ((x-140*scale, 300), (x+140*scale, 300+400*scale))
    def down(key, **kwargs):
        assert key == 'w'
        state['steps'] += 1
        state['actions'].append('w')
    def key(key, **kwargs):
        state['actions'].append(key)
        if key in ('a', 'd'):
            state['strafes'] += 1
            clock.sleep(.2)
        else:
            assert key == 'f'
            state['page'] = 'event'
    def attack(**kwargs):
        assert not task.held, '清障前必须松开移动键'
        state['actions'].append('attack')
        state['attacks'] += 1
        if scenario != 'persistent':
            state['cleared'] = True
            state['cleared_at'] = state['steps']
        if scenario in ('battle', 'component', 'event'):
            state['page'] = scenario
        if fault == 'stop':
            from utils.pause import RunStopRequested
            control.checkpoint.side_effect = RunStopRequested()
        elif fault == 'deadline':
            clock.now = task.deadline
    def capture():
        if state['attacks'] and (fault == 'unavailable' or fault == 'capture' and not state['capture_failed']):
            state['capture_failed'] = True
            raise RuntimeError('清障后截图暂时不可用')
    def process():
        if through_main:
            state['completed'] = True
            state['page'] = 'field'
            return read()
        return SimpleNamespace(page='event')
    task._prompt = lambda frame: frame.page == 'field' and frame.has('事件', '复活装置', area=(1130, 550, 1650, 720))
    task._detect_event = Mock(side_effect=detect)
    task._process_event = Mock(side_effect=process)
    task._next_region = Mock(side_effect=EventHandoffStop('advanced'))
    task._restart = Mock()
    auto.press_key_down.side_effect = down
    auto.press_key.side_effect = key
    auto.press_mouse.side_effect = attack
    auto.take_screenshot.side_effect = capture
    monkeypatch.setattr(ui.Frame, 'read', read)
    return task, state, read()


@pytest.mark.parametrize('scenario,attacks', [('blocked', 1), ('jitter', 1), ('progress', 0), ('turning', 0), ('prompt', 0)])
def test_event_area_stall_uses_one_attack_and_rechecks_before_continuing(runtime, monkeypatch, scenario, attacks):
    task, state, frame = event_obstacle_world(runtime, monkeypatch, scenario=scenario)
    assert task._event(frame).page == 'event'
    assert state['attacks'] == attacks and state['page'] == 'event'
    assert not task.held and task.finished_stage == (2, 1)
    task._process_event.assert_called_once()
    if attacks:
        assert state['actions'].count('attack') == 1 and state['actions'][-1] == 'f'


@pytest.mark.parametrize('scenario', ['battle', 'component', 'event', 'scene_change'])
def test_event_attack_returns_changed_content_without_more_movement(runtime, monkeypatch, scenario):
    task, state, frame = event_obstacle_world(runtime, monkeypatch, scenario=scenario)
    after = task._event(frame)
    assert state['attacks'] == 1 and state['actions'][-1] == 'attack'
    assert after.page == ('field' if scenario == 'scene_change' else scenario)
    if scenario == 'scene_change':
        assert after.stage.key == (2, 3)
    if scenario != 'event':
        task._process_event.assert_not_called()


def test_persistent_event_obstacle_has_a_small_attack_limit(runtime, monkeypatch):
    module, clock, _, _, _ = runtime
    task, state, frame = event_obstacle_world(runtime, monkeypatch, scenario='persistent')
    with pytest.raises(module.UnknowableError, match='普攻清障 3 次'):
        task._event(frame)
    assert state['attacks'] == 3 and clock.now < 120 and not task.held


@pytest.mark.parametrize('fault', [None, 'capture', 'lost_after_attack', 'unavailable', 'stop', 'deadline', 'before_attack_deadline'])
def test_actual_event_entry_preserves_progress_and_stops_attack_retries(runtime, monkeypatch, tmp_path, fault):
    from utils import paths
    from utils.pause import RunStopRequested

    module, _, _, _, auto = runtime
    monkeypatch.setattr(paths, 'error_screenshots_dir', lambda: tmp_path)
    task, state, _ = event_obstacle_world(runtime, monkeypatch, fault=fault, through_main=True)
    expected = (RunStopRequested if fault == 'stop' else module.UnknowableTimeout if fault in ('deadline', 'before_attack_deadline')
                else module.UnknowableReviewRequired if fault == 'unavailable' else EventHandoffStop)
    with pytest.raises(expected):
        task.start(resume=True)
    assert state['attacks'] == (0 if fault == 'before_attack_deadline' else 1)
    assert task.finished_stage == ((2, 2) if fault in (None, 'capture', 'lost_after_attack') else (2, 1))
    assert task.completed == task.restarts == 0 and not task.held
    task._restart.assert_not_called()
    if fault in ('unavailable', 'stop', 'deadline'):
        assert state['actions'][-1] == 'attack'
        task._next_region.assert_not_called()


def test_action_waits_for_late_receipt_without_duplicate_click(runtime):
    module, clock, _, _, auto = runtime
    task = module.UnknowableDomain()
    frame = SimpleNamespace(done=False)
    final = SimpleNamespace(done=True)
    task._observe = Mock(side_effect=[frame, frame, final])
    result = task._action(frame, lambda f: (960, 970), lambda f: f.done, "失败")
    assert result is final
    assert auto.click_element_with_pos.call_count == 1


def test_selection_reuses_known_names_when_selected_frame_text_is_missing(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(3, 6, "首领")
    def frame(names):
        options = tuple(ui.Choice(i, (x, 470), name) for i, (name, x) in enumerate(zip(names, (490, 960, 1430))))
        return SimpleNamespace(page="component", choices=lambda tendency: options, has=lambda *args, **kwargs: False,
                               find=lambda *args, **kwargs: ui.Label("确认", (1700, 970)))
    before, selected, after = frame(("甲组件", "乙组件", "丙组件")), frame(()), frame(("丁零件", "戊零件", "己零件"))
    task._observe = Mock(side_effect=[selected, after])
    assert task._select(before) is after
    assert auto.click_element_with_pos.call_count == 2
    assert [call.args[0][0] for call in auto.click_element_with_pos.call_args_list] == [(960, 470), (1700, 970)]
    assert not task.reward_finished and not task.final_won
    assert task.finished_stage is None


def test_final_battle_followed_directly_by_event_retains_confirmed_victory(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(3, 6, "首领")
    battle = SimpleNamespace(page="battle", match=lambda *args, **kwargs: None)
    story = SimpleNamespace(page="event")
    task._observe = Mock(return_value=story)
    assert task._battle(battle) is story
    assert task.finished_stage == (3, 6) and task.final_won
    assert not task.reward_finished
    auto.press_key.assert_not_called()


def test_capture_single_failure_recovers_in_same_operation(runtime, monkeypatch):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.held = {"w", "shift"}
    auto.take_screenshot.side_effect = [RuntimeError("首帧丢失"), True]
    frame = SimpleNamespace(page="field")
    monkeypatch.setattr(ui.Frame, "read", lambda image: frame)
    assert task._observe() is frame
    assert auto.take_screenshot.call_count == 2
    assert {call.args[0] for call in auto.input_handler.press_key_up.call_args_list} == {"w", "shift"}
    assert not task.held


def test_action_never_clicks_after_its_deadline(runtime):
    module, clock, _, _, auto = runtime
    task = module.UnknowableDomain()
    frame = SimpleNamespace()
    def slow_find(frame):
        clock.now += 5
        return 960, 970
    with pytest.raises(module.UnknowableError, match="超时"):
        task._action(frame, slow_find, lambda frame: False, "失败", seconds=1)
    auto.click_element_with_pos.assert_not_called()


@pytest.mark.parametrize("capture_fault,late_receipt,moving", [(False, False, False), (True, True, True)])
@pytest.mark.parametrize("fourth", [False, True])
def test_actual_entry_runs_three_planes_with_optional_fourth_and_local_faults(runtime, monkeypatch, capture_fault, late_receipt, moving, fourth):
    """走真实任务入口、导航、选择和输入；故障只注入截图及游戏回执。"""
    module, clock, _, _, auto = runtime
    stages = [ui.Stage(plane, area, "休整" if (plane, area) == (3, 5) else "战斗")
              for plane, total in enumerate(ui.PLANE_LENGTHS, 1) for area in range(1, total+1)]
    if fourth:
        stages.append(ui.Stage(4, 1, "谬误"))
    state = dict(index=0, page="field", done=False, battle_frames=0, pending=None, delay=0, captures=0, approach_steps=0, prebattle_reward=False)
    clicks = []
    battles = []
    held = set()

    def make_frame():
        stage = stages[state['index']]
        page = state['page']
        if page == "field":
            plane = "一二三四"[stage.plane-1]
            labels = [ui.Label(f"({stage.area}/{stage.total})第{plane}位面-区域-{stage.kind}", (170, 28))]
            if (state['done'] or stage.kind == "休整") and (not moving or state['approach_steps'] >= 2):
                labels.append(ui.Label("区域-谬误" if fourth and stage.final else "区域-战斗", (1270, 612)))
        elif page == "component":
            labels = [ui.Label("选择组件", (960, 145)), ui.Label("确认", (1700, 970))]
            labels += [ui.Label(name, (x, 500)) for name, x in zip(("甲组件", "乙组件", "丙组件"), (490, 960, 1430))]
        elif page == "result":
            labels = [ui.Label("返回主界面", (960, 970))]
        elif page == "home":
            labels = [ui.Label("谁人的陵寝", (1180, 519))]
        else:
            labels = []
        frame = ui.Frame(auto.screenshot, labels)
        def match(path, *args, **kwargs):
            if path.endswith("/divergent_universe/enemy.png") and page == "field" and not state['done']:
                return 804, 60
            if path.endswith("battle_speed.png") and page == "battle":
                return 1600, 50
            if (path.endswith(("/f.png", "/interact.png")) and page == "field"
                    and (state['done'] or stage.kind == "休整") and (not moving or state['approach_steps'] >= 2)):
                return 1095, 612
            return None
        frame.match = match
        return frame

    def capture():
        state['captures'] += 1
        clock.now += .05
        if capture_fault and state['captures'] == 2:
            raise RuntimeError("首帧漏读")
        if state['delay']:
            state['delay'] -= 1
        elif state['pending']:
            state.update(state['pending'])
            state['pending'] = None
        if state['page'] == "battle":
            state['battle_frames'] += 1
            if state['battle_frames'] >= 3:
                state.update(page="component", done=True)
        if 'w' in held and (state['done'] or stages[state['index']].kind == "休整"):
            state['approach_steps'] += 1
        auto.screenshot = Image.new("RGB", (1920, 1080))

    def click(box, **kwargs):
        x, y = box[0]
        clicks.append((state['index'], state['page'], round(x), round(y)))
        if state['page'] == "component" and y > 900:
            state.update(pending=dict(page="field", done=not state['prebattle_reward'], prebattle_reward=False), delay=2 if late_receipt else 0)
        elif state['page'] == "result":
            state.update(pending=dict(page="home"), delay=1)
        return True

    def key(key, wait_time=.12):
        clock.sleep(wait_time)
        if key == "w" and (state['done'] or stages[state['index']].kind == "休整"):
            state['approach_steps'] += 1
        if (key == "f" and state['page'] == "field" and not state['pending']
                and (not moving or state['approach_steps'] >= 2)):
            index = state['index']+1
            before_boss = stages[index].final or stages[index].plane == 4
            state.update(pending=dict(index=index, page="component" if before_boss else "field", done=False,
                                      approach_steps=0, prebattle_reward=before_boss), delay=2 if late_receipt else 0)
        if key == "esc" and (stages[state['index']].final or stages[state['index']].plane == 4):
            assert state['done'], "首领尚未胜利，禁止结束对局"
            assert not fourth or stages[state['index']].plane == 4, "第三位面通关不能代替第四位面胜利"
            state.update(page="result")
        return True

    auto.take_screenshot.side_effect = capture
    auto.click_element_with_pos.side_effect = click
    auto.press_key.side_effect = key
    def hold(key_name):
        held.add(key_name)
        if key_name == "f":
            key(key_name)
    auto.press_key_down.side_effect = hold
    auto.input_handler.press_key_up.side_effect = lambda key: held.discard(key)
    def attack(**kwargs):
        if state['page'] != "battle":
            battles.append(state['index'])
            state.update(page="battle", battle_frames=0)
    auto.press_mouse.side_effect = attack
    monkeypatch.setattr(ui.Frame, "read", lambda image, **kwargs: make_frame())
    monkeypatch.setattr(ui, "find_portals", lambda image: (ui.Portal("purple" if fourth and stages[state['index']].final else "red", (960, 350), 50),))
    task = module.UnknowableDomain(preserve_run=True)
    task.fourth_plane = fourth
    task._rotate = Mock(side_effect=AssertionError("居中交互点不需要转向"))
    assert task.start(resume=True)
    assert task.completed == 1 and task.restarts == 0
    assert state['index'] == (18 if fourth else 17)
    assert not held
    assert battles == [index for index in range(len(stages)) if index != 16]
    assert len([click for click in clicks if click[1] == "component" and click[3] > 900]) == (20 if fourth else 18)
    assert all(click[2] == 960 for click in clicks if click[1] == "component" and click[3] < 900)


def test_unknowable_tasks_run_from_gui_and_cli():
    from module.accounts.runtime import ROTATABLE, TAKEOVER
    from utils.tasks import AVAILABLE_TASKS, CLI_ONLY_TASKS, PAUSABLE_TASKS
    for name in ("unknowable", "unknowabletemp"):
        assert name in AVAILABLE_TASKS and name in PAUSABLE_TASKS
        assert name not in CLI_ONLY_TASKS and name not in ROTATABLE
    # 中途接管只认游戏里当前登录的账号，不切号。
    assert "unknowabletemp" in TAKEOVER and "unknowable" not in TAKEOVER


def test_collection_total_matches_the_gui_summary():
    from app.content.special_model import COLLECTION_TOTAL
    from tasks.weekly.unknowable_ui import COLLECTION_LEVELS
    assert COLLECTION_TOTAL == len(COLLECTION_LEVELS)


def test_visible_interaction_takes_priority_over_offscreen_portal(runtime, monkeypatch):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(1, 3, "战斗")
    frame = ui.Frame(auto.screenshot, [ui.Label("(3/4)第一位面-区域-战斗", (170, 28)),
                                      ui.Label("区域-首领", (1270, 612))])
    frame.match = lambda path, *args, **kwargs: (1095, 614) if path.endswith("interact.png") else None
    after = ui.Frame(auto.screenshot, [ui.Label("(4/4)第一位面-区域-首领", (170, 28))])
    after.match = lambda *args, **kwargs: None
    task._observe = Mock(return_value=after)
    task._rotate = Mock(side_effect=AssertionError("应当立即交互"))
    assert task._next_region(frame) is after
    auto.press_key.assert_not_called()
    auto.press_key_down.assert_not_called()
    monkeypatch.setattr(ui, "find_portals", lambda image: ())
    assert ui.portal_targets(frame) == ()


def test_portal_stops_then_reacquires_prompt_before_interaction(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    def frame(area, ready=False):
        current = ui.Frame(auto.screenshot, [ui.Label(f"({area}/4)第一位面-区域-战斗", (170, 28)),
                                             ui.Label("区域-战斗", (1270, 612))])
        current.match = lambda path, *args, **kwargs: (1095, 612) if ready and path.endswith("interact.png") else None
        return current
    before, stopped, ready, after = frame(1, True), frame(1), frame(1, True), frame(2)
    task._observe = Mock(side_effect=[stopped, stopped, ready, ready, after])
    assert task._interact_portal(before, (1, 1)) is after
    assert auto.press_key.call_count == 2
    assert all(call.args == ("s",) for call in auto.press_key.call_args_list)
    auto.press_key_down.assert_called_once_with("f")
    auto.input_handler.press_key_up.assert_called_once_with("f")


def test_rest_bypasses_station_encountered_while_finding_exit(runtime, monkeypatch):
    module, clock, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(3, 5, "休整")
    base = ui.Label("(5/6)第三位面-区域-休整", (170, 28))
    before = ui.Frame(auto.screenshot, [base, ui.Label("造物调试台", (1270, 612))])
    after = ui.Frame(auto.screenshot, [base, ui.Label("区域-首领", (1270, 612))])
    task._prompt = lambda frame: True
    task._observe = Mock(return_value=after)
    final = object()
    task._interact_portal = Mock(return_value=final)
    started = clock.now
    monkeypatch.setattr(ui, "portal_targets", lambda frame: (ui.Portal("red", (960, 350), 50),))
    assert task._next_region(before) is final
    assert [call.args for call in auto.press_key_down.call_args_list] == [("a",), ("w",)]
    auto.press_key.assert_not_called()
    assert clock.now-started == pytest.approx(1)


def test_exit_waits_for_menu_and_confirmation_receipts_with_field_header(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    menu = ui.Frame(auto.screenshot, [ui.Label("结束并结算", (1300, 970))])
    confirmation = ui.Frame(auto.screenshot, [ui.Label("(6/6)第三位面-区域-首领", (170, 28)),
                                              ui.Label("是否结束并结算？", (960, 480)), ui.Label("确认", (1200, 700))])
    result = ui.Frame(auto.screenshot, [ui.Label("返回主界面", (960, 970))])
    for frame in (menu, confirmation, result):
        frame.match = lambda *args, **kwargs: None
    assert confirmation.page == "exit"
    state = {"frame": menu}
    def click(*args, **kwargs):
        state['frame'] = confirmation if state['frame'] is menu else result
    auto.click_element_with_pos.side_effect = click
    task._observe = lambda: state['frame']
    assert task._exit_menu(menu, finish=True) is result
    assert [call.args[0][0] for call in auto.click_element_with_pos.call_args_list] == [(1300, 970), (1200, 700)]


def test_exit_has_bounded_retries_when_game_never_acknowledges(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    menu = ui.Frame(auto.screenshot, [ui.Label("结束并结算", (1300, 970))])
    task._observe = Mock(return_value=menu)
    with pytest.raises(module.UnknowableError, match="未收到回执"):
        task._exit_menu(menu, finish=True)
    assert auto.click_element_with_pos.call_count == 3


def test_exit_without_final_victory_cancels_and_returns_to_field(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    confirmation = ui.Frame(auto.screenshot, [ui.Label("进行结算并重置进度，您确认结束进程吗？", (960, 420)),
                                              ui.Label("取消", (755, 780)), ui.Label("确认", (1180, 780))])
    menu = ui.Frame(auto.screenshot, [ui.Label("暂离", (640, 970)), ui.Label("结束并结算", (1300, 970))])
    field = ui.Frame(auto.screenshot, [ui.Label("(6/6)第三位面-区域-首领", (170, 28))])
    for frame in (confirmation, menu, field):
        frame.match = lambda *args, **kwargs: None
    assert confirmation.page == "exit"
    state = {"frame": confirmation}
    auto.click_element_with_pos.side_effect = lambda *args, **kwargs: state.update(frame=menu)
    auto.press_key.side_effect = lambda *args, **kwargs: state.update(frame=field)
    task._observe = lambda: state['frame']
    assert task._exit_menu(confirmation, finish=False) is field
    assert auto.click_element_with_pos.call_args.args[0][0] == (755, 780)
    auto.press_key.assert_called_once_with("esc", wait_time=.12)
    assert not task.final_won


def test_result_waits_through_transition_and_late_unlock_popup(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.final_won = True
    labels = [[ui.Label("返回主界面", (960, 970))], [ui.Label("点击空白处关闭", (960, 790))],
              [ui.Label("谁人的陵寝", (1180, 519))],
              [ui.Label("权限解锁", (960, 150)), ui.Label("确认", (960, 997))],
              [],
              [ui.Label("积分线已更新", (960, 539))], [ui.Label("积分奖励", (155, 339))], [],
              [ui.Label("谁人的陵寝", (1180, 519))]]
    frames = [ui.Frame(auto.screenshot, current) for current in labels]
    for frame in frames:
        frame.match = lambda *args, **kwargs: None
    sequence = iter(frames)
    task._observe = Mock(side_effect=lambda: next(sequence, frames[-1]))
    assert task._run_one()
    assert task._observe.call_count >= 9
    assert auto.click_element_with_pos.call_count == 3
    assert [call.args for call in auto.press_key.call_args_list] == [("esc",), ("esc",)]


def test_home_uses_fixed_navigation_when_chapter_title_is_hidden():
    frame = ui.Frame(Image.new("RGB", (1920, 1080)), [ui.Label("不可知域", (153, 80)), ui.Label("重整模型", (120, 1001))])
    frame.match = lambda *args, **kwargs: None
    assert frame.page == "home"
    overlay = ui.Frame(frame.image, [*frame.labels, ui.Label("积分线已更新", (960, 539))])
    assert overlay.page == "score_update"


def test_weekly_reward_is_closed_with_escape_without_claiming(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    reward = ui.Frame(auto.screenshot, [ui.Label("积分奖励", (155, 339)), ui.Label("一键领取", (1640, 728))])
    home = ui.Frame(auto.screenshot, [ui.Label("不可知域", (153, 80)), ui.Label("重整模型", (120, 1001))])
    reward.match = home.match = lambda *args, **kwargs: None
    assert reward.page == "weekly_reward"
    task._observe = Mock(return_value=home)
    assert task._finish_home(reward)
    auto.press_key.assert_called_once_with("esc", wait_time=.12)
    auto.click_element_with_pos.assert_not_called()


def test_boss_first_attack_precedes_releasing_w_after_two_seconds(runtime):
    module, clock, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(1, 4, "首领")
    field = ui.Frame(auto.screenshot, [ui.Label("(4/4)第一位面-区域-首领", (170, 28))])
    field.match = lambda path, *args, **kwargs: (804, 60) if path.endswith("/divergent_universe/enemy.png") else None
    battle = SimpleNamespace(page="battle")
    task._observe = Mock(side_effect=[field, battle, battle])
    task._battle = Mock(return_value="won")
    order = []
    def attack(**kwargs):
        assert task.held == {"w"}
        order.append(("attack", clock.now))
    auto.press_mouse.side_effect = attack
    auto.input_handler.press_key_up.side_effect = lambda key: order.append((key, clock.now))
    assert task._fight(field) == "won"
    assert order == [("attack", pytest.approx(102)), ("w", pytest.approx(102))]
    auto.press_mouse.assert_called_once_with(wait_time=.08)


def test_opening_attack_releases_w_even_when_input_is_interrupted(runtime):
    module, _, _, _, auto = runtime
    from module.automation.background_input import InputInterrupted
    task = module.UnknowableDomain()
    task.held = {"w"}
    auto.press_mouse.side_effect = InputInterrupted("输入被中断")
    with pytest.raises(InputInterrupted):
        task._opening_attack()
    auto.input_handler.press_key_up.assert_called_once_with("w")
    assert not task.held


def test_entire_difficulty_mode_locked_falls_back_to_zero():
    frame = ui.Frame(Image.new("RGB", (1920, 1080), "red"), [ui.Label("难题模式", (535, 348)),
                    ui.Label("通关「谁人的陵寝」后解锁", (535, 555))])
    assert frame.difficulty == 0
    assert not frame.difficulty_button_enabled(True)
    assert not frame.difficulty_button_enabled(False)


@pytest.mark.parametrize("initial,target,maximum,expected,clicks", [
    (0, 3, 1, 1, 1), (1, 6, 1, 1, 0), (3, 1, 3, 1, 2), (0, 6, 6, 6, 6), (1, 1, 1, 1, 0),
])
def test_difficulty_selection_and_locked_fallback(runtime, initial, target, maximum, expected, clicks):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.difficulty = target
    state = dict(level=initial)
    def observe():
        frame = ui.Frame(auto.screenshot, [ui.Label("启动「模拟宇宙」", (1700, 970)),
                                         ui.Label(f"难题等级{state['level']}", (710, 153))])
        frame.difficulty_button_enabled = lambda increase: state['level'] < maximum if increase else state['level'] > 0
        return frame
    def click(box, **kwargs):
        state['level'] += 1 if box[0][0] > 500 else -1
    task._observe = observe
    auto.click_element_with_pos.side_effect = click
    task._configure_difficulty(observe())
    assert task.actual_difficulty == expected
    assert auto.click_element_with_pos.call_count == clicks


def test_difficulty_change_waits_for_late_receipt_before_resending(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.difficulty = 1
    state = dict(reads=0, sent=False)
    def observe():
        state['reads'] += 1
        frame = ui.Frame(auto.screenshot, [ui.Label("启动「模拟宇宙」", (1700, 970)),
                                         ui.Label(f"难题等级{int(state['sent'] and state['reads'] >= 5)}", (710, 153))])
        frame.difficulty_button_enabled = lambda increase: True
        return frame
    auto.click_element_with_pos.side_effect = lambda *args, **kwargs: state.update(sent=True)
    task._observe = observe
    task._configure_difficulty(observe())
    assert task.actual_difficulty == 1
    auto.click_element_with_pos.assert_called_once()


def test_fourth_plane_requires_its_own_actual_victory(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.fourth_plane = True
    task.stage = ui.Stage(3, 6, "首领")
    task._record_victory()
    assert task.final_won and not task.goal_won
    task.stage = ui.Stage(4, 1, "谬误")
    assert task.stage.boss and task.stage.total == 1
    task._record_victory()
    assert task.goal_won and task.fourth_won
    assert task.finished_stage == (4, 1)
    assert ui.portal_color("区域-谬误") == "purple"


def test_takeover_fourth_plane_retains_normal_completion_but_needs_battle(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.fourth_plane = True
    task.stage = ui.Stage(4, 1, "谬误")
    battle = SimpleNamespace(page="battle", match=lambda *args, **kwargs: None)
    aftermath = SimpleNamespace(page="field")
    task._observe = Mock(return_value=aftermath)
    assert not task.goal_won
    task._battle(battle)
    assert task.final_won and task.fourth_won and task.goal_won


def test_fourth_plane_failure_explanation_is_not_a_defeat():
    frame = ui.Frame(Image.new("RGB", (1920, 1080)), [ui.Label("挑战失败不影响通关结算", (960, 450))])
    frame.match = lambda *args, **kwargs: None
    assert frame.page != "defeat"


def normal_defeat_world(runtime, monkeypatch, *, preserve=True, fault="normal", plane=3, task_class=None, retry=False):
    from utils.pause import RunStopRequested
    from tasks.weekly.weekly_reward import WEEKLY_TITLE

    module, clock, config, control, auto = runtime
    config["unknowable_count"] = 3
    config["unknowable_retry_defeat"] = retry
    task = (task_class or module.UnknowableDomain)(preserve_run=preserve)
    task.stage = ui.Stage(plane, 6 if plane == 3 else 1, "首领" if plane == 3 else "谬误")
    task.finished_stage = (3, 5) if plane == 3 else (3, 6)
    task.final_won = plane == 4
    task.fourth_plane = True
    task._restart = Mock(side_effect=EventHandoffStop("restart"))
    task._enter = Mock(side_effect=AssertionError("战败收尾不得进入新对局"))
    state = dict(page="defeat", pending=None, actions=[], capture_fault=False, ocr_fault=False,
                 return_ignored=False, result_ready_at=0)
    labels = {
        "defeat": [ui.Label("战斗失败", (960, 267)), ui.Label("终止战斗并结算", (714, 986)),
                   ui.Label("重新挑战", (1205, 986))],
        "confirm": [ui.Label("结束本场战斗并重置「模拟宇宙」？", (960, 508)),
                    ui.Label("取消", (768, 672)), ui.Label("确认", (1185, 672))],
        "result": [ui.Label("返回主界面", (960, 970))],
        "weekly": [ui.Label("积分奖励", (WEEKLY_TITLE[0]+70, WEEKLY_TITLE[1]+40))],
        "score": [ui.Label("积分线已更新", (960, 500))],
        "close": [ui.Label("点击空白处关闭", (960, 790))],
        "unlock": [ui.Label("权限解锁", (960, 150)), ui.Label("确认", (960, 997))],
        "home": [ui.Label("谁人的陵寝", (1192, 518))],
        "field": [ui.Label("(6/6)第三位面-区域-首领", (170, 28))],
    }
    state['labels'] = labels
    def capture():
        if state['pending'] and clock.now >= state['pending'][0]:
            state['page'] = state['pending'][1]
            state['pending'] = None
            if state['page'] == "result":
                state['result_ready_at'] = clock.now+(2 if fault == "button_fade" else 0)
        if state['actions'] and (fault == "unavailable" or fault == "capture" and not state['capture_fault']):
            state['capture_fault'] = True
            raise RuntimeError("战败收尾截图暂不可用")
    def read(*args, **kwargs):
        if state['actions'] and fault == "ocr" and not state['ocr_fault']:
            state['ocr_fault'] = True
            raise RuntimeError("战败收尾 OCR 首帧漏读")
        frame = ui.Frame(auto.screenshot, labels.get(state['page'], []))
        frame.match = lambda *args, **kwargs: None
        frame.light_button = lambda area: clock.now >= state['result_ready_at']
        find = frame.find
        def lookup(*targets, **options):
            found = find(*targets, **options)
            if fault == "lookup_deadline" and "终止战斗并结算" in targets:
                clock.now = task.deadline
            return found
        frame.find = lookup
        return frame
    def click(box, **kwargs):
        point = box[0]
        page = state['page']
        state['actions'].append(("click", page, point))
        target = {"defeat": (714, 986), "confirm": (1185, 672), "result": (960, 970),
                  "close": (960, 790), "unlock": (960, 997)}[page]
        assert point == target, "不得点击重新挑战或其他未知按钮"
        if page == "result":
            assert clock.now >= state['result_ready_at'], "等待返回按钮可用后才能点击"
        if fault == "return_not_ready" and page == "result" and not state['return_ignored']:
            state['return_ignored'] = True
            return True
        after = {"defeat": "field" if fault == "field" else "confirm", "confirm": "result",
                 "result": "weekly", "close": "unlock", "unlock": "home"}[page]
        delay = 4 if fault == "late" and page in ("defeat", "confirm", "result") else 1
        state['pending'] = (clock.now+delay, after)
        if fault == "deadline":
            clock.now = task.deadline
        elif fault == "operation_deadline":
            clock.now = task.operation_deadline
        elif fault == "stop":
            control.checkpoint.side_effect = RunStopRequested()
        return fault != "input_lost"
    def key(key, **kwargs):
        assert key == "esc"
        page = state['page']
        state['actions'].append(("key", page, key))
        state['page'] = {"field": "confirm", "weekly": "score", "score": "close"}[page]
    auto.take_screenshot.side_effect = capture
    auto.click_element_with_pos.side_effect = click
    auto.press_key.side_effect = key
    monkeypatch.setattr(ui.Frame, "read", read)
    return task, state


@pytest.mark.parametrize("preserve", [False, True])
@pytest.mark.parametrize("plane", [3, 4])
def test_defeat_settles_and_returns_home_normally_without_counting_a_win(runtime, monkeypatch, preserve, plane):
    module, _, _, _, _ = runtime
    task, state = normal_defeat_world(runtime, monkeypatch, preserve=preserve, plane=plane)
    assert task.start(resume=True)
    assert state['page'] == "home" and task.battle_lost
    assert task.completed == task.restarts == 0 and not task.goal_won and not task.fourth_won
    assert task.final_won == (plane == 4)
    assert [a[1] for a in state['actions']] == ["defeat", "confirm", "result", "weekly", "score", "close", "unlock"]
    task._enter.assert_not_called()
    task._restart.assert_not_called()
    module.publish_progress.assert_called_with(
        phase="finish", unknowable_outcome="defeat", unknowable_defeats=1,
        unknowable_completed=0, unknowable_restarts=0)


@pytest.mark.parametrize("preserve", [False, True])
@pytest.mark.parametrize("fault", ["capture", "ocr", "late", "field", "return_not_ready", "button_fade", "unavailable", "input_lost",
                                   "deadline", "lookup_deadline", "operation_deadline", "stop"])
def test_defeat_cleanup_recovers_local_faults_and_honors_stop_and_shared_budget(
        runtime, monkeypatch, tmp_path, preserve, fault):
    from utils import paths
    from utils.pause import RunStopRequested

    module, _, _, _, _ = runtime
    monkeypatch.setattr(paths, "error_screenshots_dir", lambda: tmp_path)
    task, state = normal_defeat_world(runtime, monkeypatch, preserve=preserve, fault=fault)
    if fault in ("capture", "ocr", "late", "field", "return_not_ready", "button_fade"):
        assert task.start(resume=True)
        assert state['page'] == "home"
    else:
        expected = RunStopRequested if fault == "stop" else (
            module.UnknowableTimeout if fault in ("deadline", "lookup_deadline") else
            module.UnknowableReviewRequired if preserve else module.UnknowableUnavailable)
        with pytest.raises(expected):
            task.start(resume=True)
        assert state['page'] != "home"
        assert not any(call.kwargs.get("phase") == "finish" for call in module.publish_progress.call_args_list)
    task._restart.assert_not_called()
    task._enter.assert_not_called()
    assert task.battle_lost and task.completed == task.restarts == 0
    assert sum(a[0] == "click" and a[1] == "defeat" for a in state['actions']) == (0 if fault == "lookup_deadline" else 1)
    assert sum(a[0] == "click" and a[1] == "result" for a in state['actions']) <= (2 if fault == "return_not_ready" else 1)


def test_defeat_keeps_previous_completed_rounds_and_does_not_start_another(runtime, monkeypatch):
    task, state = normal_defeat_world(runtime, monkeypatch)
    task.completed = 2
    assert task.start(resume=True)
    assert state['page'] == "home" and task.completed == 2 and task.battle_lost
    task._enter.assert_not_called()
    task._restart.assert_not_called()


def test_known_defeat_can_resume_its_settlement_without_sending_terminate_again(runtime, monkeypatch):
    task, state = normal_defeat_world(runtime, monkeypatch)
    task.battle_lost = True
    state['page'] = "result"
    assert task.start(resume=True)
    assert state['page'] == "home"
    assert state['actions'][0] == ("click", "result", (960, 970))
    assert not any(action[1] == "defeat" for action in state['actions'])


def test_recovery_that_encounters_defeat_finishes_without_opening_a_new_round(runtime, monkeypatch):
    module, _, _, _, _ = runtime
    task, state = normal_defeat_world(runtime, monkeypatch, preserve=False)
    task._run_one = Mock(side_effect=RuntimeError("上一步画面暂时无法读取"))
    task._restart = module.UnknowableDomain._restart.__get__(task)
    assert task.start(resume=True)
    assert state['page'] == "home" and task.completed == task.restarts == 0
    assert task.battle_lost
    task._enter.assert_not_called()
    task._run_one.assert_called_once()


def repeat_defeat_world(runtime, monkeypatch, *, retry=True, preserve=True, fault=None, task_class=None):
    from utils.pause import RunStopRequested

    module, clock, config, control, auto = runtime
    config.update(unknowable_difficulty=3, unknowable_max_restarts=0)
    task, state = normal_defeat_world(runtime, monkeypatch, preserve=preserve, retry=retry, task_class=task_class)
    config['unknowable_count'] = 1
    state.update(page='home', starts=0, won=False, injected=False, deadlines=[])
    state['labels'].update(
        setup=[ui.Label('启动「模拟宇宙」', (1676, 969)), ui.Label('难题等级3', (710, 153)),
               ui.Label('终结技', (1300, 845))],
        tendency=[ui.Label('请选择倾向', (960, 200)), ui.Label('终结技', (720, 705)),
                  ui.Label('适合以终结技为主的队伍', (960, 885)), ui.Label('确认', (960, 980))])
    old_click, old_capture = auto.click_element_with_pos.side_effect, auto.take_screenshot.side_effect
    def click(box, **kwargs):
        point, page = box[0], state['page']
        if page == 'home':
            assert point == (1192, 518) and not task.battle_lost
            assert task.stage is None or state['starts'] == 0
            state['actions'].append(('click', page, point))
            state['page'] = 'setup'
            return True
        if page == 'setup':
            state['actions'].append(('click', page, point))
            if point == (1300, 845):
                state['page'] = 'tendency'
            else:
                assert point == (1676, 969)
                state['starts'] += 1
                state['page'] = 'field'
            return True
        if page == 'tendency':
            state['actions'].append(('click', page, point))
            if point == (960, 980):
                state['page'] = 'setup'
            else:
                assert point == (720, 560)
            return True
        sent = old_click(box, **kwargs)
        if page == 'result' and state['won']:
            state['pending'] = (state['pending'][0], 'close')
        return sent
    def capture():
        if fault == 'capture' and state['starts'] == 1 and not task.battle_lost and not state['injected']:
            state['injected'] = True
            raise RuntimeError('重开入口首帧截图漏读')
        return old_capture()
    actual_enter = (task_class or module.UnknowableDomain)._enter.__get__(task)
    def enter():
        state['deadlines'].append(task.deadline)
        if state['starts'] == 1:
            if fault == 'deadline':
                clock.now = task.deadline
            elif fault == 'stop':
                control.checkpoint.side_effect = RunStopRequested()
            elif fault == 'technical':
                raise RuntimeError('重新开局时页面识别持续不可用')
        return actual_enter()
    def fight(frame):
        if state['starts'] <= 2:
            state['page'] = 'defeat'
        else:
            state['won'] = True
            task.stage = ui.Stage(4, 1, '谬误')
            task._record_victory()
            state['page'] = 'result'
        return ui.Frame.read(auto.screenshot)
    auto.click_element_with_pos.side_effect = click
    auto.take_screenshot.side_effect = capture
    task._enter = Mock(side_effect=enter)
    task._fight = Mock(side_effect=fight)
    return task, state


@pytest.mark.parametrize('preserve', [False, True])
@pytest.mark.parametrize('fault', [None, 'capture'])
def test_retry_defeat_reenters_same_difficulty_with_a_new_match_budget(runtime, monkeypatch, preserve, fault):
    task, state = repeat_defeat_world(runtime, monkeypatch, preserve=preserve, fault=fault)
    assert task.start()
    assert state['page'] == 'home' and state['starts'] == 3
    assert task.defeats == 2 and task.completed == 1 and task.restarts == 0
    assert task.goal_won and task.fourth_won and not task.battle_lost
    assert state['deadlines'][0] < state['deadlines'][1] < state['deadlines'][2] == task.deadline
    assert task.actual_difficulty == 3
    assert sum(action[1] == 'defeat' for action in state['actions']) == 2
    task._restart.assert_not_called()


def test_retry_defeat_off_keeps_normal_single_round_ending(runtime, monkeypatch):
    task, state = repeat_defeat_world(runtime, monkeypatch, retry=False)
    assert task.start()
    assert state['page'] == 'home' and state['starts'] == 1
    assert task.defeats == 1 and task.completed == task.restarts == 0 and task.battle_lost


@pytest.mark.parametrize('fault', ['deadline', 'stop', 'technical'])
def test_retry_defeat_checks_stop_budget_and_development_faults_before_new_inputs(runtime, monkeypatch, tmp_path, fault):
    from utils import paths
    from utils.pause import RunStopRequested

    module, _, _, _, _ = runtime
    monkeypatch.setattr(paths, 'error_screenshots_dir', lambda: tmp_path)
    task, state = repeat_defeat_world(runtime, monkeypatch, fault=fault)
    expected = {'deadline': module.UnknowableTimeout, 'stop': RunStopRequested,
                'technical': module.UnknowableReviewRequired}[fault]
    with pytest.raises(expected):
        task.start()
    assert state['page'] == 'home' and state['starts'] == 1
    assert task.defeats == 1 and task.completed == task.restarts == 0
    assert sum(action[1] == 'home' for action in state['actions']) == 1
    task._restart.assert_not_called()


@pytest.mark.parametrize("title,page", [("组件覆写", "bench_rewrite"), ("组件合成", "bench_synthesis"),
                                       ("权杖改装", "bench_upgrade"), ("造物调试台", "bench_menu")])
def test_workbench_page_uses_its_own_panel_title(title, page):
    labels = [ui.Label(title, (165, 79))]
    if page == 'bench_menu':
        labels.append(ui.Label('权杖改装', (1260, 712)))
    frame = ui.Frame(Image.new("RGB", (1920, 1080)), labels)
    frame.match = lambda *args, **kwargs: None
    assert frame.page == page


@pytest.mark.parametrize('option', ['组件覆写', '组件合成', '权杖改装'])
def test_workbench_menu_accepts_any_visible_function(option):
    frame = ui.Frame(Image.new('RGB', (1920, 1080)),
                     [ui.Label('造物调试台', (165, 79)), ui.Label(option, (1260, 500))])
    assert frame.page == 'bench_menu'


@pytest.mark.parametrize('point', [(165, 79), (541, 134)])
def test_floating_table_name_without_menu_options_remains_field(point):
    frame = ui.Frame(Image.new('RGB', (1920, 1080)),
                     [ui.Label('(8/8)第二位面-区域-首领', (168, 28)),
                      ui.Label('造物调试台', point), ui.Label('造物调试台', (1270, 612))])
    frame.match = lambda *args, **kwargs: None
    assert frame.page == 'field' and frame.stage.key == (2, 8)


def test_multiple_events_reenter_when_next_frame_is_out_of_view(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(1, 2, "事件")
    field = ui.Frame(auto.screenshot, [ui.Label("(2/4)第一位面-区域-事件", (168, 28))])
    counts = iter((2, 1))
    def event(frame):
        task._event_count_at_start = next(counts)
        return field
    task._event = Mock(side_effect=event)
    task._observe = Mock(return_value=field)
    task._detect_event = Mock(side_effect=[None, ((700, 300), (800, 440)), ((700, 300), (800, 440)), None])
    task._reenter_area = Mock(return_value=field)
    assert task._event_area(field) is field
    assert task._event.call_count == 2 and task._reenter_area.call_count == 1
    assert task.finished_stage == (1, 2)
    auto.press_mouse.assert_not_called()


def test_single_event_can_leave_without_an_unneeded_reentry(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(1, 2, "事件")
    task._event_count_at_start = 1
    field = ui.Frame(auto.screenshot, [ui.Label("(2/4)第一位面-区域-事件", (168, 28))])
    task._event = Mock(return_value=field)
    task._observe = Mock(return_value=field)
    task._detect_event = Mock(return_value=None)
    task._reenter_area = Mock()
    assert task._event_area(field) is field
    assert task.finished_stage == (1, 2)
    task._reenter_area.assert_not_called()


def test_known_remaining_event_is_not_marked_complete_after_a_missed_read(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain(preserve_run=True)
    task.stage = ui.Stage(1, 2, "事件")
    field = ui.Frame(auto.screenshot, [ui.Label("(2/4)第一位面-区域-事件", (168, 28))])
    task._event_count_at_start = 2
    task._event = Mock(side_effect=[field, module.UnknowableReviewRequired("剩余画框需核对")])
    task._observe = Mock(return_value=field)
    task._detect_event = Mock(return_value=None)
    task._reenter_area = Mock(return_value=field)
    with pytest.raises(module.UnknowableReviewRequired, match="剩余画框需核对"):
        task._event_area(field)
    assert task.finished_stage is None


def test_reenter_uses_leave_and_continue_preserving_match_and_difficulty(runtime, monkeypatch):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(1, 2, "事件")
    task.difficulty = 3
    task.actual_difficulty = 1
    labels = {
        "field": [ui.Label("(2/4)第一位面-区域-事件", (168, 28))],
        "exit": [ui.Label("暂离", (1350, 897)), ui.Label("结束并结算", (1300, 981))],
        "office": [ui.Label("黑塔的办公室", (123, 28))],
        "expansion": [ui.Label("扩展装置", (126, 65)), ui.Label("不可知域", (878, 560))],
        "home": [ui.Label("不可知域", (153, 80)), ui.Label("重整模型", (120, 1001)), ui.Label("谁人的陵寝", (1180, 518))],
        "resume": [ui.Label("谁人的陵寝", (164, 79)), ui.Label("追加难题+1", (357, 285)),
                   ui.Label("结束并结算", (1299, 969)), ui.Label("继续进度", (1693, 969))],
    }
    state = dict(page="field")
    clicks = []
    def observe():
        frame = ui.Frame(auto.screenshot, labels[state['page']])
        frame.match = lambda *args, **kwargs: None
        return frame
    def click(box, **kwargs):
        clicks.append((state['page'], box[0]))
        state['page'] = dict(exit="office", expansion="home", home="resume", resume="field")[state['page']]
    auto.press_key.side_effect = lambda *args, **kwargs: state.update(page="exit")
    auto.click_element_with_pos.side_effect = click
    task._observe = observe
    task._configure_difficulty = Mock(side_effect=AssertionError("继续进度不得切换等级或新开局"))
    navigate = Mock(side_effect=lambda target: state.update(page="expansion"))
    monkeypatch.setattr(module, "screen", SimpleNamespace(change_to=navigate))
    result = task._reenter_area(observe())
    assert result.stage == task.stage
    assert task.actual_difficulty == 1
    assert [page for page, _ in clicks] == ["exit", "expansion", "home", "resume"]
    assert clicks[-1][1] == (1693, 969)
    auto.press_key.assert_called_once_with("esc", wait_time=.12)
    navigate.assert_called_once_with("universe_expansion")


@pytest.mark.parametrize("scenario", ["skip", "dialogue", "transition", "unavailable", "deadline", "stop"])
def test_leave_recovers_story_with_autoplot_and_shared_limits(runtime, monkeypatch, scenario):
    from utils.autoplot_detector import SceneDetector
    from utils.pause import RunStopRequested

    module, clock, _, control, auto = runtime
    task = module.UnknowableDomain()
    task.deadline = clock.now+(1 if scenario == "deadline" else 200)
    state = dict(page="transition", observations=0)
    calls = []

    def observe():
        state['observations'] += 1
        if state['page'] == "transition" and state['observations'] >= 3 and scenario != "unavailable":
            state['page'] = "office" if scenario == "transition" else "story"
        labels = [ui.Label("黑塔的办公室", (123, 28))] if state['page'] == "office" else []
        frame = ui.Frame(auto.screenshot, labels)
        frame.page = "unknown"
        return frame

    def skip():
        if state['page'] != "story" or scenario != "skip":
            return False
        calls.append("skip")
        state['page'] = "confirm"
        return True

    def confirm(**kwargs):
        assert kwargs == dict(max_retries=1)
        assert state['page'] == "confirm"
        calls.append("confirm")
        state['page'] = "office"
        return True

    def is_dialogue():
        if scenario == "stop" and state['page'] == "story":
            control.checkpoint.side_effect = RunStopRequested()
        if scenario == "deadline" and state['page'] == "story":
            clock.sleep(.5)
        return state['page'] in ("story", "line")

    def option():
        if state['page'] != "story":
            return False
        calls.append("option")
        state['page'] = "line"
        return True

    def advance():
        assert state['page'] == "line"
        calls.append("continue")
        state['page'] = "office"
        return True

    task._observe = observe
    monkeypatch.setattr(SceneDetector, "detect_skip_button", skip)
    monkeypatch.setattr(SceneDetector, "click_confirm", confirm)
    monkeypatch.setattr(SceneDetector, "is_dialog_scene", is_dialogue)
    monkeypatch.setattr(SceneDetector, "click_dialog_option", option)
    monkeypatch.setattr(SceneDetector, "click_continue", advance)
    if scenario in ("unavailable", "deadline", "stop"):
        error = {"unavailable": module.UnknowableError, "deadline": module.UnknowableTimeout,
                 "stop": RunStopRequested}[scenario]
        with pytest.raises(error):
            task._wait_after_leave()
        assert not calls
        assert clock.now <= 221
    else:
        assert task._wait_after_leave().has("黑塔的办公室")
        assert calls == {"skip": ["skip", "confirm"], "dialogue": ["option", "continue"], "transition": []}[scenario]
    auto.press_key.assert_not_called()
    auto.press_key_down.assert_not_called()


def test_rest_after_workbench_identifies_exit_before_any_movement(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(3, 5, "休整")
    task.workbench_done.add(task.stage.key)
    frame = object()
    result = object()
    task._next_region = Mock(return_value=result)
    assert task._rest(frame) is result
    task._next_region.assert_called_once_with(frame)
    assert task.finished_stage == (3, 5)
    auto.press_key.assert_not_called()
    auto.press_key_down.assert_not_called()


def test_fourth_workbench_restores_spawn_heading_before_fight(runtime, monkeypatch):
    from tasks.weekly import unknowable_workbench as workbench

    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(4, 1, "谬误")
    before = SimpleNamespace(page="bench_menu")
    changed_heading = SimpleNamespace(page="field")
    restored_heading = SimpleNamespace(page="field")
    bench = SimpleNamespace(run=Mock(return_value=changed_heading), upgraded=0, synthesized=1, rewritten=0)
    monkeypatch.setattr(workbench, "number", lambda *args: 800)
    monkeypatch.setattr(workbench, "Workbench", Mock(return_value=bench))
    task._reenter_area = Mock(return_value=restored_heading)
    assert task._use_workbench(before) is restored_heading
    task._reenter_area.assert_called_once()
    assert task._reenter_area.call_args.args == (changed_heading,)
    assert task.workbench_done == {(4, 1)}
    assert task.workbench_counts == dict(upgraded=0, synthesized=1, rewritten=0)
    auto.press_key.assert_not_called()
    auto.press_key_down.assert_not_called()


def test_leave_failure_reports_the_unfinished_story_and_does_not_enter(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(4, 1, "谬误")
    frame = SimpleNamespace(page="exit")
    task._text_action = Mock(return_value=frame)
    task._wait_after_leave = Mock(side_effect=module.UnknowableError("当前步骤超时"))
    task._enter = Mock()
    with pytest.raises(module.UnknowableError, match="暂离后未能处理完剧情"):
        task._reenter_area(frame)
    task._enter.assert_not_called()
    auto.press_key.assert_not_called()


@pytest.mark.parametrize("partial", [False, True])
def test_team_selection_preserves_existing_characters(runtime, partial):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    frame = ui.Frame(auto.screenshot)
    frame.team_size = 1 if partial else 4
    assert frame.team_size == (1 if partial else 4)
    assert task._choose_team(frame) is frame
    auto.click_element_with_pos.assert_not_called()
    auto.press_key.assert_not_called()


def _render_team_slots(filled_indices, *, bg_rgb=(70, 28, 28)):
    import cv2
    import numpy as np

    image = Image.new("RGB", (1920, 1080), (20, 15, 18))
    pixels = np.asarray(image).copy()
    sample = cv2.cvtColor(ui.template("./assets/images/share/universe/empty_character_slot.png"), cv2.COLOR_BGR2RGB)
    height, width = sample.shape[:2]
    for index, x in enumerate(ui.TEAM_SLOTS):
        pixels[940:995, x-28:x+28] = bg_rgb
        if index in filled_indices:
            pixels[949:989, x-20:x+20] = (230, 195, 165)
        else:
            top = 967 - height // 2
            left = x - width // 2
            patch = np.maximum(np.asarray(bg_rgb, dtype=np.uint8), sample)
            pixels[top:top+height, left:left+width] = patch
    return Image.fromarray(pixels)


@pytest.mark.parametrize("filled", [(), (0,), (0, 2), (0, 1, 2, 3)])
def test_team_size_excludes_empty_slots_on_tinted_background(filled):
    frame = ui.Frame(_render_team_slots(filled, bg_rgb=(70, 28, 28)))
    assert frame.empty_team is (len(filled) == 0)
    assert frame.team_size == len(filled)


def test_choose_team_downloads_when_empty_slots_sit_on_red_setup_background(runtime):
    module, _, _, _, _ = runtime
    task = module.UnknowableDomain()
    frame = ui.Frame(_render_team_slots((), bg_rgb=(70, 28, 28)), [ui.Label("启动「模拟宇宙」", (1676, 969))])
    downloaded = SimpleNamespace(page="setup", team_size=4)
    task._download_team = Mock(return_value=downloaded)
    assert frame.empty_team is True
    assert frame.team_size == 0
    assert task._choose_team(frame) is downloaded
    task._download_team.assert_called_once_with(frame)


def test_configure_tendency_waits_for_close_animation_before_team_check(runtime):
    module, clock, _, _, auto = runtime
    task = module.UnknowableDomain()
    tendency_frame = ui.Frame(auto.screenshot, [
        ui.Label("请选择倾向", (960, 200)),
        ui.Label("终结技", (720, 705)),
        ui.Label("适合以终结技为主的队伍", (960, 885)),
        ui.Label("确认", (960, 980)),
    ])
    setup_labels = [ui.Label("启动「模拟宇宙」", (1676, 969)), ui.Label("终结技", (1300, 845))]
    fading_setup = ui.Frame(_render_team_slots((0,), bg_rgb=(70, 28, 28)), setup_labels)
    settled_setup = ui.Frame(_render_team_slots((), bg_rgb=(70, 28, 28)), setup_labels)
    observed = iter([fading_setup, settled_setup])
    task._observe = Mock(side_effect=lambda: next(observed))
    auto.click_element_with_pos.return_value = True

    start = clock.now
    result = task._configure_tendency(tendency_frame)
    assert result is settled_setup
    assert result.empty_team is True and result.team_size == 0
    assert clock.now - start == pytest.approx(.65)


@pytest.mark.parametrize("number", [0, 20])
def test_invalid_empty_team_preset_is_reported_before_input(runtime, number):
    module, _, config, _, auto = runtime
    config['unknowable_team_number'] = number
    task = module.UnknowableDomain()
    with pytest.raises(ValueError, match="unknowable_team_number"):
        task.start()
    auto.click_element_with_pos.assert_not_called()


def team_download_world(runtime, monkeypatch, *, fault="normal", number=1, task_class=None, chapter=None):
    from utils.pause import RunStopRequested

    module, clock, config, control, auto = runtime
    from tasks.base import list_drag
    monkeypatch.setattr(list_drag, "time", module.time)
    config['unknowable_team_number'] = number
    task = (task_class or module.UnknowableDomain)(preserve_run=True)
    task.deadline = clock.now+120
    state = dict(page="home" if chapter else "setup", selected=False, ready_at=0, actions=[], capture_failed=False,
                  scrolled=fault in ("scrolled", "missed_top_drag"), chosen_team=None, reset_drags=0)

    def make_frame():
        page = state['page']
        downloaded = state['selected'] and clock.now >= state['ready_at'] and fault != "unavailable"
        labels = [ui.Label('启动「模拟宇宙」', (1676, 969)), ui.Label("难题等级0", (710, 153))]
        if chapter:
            labels = [ui.Label('启动「模拟宇宙」', (1676, 969)), ui.Label(chapter, (1160, 134))]
        labels.append(ui.Label('终结技', (1300, 845)))
        if page == "home":
            labels = [ui.Label("不可知域", (153, 80)), ui.Label("重整模型", (120, 1001)),
                      ui.Label(chapter, (1192, 518))]
        elif page == "tendency":
            labels = [ui.Label("请选择倾向", (960, 200)), ui.Label("终结技", (720, 705)),
                      ui.Label('适合以终结技为主的队伍', (960, 885)), ui.Label("确认", (960, 980))]
        elif page == "scepter":
            labels = [ui.Label("选择权杖", (960, 145))]
        elif page == "path_switch":
            labels = [ui.Label("提示", (960, 342)),
                      ui.Label("是否切换为队伍中预设的命途？", (956, 610)),
                      ui.Label("请注意不同命途下，角色装备的光锥和遗器各自独立", (960, 642)),
                      ui.Label("取消", (770, 744)), ui.Label("确认", (1188, 743))]
        elif page in ("characters", "presets"):
            labels += [ui.Label("角色列表", (170, 88)), ui.Label("预设编队", (427, 88))]
            if page == "presets":
                visible = range(5, 10) if state['scrolled'] else range(1, 5)
                labels += [ui.Label(f"自定义编队{i}" if fault == "renamed" else f"队伍{i}",
                                    (76, 154+207*(i-min(visible)))) for i in visible]
                if state['selected']:
                    selected_y = 154+207*(number-min(visible))
                    labels.append(ui.Label("已启用", (510, selected_y+(207 if fault == "wrong_badge" else 0))))
        frame = ui.Frame(auto.screenshot, labels)
        frame.team_size = 4 if downloaded else 0
        frame.empty_team = not downloaded
        return frame

    def capture(*args, crop=None):
        control.checkpoint()
        if fault == "capture" and state['page'] == "characters" and not state['capture_failed']:
            state['capture_failed'] = True
            raise RuntimeError("角色列表首帧暂时不可用")
        if fault == "deadline" and state['page'] == "presets":
            clock.now = task.deadline
        image = Image.new("RGB", (1920, 1080), (100, 100, 100) if state['scrolled'] else (40, 40, 40))
        if state['page'] == "presets":
            image.paste("white", (305, 76, 550, 103))
        if crop is not None:
            left, top, width, height = (round(crop[0]*1920), round(crop[1]*1080),
                                        round(crop[2]*1920), round(crop[3]*1080))
            auto.screenshot = image.crop((left, top, left+width, top+height))
            auto.screenshot_pos = (left, top, width, height)
        else:
            auto.screenshot = image
            auto.screenshot_pos = (0, 0, 1920, 1080)
        return auto.screenshot, auto.screenshot_pos, 1

    def click(box, **kwargs):
        point = box[0]
        page = state['page']
        if page == "home":
            state['actions'].append("open_chapter")
            state['page'] = "setup"
        elif page == "setup":
            if point == (1300, 845):
                state['actions'].append("open_tendency")
                state['page'] = "tendency"
            elif point[0] < 1500:
                state['actions'].append("open_characters")
                state['page'] = "characters"
            else:
                state['actions'].append("start")
                if state['selected']:
                    state['page'] = "scepter"
        elif page == "tendency":
            state['actions'].append("confirm_tendency" if point[1] > 900 else "choose_tendency")
            if point[1] > 900:
                state['page'] = "setup"
        elif page == "characters":
            state['actions'].append("open_presets")
            state['page'] = "presets"
        elif page == "presets":
            chosen = 1 if point == ui.FIRST_TEAM else number
            if chosen == 1:
                assert not state['scrolled'], "固定点击第一队前必须回到列表顶部"
            state['actions'].append(f"choose_team_{chosen}")
            if fault == "missed_click" and state['actions'].count(f"choose_team_{chosen}") == 1:
                return False
            state['chosen_team'] = chosen
            if fault.startswith("path_switch"):
                state['page'] = "path_switch"
                return True
            state['selected'] = True
            state['ready_at'] = clock.now+(2.2 if fault in ("late", "missing_receipt") else 0)
            if fault == "stop":
                control.checkpoint.side_effect = RunStopRequested()
            if fault == "missing_receipt":
                return False
        elif page == "path_switch":
            assert point == (1188, 743), "命途切换提示必须点击右侧确认按钮"
            state['actions'].append("confirm_path_switch")
            if fault == "path_switch_missed" and state['actions'].count("confirm_path_switch") == 1:
                return True
            if fault == "path_switch_stop":
                control.checkpoint.side_effect = RunStopRequested()
            if fault == "path_switch_failed":
                return True
            state['page'] = "presets"
            state['selected'] = True
            state['ready_at'] = clock.now+(2.2 if fault == "path_switch_late" else 0)
        return True

    def key(key, **kwargs):
        assert key == "esc" and state['page'] == "presets"
        state['actions'].append("close_presets")
        state['page'] = "setup"

    def drag(start, end, *args, **kwargs):
        from module.automation.input_base import input_deadline_reached
        control.checkpoint()
        if input_deadline_reached(clock.now):
            return False
        assert state['page'] == "presets"
        state['actions'].append("scroll_presets")
        if end[1] > start[1]:
            state['reset_drags'] += 1
            if fault == "missed_top_drag" and state['reset_drags'] == 1:
                return True
            if fault == "top_stop":
                control.checkpoint.side_effect = RunStopRequested()
            if fault == "top_deadline":
                clock.now = task.deadline
            if fault == "top_unavailable":
                return False
        state['scrolled'] = end[1] < start[1]
        return True

    auto.take_screenshot.side_effect = capture
    auto.click_element_with_pos.side_effect = click
    auto.press_key.side_effect = key
    auto.drag_mouse = Mock(side_effect=drag)
    monkeypatch.setattr(ui.Frame, "read", lambda *args, **kwargs: make_frame())
    return task, state


@pytest.mark.parametrize("fault", ["normal", "capture", "late", "unavailable", "wrong_badge", "deadline", "stop"])
def test_entry_downloads_empty_team_and_checks_receipt_before_start(runtime, monkeypatch, fault):
    from utils.pause import RunStopRequested

    module, _, _, _, auto = runtime
    task, state = team_download_world(runtime, monkeypatch, fault=fault)
    if fault in ("unavailable", "deadline", "stop"):
        error = {"deadline": module.UnknowableTimeout, "stop": RunStopRequested}.get(fault, module.UnknowableError)
        with pytest.raises(error):
            task._enter()
        assert "start" not in state['actions'] and "close_presets" not in state['actions']
        assert state['actions'].count("choose_team_1") <= 2
    else:
        assert task._enter().page == "scepter"
        assert [action for action in state['actions'] if action != "scroll_presets"][-5:] == [
            "open_characters", "open_presets", "choose_team_1", "close_presets", "start"]
        assert state['actions'].count("choose_team_1") == 1
        assert state['reset_drags'] == 2


def test_empty_team_selection_scrolls_to_configured_preset(runtime, monkeypatch):
    task, state = team_download_world(runtime, monkeypatch, number=7)
    assert task._enter().page == "scepter"
    assert state['actions'][-5:] == ["open_presets", "scroll_presets", "choose_team_7", "close_presets", "start"]


@pytest.mark.parametrize("number", [1, 2])
@pytest.mark.parametrize("fault", ["path_switch", "path_switch_late", "path_switch_missed",
                                   "path_switch_failed", "path_switch_stop"])
def test_empty_team_selection_confirms_path_switch_prompt(runtime, monkeypatch, number, fault):
    from utils.pause import RunStopRequested

    module, _, _, _, _ = runtime
    task, state = team_download_world(runtime, monkeypatch, number=number, fault=fault)
    if fault in ("path_switch_failed", "path_switch_stop"):
        expected = RunStopRequested if fault == "path_switch_stop" else module.UnknowableError
        with pytest.raises(expected):
            task._enter()
        assert "close_presets" not in state['actions'] and "start" not in state['actions']
    else:
        assert task._enter().page == "scepter"
        assert state['chosen_team'] == number
        assert [action for action in state['actions'] if action != "scroll_presets"][-6:] == [
            "open_characters", "open_presets", f"choose_team_{number}",
            *(["confirm_path_switch"] * (2 if fault == "path_switch_missed" else 1)),
            "close_presets", "start"][-6:]
        assert state['actions'].count("confirm_path_switch") == (2 if fault == "path_switch_missed" else 1)
        assert state['actions'].count("start") == 1


def test_restart_cancels_stray_path_switch_prompt(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    path_switch = ui.Frame(auto.screenshot, [
        ui.Label("提示", (960, 342)),
        ui.Label("是否切换为队伍中预设的命途？", (956, 610)),
        ui.Label("取消", (770, 744)),
        ui.Label("确认", (1188, 743)),
    ])
    home = ui.Frame(auto.screenshot, [ui.Label("不可知域", (153, 80)), ui.Label("谁人的陵寝", (1180, 518))])
    assert path_switch.page == "path_switch"
    observed = iter([path_switch, home])
    task._observe = Mock(side_effect=lambda: next(observed))
    task._enter = Mock()
    task._restart()
    auto.click_element_with_pos.assert_called_once_with(((770, 744), (770, 744)))
    auto.press_key.assert_not_called()


def test_missing_preset_falls_back_to_first_without_changing_configured_number(runtime, monkeypatch):
    module, clock, _, _, _ = runtime
    task, state = team_download_world(runtime, monkeypatch, number=19)
    assert task._enter().page == "scepter"
    assert state['actions'].count("scroll_presets") == 11
    assert state['chosen_team'] == 1 and task.team_number == 19
    assert state['actions'].count("start") == 1
    assert clock.now < task.deadline


@pytest.mark.parametrize("selected", [False, True])
def test_preset_panel_uses_active_tab_instead_of_team_names(selected):
    image = Image.new("RGB", (1920, 1080))
    if selected:
        image.paste("white", (305, 76, 550, 103))
    frame = ui.Frame(image, [ui.Label("角色列表", (170, 88)), ui.Label("预设编队", (427, 88)),
                             ui.Label("自定义队名", (76, 154))])
    assert frame.preset_panel is selected


@pytest.mark.parametrize("number", [1, 7])
def test_renamed_presets_fall_back_to_first_without_reading_its_name(runtime, monkeypatch, number):
    task, state = team_download_world(runtime, monkeypatch, fault="renamed", number=number)
    find = ui.Frame.find

    def find_without_first_name(frame, *targets, **kwargs):
        assert "队伍1" not in targets, "固定位置选择第一队不应查找队名"
        return find(frame, *targets, **kwargs)

    monkeypatch.setattr(ui.Frame, "find", find_without_first_name)
    assert task._enter().page == "scepter"
    assert state['chosen_team'] == 1
    assert state['actions'].count("choose_team_1") == 1
    assert state['actions'].count("start") == 1


@pytest.mark.parametrize("fault", ["scrolled", "missed_top_drag", "missing_receipt", "missed_click"])
def test_first_preset_recovers_list_position_and_missing_input_receipts(runtime, monkeypatch, fault):
    task, state = team_download_world(runtime, monkeypatch, fault=fault)
    assert task._enter().page == "scepter"
    assert state['chosen_team'] == 1 and not state['scrolled']
    assert state['actions'].count("choose_team_1") == (2 if fault == "missed_click" else 1)
    assert state['actions'].count("start") == 1


def test_first_preset_unconfirmed_top_warns_and_continues(runtime, monkeypatch):
    module, _, _, _, _ = runtime
    task, state = team_download_world(runtime, monkeypatch, fault="top_unavailable")
    assert task._enter().page == "scepter"
    assert state['actions'].count("choose_team_1") == state['actions'].count("start") == 1
    assert any("按已到顶继续" in item.args[0] for item in module.log.warning.call_args_list)
    assert not any("列表已回到顶部" in item.args[0] for item in module.log.info.call_args_list)


@pytest.mark.parametrize("fault", ["top_stop", "top_deadline"])
def test_first_preset_does_not_click_or_start_after_reset_stops(runtime, monkeypatch, fault):
    from utils.pause import RunStopRequested
    module, _, _, _, _ = runtime
    task, state = team_download_world(runtime, monkeypatch, fault=fault)
    error = {"top_stop": RunStopRequested, "top_deadline": module.UnknowableTimeout}.get(
        fault, module.UnknowableError)
    with pytest.raises(error):
        task._enter()
    assert not state['selected'] and state['reset_drags'] == 1
    assert "start" not in state['actions']


@pytest.mark.parametrize("page", ["setup", "presets"])
def test_existing_downloaded_characters_are_kept_without_preset_selection(runtime, monkeypatch, page):
    task, state = team_download_world(runtime, monkeypatch, fault="renamed")
    state.update(page=page, selected=True)
    frame = task._choose_team(task._observe())
    assert frame.team_size == 4 and not frame.team_panel
    assert task._enter().page == "scepter"
    assert state['actions'].count("start") == 1
    assert state['actions'].count("close_presets") == int(page == "presets")
    assert not any(action in ("open_characters", "open_presets") or action.startswith("choose_team_")
                   for action in state['actions'])


@pytest.mark.parametrize("opening", ["event", "domain_tutorial"])
def test_entry_accepts_event_or_tutorial_without_repeating_start(runtime, monkeypatch, opening):
    task, state = team_download_world(runtime, monkeypatch)
    read = ui.Frame.read
    def opening_frame(*args, **kwargs):
        frame = read(*args, **kwargs)
        if state['page'] == 'scepter':
            frame.page = opening
        return frame
    monkeypatch.setattr(ui.Frame, "read", opening_frame)
    assert task._enter().page == opening
    assert state['actions'].count('start') == 1


def test_reward_area_uses_events_instead_of_the_battle_opener(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain(preserve_run=True)
    frame = ui.Frame(auto.screenshot, [ui.Label('(3/4)第一位面-区域-奖励', (170, 28))])
    task._observe = Mock(return_value=frame)
    task._event_area = Mock(side_effect=module.UnknowableReviewRequired('已进入奖励事件流程'))
    task._fight = Mock(side_effect=AssertionError('奖励区域不能直行攻击'))
    with pytest.raises(module.UnknowableReviewRequired, match='已进入奖励事件流程'):
        task._run_one()
    task._event_area.assert_called_once_with(frame)
    task._fight.assert_not_called()
    auto.press_key.assert_not_called()


def test_reward_event_battle_keeps_unprocessed_frames_pending(runtime):
    module, _, _, _, _ = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(1, 3, '奖励')
    task._record_victory()
    assert task.event_battle_finished == (1, 3) and task.finished_stage is None


def test_single_option_is_rechecked_before_clicking_a_still_revealing_layout(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    single = SimpleNamespace(page='curio', choices=lambda tendency: (ui.Choice(0, (960, 470), '唯一奇物'),))
    three = ui.Frame(auto.screenshot, [ui.Label('请选择奇物', (960, 146)), ui.Label('确认', (1700, 970))])
    three.choices = lambda tendency: (ui.Choice(0, (490, 470), '左侧图鉴', catalog=True),
                                    ui.Choice(1, (960, 470), '中间奇物'), ui.Choice(2, (1430, 470), '右侧奇物'))
    field = SimpleNamespace(page='field')
    task._observe = Mock(side_effect=[three, three, field])
    task._click = Mock()
    assert task._select(single) is field
    assert task._click.call_args_list[0].args == (three, (490, 470))
    assert task._click.call_count == 2


@pytest.mark.parametrize('title,page', [('选择权杖', 'scepter'), ('选择组件', 'component'), ('选择奇物', 'curio')])
def test_choice_page_also_uses_fixed_corner_title_when_reward_heading_changes(title, page):
    frame = ui.Frame(Image.new('RGB', (1920, 1080)), [ui.Label(title, (150, 80)),
                     ui.Label('奇物发挥了作用，你可额外选择1次组件', (960, 146))])
    assert frame.page == page


@pytest.mark.parametrize('corner,center,page', [('选择组件', '选择权杖', 'component'),
                                               ('选择奇物', '选择组件', 'curio'),
                                               ('选择权杖', '选择奇物', 'scepter')])
def test_corner_choice_title_takes_precedence_over_center_title(corner, center, page):
    frame = ui.Frame(Image.new('RGB', (1920, 1080)), [ui.Label(corner, (150, 80)), ui.Label(center, (960, 146))])
    assert frame.page == page


def test_event_page_uses_corner_title_while_continue_button_is_not_yet_visible():
    frame = ui.Frame(Image.new('RGB', (1920, 1080)), [ui.Label('事件', (150, 80))])
    assert frame.page == 'event'


@pytest.mark.parametrize('outcome', ['advance', 'unavailable', 'stop'])
def test_event_corner_title_waits_for_delayed_controls_with_one_shared_budget(runtime, monkeypatch, outcome):
    from tasks.weekly import divergent_universe
    from utils.pause import RunStopRequested

    module, clock, _, control, _ = runtime
    task = module.UnknowableDomain()
    task.deadline = clock.now+200
    frames = 0
    def process():
        nonlocal frames
        frames += 1
        clock.sleep(1)
        if outcome == 'stop':
            control.checkpoint.side_effect = RunStopRequested()
    handler = SimpleNamespace(process_event=process)
    monkeypatch.setattr(divergent_universe, 'DivergentUniverse', lambda: handler)
    task._observe = lambda: SimpleNamespace(page='field' if outcome == 'advance' and frames >= 3 else 'event')
    if outcome == 'advance':
        assert task._process_event().page == 'field' and frames == 3
    else:
        with pytest.raises(RunStopRequested if outcome == 'stop' else module.UnknowableError):
            task._process_event()
        assert frames == 1 if outcome == 'stop' else clock.now < 227


@pytest.mark.parametrize('before_count,after_count', [(2, 3), (3, 2), (1, 3), (1, 2)])
def test_changed_valid_card_count_confirms_progress_without_clicking_new_page_confirm(runtime, before_count, after_count):
    module, _, _, _, _ = runtime
    task = module.UnknowableDomain()
    def frame(count):
        centers = (960,) if count == 1 else (725, 1195) if count == 2 else (490, 960, 1430)
        return SimpleNamespace(page='component',
            choices=lambda tendency: tuple(ui.Choice(i, (x, 470), '同名组件') for i, x in enumerate(centers)),
            has=lambda *args, **kwargs: False,
            find=lambda *args, **kwargs: ui.Label('确认', (1700, 970)))
    before, after = frame(before_count), frame(after_count)
    task._observe = Mock(side_effect=([before] if before_count == 1 else [])+[before, after])
    task._click = Mock()
    assert task._select(before) is after
    assert task._click.call_count == 2
    assert task._click.call_args_list[-1].args == (before, (1700, 970))


def test_opened_event_content_is_processed_before_checking_remaining_frames(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(2, 3, '事件')
    field = ui.Frame(auto.screenshot, [ui.Label("(3/8)第二位面-区域-事件", (170, 28))])
    task._event = Mock(side_effect=AssertionError('已打开的内容不能再次寻找和交互装置'))
    task._process_event = Mock(return_value=field)
    task._detect_event = Mock(return_value=None)
    task._observe = Mock(return_value=field)
    assert task._event_area(SimpleNamespace(page='event')) is field
    task._process_event.assert_called_once()
    task._event.assert_not_called()
    assert task.finished_stage == (2, 3)


def test_event_crop_detection_restores_full_frame_and_maps_coordinates(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    full = auto.screenshot
    reads = []
    def detect(*args, **kwargs):
        assert args[1] == "yolo_with_multiple_targets" and args[2] == .2
        assert kwargs == dict(relative=True, take_screenshot=False)
        reads.append(auto.screenshot.size)
        if len(reads) == 3:
            return [((339, 178), (436, 312)), ((0, 180), (36, 312))]
        return []
    auto.find_element.side_effect = detect
    assert task._detect_event() == ((739, 298), (836, 432))
    assert auto.screenshot is full
    assert reads == [(1920, 1080)]+[(720, 720)]*4
    auto.take_screenshot.assert_called_once()
    auto.press_key.assert_not_called()


def test_event_crop_detection_restores_frame_when_stopped(runtime):
    from utils.pause import RunStopRequested
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    full = auto.screenshot
    auto.find_element.side_effect = [[], RunStopRequested()]
    with pytest.raises(RunStopRequested):
        task._detect_event()
    assert auto.screenshot is full
    auto.press_key.assert_not_called()


def test_named_portal_uses_short_steps_even_if_caption_later_fades(runtime, monkeypatch):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(1, 1, "战斗")
    state = dict(steps=0, advanced=False)
    def observe(**kwargs):
        if state['advanced']:
            labels = [ui.Label("(2/4)第一位面-区域-战斗", (170, 28))]
        else:
            labels = [ui.Label("(1/4)第一位面-区域-战斗", (170, 28))]
            if state['steps'] == 0:
                labels += [ui.Label("区域-战斗", (960, 250))]
            if state['steps'] >= 2:
                labels += [ui.Label("区域-战斗", (1270, 612))]
        frame = ui.Frame(auto.screenshot, labels)
        frame.match = lambda path, *args, **kwargs: (1095, 612) if state['steps'] >= 2 and path.endswith("interact.png") else None
        return frame
    def key(name, wait_time=.12):
        assert name == "w" and wait_time == .15
        state['steps'] += 1
    auto.press_key.side_effect = key
    task._portal_prompt_visible = Mock(side_effect=lambda: state['steps'] >= 2)
    def down(name):
        assert name == "f"
        state['advanced'] = True
    auto.press_key_down.side_effect = down
    task._observe = observe
    task._rotate = Mock(side_effect=AssertionError("已对准入口"))
    monkeypatch.setattr(ui, "find_portals", lambda image: (ui.Portal("red", (960, 350), 100),))
    assert task._next_region(observe()).stage.key == (1, 2)
    assert state['steps'] == 2
    auto.press_key_down.assert_called_once_with("f")
    assert not task.held


def test_tenth_step_full_check_processes_late_prompt(runtime):
    module, clock, _, _, auto = runtime
    task = module.UnknowableDomain()
    before = ui.Frame(auto.screenshot, [ui.Label("(1/4)第一位面-区域-战斗", (170, 28))])
    prompt = ui.Frame(auto.screenshot, [*before.labels, ui.Label("区域-战斗", (1270, 612))])
    def late_frame(**kwargs):
        clock.now += 4
        return prompt
    task._observe = late_frame
    task._portal_prompt_visible = Mock(return_value=False)
    task._prompt = lambda frame: frame is prompt
    task._interact_portal = Mock(return_value="advanced")
    budget = {"left": 10, "last_sent": 0}
    assert task._walk_portal(before, (1, 1), "red", budget) == "advanced"
    task._interact_portal.assert_called_once_with(prompt, (1, 1), budget)
    assert not task.held


def test_portal_scan_reenters_once_without_extending_operation_budget(runtime, monkeypatch):
    module, clock, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(2, 1, "遭遇")
    field = ui.Frame(auto.screenshot, [ui.Label("(1/8)第二位面-区域-遭遇", (168, 28))])
    frame_after_reset = ui.Frame(auto.screenshot, [*field.labels, ui.Label("区域-战斗", (1270, 612))])
    field.match = lambda *args, **kwargs: None
    frame_after_reset.match = lambda path, *args, **kwargs: (1095, 612) if path.endswith("interact.png") else None
    task._observe = Mock(return_value=field)
    task._capture_portal_frame = task._observe
    task._rotate = Mock(side_effect=lambda offset: clock.sleep(1))
    def reset(*args, **kwargs):
        assert task.operation_deadline == 240
        clock.sleep(20)
        task._observe.return_value = frame_after_reset
        return field
    task._reenter_area = Mock(side_effect=reset)
    def interact(frame, old, budget):
        assert task.operation_deadline == 240 and budget['left'] == 60
        return "advanced"
    task._interact_portal = Mock(side_effect=interact)
    monkeypatch.setattr(ui, "portal_targets", lambda frame: ())
    assert task._next_region(field) == "advanced"
    task._reenter_area.assert_called_once()
    auto.press_key_down.assert_called_once_with("w")
    auto.input_handler.press_key_up.assert_called_once_with("w")
    assert task._rotate.call_count == 36


def test_portal_scan_stops_after_one_unsuccessful_reentry(runtime, monkeypatch):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(2, 1, "遭遇")
    task.finished_stage = (2, 1)
    frame = ui.Frame(auto.screenshot, [ui.Label("(1/8)第二位面-区域-遭遇", (168, 28))])
    frame.match = lambda *args, **kwargs: None
    task._observe = Mock(return_value=frame)
    task._capture_portal_frame = task._observe
    task._rotate = Mock()
    task._reenter_area = Mock(return_value=frame)
    monkeypatch.setattr(ui, "portal_targets", lambda frame: ())
    with pytest.raises(module.UnknowableError, match="未找到下一区域"):
        task._next_region(frame)
    task._reenter_area.assert_called_once()
    assert task._rotate.call_count == 72
    assert task.finished_stage == (2, 1)


def blank_frame(labels=()):
    return ui.Frame(Image.new("RGB", (1920, 1080)), labels)


def completed_workbench_field_world(runtime, monkeypatch, *, fault=None, frame_class=None):
    module, clock, _, control, auto = runtime
    from utils.pause import RunStopRequested

    task = module.UnknowableDomain(preserve_run=True)
    task.stage = ui.Stage(2, 8, '首领')
    task.finished_stage = task.stage.key
    task.workbench_done = {task.stage.key}
    task.workbench_counts = dict(upgraded=5, synthesized=5, rewritten=0)
    task.workbench_enabled = True
    image = auto.screenshot
    frame = (frame_class or ui.Frame)(image, [ui.Label('(8/8)第二位面-区域-首领', (168, 28)),
                                            ui.Label('造物调试台', (541, 134)),
                                            ui.Label('造物调试台', (1270, 612))])
    reads = []
    def capture():
        reads.append(len(reads)+1)
        if fault == 'deadline':
            clock.now = task.deadline
        if fault == 'stop':
            control.checkpoint.side_effect = RunStopRequested()
        if fault == 'unavailable' or fault == 'capture_once' and len(reads) == 1:
            return False
        auto.screenshot = image
        return True
    def read(*args, **kwargs):
        if fault == 'transition' and len(reads) == 1:
            return SimpleNamespace(page='unknown')
        return frame
    auto.take_screenshot.side_effect = capture
    monkeypatch.setattr(ui.Frame, 'read', read)
    task._use_workbench = Mock(side_effect=RuntimeError('不应重复操作已完成的调试台'))
    task._next_region = Mock(side_effect=EventHandoffStop('advanced'))
    task._restart = Mock()
    return task, reads


@pytest.mark.parametrize('fault', [None, 'capture_once', 'transition', 'unavailable', 'deadline', 'stop'])
def test_completed_workbench_field_continues_same_match_with_bounded_faults(runtime, monkeypatch, tmp_path, fault):
    from utils import paths
    from utils.pause import RunStopRequested
    module, _, _, _, auto = runtime
    monkeypatch.setattr(paths, 'error_screenshots_dir', lambda: tmp_path)
    task, reads = completed_workbench_field_world(runtime, monkeypatch, fault=fault)
    expected = {'unavailable': module.UnknowableUnavailable, 'deadline': module.UnknowableTimeout,
                'stop': RunStopRequested}.get(fault, EventHandoffStop)
    with pytest.raises(expected):
        task.start(resume=True)
    task._use_workbench.assert_not_called()
    task._restart.assert_not_called()
    assert task._next_region.call_count == (0 if fault in ('unavailable', 'deadline', 'stop') else 1)
    assert task.workbench_counts == dict(upgraded=5, synthesized=5, rewritten=0)
    assert task.workbench_done == {(2, 8)} and task.finished_stage == (2, 8)
    assert task.completed == task.restarts == 0 and len(reads) <= 3
    auto.press_key.assert_not_called()
    auto.press_key_down.assert_not_called()
    auto.press_mouse.assert_not_called()
    auto.click_element_with_pos.assert_not_called()


def test_workbench_price_ignores_account_balance_and_other_numbers():
    from tasks.weekly.unknowable_workbench import number
    frame = blank_frame([ui.Label('875', (1740, 66)), ui.Label('×200', (1587, 1005)),
                                          ui.Label('召唤速度为100', (690, 568)), ui.Label('改装', (1748, 1004))])
    assert number(frame, (1500, 960, 1640, 1050)) == 200


def test_used_synthesis_count_is_read_at_the_disabled_button_position():
    frame = blank_frame([ui.Label('剩余次数0', (1333, 983))])
    assert ui.workbench_remaining(frame) == 0


def test_red_zero_uses_bounded_same_frame_crop_when_full_ocr_misses(monkeypatch):
    import importlib
    ocr_module = importlib.import_module('module.ocr')
    recognize = Mock(side_effect=[
        [([[100, 65], [205, 65], [205, 95], [100, 95]], ('组件合成', .99))],
        [([[170, 71], [290, 71], [290, 95], [170, 95]], ('剩余次数0', .99))],
    ])
    monkeypatch.setattr(ocr_module, 'ocr', SimpleNamespace(recognize_multi_lines=recognize))
    frame = ui.Frame.read(blank_frame().image)
    assert frame.page == 'bench_synthesis'
    assert ui.workbench_remaining(frame) == 0
    assert [call.args[0].shape[:2] for call in recognize.call_args_list] == [(1080, 1920), (155, 460)]


def test_missing_first_frame_count_waits_then_skips_used_synthesis(runtime):
    from tasks.weekly.unknowable_workbench import Workbench
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    first = ui.Frame(auto.screenshot, [ui.Label('组件合成', (153, 80))])
    ready = ui.Frame(auto.screenshot, [*first.labels, ui.Label('剩余次数0', (1333, 983))])
    task._observe = Mock(return_value=ready)
    bench = Workbench(task, budget=151)
    assert bench.synthesize(first) is ready
    assert bench.synthesized == 0
    auto.click_element_with_pos.assert_not_called()


@pytest.mark.parametrize('capture_fault,late_receipt', [(False, False), (True, True)])
def test_paid_workbench_action_waits_through_local_faults_without_resending(runtime, monkeypatch, capture_fault, late_receipt):
    from tasks.weekly.unknowable_workbench import Workbench
    module, clock, _, _, auto = runtime
    task = module.UnknowableDomain()
    preview = ui.Frame(auto.screenshot, [ui.Label('改装预览', (960, 98)), ui.Label('改装', (1748, 1004))])
    receipt = ui.Frame(auto.screenshot, [ui.Label('权杖改装', (960, 87)),
                      ui.Label('进化改-机械', (960, 490)), ui.Label('点击空白处关闭', (960, 1018))])
    captures = 0
    def capture():
        nonlocal captures
        captures += 1
        clock.sleep(.5)
        if capture_fault and captures == 1:
            raise RuntimeError('截图暂不可用')
    auto.take_screenshot.side_effect = capture
    monkeypatch.setattr(ui.Frame, 'read', lambda image: receipt if clock.now >= (108 if late_receipt else 101) else ui.Frame(image))
    bench = Workbench(task, budget=875)
    assert bench._paid(preview, '改装', 200, lambda f: f.page == 'close') is receipt
    assert bench.budget == 675
    auto.click_element_with_pos.assert_called_once()


def test_unconfirmed_paid_action_does_not_repeat_or_claim_progress(runtime):
    from tasks.weekly.unknowable_workbench import Workbench
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    preview = ui.Frame(auto.screenshot, [ui.Label('改装', (1748, 1004))])
    auto.take_screenshot.side_effect = RuntimeError('持续无法截图')
    bench = Workbench(task, budget=875)
    with pytest.raises(module.UnknowableError):
        bench._paid(preview, '改装', 200, lambda f: f.page == 'close')
    auto.click_element_with_pos.assert_called_once()
    assert bench.budget == 875 and bench.upgraded == 0


def test_user_stop_after_paid_input_sends_no_more_inputs(runtime):
    from tasks.weekly.unknowable_workbench import Workbench
    from utils.pause import RunStopRequested
    module, _, _, control, auto = runtime
    task = module.UnknowableDomain()
    preview = ui.Frame(auto.screenshot, [ui.Label('改装', (1748, 1004))])
    auto.click_element_with_pos.side_effect = lambda *args, **kwargs: setattr(control.checkpoint, 'side_effect', RunStopRequested())
    bench = Workbench(task, budget=875)
    with pytest.raises(RunStopRequested):
        bench._paid(preview, '改装', 200, lambda f: f.page == 'close')
    auto.click_element_with_pos.assert_called_once()
    auto.press_key.assert_not_called()
    assert bench.budget == 875


@pytest.mark.parametrize('development', [False, True])
def test_optional_workbench_failure_recovers_in_development_and_production(runtime, monkeypatch, development):
    from tasks.weekly.unknowable_workbench import Workbench
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain(preserve_run=development)
    task.stage = ui.Stage(2, 8, '首领')
    labels = {
        'bench_menu': [ui.Label('造物调试台', (165, 80)), ui.Label('权杖改装', (1260, 712)),
                       ui.Label('875', (1740, 66))],
        'bench_rewrite': [ui.Label('组件覆写', (153, 80))],
        'field': [ui.Label('(8/8)第二位面-区域-首领', (168, 28))],
    }
    state = dict(page='bench_rewrite')
    task._observe = lambda: ui.Frame(auto.screenshot, labels[state['page']])
    auto.press_key.side_effect = lambda *args, **kwargs: state.update(page='bench_menu' if state['page'] == 'bench_rewrite' else 'field')
    monkeypatch.setattr(Workbench, 'run', Mock(side_effect=RuntimeError('调试台 OCR 故障')))
    menu = ui.Frame(auto.screenshot, labels['bench_menu'])
    assert task._use_workbench(menu).page == 'field'
    assert auto.press_key.call_count == 2
    assert task.workbench_done == {(2, 8)}
    assert task.workbench_counts == dict(upgraded=0, synthesized=0, rewritten=0)


def test_paged_domain_tutorial_advances_then_closes(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    first = blank_frame([ui.Label('不可知域·组件覆写', (961, 227)), ui.Label('第一段说明', (960, 717))])
    first.match = lambda path, *args: (1810, 510) if path.endswith('tutorial_next.png') else None
    last = blank_frame([ui.Label('不可知域·组件覆写', (961, 227)),
                                         ui.Label('第二段说明', (960, 717)), ui.Label('关闭', (960, 889))])
    field = ui.Frame(auto.screenshot, [ui.Label('(8/8)第二位面-区域-首领', (168, 28))])
    state = dict(frame=first)
    def click(*args, **kwargs):
        state['frame'] = last if state['frame'] is first else field
    auto.click_element_with_pos.side_effect = click
    task._observe = lambda: state['frame']
    assert task._close_domain_tutorial(first) is field
    assert auto.click_element_with_pos.call_count == 2
    assert auto.click_element_with_pos.call_args_list[0].args[0][0][0] > 1750
    auto.press_key.assert_not_called()


def test_workbench_task_counters_survive_match_restart(runtime):
    module, _, _, _, _ = runtime
    task = module.UnknowableDomain()
    task.workbench_counts = dict(upgraded=2, synthesized=1, rewritten=3)
    task.workbench_done = {(2, 8)}
    task._reset_match()
    assert task.workbench_counts == dict(upgraded=2, synthesized=1, rewritten=3)
    assert not task.workbench_done


def test_used_boss_workbench_can_be_bypassed_before_leaving(runtime, monkeypatch):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(2, 8, '首领')
    task.workbench_done = {(2, 8)}
    state = dict(phase='table')
    def observe(**kwargs):
        stage = '(1/6)第三位面-区域-战斗' if state['phase'] == 'after' else '(8/8)第二位面-区域-首领'
        labels = [ui.Label(stage, (168, 28))]
        if state['phase'] != 'after':
            labels += [ui.Label('造物调试台' if state['phase'] == 'table' else '区域-遭遇', (1270, 614))]
        frame = ui.Frame(auto.screenshot, labels)
        frame.match = lambda path, *args, **kwargs: (1095, 614) if path.endswith('interact.png') else None
        return frame
    def down(key):
        if key == 'w':
            state['phase'] = 'portal'
        if key == 'f':
            assert state['phase'] == 'portal'
            state['phase'] = 'after'
    auto.press_key_down.side_effect = down
    task._observe = observe
    monkeypatch.setattr(ui, 'portal_targets', lambda frame: (ui.Portal('red', (960, 350), 50),))
    assert task._next_region(observe()).stage.key == (3, 1)
    assert [call.args[0] for call in auto.press_key_down.call_args_list] == ['a', 'w', 'f']


@pytest.mark.parametrize('unrelated', ['复活装置', '区域-事件'])
def test_non_target_f_prompt_does_not_block_short_steps_or_receive_f(runtime, monkeypatch, unrelated):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(1, 1, '战斗')
    state = dict(phase='other')
    def observe(**kwargs):
        labels = [ui.Label('(2/4)第一位面-区域-战斗' if state['phase'] == 'after' else '(1/4)第一位面-区域-战斗', (168, 28))]
        if state['phase'] != 'after':
            labels += [ui.Label(unrelated if state['phase'] == 'other' else '区域-战斗', (1270, 614))]
        frame = ui.Frame(auto.screenshot, labels)
        frame.match = lambda path, *args, **kwargs: (1095, 614) if path.endswith('interact.png') else None
        return frame
    def key(name, wait_time=.12):
        assert name == 'w' and wait_time == .15
        state['phase'] = 'portal'
    def down(name):
        assert name == 'f' and state['phase'] == 'portal'
        state['phase'] = 'after'
    auto.press_key.side_effect = key
    auto.press_key_down.side_effect = down
    task._observe = observe
    monkeypatch.setattr(ui, 'portal_targets', lambda frame: (ui.Portal('red', (960, 350), 50),))
    assert task._next_region(observe()).stage.key == (1, 2)
    assert auto.press_key.call_count == 10
    assert auto.press_key_down.call_count == 1


def test_portal_rechecks_destination_before_pressing_f(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    def frame(name):
        current = ui.Frame(auto.screenshot, [ui.Label('(1/4)第一位面-区域-战斗', (168, 28)), ui.Label(name, (1270, 614))])
        current.match = lambda path, *args, **kwargs: (1095, 614) if path.endswith('interact.png') else None
        return current
    task._observe = Mock(return_value=frame('区域-事件'))
    with pytest.raises(module.UnknowableError, match='其他区域'):
        task._interact_portal(frame('区域-战斗'), (1, 1))
    auto.press_key.assert_not_called()
    auto.press_key_down.assert_not_called()


def test_event_battle_has_its_own_budget_instead_of_short_reward_cleanup(runtime):
    module, clock, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(3, 1, '遭遇')
    field = ui.Frame(auto.screenshot, [ui.Label('(1/6)第三位面-区域-遭遇', (168, 28))])
    battle = SimpleNamespace(page='battle', match=lambda *args, **kwargs: None)
    task._event_count_at_start = 1
    task._event = Mock(return_value=battle)
    task._observe = Mock(side_effect=lambda: battle if clock.now < 200 else field)
    task._detect_event = Mock(return_value=None)
    assert task._event_area(field) is field
    assert clock.now >= 200
    assert task.finished_stage is None
    assert task.event_battle_finished == (3, 1)
    task._detect_event.assert_not_called()
    auto.press_mouse.assert_not_called()


def test_takeover_event_battle_retains_victory_without_clearing_remaining_events(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(3, 1, '遭遇')
    battle = SimpleNamespace(page='battle', match=lambda *args, **kwargs: None)
    reward = SimpleNamespace(page='component')
    task._observe = Mock(return_value=reward)
    task._battle(battle)
    assert task.event_battle_finished == (3, 1)
    assert task.finished_stage is None
    assert not task.final_won and not task.fourth_won


@pytest.mark.parametrize('remaining', [False, True])
def test_resume_won_event_reenters_and_checks_remaining_frames(runtime, remaining):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(3, 1, '遭遇')
    task.event_battle_finished = (3, 1)
    field = ui.Frame(auto.screenshot, [ui.Label('(1/6)第三位面-区域-遭遇', (168, 28))])
    task._reenter_area = Mock(return_value=field)
    task._detect_event = Mock(return_value=((800, 300), (1100, 700)) if remaining else None)
    task._observe = Mock(return_value=field)
    task._event_area = Mock(return_value='remaining processed')
    result = task._resume_event_area(field)
    task._reenter_area.assert_called_once()
    if remaining:
        assert result == 'remaining processed'
        task._event_area.assert_called_once_with(field)
        assert task.finished_stage is None
        assert task.event_battle_finished is None
    else:
        assert result is field and task.finished_stage == (3, 1)
        assert task.event_battle_finished is None
        assert task._detect_event.call_count == 2
        task._event_area.assert_not_called()
    auto.press_mouse.assert_not_called()


def test_completed_event_can_briefly_reappear_during_reload(runtime):
    module, clock, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(3, 1, '遭遇')
    task.event_battle_finished = (3, 1)
    field = ui.Frame(auto.screenshot, [ui.Label('(1/6)第三位面-区域-遭遇', (168, 28))])
    task._reenter_area = Mock(return_value=field)
    task._detect_event = Mock(side_effect=[((912, 292), (1007, 421)), None, None])
    task._observe = Mock(return_value=field)
    task._event_area = Mock()
    assert task._resume_event_area(field) is field
    assert task.finished_stage == (3, 1)
    assert task.event_battle_finished is None
    assert clock.now == pytest.approx(102.4)
    task._event_area.assert_not_called()
    auto.press_mouse.assert_not_called()


class EventHandoffStop(BaseException):
    pass


def event_battle_handoff_world(runtime, *, task_class=None, remaining=False, fault=None):
    from utils.pause import RunStopRequested
    module, clock, _, control, auto = runtime
    task = (task_class or module.UnknowableDomain)(preserve_run=True)
    task.deadline = clock.now+300
    task.stage = ui.Stage(3, 1, '遭遇')
    field = ui.Frame(auto.screenshot, [ui.Label('(1/6)第三位面-区域-遭遇', (168, 28))])
    battle = SimpleNamespace(page='battle', match=lambda *args, **kwargs: None)
    state = dict(reentered=False, events=0, detects=0, advanced=False)
    samples = iter([True, True, False] if remaining else [True, False, False] if fault == 'transient' else [False, False])
    task._observe = Mock(return_value=field)
    def event(frame):
        state['events'] += 1
        if state['events'] == 1:
            return battle
        if remaining and state['reentered']:
            return field
        raise EventHandoffStop('repeated frame search')
    def reenter(frame, **kwargs):
        state['reentered'] = True
        if fault == 'stop':
            control.checkpoint.side_effect = RunStopRequested()
        elif fault == 'deadline':
            clock.now = task.deadline
        return field
    def detect(**kwargs):
        state['detects'] += 1
        # 战斗结算时的一帧残留不能作为还有新画框的回执。
        visible = next(samples, False) if state['reentered'] else True
        return ((800, 300), (1100, 700)) if visible else None
    def advance(*args, **kwargs):
        state['advanced'] = True
        raise EventHandoffStop('advanced')
    task._event = Mock(side_effect=event)
    task._reenter_area = Mock(side_effect=reenter)
    task._detect_event = Mock(side_effect=detect)
    task._next_region = Mock(side_effect=advance)
    return task, state


@pytest.mark.parametrize('remaining,fault', [(False, None), (True, None), (False, 'transient'),
                                           (False, 'stop'), (False, 'deadline')])
def test_same_run_event_victory_uses_resume_flow_before_searching_again(runtime, remaining, fault):
    from utils.pause import RunStopRequested
    module, _, _, _, auto = runtime
    task, state = event_battle_handoff_world(runtime, remaining=remaining, fault=fault)
    expected = RunStopRequested if fault == 'stop' else module.UnknowableTimeout if fault == 'deadline' else EventHandoffStop
    with pytest.raises(expected) as error:
        task._run_one()
    task._reenter_area.assert_called_once()
    if fault in ('stop', 'deadline'):
        assert not state['advanced'] and not state['detects']
        assert task.event_battle_finished == (3, 1) and task.finished_stage is None
    else:
        assert str(error.value) == 'advanced' and state['advanced']
        assert state['events'] == (2 if remaining else 1)
        assert task.finished_stage == (3, 1) and task.event_battle_finished is None
    auto.press_mouse.assert_not_called()


def test_resume_only_does_not_start_a_new_run_when_saved_run_is_missing(runtime, monkeypatch):
    module, _, _, _, _ = runtime
    task, state = team_download_world(runtime, monkeypatch, chapter='谁人的陵寝')
    with pytest.raises(module.UnknowableError, match='未启动新一轮'):
        task._enter(resume_only=True)
    assert state['actions'] == ['open_chapter']


def test_home_with_known_unfinished_run_continues_saved_progress(runtime):
    module, _, _, _, _ = runtime
    task = module.UnknowableDomain(preserve_run=True)
    task.stage = ui.Stage(2, 6, '遭遇')
    task.finished_stage = (2, 6)
    field = SimpleNamespace(page='field', stage=task.stage)
    task._observe = Mock(return_value=SimpleNamespace(page='home'))
    task._enter = Mock(return_value=field)
    task._next_region = Mock(side_effect=EventHandoffStop('advanced'))
    with pytest.raises(EventHandoffStop, match='advanced'):
        task._run_one()
    task._enter.assert_called_once_with(resume_only=True)
    assert task.completed == 0 and not task.final_won


@pytest.mark.parametrize('centered', [False, True])
def test_lost_portal_recovers_toward_last_target_or_taps_forward_when_aligned(runtime, monkeypatch, centered):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(1, 1, '战斗')
    base = ui.Label('(1/4)第一位面-区域-战斗', (168, 28))
    before = ui.Frame(auto.screenshot, [base])
    missing = [ui.Frame(auto.screenshot, [base]) for _ in range(3)]
    ready = ui.Frame(auto.screenshot, [base, ui.Label('区域-战斗', (1270, 613))])
    task._prompt = lambda frame: frame is ready
    task._rotate = Mock()
    task._walk_portal = Mock(return_value=missing[0])
    task._observe = Mock(side_effect=(missing[1:] if centered else missing)+[ready])
    task._capture_portal_frame = task._observe
    task._interact_portal = Mock(return_value='entered')
    monkeypatch.setattr(ui, 'portal_targets', lambda frame: (ui.Portal('red', (960 if centered else 660, 350), 60),)
                        if frame is before else ())
    assert task._next_region(before) == 'entered'
    if centered:
        task._rotate.assert_not_called()
        assert task._walk_portal.call_count == 2
        auto.press_key.assert_not_called()
    else:
        assert [call.args[0] for call in task._rotate.call_args_list] == [-300, -160]
        auto.press_key.assert_not_called()


@pytest.mark.parametrize('image_visible', [False, True])
def test_return_to_blue_fallback_stops_as_soon_as_image_or_f_prompt_is_seen(runtime, monkeypatch, image_visible):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(1, 1, '战斗')
    base = ui.Label('(1/4)第一位面-区域-战斗', (168, 28))
    before = ui.Frame(auto.screenshot, [base])
    empty = ui.Frame(auto.screenshot, [base])
    ready = ui.Frame(auto.screenshot, [base, ui.Label('区域-事件', (1270, 613))])
    task._prompt = lambda frame: frame is ready
    task._rotate = Mock()
    task._observe = Mock(side_effect=[empty]*37+[ready])
    task._capture_portal_frame = task._observe
    task._interact_portal = Mock(return_value='entered')
    monkeypatch.setattr(ui, 'portal_targets', lambda frame: (ui.Portal('blue', (700, 350), 60),)
                        if frame is before or image_visible and frame is ready else ())
    assert task._next_region(before) == 'entered'
    turns = [call.args[0] for call in task._rotate.call_args_list]
    assert turns == [-570]*36+[570]


def test_scepter_replacement_chooses_worst_owned_tags_and_confirms_once(runtime, monkeypatch):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    state = dict(index=0, confirmed=False)
    def observe():
        if state['confirmed']:
            return SimpleNamespace(page='close')
        return SimpleNamespace(page='scepter_replace', index=state['index'],
                               texts=lambda area: (ui.Label(f'旧权杖{state["index"]}', (1450, 490)),),
                               light_button=lambda area: True,
                               find=lambda *args, **kwargs: ui.Label('确认', (1170, 985)))
    def click(frame, point):
        if point[0] == 230:
            state['index'] = (532, 669, 807).index(point[1])
        else:
            assert point == (1170, 985)
            assert state['index'] == 1
            assert not state['confirmed']
            state['confirmed'] = True
    task._click = Mock(side_effect=click)
    task._observe = observe
    monkeypatch.setattr(ui, 'replacement_selected', lambda frame, index: frame.index == index)
    monkeypatch.setattr(ui, 'green_tag_rank', lambda frame, area, tendency: [(1, 1), (0, 0), (1, 1)][frame.index])
    assert task._replace_scepter(observe()).page == 'close'
    assert task._click.call_count == 5
    assert state['confirmed']


def test_replacement_selected_and_focused_distinguish_mint_and_gold_borders():
    import numpy as np

    image = Image.new("RGB", (1920, 1080), (20, 20, 20))
    pixels = np.asarray(image).copy()
    # 0 号槽位绿色替换边框，1 号槽位金色详情括号，2 号槽位无高亮。
    pixels[532-40:532+40, 80:95] = (90, 235, 200)
    pixels[669-40:669+40, 80:95] = (235, 175, 45)
    frame = ui.Frame(Image.fromarray(pixels))
    assert [ui.replacement_selected(frame, i) for i in range(3)] == [True, False, False]
    assert [ui.replacement_focused(frame, i) for i in range(3)] == [False, True, False]


@pytest.mark.parametrize("locked_index", [0, 1])
def test_scepter_replacement_confirms_locked_target_when_other_rows_only_focus(runtime, monkeypatch, locked_index):
    module, _, _, _, _ = runtime
    task = module.UnknowableDomain()
    state = dict(focused=None, selected=locked_index, confirmed=False)

    def observe():
        if state['confirmed']:
            return SimpleNamespace(page='field')
        shown = locked_index if state['focused'] is None else state['focused']
        return SimpleNamespace(
            page='scepter_replace', focused=state['focused'], selected=state['selected'],
            texts=lambda area: (ui.Label(f'旧权杖{shown}', (1450, 490)),),
            light_button=lambda area: True,
            find=lambda *args, **kwargs: ui.Label('确认', (1184, 979)) if '确认' in args else ui.Label('放弃', (794, 980)),
        )

    def click(frame, point):
        if point[0] == 230:
            state['focused'] = (532, 669, 807).index(point[1])
        else:
            assert point == (1184, 979)
            assert state['selected'] == locked_index
            state['confirmed'] = True

    task._click = Mock(side_effect=click)
    task._observe = observe
    monkeypatch.setattr(ui, 'replacement_selected', lambda frame, index: frame.selected == index)
    monkeypatch.setattr(ui, 'replacement_focused', lambda frame, index: frame.focused == index)
    monkeypatch.setattr(ui, 'green_tag_rank', lambda frame, area, tendency: (0, 0))
    assert task._replace_scepter(observe()).page == 'field'
    assert state['confirmed']


def test_scepter_replacement_abandons_when_no_slot_can_be_selected(runtime, monkeypatch):
    module, _, _, _, _ = runtime
    task = module.UnknowableDomain()
    state = dict(focused=None, abandoned=False)

    def observe():
        if state['abandoned']:
            return SimpleNamespace(page='field')
        return SimpleNamespace(
            page='scepter_replace', focused=state['focused'],
            texts=lambda area: (ui.Label('旧权杖', (1450, 490)),),
            light_button=lambda area: False,
            find=lambda *args, **kwargs: ui.Label('放弃', (794, 980)) if '放弃' in args else None,
        )

    def click(frame, point):
        if point[0] == 230:
            state['focused'] = (532, 669, 807).index(point[1])
        else:
            assert point == (794, 980)
            state['abandoned'] = True

    task._click = Mock(side_effect=click)
    task._observe = observe
    monkeypatch.setattr(ui, 'replacement_selected', lambda frame, index: False)
    monkeypatch.setattr(ui, 'replacement_focused', lambda frame, index: frame.focused == index)
    assert task._replace_scepter(observe()).page == 'field'
    assert state['abandoned']


def test_restart_abandons_scepter_replace_instead_of_looping_esc(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    scepter_replace = ui.Frame(auto.screenshot, [
        ui.Label("替换权杖", (961, 82)),
        ui.Label("放弃", (794, 980)),
        ui.Label("确认", (1184, 979)),
    ])
    field = ui.Frame(auto.screenshot, [ui.Label("(5/8)第二位面-区域-战斗", (170, 28))])
    exit_menu = ui.Frame(auto.screenshot, [ui.Label("结束并结算", (1200, 900))])
    home = ui.Frame(auto.screenshot, [ui.Label("不可知域", (153, 80)), ui.Label("谁人的陵寝", (1180, 518))])
    observed = iter([scepter_replace, field, exit_menu, home])
    task._observe = Mock(side_effect=lambda: next(observed))
    task._enter = Mock()
    task._restart()
    assert [call.args[0][0] for call in auto.click_element_with_pos.call_args_list] == [(794, 980), (1200, 900)]
    auto.press_key.assert_called_once_with("esc", wait_time=.12)


def test_rest_workbench_approaches_before_searching_for_nearby_text(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(3, 5, '休整')
    field = ui.Frame(auto.screenshot, [ui.Label('(5/6)第三位面-区域-休整', (168, 28))])
    station = ui.Frame(auto.screenshot, [*field.labels, ui.Label('造物调试台', (1270, 615))])
    menu = ui.Frame(auto.screenshot, [ui.Label('造物调试台', (165, 80)), ui.Label('权杖改装', (1260, 712))])
    task._observe = Mock(side_effect=[station, menu])
    task._prompt = lambda frame: True
    task._rotate = Mock()
    assert task._open_workbench(field).page == 'bench_menu'
    auto.press_key_down.assert_called_once_with('w')
    auto.press_key.assert_called_once_with('f', wait_time=.12)
    task._rotate.assert_not_called()


def test_workbench_search_restores_heading_when_table_is_absent(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(1, 4, '首领')
    field = ui.Frame(auto.screenshot, [ui.Label('(4/4)第一位面-区域-首领', (168, 28))])
    task._observe = Mock(return_value=field)
    task._rotate = Mock()
    assert task._open_workbench(field) is field
    assert [call.args[0] for call in task._rotate.call_args_list] == [570]*36+[-570]*36
    auto.press_key.assert_not_called()
    auto.press_key_down.assert_not_called()


def test_card_names_missed_by_full_frame_are_read_from_same_frame_crop(monkeypatch):
    from module import ocr as ocr_module
    def label(text, x, y):
        return ([[x-20, y-10], [x+20, y-10], [x+20, y+10], [x-20, y+10]], (text, .99))
    recognize = Mock(side_effect=[
        [label('组件合成完毕，获得额外组件', 960, 146), label('×2', 360, 276),
         label('充能', 490, 825), label('通用', 960, 825), label('充能', 1430, 825)],
        [label('动能减耗', 218, 102), label('随机锚准', 686, 102), label('离散型萃取', 1155, 102)],
    ])
    monkeypatch.setattr(ocr_module, 'ocr', SimpleNamespace(recognize_multi_lines=recognize))
    frame = ui.Frame.read(blank_frame().image)
    choices = frame.choices('终结技')
    assert [choice.name for choice in choices] == ['动能减耗', '随机锚准', '离散型萃取']
    assert choices[0].synthesis
    assert ui.choose_option(choices, 'component').index == 0
    assert [call.args[0].shape[:2] for call in recognize.call_args_list] == [(1080, 1920), (160, 1370)]


@pytest.mark.parametrize('stage,elapsed', [(ui.Stage(3, 6, '首领'), 780), (ui.Stage(4, 1, '谬误'), 1860)])
def test_long_multiphase_boss_can_finish_within_task_budget(runtime, stage, elapsed):
    module, clock, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = stage
    task.deadline = clock.now+4000
    battle = SimpleNamespace(page='battle', match=lambda *args, **kwargs: None)
    field = SimpleNamespace(page='field')
    finish_at = clock.now+elapsed
    task._observe = lambda: field if clock.now >= finish_at else battle
    assert task._battle(battle) is field
    assert task.finished_stage == stage.key
    assert task.final_won
    assert task.fourth_won == (stage.plane == 4)
    auto.press_key.assert_not_called()


def test_long_boss_still_stops_at_total_task_deadline(runtime):
    module, clock, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(4, 1, '谬误')
    task.deadline = clock.now+30
    battle = SimpleNamespace(page='battle', match=lambda *args, **kwargs: None)
    task._observe = lambda: battle
    with pytest.raises(module.UnknowableTimeout, match='单局时限'):
        task._battle(battle)
    assert clock.now == pytest.approx(130)
    assert not task.fourth_won
    auto.press_key.assert_not_called()


def fourth_entry_frame(remaining=0):
    frame = blank_frame([ui.Label('第四位面开启', (330, 643)),
                                         ui.Label(f'额外轮次计数：{remaining}', (747, 356)),
                                         ui.Label('需要消耗1额外轮次计数，确认是否前往', (1078, 409)),
                                         ui.Label('取消', (714, 745)),
                                         ui.Label('确认前往', (1204, 745))])
    frame.image.paste('white', (1020, 720, 1380, 770))
    return frame


def test_fourth_entry_reads_zero_without_using_white_button_as_availability():
    frame = fourth_entry_frame()
    assert frame.page == 'fourth_entry'
    assert frame.fourth_rounds == 0 and frame.fourth_cost == 1
    assert frame.light_button((1020, 720, 1380, 770))


def round_exhaustion_world(runtime, monkeypatch, *, development=True, fault='normal', task_class=None):
    module, clock, defaults, control, auto = runtime
    task = (task_class or module.UnknowableDomain)(preserve_run=development)
    task.fourth_plane = True
    task._restart = Mock()
    state = dict(page='entry', until=0, captures=0, actions=[])
    frames = {
        'entry': fourth_entry_frame(),
        'field': ui.Frame(auto.screenshot, [ui.Label('(6/6)第三位面-区域-首领', (168, 28))]),
        'menu': ui.Frame(auto.screenshot, [ui.Label('结束并结算', (1300, 970))]),
        'confirm': ui.Frame(auto.screenshot, [ui.Label('确认结束进程', (960, 420)), ui.Label('确认', (1200, 745))]),
        'result': ui.Frame(auto.screenshot, [ui.Label('返回主界面', (960, 970))]),
        'close': ui.Frame(auto.screenshot, [ui.Label('点击空白处关闭', (960, 1000))]),
        'weekly': ui.Frame(auto.screenshot, [ui.Label('积分奖励', (155, 339)), ui.Label('一键领取', (1640, 728))]),
        'home': ui.Frame(auto.screenshot, [ui.Label('谁人的陵寝', (960, 500))]),
    }
    def capture():
        state['captures'] += 1
        clock.sleep(.05)
        if fault == 'capture' and state['captures'] == 1 or fault == 'unavailable' and state['actions']:
            raise RuntimeError('截图暂不可用')
    def read(image, **kwargs):
        if state['until'] and clock.now >= state['until']:
            state.update(page='field', until=0)
        return frames[state['page']]
    def click(points):
        point = points[0]
        page = state['page']
        state['actions'].append(('click', page, point))
        expected = {'entry': (714, 745), 'menu': (1300, 970), 'confirm': (1200, 745),
                    'result': (960, 970), 'close': (960, 1000)}
        assert point == expected[page]
        if page == 'entry' and fault in ('late', 'deadline'):
            state['until'] = clock.now+(2.6 if fault == 'late' else 10)
        else:
            state['page'] = dict(entry='field', menu='confirm', confirm='result', result='close', close='weekly')[page]
        if fault == 'stop':
            from utils.pause import RunStopRequested
            control.checkpoint.side_effect = RunStopRequested()
    def key(name, **kwargs):
        assert name == 'esc'
        state['actions'].append(('key', name))
        state['page'] = {'field': 'menu', 'weekly': 'home'}[state['page']]
    if fault == 'deadline':
        defaults['unknowable_time_limit'] = .04
    auto.take_screenshot.side_effect = capture
    auto.click_element_with_pos.side_effect = click
    auto.press_key.side_effect = key
    monkeypatch.setattr(ui.Frame, 'read', read)
    return task, state


@pytest.mark.parametrize('development', [False, True])
@pytest.mark.parametrize('fault', ['normal', 'capture', 'late'])
def test_round_exhaustion_normally_exits_through_actual_task_entry(runtime, monkeypatch, development, fault):
    task, state = round_exhaustion_world(runtime, monkeypatch, development=development, fault=fault)
    assert task.start(resume=True)
    assert state['page'] == 'home'
    assert task.fourth_skipped and task.final_won and not task.fourth_won
    assert not task.goal_won and task.completed == 0 and task.restarts == 0
    assert len(state['actions']) == 7
    assert state['actions'][0] == ('click', 'entry', (714, 745))
    assert state['actions'][-1] == ('key', 'esc')
    task._restart.assert_not_called()


@pytest.mark.parametrize('fault', ['deadline', 'unavailable', 'stop'])
def test_round_exhaustion_exit_keeps_stop_and_deadline_bounds(runtime, monkeypatch, fault):
    from utils.pause import RunStopRequested
    module, clock, _, _, _ = runtime
    task, state = round_exhaustion_world(runtime, monkeypatch, fault=fault)
    error = {'deadline': module.UnknowableTimeout, 'unavailable': module.UnknowableReviewRequired, 'stop': RunStopRequested}[fault]
    with pytest.raises(error):
        task.start(resume=True)
    assert len(state['actions']) == 1
    assert task.completed == 0 and not task.fourth_won
    assert clock.now < 105
    task._restart.assert_not_called()


def test_fourth_entry_waits_through_old_field_for_delayed_receipt(runtime):
    module, clock, _, _, auto = runtime
    task = module.UnknowableDomain()
    task._click = Mock()
    old = ui.Frame(auto.screenshot, [ui.Label('(6/6)第三位面-区域-首领', (168, 28))])
    new = ui.Frame(auto.screenshot, [ui.Label('(1/1)第四位面-区域-谬误', (168, 28))])
    task._observe = lambda: old if clock.now < 103 else new
    assert task._enter_fourth(fourth_entry_frame(2)) is new
    task._click.assert_called_once()
    assert clock.now >= 103
    assert task.final_won and not task.fourth_won


def test_fourth_entry_does_not_resend_consuming_confirmation_after_read_failure(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task._click = Mock()
    task._observe = Mock(side_effect=module.UnknowableError('当前画面暂不可读'))
    with pytest.raises(module.UnknowableError):
        task._enter_fourth(fourth_entry_frame(2))
    assert task._fourth_entry_sent
    new = ui.Frame(auto.screenshot, [ui.Label('(1/1)第四位面-区域-谬误', (168, 28))])
    task._observe = Mock(return_value=new)
    assert task._enter_fourth(fourth_entry_frame(2)) is new
    task._click.assert_called_once()


@pytest.mark.parametrize('recognized,expected', [('×500', 500), ('×5O0', None)])
def test_workbench_cost_uses_one_same_frame_crop_when_global_ocr_misses(monkeypatch, recognized, expected):
    from module import ocr as ocr_module
    from tasks.weekly.unknowable_workbench import number
    recognize = Mock(return_value=[(None, (recognized, .695))])
    monkeypatch.setattr(ocr_module, 'ocr', SimpleNamespace(recognize_multi_lines=recognize))
    frame = blank_frame()
    assert number(frame, (1500, 960, 1640, 1050)) == expected
    recognize.assert_called_once()
    assert recognize.call_args.args[0].shape[:2] == (90, 140)
    assert recognize.call_args.kwargs == {}


def test_known_workbench_cost_does_not_repeat_ocr(monkeypatch):
    from module import ocr as ocr_module
    from tasks.weekly.unknowable_workbench import number
    recognize = Mock()
    monkeypatch.setattr(ocr_module, 'ocr', SimpleNamespace(recognize_multi_lines=recognize))
    frame = blank_frame([ui.Label('×500', (1588, 1005))])
    assert number(frame, (1500, 960, 1640, 1050)) == 500
    recognize.assert_not_called()


def test_workbench_preview_takeover_returns_to_details_before_reading_budget(runtime, monkeypatch):
    from tasks.weekly.unknowable_workbench import Workbench
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain(preserve_run=True)
    task.stage = ui.Stage(2, 8, '首领')
    preview = blank_frame([ui.Label('改装预览', (960, 98)), ui.Label('改装', (1748, 1004))])
    details = ui.Frame(auto.screenshot, [ui.Label('权杖改装', (165, 80)), ui.Label('875', (1740, 66))])
    field = ui.Frame(auto.screenshot, [ui.Label('(8/8)第二位面-区域-首领', (168, 28))])
    task._observe = Mock(return_value=details)
    def run(bench, frame, **kwargs):
        assert frame is details and bench.budget == 875
        return field
    monkeypatch.setattr(Workbench, 'run', run)
    assert task._use_workbench(preview) is field
    auto.press_key.assert_called_once_with('esc', wait_time=.12)
    auto.click_element_with_pos.assert_not_called()
    assert task.workbench_done == {(2, 8)}


def late_workbench_world(runtime, monkeypatch, *, operation, fault='normal', bench_class=None, animations=0):
    from tasks.weekly import unknowable_workbench as workbench
    from utils.pause import RunStopRequested
    module, clock, _, control, auto = runtime
    monkeypatch.setattr(workbench, 'time', SimpleNamespace(monotonic=clock.monotonic))
    task = module.UnknowableDomain()
    state = dict(page='start', actions=[], captures=0, animations=animations)
    frames = {
        'start': ui.Frame(auto.screenshot, [ui.Label('组件合成' if operation == 'finish' else '权杖改装', (153, 80))]),
        'reward': ui.Frame(auto.screenshot, [ui.Label('组件合成完毕，获得额外组件', (960, 146))]),
        'animation': ui.Frame(auto.screenshot, [ui.Label('点击空白处关闭', (960, 800))]),
        'synthesis': ui.Frame(auto.screenshot, [ui.Label('组件合成', (153, 80))]),
        'menu': ui.Frame(auto.screenshot, [ui.Label('造物调试台', (165, 80)), ui.Label('组件覆写', (1300, 270))]),
        'rewrite': ui.Frame(auto.screenshot, [ui.Label('组件覆写', (153, 80))]),
        'field': ui.Frame(auto.screenshot, [ui.Label('(8/8)第二位面-区域-首领', (168, 28))]),
    }
    def capture():
        state['captures'] += 1
        clock.sleep(.25 if fault == 'deadline' else .05)
        if fault == 'capture' and state['captures'] == 1 or fault == 'unavailable':
            raise RuntimeError('结果转场时截图暂不可用')
    def key(name, **kwargs):
        assert name == 'esc'
        state['actions'].append(('key', name))
        if state['page'] == 'animation':
            state['animations'] -= 1
            state['page'] = 'animation' if state['animations'] else 'reward'
        else:
            state['page'] = {'start': 'animation' if animations else 'reward', 'reward': 'reward',
                             'synthesis': 'menu', 'menu': 'field'}[state['page']]
        if fault == 'stop':
            control.checkpoint.side_effect = RunStopRequested()
    def select(frame):
        assert frame is frames['reward']
        state['page'] = 'synthesis'
        return frames['synthesis']
    def click(points):
        assert state['page'] == 'menu' and points[0] == (1300, 270)
        state['actions'].append(('click', points[0]))
        state['page'] = 'rewrite'
    if fault == 'deadline':
        task.deadline = clock.now+.2
    task._select = Mock(side_effect=select)
    auto.take_screenshot.side_effect = capture
    auto.press_key.side_effect = key
    auto.click_element_with_pos.side_effect = click
    monkeypatch.setattr(ui.Frame, 'read', lambda *args, **kwargs: frames[state['page']])
    bench = (bench_class or workbench.Workbench)(task, budget=342)
    action = (lambda: bench.finish(frames['start'])) if operation == 'finish' else (
        lambda: bench._submenu(frames['start'], '组件覆写', 'bench_rewrite'))
    return task, bench, state, action


@pytest.mark.parametrize('operation', ['finish', 'submenu'])
@pytest.mark.parametrize('fault', ['normal', 'capture'])
@pytest.mark.parametrize('animations', [0, 8])
def test_late_workbench_reward_is_selected_before_continuing_navigation(runtime, monkeypatch, operation, fault, animations):
    task, bench, state, action = late_workbench_world(runtime, monkeypatch, operation=operation, fault=fault, animations=animations)
    result = action()
    assert result.page == ('field' if operation == 'finish' else 'bench_rewrite')
    task._select.assert_called_once()
    assert len(state['actions']) == 3+animations
    assert bench.budget == 342 and bench.synthesized == 0


@pytest.mark.parametrize('operation', ['finish', 'submenu'])
@pytest.mark.parametrize('fault', ['stop', 'deadline', 'unavailable'])
@pytest.mark.parametrize('animations', [0, 8])
def test_late_workbench_reward_navigation_keeps_exit_bounds(runtime, monkeypatch, operation, fault, animations):
    from utils.pause import RunStopRequested
    module, clock, _, _, _ = runtime
    task, bench, state, action = late_workbench_world(runtime, monkeypatch, operation=operation, fault=fault, animations=animations)
    error = {'stop': RunStopRequested, 'deadline': module.UnknowableTimeout, 'unavailable': module.UnknowableError}[fault]
    with pytest.raises(error):
        action()
    assert len(state['actions']) == 1 and clock.now < 102
    task._select.assert_not_called()
    assert bench.budget == 342 and bench.synthesized == 0


def portal_transient_prompt_world(runtime, *, task_class=None):
    module, _, _, _, auto = runtime
    task = (task_class or module.UnknowableDomain)()
    before = ui.Frame(auto.screenshot, [ui.Label('(4/6)第三位面-区域-战斗', (168, 28)),
                                        ui.Label('区域-休整', (1270, 612))])
    faded = ui.Frame(auto.screenshot, [ui.Label('(4/6)第三位面-区域-战斗', (168, 28))])
    after = ui.Frame(auto.screenshot, [ui.Label('(5/6)第三位面-区域-休整', (168, 28))])
    before.match = lambda path, *args, **kwargs: (1095, 612) if path.endswith('interact.png') else None
    faded.match = after.match = lambda *args, **kwargs: None
    state = dict(sent=False, events=[])
    def down(key):
        assert key == 'f'
        state['sent'] = True
        state['events'].append('f')
    def observe():
        state['events'].append('observe')
        return after if state['sent'] else faded
    auto.press_key_down.side_effect = down
    task._observe = Mock(side_effect=observe)
    task.frame = before
    return task, before, after, state


def test_current_transient_portal_prompt_is_used_before_next_capture(runtime):
    _, _, _, _, auto = runtime
    task, before, after, state = portal_transient_prompt_world(runtime)
    budget = dict(left=3, last_sent=0)
    assert task._interact_portal(before, (3, 4), budget) is after
    assert state['events'] == ['f', 'observe']
    assert budget['left'] == 2
    auto.press_key.assert_not_called()


def test_transient_portal_prompt_still_checks_input_budget(runtime):
    module, _, _, _, auto = runtime
    task, before, _, state = portal_transient_prompt_world(runtime)
    with pytest.raises(module.UnknowableError, match='输入次数'):
        task._interact_portal(before, (3, 4), dict(left=0, last_sent=0))
    assert not state['sent']
    auto.press_key_down.assert_not_called()


def table_reacquire_world(runtime, *, task_class=None, persistent=False):
    module, _, _, _, auto = runtime
    task = (task_class or module.UnknowableDomain)()
    task.stage = ui.Stage(3, 5, '休整')
    base = ui.Label('(5/6)第三位面-区域-休整', (168, 28))
    before = ui.Frame(auto.screenshot, [base, ui.Label('造物调试台', (960, 270))])
    missing = ui.Frame(auto.screenshot, [base])
    target = ui.Frame(auto.screenshot, [base, ui.Label('区域-调试台', (1270, 612))])
    menu = ui.Frame(auto.screenshot, [ui.Label('造物调试台', (165, 80)), ui.Label('权杖改装', (1260, 712))])
    task._prompt = lambda frame: False
    task._rotate = Mock()
    task._observe = Mock(return_value=missing) if persistent else Mock(side_effect=[missing, missing, missing, target, menu])
    return task, before, menu


def test_table_name_overlap_and_faded_key_icon_do_not_block_interaction(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    task.stage = ui.Stage(3, 5, '休整')
    current = ui.Frame(auto.screenshot, [ui.Label('(5/6)第三位面-区域-休整', (168, 28)),
                                         ui.Label('区域-调试台', (1270, 612))])
    menu = ui.Frame(auto.screenshot, [ui.Label('造物调试台', (165, 80)), ui.Label('权杖改装', (1260, 712))])
    task._prompt = lambda frame: False
    task._observe = Mock(return_value=menu)
    assert task._open_workbench(current) is menu
    auto.press_key.assert_called_once_with('f', wait_time=.12)
    auto.press_key_down.assert_not_called()


def test_table_name_loss_skips_without_repositioning(runtime):
    _, _, _, _, auto = runtime
    task, before, menu = table_reacquire_world(runtime)
    assert task._open_workbench(before).page == 'field'
    auto.press_key_down.assert_not_called()
    assert [call.args[0] for call in auto.press_key.call_args_list] == ['w']
    task._rotate.assert_not_called()


def test_table_name_loss_does_not_restart_search_when_target_stays_unavailable(runtime):
    module, clock, _, _, auto = runtime
    task, before, _ = table_reacquire_world(runtime, persistent=True)
    assert task._open_workbench(before).page == 'field'
    auto.press_key_down.assert_not_called()
    assert [call.args[0] for call in auto.press_key.call_args_list] == ['w']
    task._rotate.assert_not_called()
    assert clock.now < 105


def test_table_name_loss_keeps_outer_deadline(runtime):
    module, clock, _, _, auto = runtime
    task, before, _ = table_reacquire_world(runtime)
    task.deadline = clock.now+.25
    with pytest.raises(module.UnknowableTimeout):
        task._open_workbench(before)
    auto.press_key_down.assert_not_called()
    assert [call.args[0] for call in auto.press_key.call_args_list] == ['w']
    assert not task.held


def stage_header_workbench_world(runtime, monkeypatch, *, task_class=None, fault="transient"):
    from tasks.weekly.unknowable_workbench import Workbench
    from utils.pause import RunStopRequested

    module, clock, _, control, auto = runtime
    task = (task_class or module.UnknowableDomain)(preserve_run=True)
    task.stage = ui.Stage(1, 4, "首领")
    task.finished_stage = task.stage.key
    task.workbench_enabled = True
    task.deadline = clock.now+60
    header = ui.Label("(4/4)第一位面-区域-首领", (170, 28))
    field = ui.Frame(auto.screenshot, [header, ui.Label("造物调试台", (960, 270))])
    ready = ui.Frame(auto.screenshot, [header, ui.Label("区域-调试台", (1290, 612))])
    menu = ui.Frame(auto.screenshot, [ui.Label("造物调试台", (165, 80)), ui.Label('权杖改装', (1260, 712)),
                                    ui.Label("378", (1735, 50))])
    unknown = SimpleNamespace(page="unknown")
    reads = []
    def observe():
        reads.append(len(reads)+1)
        if len(reads) == 1:
            return field
        if len(reads) == 2 or fault == "persistent":
            if fault == "deadline":
                clock.now = task.deadline
            elif fault == "stop":
                control.checkpoint.side_effect = RunStopRequested()
            task._check()
            return unknown
        return ready if len(reads) == 3 else menu
    task._observe = Mock(side_effect=observe)
    task._rotate = Mock()
    task._next_region = Mock(side_effect=EventHandoffStop("advanced"))
    task._restart = Mock()
    monkeypatch.setattr(Workbench, "run", Mock(return_value=field))
    return task, reads


@pytest.mark.parametrize("fault", ["transient", "persistent", "deadline", "stop"])
def test_same_run_workbench_rechecks_missing_stage_before_further_input(runtime, monkeypatch, tmp_path, fault):
    from utils import paths
    from utils.pause import RunStopRequested

    module, _, _, _, auto = runtime
    monkeypatch.setattr(paths, "error_screenshots_dir", lambda: tmp_path)
    task, reads = stage_header_workbench_world(runtime, monkeypatch, fault=fault)
    expected = {"transient": EventHandoffStop, "persistent": module.UnknowableReviewRequired,
                "deadline": module.UnknowableTimeout, "stop": RunStopRequested}[fault]
    with pytest.raises(expected):
        task.start(resume=True)
    assert task.finished_stage == (1, 4) and task.completed == task.restarts == 0
    task._restart.assert_not_called()
    task._rotate.assert_not_called()
    auto.press_mouse.assert_not_called()
    keys = [call.args[0] for call in auto.press_key.call_args_list]
    assert keys == (["w", "f"] if fault == "transient" else ["w"]+["esc"]*8 if fault == "persistent" else ["w"])
    if fault == "transient":
        assert task.workbench_done == {(1, 4)} and len(reads) == 4
        task._next_region.assert_called_once()
    else:
        assert not task.workbench_done
        task._next_region.assert_not_called()


def _render_hud_chevron(*, expanded):
    import cv2
    import numpy as np

    image = Image.new("RGB", (1920, 1080), (20, 20, 20))
    pixels = np.asarray(image).copy()
    sample = cv2.cvtColor(ui.template("./assets/images/screen/divergent_universe/show.png"), cv2.COLOR_BGR2RGB)
    if not expanded:
        sample = sample[::-1]
    height, width = sample.shape[:2]
    pixels[57:105, 383:454] = (212, 193, 148)
    pixels[72:72+height, 407:407+width] = sample
    return Image.fromarray(pixels)


def test_hud_collapse_button_matches_only_expanded_chevron():
    expanded = ui.Frame(_render_hud_chevron(expanded=True))
    collapsed = ui.Frame(_render_hud_chevron(expanded=False))
    blank = ui.Frame(Image.new("RGB", (1920, 1080)))
    assert expanded.hud_collapse_button == (416, 82)
    assert collapsed.hud_collapse_button is None
    assert blank.hud_collapse_button is None


def test_run_one_collapses_expanded_hud_with_alt_click_before_field_action(runtime):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    header = [ui.Label("(5/8)第二位面-区域-战斗", (170, 28))]
    expanded = ui.Frame(_render_hud_chevron(expanded=True), header)
    collapsed = ui.Frame(_render_hud_chevron(expanded=False), header)
    events = []
    auto.press_key_down.side_effect = lambda key: events.append(("down", key))
    auto.input_handler.press_key_up.side_effect = lambda key: events.append(("up", key))
    auto.click_element_with_pos.side_effect = lambda box: events.append(("click", box[0])) or True
    observed = iter([expanded, collapsed])
    task._observe = Mock(side_effect=lambda: next(observed))
    task._fight = Mock(side_effect=EventHandoffStop("fight_started"))

    with pytest.raises(EventHandoffStop, match="fight_started"):
        task._run_one()

    assert events == [("down", "alt"), ("click", (416, 82)), ("up", "alt")]
    assert not task.held
    task._fight.assert_called_once_with(collapsed)


@pytest.mark.parametrize("fault", ["missed_once", "persistent_failure", "window_lost"])
def test_collapse_hud_releases_alt_on_fault_and_avoids_infinite_retry(runtime, fault):
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain()
    header = [ui.Label("(5/8)第二位面-区域-战斗", (170, 28))]
    next_header = [ui.Label("(6/8)第二位面-区域-战斗", (170, 28))]
    expanded = ui.Frame(_render_hud_chevron(expanded=True), header)
    collapsed = ui.Frame(_render_hud_chevron(expanded=False), header)
    next_expanded = ui.Frame(_render_hud_chevron(expanded=True), next_header)
    next_collapsed = ui.Frame(_render_hud_chevron(expanded=False), next_header)
    clicks = []

    def click(box):
        clicks.append(box[0])
        if fault == "window_lost":
            raise module.GameWindowLost("窗口已关闭")
        if fault == "missed_once" and len(clicks) == 1:
            return False
        return True

    auto.click_element_with_pos.side_effect = click
    if fault == "missed_once":
        frames = [expanded] + [expanded] * 8 + [collapsed]
        task._observe = Mock(side_effect=lambda: frames.pop(0) if frames else collapsed)
        task._fight = Mock(side_effect=EventHandoffStop("fight_started"))
        with pytest.raises(EventHandoffStop):
            task._run_one()
        assert len(clicks) == 2
        assert auto.input_handler.press_key_up.call_count == 2
        assert not task.held
        task._fight.assert_called_once_with(collapsed)
    elif fault == "window_lost":
        task._observe = Mock(return_value=expanded)
        with pytest.raises(module.GameWindowLost):
            task._run_one()
        auto.input_handler.press_key_up.assert_called_once_with("alt")
        assert not task.held
    else:
        stage_state = dict(stage=0)
        def observe():
            if stage_state['stage'] == 0:
                return expanded
            return next_collapsed if len(clicks) >= 3 else next_expanded
        def fight(frame):
            if stage_state['stage'] == 0:
                stage_state['stage'] = 1
                return expanded  # 同区域再次回到 field 不应反复尝试收起
            if stage_state['stage'] == 1:
                stage_state['stage'] = 2
                return next_expanded  # 进入新区域后应恢复尝试收起
            raise EventHandoffStop("done")
        task._observe = Mock(side_effect=observe)
        task._fight = Mock(side_effect=fight)
        with pytest.raises(EventHandoffStop, match="done"):
            task._run_one()
        assert len(clicks) == 3  # 原区域失败 2 次后跳过；换到新区域再尝试 1 次并成功
        assert auto.input_handler.press_key_up.call_count == 3
        assert not task.held
        assert task._fight.call_args_list[0].args == (expanded,)
        assert task._fight.call_args_list[1].args == (expanded,)
        assert task._fight.call_args_list[2].args == (next_collapsed,)


@pytest.mark.parametrize("initial_labels", [
    pytest.param([ui.Label("点击领取今日补给", (960, 880))], id="monthly_card"),
    pytest.param([ui.Label("点击空白处关闭", (960, 880))], id="close_popup"),
    pytest.param([ui.Label("(1/4)第一位面-区域-战斗", (168, 28))], id="field"),
    pytest.param([ui.Label("战斗失败", (960, 260))], id="defeat"),
    pytest.param([ui.Label("暂离", (1350, 897))], id="exit"),
])
def test_non_takeover_start_always_enters_via_navigation_instead_of_in_match_loop(runtime, monkeypatch, initial_labels):
    """按设置运行不检测游戏内对局，遇到月卡弹窗或局内画面也必须先走常规入口导航。"""
    module, _, _, _, auto = runtime
    task = module.UnknowableDomain(preserve_run=True)
    initial = ui.Frame(auto.screenshot, initial_labels)
    initial.match = lambda *args, **kwargs: None
    state = dict(page="initial")
    frames = {
        "initial": initial,
        "expansion": ui.Frame(auto.screenshot, [ui.Label("扩展装置", (126, 65)), ui.Label("不可知域", (920, 560))]),
        "home": ui.Frame(auto.screenshot, [ui.Label("不可知域", (153, 80)), ui.Label("重整模型", (120, 1001)),
                                           ui.Label("谁人的陵寝", (1180, 518))]),
        "setup": ui.Frame(auto.screenshot, [ui.Label("启动「模拟宇宙」", (1676, 969))]),
        "field": ui.Frame(auto.screenshot, [ui.Label("(1/4)第一位面-区域-战斗", (168, 28))]),
    }
    for current in frames.values():
        current.match = lambda *args, **kwargs: None

    task._observe = Mock(side_effect=lambda: frames[state["page"]])
    task._configure_difficulty = task._configure_tendency = task._choose_team = lambda frame: frame
    task._run_one = Mock()
    auto.click_element_with_pos.side_effect = lambda box, **_: state.update(
        page={"expansion": "home", "home": "setup", "setup": "field"}[state["page"]]
    ) or True
    navigate = Mock(side_effect=lambda target: state.update(page="expansion"))
    monkeypatch.setattr(module, "screen", SimpleNamespace(change_to=navigate))

    assert task.start(resume=False) is True
    navigate.assert_called_once_with("universe_expansion")
    task._run_one.assert_called_once_with()
    assert state["page"] == "field"


@pytest.mark.parametrize("stage_text,stage,fourth", [
    pytest.param("(6/6)第三位面-区域-首领", ui.Stage(3, 6, "首领"), False, id="plane3_boss"),
    pytest.param("(1/1)第四位面-区域-谬误", ui.Stage(4, 1, "谬误"), True, id="plane4_boss"),
])
def test_final_victory_esc_waits_for_exit_menu_instead_of_repressing_on_stale_field(runtime, stage_text, stage, fourth):
    """最终首领胜利后按 Esc，若首帧仍截到旧的大世界画面或过渡黑屏，只继续等待而不重复按 Esc 关掉菜单。"""
    module, clock, _, _, auto = runtime
    task = module.UnknowableDomain(preserve_run=True)
    task.fourth_plane = fourth
    task.stage = stage
    task.finished_stage = stage.key
    task.final_won = True
    task.fourth_won = fourth

    frames = {
        "field": ui.Frame(auto.screenshot, [ui.Label(stage_text, (170, 28))]),
        "unknown": ui.Frame(auto.screenshot, []),
        "exit": ui.Frame(auto.screenshot, [ui.Label("暂离", (1440, 865)), ui.Label("结束并结算", (1480, 960))]),
        "confirm": ui.Frame(auto.screenshot, [ui.Label("进行结算并重置进度，您确认结束进程吗？", (960, 420)),
                                              ui.Label("取消", (755, 780)), ui.Label("确认", (1180, 780))]),
        "result": ui.Frame(auto.screenshot, [ui.Label("返回主界面", (960, 970))]),
        "home": ui.Frame(auto.screenshot, [ui.Label("不可知域", (153, 80)), ui.Label("重整模型", (120, 1001)),
                                           ui.Label("谁人的陵寝", (1180, 518))]),
    }
    for current in frames.values():
        current.match = lambda *args, **kwargs: None

    state = dict(page="field", after_esc=[], clicks=[])

    def press_key(key, wait_time=.12):
        clock.sleep(wait_time)
        assert key == "esc"
        # 模拟按 Esc 后菜单尚未展开完，前两帧仍读到旧 field、随后一帧过渡态 unknown，最后才出现 exit 菜单。
        state["after_esc"] = ["field", "field", "unknown", "exit"]
        return True

    def observe():
        clock.sleep(1.8)
        if state["after_esc"]:
            state["page"] = state["after_esc"].pop(0)
        return frames[state["page"]]

    def click(box, **kwargs):
        state["clicks"].append((state["page"], box[0]))
        if state["page"] == "exit":
            state["page"] = "confirm"
        elif state["page"] == "confirm":
            state["page"] = "result"
        elif state["page"] == "result":
            state["page"] = "home"
        return True

    auto.press_key.side_effect = press_key
    auto.click_element_with_pos.side_effect = click
    task._observe = Mock(side_effect=observe)

    assert task._run_one() is True
    auto.press_key.assert_called_once_with("esc", wait_time=.12)
    assert [page for page, _ in state["clicks"]] == ["exit", "confirm", "result"]


def test_final_victory_esc_timeout_retries_when_keypress_is_dropped(runtime):
    """按 Esc 后超过等待时限仍停留在 field 时，应走复核重试而非静默死循环。"""
    module, clock, _, _, auto = runtime
    task = module.UnknowableDomain(preserve_run=False)
    task.stage = ui.Stage(3, 6, "首领")
    task.finished_stage = task.stage.key
    task.final_won = True

    frames = {
        "field": ui.Frame(auto.screenshot, [ui.Label("(6/6)第三位面-区域-首领", (170, 28))]),
        "exit": ui.Frame(auto.screenshot, [ui.Label("暂离", (1440, 865)), ui.Label("结束并结算", (1480, 960))]),
        "result": ui.Frame(auto.screenshot, [ui.Label("返回主界面", (960, 970))]),
        "home": ui.Frame(auto.screenshot, [ui.Label("不可知域", (153, 80)), ui.Label("重整模型", (120, 1001)),
                                           ui.Label("谁人的陵寝", (1180, 518))]),
    }
    for current in frames.values():
        current.match = lambda *args, **kwargs: None

    state = dict(page="field", esc_count=0)

    def press_key(key, wait_time=.12):
        clock.sleep(wait_time)
        assert key == "esc"
        state["esc_count"] += 1
        if state["esc_count"] >= 2:
            state["page"] = "exit"
        return True

    def click(box, **kwargs):
        state["page"] = "result" if state["page"] == "exit" else "home"
        return True

    auto.press_key.side_effect = press_key
    auto.click_element_with_pos.side_effect = click
    task._observe = Mock(side_effect=lambda: frames[state["page"]])

    assert task._run_one() is True
    assert state["esc_count"] == 2
    assert any("当前步骤超时" in str(call.args[0]) for call in module.log.warning.call_args_list)


@pytest.mark.parametrize("start_page,labels", [
    pytest.param("bench_menu", [ui.Label("造物调试台", (165, 79)), ui.Label("权杖改装", (1260, 712))], id="disabled_workbench"),
    pytest.param("weekly_reward", [ui.Label("积分奖励", (155, 339)), ui.Label("一键领取", (1640, 728))], id="weekly_reward"),
    pytest.param("score_update", [ui.Label("积分线已更新", (960, 539))], id="score_update"),
])
def test_run_one_esc_on_disabled_workbench_and_popups_waits_for_page_leave(runtime, start_page, labels):
    """主循环按 Esc 关闭禁用调试台或积分弹窗时，首帧仍见原页或过渡帧不应重复按 Esc。"""
    module, clock, _, _, auto = runtime
    task = module.UnknowableDomain(preserve_run=True)
    task.workbench_enabled = False

    start_frame = ui.Frame(auto.screenshot, labels)
    unknown_frame = ui.Frame(auto.screenshot, [])
    field_frame = ui.Frame(auto.screenshot, [ui.Label("(1/4)第一位面-区域-战斗", (168, 28))])
    for current in (start_frame, unknown_frame, field_frame):
        current.match = lambda *args, **kwargs: None
    assert start_frame.page == start_page

    class StopAfterField(BaseException):
        pass

    sequence = iter([start_frame, start_frame, unknown_frame, field_frame])
    task._observe = Mock(side_effect=lambda: next(sequence, field_frame))
    task._fight = Mock(side_effect=StopAfterField())

    with pytest.raises(StopAfterField):
        task._run_one()

    auto.press_key.assert_called_once_with("esc", wait_time=.12)
    task._fight.assert_called_once_with(field_frame)


