import io
import sys
import unittest
from contextlib import ExitStack
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tools import kitchen_entry as entry, kitchen_flow as flow


def test_save_sample_accepts_rgba_frames(tmp_path):
    """YaaGL 截图是 RGBA，取样保存成 JPEG 不能再报 cannot write mode RGBA as JPEG。"""
    from PIL import Image

    from tools.kitchen import _save_sample

    _save_sample(Image.new("RGBA", (40, 30), (10, 20, 30, 0)), tmp_path / "sample.jpg")

    with Image.open(tmp_path / "sample.jpg") as saved:
        assert saved.mode == "RGB" and saved.size == (40, 30)


def test_templates_follow_the_resource_dir_of_the_frozen_app(tmp_path, monkeypatch):
    """打包版把资源放在 Contents/Resources，模板必须经 resource_dir() 定位，不能按 exe 目录拼路径。"""
    import shutil

    from utils.autoplot_config import Img

    root = Path(__file__).resolve().parents[2]
    (tmp_path / "assets/images/screen").mkdir(parents=True)
    (tmp_path / "assets/images/share/plot").mkdir(parents=True)
    shutil.copy(root / "assets/images/screen/main.png", tmp_path / "assets/images/screen/main.png")
    shutil.copy(root / "assets/images/share/plot/start.png", tmp_path / "assets/images/share/plot/start.png")
    monkeypatch.setattr("utils.paths.resource_dir", lambda: tmp_path)
    entry._world_template.cache_clear()
    flow._dialog_template.cache_clear()
    try:
        assert entry._world_template().shape == (29, 32)
        assert flow._dialog_template(Img.START[0]).shape == (19, 18, 3)
    finally:
        entry._world_template.cache_clear()
        flow._dialog_template.cache_clear()


def rows(*names):
    return tuple((name, .3 + i * .09) for i, name in enumerate(names))


class EntryTests(unittest.TestCase):
    def record(self, views, pages=(), *, kitchen_prologue=False, resume_story=False):
        snapshots = [(5, (i, None, None)) for i in range(len(views))]
        self.clicks = Mock()
        self.drags = Mock()
        self.f1 = Mock()
        self.approach = Mock()
        with ExitStack() as stack:
            def use(module, name, **kw):
                return stack.enter_context(patch.object(module, name, **kw))
            use(Path, 'mkdir')
            use(entry, '_save_sample')
            use(entry, '_wait_for_game', return_value=snapshots[0])
            use(entry, 'capture_game', side_effect=snapshots[1:])
            use(entry, 'inspect_entry', side_effect=views)
            use(entry, '_has_kitchen_prologue', return_value=kitchen_prologue)
            use(entry, '_open_journal', new=self.f1)
            use(entry, '_approach_kitchen', new=self.approach)
            use(entry.time, 'sleep')
            use(entry.time, 'monotonic', side_effect=count(start=10))
            use(flow, '_click', new=self.clicks)
            use(flow, '_drag', new=self.drags)
            use(flow, '_current_page', side_effect=pages)
            return entry.enter_kitchen(Path('sample-entry'), log=Mock(), resume_story=resume_story)

    def test_left_card_label_can_appear_in_another_row(self):
        labels = {entry.JOURNAL: '旅情事记', entry.EVENTS: '活动札记', entry.DETAIL_TITLE: '其他活动'}
        for y in (.28, .52, .84):
            card_rows = [('别的活动', (.08, .18)), ('剧场版绒绒号：欢闹厨房', (.075, y))]
            with (self.subTest(y=y), patch.object(entry, '_is_world', return_value=False),
                  patch.object(entry, '_read_label', side_effect=lambda _, box: labels.get(box, '')),
                  patch.object(entry, '_event_rows', return_value=card_rows)):
                result = entry.inspect_entry(object())
                self.assertEqual(result.kind, 'events')
                self.assertEqual(result.point, (.075, y))

    def test_search_finds_card_above_start_and_unlocks_then_hands_off_story(self):
        middle = entry.EntryView('events', rows=rows('丙', '丁', '戊', '己'))
        bottom = entry.EntryView('events', rows=rows('丁', '戊', '己', '庚'))
        target = (.07, .41)
        story = flow.KitchenPage('剧情对话', 'story')
        result = self.record([
            entry.EntryView('world'), middle, bottom, bottom, bottom, middle,
            entry.EntryView('events', target), entry.EntryView('locked', (.86, .91)),
            entry.EntryView('confirm', (.61, .69)), entry.EntryView('other'), entry.EntryView('other'),
        ], [flow.KitchenPage('未识别画面'), story])
        self.assertEqual(result, story)
        self.f1.assert_called_once()
        self.assertEqual([args.args[1] for args in self.clicks.call_args_list], [target, (.86, .91), (.61, .69)])
        drags = [args.args[1:] for args in self.drags.call_args_list]
        self.assertEqual(drags[:3], [(entry.LEFT_LOW, entry.LEFT_HIGH)] * 3)
        self.assertEqual(drags[3:], [(entry.LEFT_HIGH, entry.LEFT_LOW)] * 2)

    def test_unattributed_unlock_dialog_is_cancelled_never_confirmed(self):
        # 无法确认来自厨房的提前解锁弹窗：只点「取消」，绝不点「解锁」；两次取消仍回不去才停下。
        views = [entry.EntryView('confirm', (.61, .69))] * 12
        with self.assertRaisesRegex(RuntimeError, '两次取消未确认的解锁弹窗后画面未推进'):
            self.record(views)
        self.assertEqual([call.args[1] for call in self.clicks.call_args_list], [entry.DIALOG_CANCEL_POINT] * 2)
        self.f1.assert_not_called()

    def test_lost_unlock_source_reopens_the_dialog_from_the_kitchen_card(self):
        # 点「立即解锁」后窗口不可用等原因丢了弹窗来源：取消后回到厨房卡片重新打开，再确认解锁。
        home = flow.KitchenPage('活动主页', 'open-briefing')
        views = [
            entry.EntryView('locked', (.86, .91)), entry.EntryView('events'), entry.EntryView('confirm', (.61, .69)),
            entry.EntryView('locked', (.86, .91)), entry.EntryView('confirm', (.61, .69)), entry.EntryView('other'),
        ]
        self.assertEqual(self.record(views, [home]), home)
        self.assertEqual([call.args[1] for call in self.clicks.call_args_list],
                         [(.86, .91), entry.DIALOG_CANCEL_POINT, (.86, .91), (.61, .69)])

    def test_unlocked_activity_and_running_shift_skip_unlock(self):
        live = flow.KitchenPage('营业中', 'run-shift')
        result = self.record([entry.EntryView('participate', (.86, .91)), entry.EntryView('other')], [live])
        self.assertEqual(result, live)
        self.assertEqual(self.clicks.call_args.args[1], (.86, .91))
        self.f1.assert_not_called()
        result = self.record([entry.EntryView('teleport', (.91, .918)), entry.EntryView('other')], [live])
        self.assertEqual(result, live)
        self.assertEqual([call.args[1] for call in self.clicks.call_args_list], [(.91, .918)])
        self.f1.assert_not_called()
        result = self.record([entry.EntryView('near-kitchen'), entry.EntryView('other')], [live])
        self.assertEqual(result, live)
        self.approach.assert_called_once()
        self.clicks.assert_not_called()
        self.f1.assert_not_called()
        result = self.record([entry.EntryView('other')], [live])
        self.assertEqual(result, live)
        self.clicks.assert_not_called()
        self.f1.assert_not_called()

    def test_unlocked_event_map_requires_teleport(self):
        labels = {
            entry.MAP_TITLE: '剧场版绒绒号：欢闹厨房',
            entry.MAP_TRACK: '停止追踪',
            entry.MAP_TELEPORT: '传送',
        }
        with (
            patch.object(entry, '_is_world', return_value=False),
            patch.object(entry, '_read_label', side_effect=lambda _, box: labels.get(box, '')),
        ):
            view = entry.inspect_entry(object())
        self.assertEqual(view.kind, 'teleport')
        self.assertEqual(view.point, (.91, .918))

    def test_teleported_bakery_prompt_walks_into_the_kitchen(self):
        labels = {
            entry.NEAR_TITLE: '剧场版绒绒号：欢闹厨房',
            entry.NEAR_OBJECTIVE: '前往任务目标',
        }
        with (
            patch.object(entry, '_is_world', return_value=False),
            patch.object(entry, '_read_label', side_effect=lambda _, box: labels.get(box, '')),
        ):
            view = entry.inspect_entry(object())
        self.assertEqual(view.kind, 'near-kitchen')

    def test_accidentally_opened_chat_is_closed_before_entering(self):
        labels = {
            entry.CHAT_TITLE: '聊天对话',
            entry.CHAT_CONTACT: '发起聊天',
        }
        with (
            patch.object(entry, '_is_world', return_value=False),
            patch.object(entry, '_read_label', side_effect=lambda _, box: labels.get(box, '')),
        ):
            view = entry.inspect_entry(object())
        self.assertEqual(view.kind, 'chat-dialog')
        self.assertEqual(view.point, (.972, .067))

    def test_mid_story_restart_checks_kitchen_dialogue_or_explicit_resume(self):
        generic = entry.EntryView('other')
        story = flow.KitchenPage('剧情对话', 'story')
        with self.assertRaisesRegex(RuntimeError, '未能确认属于欢闹厨房'):
            self.record([generic] * 12, [story] * 12)
        for options in ({'kitchen_prologue': True}, {'resume_story': True}):
            with self.subTest(options=options):
                self.assertEqual(self.record([generic], [story], **options), story)
                self.clicks.assert_not_called()
                self.f1.assert_not_called()

    def test_stuck_list_and_alternating_pages_are_bounded(self):
        a = entry.EntryView('events', rows=rows('甲', '乙', '丙', '丁'))
        b = entry.EntryView('events', rows=rows('戊', '己', '庚', '辛'))
        for views in ([a] * 8, [a, b] * 4):
            with self.subTest(views=views), self.assertRaisesRegex(RuntimeError, '仍未找到'):
                self.record(views)
            directions = {call.args[1:] for call in self.drags.call_args_list}
            self.assertEqual(directions, {(entry.LEFT_HIGH, entry.LEFT_LOW), (entry.LEFT_LOW, entry.LEFT_HIGH)})
            self.assertLessEqual(self.drags.call_count, 6)
            self.clicks.assert_not_called()

    def test_one_missing_ocr_line_and_background_animation_do_not_hide_an_edge(self):
        first = rows('甲', '乙', '丙', '丁', '戊')
        second = tuple((name, y + .003) for name, y in first if name != '丙')
        self.assertTrue(entry._same_list(first, second))
        self.assertFalse(entry._same_list(first, tuple((name, y + .08) for name, y in first)))

    def test_persistent_entry_window_loss_has_a_clear_exit(self):
        first = (5, (object(), None, None))
        with (
            patch.object(Path, 'mkdir'),
            patch.object(entry, '_save_sample'),
            patch.object(entry, '_wait_for_game', side_effect=[first, entry.GameUnavailable('仍窗口不可用')]),
            patch.object(entry, 'capture_game', side_effect=entry.GameUnavailable('窗口不可用')),
            patch.object(entry, 'inspect_entry', return_value=entry.EntryView('world')),
            patch.object(entry, '_open_journal', return_value=None),
            patch.object(entry.time, 'sleep'),
        ):
            with self.assertRaisesRegex(RuntimeError, '窗口或截图连续'):
                entry.enter_kitchen(Path('sample-entry'), wait_for_game=3, log=Mock())

    def test_pause_inside_an_action_does_not_count_toward_the_entry_time_limit(self):
        # 停在「立即解锁」点击里 500 秒（远超入口总时限），恢复后仍要接着识别，不能直接报超时。
        clock = [0.0]
        snapshots = [(5, (i, None, None)) for i in range(3)]

        def paused_click(*_):
            clock[0] += 500
            flow._paused_total += 500
            raise flow._PausedAction("暂停已恢复，重新识别当前画面")

        home = flow.KitchenPage('活动主页', 'open-briefing')
        with ExitStack() as stack:
            def use(module, name, **kw):
                return stack.enter_context(patch.object(module, name, **kw))
            use(Path, 'mkdir')
            use(entry, '_save_sample')
            use(entry, '_wait_for_game', return_value=snapshots[0])
            use(entry, 'capture_game', side_effect=snapshots[1:])
            use(entry, 'inspect_entry', side_effect=[entry.EntryView('locked', (.86, .91)), entry.EntryView('other')])
            use(entry, '_has_kitchen_prologue', return_value=False)
            use(entry.time, 'sleep', side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds))
            use(entry.time, 'monotonic', side_effect=lambda: clock[0])
            use(flow, '_click', new=paused_click)
            use(flow, '_current_page', return_value=home)
            self.assertEqual(entry.enter_kitchen(Path('sample-entry'), log=Mock()), home)

    def test_unlock_dialog_stays_valid_across_a_pause(self):
        # 点「立即解锁」后暂停 20 秒（超过 14 秒有效期）：暂停不计入有效期，恢复后仍确认解锁。
        clock = [0.0]
        snapshots = [(5, (i, None, None)) for i in range(4)]
        clicks = []

        def click(snapshot, point):
            clicks.append(point)
            if len(clicks) == 1:
                clock[0] += 20
                flow._paused_total += 20

        home = flow.KitchenPage('活动主页', 'open-briefing')
        views = [entry.EntryView('locked', (.865, .912)), entry.EntryView('confirm', (.612, .688)), entry.EntryView('other')]
        with ExitStack() as stack:
            def use(module, name, **kw):
                return stack.enter_context(patch.object(module, name, **kw))
            use(Path, 'mkdir')
            use(entry, '_save_sample')
            use(entry, '_wait_for_game', return_value=snapshots[0])
            use(entry, 'capture_game', side_effect=snapshots[1:])
            use(entry, 'inspect_entry', side_effect=views)
            use(entry, '_has_kitchen_prologue', return_value=False)
            use(entry.time, 'sleep', side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds))
            use(entry.time, 'monotonic', side_effect=lambda: clock[0])
            use(flow, '_click', new=click)
            use(flow, '_current_page', return_value=home)
            self.assertEqual(entry.enter_kitchen(Path('sample-entry'), log=Mock()), home)
        self.assertEqual(clicks, [(.865, .912), (.612, .688)])

    def test_pause_while_first_waiting_for_the_game_extends_the_entry_limit(self):
        # 任务刚启动、首次等待游戏窗口可用时暂停超过入口总时限：恢复后仍要接着识别。
        clock = [0.0]
        snapshots = [(5, (i, None, None)) for i in range(2)]
        pause_for = entry.ENTRY_MAX_SECONDS + 30

        def wait_for_game(*_, **__):
            clock[0] += pause_for
            flow._paused_total += pause_for
            return snapshots[0]

        home = flow.KitchenPage('活动主页', 'open-briefing')
        with ExitStack() as stack:
            def use(module, name, **kw):
                return stack.enter_context(patch.object(module, name, **kw))
            use(Path, 'mkdir')
            use(entry, '_save_sample')
            use(entry, '_wait_for_game', side_effect=wait_for_game)
            use(entry, 'capture_game', side_effect=snapshots[1:])
            use(entry, 'inspect_entry', return_value=entry.EntryView('other'))
            use(entry, '_has_kitchen_prologue', return_value=False)
            use(entry.time, 'sleep', side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds))
            use(entry.time, 'monotonic', side_effect=lambda: clock[0])
            use(flow, '_current_page', return_value=home)
            self.assertEqual(entry.enter_kitchen(Path('sample-entry'), log=Mock()), home)

    def test_unreachable_prince_falls_back_to_journal_teleport(self):
        # 标记在身后、走不过去时，不再报错退出，改走 F1 活动札记传送到幻太子身边。
        approach = Mock(side_effect=entry.PrinceUnreachable('幻太子的任务标记在身后或侧面'))
        home = flow.KitchenPage('活动主页', 'open-briefing')
        with patch.object(entry, '_approach_prince', new=approach):
            self.record([entry.EntryView('find-prince'), entry.EntryView('find-prince'), entry.EntryView('other')],
                        [home])
        approach.assert_called_once()
        self.f1.assert_called_once()

    def test_slow_loading_after_unlock_waits_for_scene_and_hands_off_story(self):
        # 确认提前解锁后低速磁盘加载场景超过 1 分钟（远超原 32 秒上限），加载完仍正常交接剧情。
        clock = [0.0]
        snapshot = (5, (object(), None, None))
        story = flow.KitchenPage('剧情对话', 'story')
        unknown = flow.KitchenPage('未识别画面')
        initial = iter([entry.EntryView('locked', (.865, .912)), entry.EntryView('confirm', (.612, .688))])

        with ExitStack() as stack:
            def use(module, name, **kw):
                return stack.enter_context(patch.object(module, name, **kw))
            use(Path, 'mkdir')
            save = use(entry, '_save_sample')
            use(entry, '_wait_for_game', return_value=snapshot)
            use(entry, 'capture_game', return_value=snapshot)
            use(entry, 'inspect_entry', side_effect=lambda _: next(initial, entry.EntryView('other')))
            use(entry, '_has_kitchen_prologue', return_value=False)
            use(entry.time, 'sleep', side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds))
            use(entry.time, 'monotonic', side_effect=lambda: clock[0])
            use(flow, '_click')
            use(flow, '_current_page', side_effect=lambda _: story if clock[0] >= 90 else unknown)
            result = entry.enter_kitchen(Path('sample-entry'), log=Mock())
        self.assertEqual(result, story)
        self.assertGreaterEqual(clock[0], 90)
        self.assertFalse(any(call.args[1].name == 'entry-unrecognized.jpg' for call in save.call_args_list))

    def test_stalled_loading_after_unlock_still_times_out_at_entered_limit(self):
        # 确认解锁后一直卡在未识别画面，达到新的入口加载上限后仍会安全报错并保存诊断图。
        clock = [0.0]
        snapshot = (5, (object(), None, None))
        unknown = flow.KitchenPage('未识别画面')
        initial = iter([entry.EntryView('locked', (.865, .912)), entry.EntryView('confirm', (.612, .688))])

        with ExitStack() as stack:
            def use(module, name, **kw):
                return stack.enter_context(patch.object(module, name, **kw))
            use(Path, 'mkdir')
            save = use(entry, '_save_sample')
            use(entry, '_wait_for_game', return_value=snapshot)
            use(entry, 'capture_game', return_value=snapshot)
            use(entry, 'inspect_entry', side_effect=lambda _: next(initial, entry.EntryView('other')))
            use(entry, '_has_kitchen_prologue', return_value=False)
            use(entry.time, 'sleep', side_effect=lambda seconds: clock.__setitem__(0, clock[0] + seconds))
            use(entry.time, 'monotonic', side_effect=lambda: clock[0])
            use(flow, '_click')
            use(flow, '_current_page', return_value=unknown)
            with self.assertRaisesRegex(RuntimeError, '活动入口未能确认下一步'):
                entry.enter_kitchen(Path('sample-entry'), log=Mock())
        self.assertGreaterEqual(clock[0], entry.ENTERED_UNSEEN_SECONDS)
        self.assertLess(clock[0], entry.ENTRY_MAX_SECONDS)
        self.assertEqual(save.call_args.args[1].name, 'entry-unrecognized.jpg')


class EntryCommandTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('module.config.cfg', SimpleNamespace(control_backend='local', ui_profile='pc_1080')))
        self.prepare = self.enterContext(patch.object(flow, 'prepare_game'))

    def test_regular_command_enters_kitchen_before_starting_flow(self):
        desktop = SimpleNamespace(PAUSE=.1)
        actions = Mock()
        fake_modules = {'pyautogui': desktop, 'utils.admin': SimpleNamespace(is_user_admin=lambda: True),
                        'module.ocr': SimpleNamespace(ocr=object())}
        with (patch.object(sys, 'platform', 'win32'), patch.dict(sys.modules, fake_modules),
              patch.object(entry, 'enter_kitchen', new=actions.enter), patch.object(flow, 'run_flow', new=actions.run)):
            self.assertEqual(flow.main(['--sample-dir', 'kitchen-samples', '--wait-for-game', '2']), 0)
        self.assertEqual([call[0] for call in actions.mock_calls], ['enter', 'run'])
        self.assertEqual(actions.enter.call_args.args, (Path('kitchen-samples/entry'),))
        self.assertEqual(actions.enter.call_args.kwargs, {'wait_for_game': 2, 'resume_story': False})
        self.assertEqual(desktop.PAUSE, .1)
        self.prepare.assert_called_once_with()

    def test_identify_page_reports_the_entry_without_game_input(self):
        with (patch.object(sys, 'platform', 'win32'), patch.object(sys, 'stdout', new_callable=io.StringIO) as output,
              patch.object(flow, '_wait_for_game', return_value=(5, (object(), None, None))),
              patch.object(entry, 'inspect_entry', return_value=entry.EntryView('locked')),
              patch.object(entry, 'enter_kitchen') as enter, patch.object(flow, 'run_flow') as run):
            self.assertEqual(flow.main(['--identify-page']), 0)
        self.assertIn('可提前解锁', output.getvalue())
        self.prepare.assert_called_once_with()
        enter.assert_not_called()
        run.assert_not_called()


class ThemeStoreEntryTests(unittest.TestCase):
    def view(self, labels, world):
        with (
            patch.object(entry, '_is_world', return_value=world),
            patch.object(entry, '_read_label', side_effect=lambda _, box: labels.get(box, '')),
        ):
            return entry.inspect_entry(object())

    def test_prince_dialogue_continues_after_a_pause(self):
        # 对话中途暂停再恢复：留在幻太子对话里继续推进，不能交回入口当成无法确认的剧情。
        dialogue, world = (5, (object(), None, None)), (5, (object(), None, None))
        click = Mock(side_effect=[flow._PausedAction("暂停已恢复"), None])
        with (
            patch.object(entry, "_press"),
            patch.object(entry, "capture_game", side_effect=[dialogue, dialogue, world]),
            patch.object(entry, "_is_world", side_effect=[False, False, True]),
            patch.object(flow, "_click", new=click),
            patch.object(entry.time, "sleep"),
        ):
            self.assertIs(entry._talk_to_prince(dialogue, Mock()), world)
        self.assertEqual(click.call_count, 2)

    def test_prince_dialogue_waits_for_window_and_continues(self):
        # 对话开始后游戏短暂窗口不可用：在对话流程里等待窗口恢复再继续，不能交回入口丢掉对话上下文。
        dialogue, world = (5, (object(), None, None)), (5, (object(), None, None))
        recover = Mock(return_value=dialogue)
        with (
            patch.object(entry, "_press"),
            patch.object(entry, "capture_game", side_effect=[entry.GameUnavailable("窗口不可用"), dialogue, world]),
            patch.object(entry, "_is_world", side_effect=[False, True]),
            patch.object(flow, "_click"),
            patch.object(entry.time, "sleep"),
        ):
            self.assertIs(entry._talk_to_prince(dialogue, Mock(), recover=recover), world)
        recover.assert_called_once()

    def test_entering_the_kitchen_uses_the_configured_interact_key(self):
        # 用户把游戏交互键从 F 改成 G：走到门口后要按 G，输入后端不会自动换键。
        sent = []
        cfg = SimpleNamespace(get_game_hotkey=lambda key, default=None: "g" if key == "hotkey_interact" else default)
        with (
            patch.dict(sys.modules, {"module.config": SimpleNamespace(cfg=cfg)}),
            patch.object(entry, "_send_input", side_effect=lambda name, key, **_: sent.append(key)),
            patch.object(flow, "_hold_for_pause"),
            patch.object(entry.time, "sleep"),
        ):
            entry._approach_kitchen((5, (object(), None, None)))
        self.assertEqual(sent, ["w", "g"])

    def test_prince_dialogue_retries_a_click_that_was_not_delivered(self):
        # 一次对白点击没送达：留在幻太子对话里重试，不能结束已经确认的对话。
        dialogue, world = (5, (object(), None, None)), (5, (object(), None, None))
        click = Mock(side_effect=[flow._PageActionUnconfirmed("点击未发送"), None])
        with (
            patch.object(entry, "_press"),
            patch.object(entry, "capture_game", side_effect=[dialogue, dialogue, world]),
            patch.object(entry, "_is_world", side_effect=[False, False, True]),
            patch.object(flow, "_click", new=click),
            patch.object(entry.time, "sleep"),
        ):
            self.assertIs(entry._talk_to_prince(dialogue, Mock()), world)
        self.assertEqual(click.call_count, 2)

    def test_post_ending_map_teleports_to_the_dessert_shop(self):
        view = self.view({entry.MAP_TITLE: '神的甜品店', entry.THEME_MAP_TELEPORT: '传送'}, world=False)
        self.assertEqual((view.kind, view.point), ('theme-teleport', (.86, .9)))

    def test_world_prompts_for_prince_and_business(self):
        self.assertEqual(self.view({entry.WORLD_PROMPT: 'F幻太子'}, world=True).kind, 'talk-prince')
        self.assertEqual(self.view({entry.WORLD_PROMPT: 'F开始营业吧！'}, world=True).kind, 'start-business')
        self.assertEqual(self.view({}, world=True).kind, 'world')

    def test_prince_quest_walks_toward_him_until_the_prompt_appears(self):
        quest = {entry.QUEST_OBJECTIVE: '和幻太子聊聊', entry.NEAR_TITLE: '剧场版绒绒号：欢闹厨房',
                 entry.NEAR_OBJECTIVE: '前往任务目标'}
        self.assertEqual(self.view(quest, world=True).kind, 'find-prince')
        self.assertEqual(self.view({**quest, entry.WORLD_PROMPT: 'F幻太子'}, world=True).kind, 'talk-prince')
