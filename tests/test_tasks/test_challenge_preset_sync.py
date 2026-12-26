"""游戏内「编队」自动扫描、名称/成员解析与合并同步测试。"""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw
import pytest

from tasks.challenge.presets import build_synced_config_updates, merge_synced_presets


def _box(cx, cy, w=80, h=24):
    return (
        (cx - w / 2, cy - h / 2),
        (cx + w / 2, cy - h / 2),
        (cx + w / 2, cy + h / 2),
        (cx - w / 2, cy + h / 2),
    )


def _load_preset_sync(auto_mock=None, screen_mock=None, cfg_mock=None, char_names=None):
    auto_obj = auto_mock or Mock()
    screen_obj = screen_mock or Mock()
    cfg_obj = cfg_mock or Mock()
    names = char_names if char_names is not None else {
        "Acheron": "黄泉",
        "Jiaoqiu": "椒丘",
        "Pela": "佩拉",
        "Aventurine": "砂金",
        "RuanMei": "阮·梅",
        "Bronya": "布洛妮娅",
        "Firefly": "流萤",
        "March7th": "三月七（冰）",
        "March7thImaginary": "三月七（虚数）",
        "StelleRemembrance": "星（记忆）",
        "CaelumImaginary": "穹（同谐）",
        "TheHerta": "大黑塔",
    }
    stubs = {}
    for mod_name, members in {
        "module.automation": {"auto": auto_obj},
        "module.config": {"cfg": cfg_obj},
        "module.config.platform": {"get_ui_profile": lambda _c=None: SimpleNamespace(name="pc_1080")},
        "module.localization": {
            "get_raw_character_names": lambda: names,
            # 故意放入英文译名，验证扫描流程不会错用受界面语言影响的 get_character_names()
            "get_character_names": lambda: {k: k for k in names},
        },
        "module.logger": {"log": Mock()},
        "module.screen": {"screen": screen_obj},
    }.items():
        stub = ModuleType(mod_name)
        stub.__dict__.update(members)
        stubs[mod_name] = stub

    path = Path(__file__).parents[2] / "tasks/challenge/preset_sync.py"
    spec = importlib.util.spec_from_file_location("_preset_sync_test", path)
    module = importlib.util.module_from_spec(spec)
    stubs[spec.name] = module
    with patch.dict(sys.modules, stubs):
        spec.loader.exec_module(module)
    return module, auto_obj, screen_obj, cfg_obj, names


def test_parse_team_name_supports_top_left_bottom_left_and_fallback():
    mod, _, _, _, _ = _load_preset_sync()
    # 情况 1：左上角“编队”下方显示自定义队名，同时清洗全角标点与编辑图标残留
    top = [(_box(80, 20), ("编队", 0.99)), (_box(120, 62), ("黄泉队✎", 0.96))]
    bottom = [(_box(90, 40), ("队伍详情", 0.98))]
    assert mod.parse_team_name(top, bottom, 1) == "黄泉队"
    assert mod.parse_team_name([(_box(120, 62), ("队伍4：", 0.97))], [], 4) == "队伍4"
    assert mod.parse_team_name([(_box(120, 62), ("队伍6，", 0.97))], [], 6) == "队伍6"

    # 情况 2：左上角仅有“编队”，左下角显示自定义队名
    top_only = [(_box(80, 20), ("编队", 0.99))]
    bottom_name = [(_box(120, 45), ("流萤击破队", 0.97))]
    assert mod.parse_team_name(top_only, bottom_name, 2) == "流萤击破队"

    # 情况 3：两处均无自定义名时回退默认“队伍N”
    assert mod.parse_team_name(top_only, bottom, 3) == "队伍3"


def test_parse_roster_members_resolves_paths_special_chars_and_new_characters():
    mod, _, _, _, names = _load_preset_sync()
    # 相对 ROSTER_SCAN (60, 660) 的 4 槽位坐标
    roster_ocr = [
        # 1号位 (x ~ 250 -> 310)
        (_box(250, 40), ("黄泉", 0.99)),
        (_box(250, 95), ("虚无", 0.98)),
        (_box(250, 145), ("等级 80", 0.99)),
        # 2号位 (x ~ 660 -> 720): 中间点误识别 + 命途区分三月七
        (_box(660, 40), ("三月七", 0.98)),
        (_box(660, 95), ("巡猎", 0.98)),
        (_box(660, 145), ("Lv.80", 0.98)),
        # 3号位 (x ~ 1080 -> 1140): 阮·梅中间点容错
        (_box(1080, 40), ("阮?梅", 0.95)),
        (_box(1080, 95), ("同谐", 0.99)),
        (_box(1080, 145), ("等级80", 0.99)),
        # 4号位 (x ~ 1500 -> 1560): 未收录新角色保留原名
        (_box(1500, 40), ("未收录新角色", 0.97)),
        (_box(1500, 95), ("欢愉", 0.96)),
    ]
    assert mod.parse_roster_members(roster_ocr, character_names=names) == [
        "Acheron",
        "March7thImaginary",
        "RuanMei",
        "未收录新角色",
    ]

    # 空槽位保持中间站位索引（1号位和4号位有人，2/3号位为空）
    sparse_ocr = [
        (_box(250, 40), ("星", 0.99)),
        (_box(250, 95), ("记忆", 0.99)),
        (_box(1500, 40), ("大黑塔", 0.99)),
        (_box(1500, 95), ("智识", 0.99)),
    ]
    assert mod.parse_roster_members(sparse_ocr, character_names=names) == [
        "StelleRemembrance", "", "", "TheHerta",
    ]

    # 全空队伍返回空列表
    assert mod.parse_roster_members([(_box(250, 80), ("点击添加", 0.99))], character_names=names) == []


def test_merge_synced_presets_preserves_techniques_and_tracks_renames():
    existing = [
        {"slot": 1, "name": "队伍1", "members": [["Acheron", -1], ["Jiaoqiu", 1], ["Pela", 0], ["Aventurine", 1]]},
        {"slot": 2, "name": "流萤队", "members": [["Firefly", -1], ["RuanMei", 1]]},
    ]
    scanned = [
        # 槽位 1 改名为“黄泉队”，且 3 号位从佩拉换成布洛妮娅
        {"slot": 1, "name": "黄泉队", "members": ["Acheron", "Jiaoqiu", "Bronya", "Aventurine"]},
        # 槽位 2 顺序微调，保留各自秘技次数
        {"slot": 2, "name": "流萤队", "members": ["RuanMei", "Firefly"]},
        # 槽位 3 新增编队，默认首位开怪 (-1)
        {"slot": 3, "name": "大黑塔队", "members": ["TheHerta", "Pela"]},
    ]
    merged, renamed = merge_synced_presets(existing, scanned)
    assert renamed == {"队伍1": "黄泉队"}
    assert merged == [
        {"slot": 1, "name": "黄泉队", "members": [["Acheron", -1], ["Jiaoqiu", 1], ["Bronya", 0], ["Aventurine", 1]]},
        {"slot": 2, "name": "流萤队", "members": [["RuanMei", 1], ["Firefly", -1]]},
        {"slot": 3, "name": "大黑塔队", "members": [["TheHerta", -1], ["Pela", 0]]},
    ]

    cfg = Mock()
    values = {
        "challenge_preset_teams": existing,
        "forgottenhall_preset_team1": "队伍1",
        "forgottenhall_preset_team2": "流萤队",
        "purefiction_preset_team1": "队伍1",
    }
    cfg.get_value.side_effect = lambda key, default=None: values.get(key, default)
    updates, _ = build_synced_config_updates(cfg, scanned, timestamp=1700000000)
    assert updates["forgottenhall_preset_team1"] == "黄泉队"
    assert updates["purefiction_preset_team1"] == "黄泉队"
    assert "forgottenhall_preset_team2" not in updates
    assert updates["challenge_preset_sync_timestamp"] == 1700000000


def test_scan_in_game_preset_teams_sweeps_multiple_pages_without_activating(monkeypatch):
    teams_db = {
        "01": ("黄泉队", [("黄泉", "虚无"), ("椒丘", "虚无")]),
        "02": ("流萤队", [("流萤", "毁灭"), ("阮·梅", "同谐")]),
        "03": ("空队伍", []),
        "08": ("大黑塔队", [("大黑塔", "智识"), ("佩拉", "虚无")]),
    }

    class FakeAuto:
        def __init__(self):
            self.page = 0
            self.selected = "02"
            self.positions = {}
            self.ocr_result = []
            self.clicked_activate = False

        def take_screenshot(self, crop=None):
            if crop == mod.TEAM_TABS:
                labels = ("01", "02", "03") if self.page == 0 else ("02", "03", "08")
                frame = Image.new("RGB", (930, 88))
                self.ocr_result = []
                self.positions = {}
                for idx, label in enumerate(labels):
                    center = 90 + idx * 140
                    if label == self.selected:
                        ImageDraw.Draw(frame).rectangle((center - 45, 76, center + 45, 78), fill="white")
                    box = ((center - 20, 14), (center + 20, 14), (center + 20, 49), (center - 20, 49))
                    self.ocr_result.append((box, (label, 0.99)))
                    self.positions[self.calculate_text_position(box, False)] = label
                return frame, (0, 0, 930, 88), 1
            name, members = teams_db[self.selected]
            if crop == mod.TEAM_NAME_TOP_LEFT:
                self.ocr_result = [(_box(60, 15), ("编队", 0.99)), (_box(120, 58), (name, 0.98))]
            elif crop == mod.TEAM_NAME_BOTTOM_LEFT:
                self.ocr_result = []
            elif crop == mod.ROSTER_SCAN:
                self.ocr_result = []
                for idx, (char_name, path) in enumerate(members):
                    x = 250 + idx * 420
                    self.ocr_result.append((_box(x, 35), (char_name, 0.99)))
                    self.ocr_result.append((_box(x, 90), (path, 0.99)))
            return Image.new("RGB", (100, 100)), (0, 0, 100, 100), 1

        def perform_ocr(self, *, raise_on_error=False):
            pass

        def calculate_text_position(self, box, relative=False):
            return box[0], box[2]

        def click_element_with_pos(self, pos):
            if pos in self.positions:
                self.selected = self.positions[pos]
            return True

        def find_element(self, target, *args, **kwargs):
            return True

    fake_auto = FakeAuto()
    fake_screen = Mock()
    fake_cfg = Mock()
    fake_cfg.get_value.side_effect = lambda key, default=None: True if key == "challenge_preset_auto_sync_enable" else default
    mod, _, _, _, _ = _load_preset_sync(auto_mock=fake_auto, screen_mock=fake_screen, cfg_mock=fake_cfg)

    def fake_drag(auto_obj, start, end, *, crop, **kwargs):
        auto_obj.page = 1 if start[0] > end[0] else 0
        return True

    monkeypatch.setattr(mod, "drag_list", fake_drag)
    monkeypatch.setattr(mod, "time", SimpleNamespace(sleep=Mock(), monotonic=lambda: 0.0, time=lambda: 1700000123))
    monkeypatch.setitem(mod._choose_tab.__globals__, "time", SimpleNamespace(sleep=Mock(), monotonic=lambda: 0.0))

    assert mod.auto_sync_on_game_entry() is True
    fake_screen.change_to.assert_any_call("configure_team")
    fake_screen.change_to.assert_any_call("main", max_recursion=1)
    fake_cfg.set_values.assert_called_once()
    saved = fake_cfg.set_values.call_args.args[0]
    assert [entry["name"] for entry in saved["challenge_preset_teams"]] == ["黄泉队", "流萤队", "大黑塔队"]
    assert saved["challenge_preset_teams"][0]["members"] == [["Acheron", -1], ["Jiaoqiu", 0]]
    assert saved["challenge_preset_teams"][2]["members"] == [["TheHerta", -1], ["Pela", 0]]
    assert saved["challenge_preset_sync_timestamp"] == 1700000123


def test_merge_synced_presets_inherits_blank_slot_techniques_when_characters_identified():
    existing = [
        {"name": "队伍1", "members": [["", 1], ["", -1]]},
        {"slot": 2, "name": "队伍2", "members": [["Acheron", -1], ["", 2], ["", 0], ["", 1]]},
    ]
    scanned = [
        {"slot": 1, "name": "队伍1", "members": ["Acheron", "Pela"]},
        {"slot": 2, "name": "队伍2", "members": ["Acheron", "Jiaoqiu", "Pela", "Aventurine"]},
    ]
    merged, renamed = merge_synced_presets(existing, scanned)
    assert renamed == {}
    assert merged == [
        {"slot": 1, "name": "队伍1", "members": [["Acheron", 1], ["Pela", -1]]},
        {"slot": 2, "name": "队伍2", "members": [["Acheron", -1], ["Jiaoqiu", 2], ["Pela", 0], ["Aventurine", 1]]},
    ]


def test_merge_synced_presets_incomplete_preserves_unscanned_entries():
    existing = [
        {"slot": 1, "name": "队伍1", "members": [["Acheron", -1], ["Pela", 1]]},
        {"slot": 2, "name": "流萤队", "members": [["Firefly", -1], ["RuanMei", 1]]},
        {"name": "手动编队", "members": [["", 1], ["", -1]]},
    ]
    scanned = [
        {"slot": 1, "name": "黄泉队", "members": ["Acheron", "Jiaoqiu"]},
    ]
    merged, renamed = merge_synced_presets(existing, scanned, complete=False)
    assert renamed == {"队伍1": "黄泉队"}
    assert [entry["name"] for entry in merged] == ["黄泉队", "流萤队", "手动编队"]
    assert merged[0]["members"] == [["Acheron", -1], ["Jiaoqiu", 0]]
    assert merged[1] == {"slot": 2, "name": "流萤队", "members": [["Firefly", -1], ["RuanMei", 1]]}
    assert merged[2] == {"name": "手动编队", "members": [["", 1], ["", -1]]}


def test_raw_character_names_ignores_ui_language_for_ocr_resolution():
    from module.localization import (
        get_current_language,
        get_raw_character_names,
        load_language,
    )

    previous = get_current_language()
    try:
        load_language("en_US")
        raw = get_raw_character_names()
        assert raw["Acheron"] == "黄泉"
        assert raw["Pela"] == "佩拉"

        mod, _, _, _, _ = _load_preset_sync(char_names=raw)
        roster_ocr = [
            (_box(250, 40), ("黄泉", 0.99)),
            (_box(250, 95), ("虚无", 0.98)),
            (_box(660, 40), ("佩拉", 0.99)),
            (_box(660, 95), ("虚无", 0.98)),
        ]
        assert mod.parse_roster_members(roster_ocr) == ["Acheron", "Pela"]
    finally:
        load_language(previous)


def test_auto_sync_is_disabled_by_default(monkeypatch):
    fake_cfg = Mock()
    fake_cfg.get_value.side_effect = lambda key, default=None: default
    mod, _, _, _, _ = _load_preset_sync(cfg_mock=fake_cfg)
    scan_mock = Mock()
    monkeypatch.setattr(mod, "scan_in_game_preset_teams", scan_mock)

    assert mod.auto_sync_on_game_entry() is False
    scan_mock.assert_not_called()

    example_yaml = (Path(__file__).parents[2] / "assets/config/config.example.yaml").read_text(encoding="utf-8")
    assert "challenge_preset_auto_sync_enable: false" in example_yaml


def test_incomplete_scan_preserves_existing_presets_and_reports_failure(monkeypatch):
    existing = [
        {"slot": 1, "name": "队伍1", "members": [["Acheron", -1], ["Jiaoqiu", 1]]},
        {"slot": 2, "name": "流萤队", "members": [["Firefly", -1], ["RuanMei", 1]]},
    ]

    class TimeoutOnSecondTabAuto:
        def __init__(self):
            self.selected = "01"
            self.positions = {}
            self.ocr_result = []

        def take_screenshot(self, crop=None):
            if crop == mod.TEAM_TABS:
                frame = Image.new("RGB", (930, 88))
                self.ocr_result = []
                self.positions = {}
                for idx, label in enumerate(("01", "02")):
                    center = 90 + idx * 140
                    if label == self.selected:
                        ImageDraw.Draw(frame).rectangle((center - 45, 76, center + 45, 78), fill="white")
                    box = ((center - 20, 14), (center + 20, 14), (center + 20, 49), (center - 20, 49))
                    self.ocr_result.append((box, (label, 0.99)))
                    self.positions[self.calculate_text_position(box, False)] = label
                return frame, (0, 0, 930, 88), 1
            if crop == mod.TEAM_NAME_TOP_LEFT:
                self.ocr_result = [(_box(60, 15), ("编队", 0.99)), (_box(120, 58), ("黄泉队", 0.98))]
            elif crop == mod.ROSTER_SCAN:
                self.ocr_result = [
                    (_box(250, 35), ("黄泉", 0.99)),
                    (_box(250, 90), ("虚无", 0.99)),
                ]
            else:
                self.ocr_result = []
            return Image.new("RGB", (100, 100)), (0, 0, 100, 100), 1

        def perform_ocr(self, *, raise_on_error=False):
            pass

        def calculate_text_position(self, box, relative=False):
            return box[0], box[2]

        def click_element_with_pos(self, pos):
            return True

        def find_element(self, target, *args, **kwargs):
            return True

    fake_auto = TimeoutOnSecondTabAuto()
    fake_screen = Mock()
    saved_state = {
        "challenge_preset_auto_sync_enable": True,
        "challenge_preset_teams": existing,
        "challenge_preset_sync_timestamp": 1600000000,
    }
    fake_cfg = Mock()
    fake_cfg.get_value.side_effect = lambda key, default=None: saved_state.get(key, default)
    mod, _, _, _, _ = _load_preset_sync(auto_mock=fake_auto, screen_mock=fake_screen, cfg_mock=fake_cfg)

    # 切到 02 号页签失败，导致扫描不完整
    monkeypatch.setattr(mod, "_choose_tab", Mock(return_value=False))
    monkeypatch.setattr(mod, "drag_list", Mock(return_value=True))
    monkeypatch.setattr(mod, "time", SimpleNamespace(sleep=Mock(), monotonic=lambda: 0.0, time=lambda: 1700000999))

    assert mod.sync_preset_teams(allow_skip_on_error=True) is False
    fake_cfg.set_values.assert_called_once()
    updates = fake_cfg.set_values.call_args.args[0]
    assert [entry["name"] for entry in updates["challenge_preset_teams"]] == ["黄泉队", "流萤队"]
    assert updates["challenge_preset_teams"][1] == existing[1]
    assert "challenge_preset_sync_timestamp" not in updates


def test_auto_sync_restores_main_when_enter_configure_team_fails_and_escalates_recovery_error():
    from tasks.base.task_steps import GameRecoveryError

    # 情况 1：进入编队页半路失败，但 restore_main 成功退回主界面 -> 安全跳过并返回 False
    fake_screen = Mock()
    fake_screen.change_to.side_effect = [RuntimeError("导航停在菜单"), None]
    fake_cfg = Mock()
    fake_cfg.get_value.side_effect = lambda key, default=None: (
        True if key == "challenge_preset_auto_sync_enable" else default
    )
    mod, _, _, _, _ = _load_preset_sync(screen_mock=fake_screen, cfg_mock=fake_cfg)
    assert mod.auto_sync_on_game_entry() is False
    fake_screen.change_to.assert_any_call("configure_team")
    fake_screen.change_to.assert_any_call("main", max_recursion=1)

    # 情况 2：进入编队页失败且无法退回主界面 -> 抛出 GameRecoveryError，不允许静默吞掉
    fake_screen_stuck = Mock()
    fake_screen_stuck.change_to.side_effect = [RuntimeError("导航卡死"), RuntimeError("无法返回主界面")]
    mod2, _, _, _, _ = _load_preset_sync(screen_mock=fake_screen_stuck, cfg_mock=fake_cfg)
    with pytest.raises(GameRecoveryError, match="无法返回主界面"):
        mod2.auto_sync_on_game_entry()


def test_unconfirmed_team_name_marks_scan_incomplete_without_false_rename(monkeypatch):
    existing = [
        {"slot": 1, "name": "黄泉队", "members": [["Acheron", -1], ["Jiaoqiu", 1]]},
        {"slot": 2, "name": "流萤队", "members": [["Firefly", -1], ["RuanMei", 1]]},
    ]

    class MissingNameOnFirstTabAuto:
        def __init__(self):
            self.selected = "01"
            self.positions = {}
            self.ocr_result = []

        def take_screenshot(self, crop=None):
            if crop == mod.TEAM_TABS:
                frame = Image.new("RGB", (930, 88))
                self.ocr_result = []
                self.positions = {}
                for idx, label in enumerate(("01", "02")):
                    center = 90 + idx * 140
                    if label == self.selected:
                        ImageDraw.Draw(frame).rectangle((center - 45, 76, center + 45, 78), fill="white")
                    box = ((center - 20, 14), (center + 20, 14), (center + 20, 49), (center - 20, 49))
                    self.ocr_result.append((box, (label, 0.99)))
                    self.positions[self.calculate_text_position(box, False)] = label
                return frame, (0, 0, 930, 88), 1
            if self.selected == "01":
                if crop == mod.ROSTER_SCAN:
                    self.ocr_result = [
                        (_box(250, 35), ("黄泉", 0.99)),
                        (_box(250, 90), ("虚无", 0.99)),
                    ]
                else:
                    # 左上角与左下角均临时未读出队名
                    self.ocr_result = [(_box(60, 15), ("编队", 0.99))]
            else:
                if crop == mod.ROSTER_SCAN:
                    self.ocr_result = [
                        (_box(250, 35), ("流萤", 0.99)),
                        (_box(250, 90), ("毁灭", 0.99)),
                    ]
                elif crop == mod.TEAM_NAME_TOP_LEFT:
                    self.ocr_result = [(_box(60, 15), ("编队", 0.99)), (_box(120, 58), ("流萤队", 0.98))]
                else:
                    self.ocr_result = []
            return Image.new("RGB", (100, 100)), (0, 0, 100, 100), 1

        def perform_ocr(self, *, raise_on_error=False):
            pass

        def calculate_text_position(self, box, relative=False):
            return box[0], box[2]

        def click_element_with_pos(self, pos):
            if pos in self.positions:
                self.selected = self.positions[pos]
            return True

        def find_element(self, target, *args, **kwargs):
            return True

    fake_auto = MissingNameOnFirstTabAuto()
    fake_screen = Mock()
    saved_state = {
        "challenge_preset_auto_sync_enable": True,
        "challenge_preset_teams": existing,
        "forgottenhall_preset_team1": "黄泉队",
        "challenge_preset_sync_timestamp": 1600000000,
    }
    fake_cfg = Mock()
    fake_cfg.get_value.side_effect = lambda key, default=None: saved_state.get(key, default)
    mod, _, _, _, _ = _load_preset_sync(auto_mock=fake_auto, screen_mock=fake_screen, cfg_mock=fake_cfg)
    monkeypatch.setattr(mod, "drag_list", Mock(return_value=True))
    monkeypatch.setattr(mod, "time", SimpleNamespace(sleep=Mock(), monotonic=lambda: 0.0, time=lambda: 1700000999))
    monkeypatch.setitem(mod._choose_tab.__globals__, "time", SimpleNamespace(sleep=Mock(), monotonic=lambda: 0.0))

    assert mod.sync_preset_teams(allow_skip_on_error=True) is False
    fake_cfg.set_values.assert_called_once()
    updates = fake_cfg.set_values.call_args.args[0]
    names = [entry["name"] for entry in updates["challenge_preset_teams"]]
    assert "黄泉队" in names
    assert "队伍1" not in names
    assert "forgottenhall_preset_team1" not in updates
    assert "challenge_preset_sync_timestamp" not in updates

    # 直接调用 merge_synced_presets 且 name_confirmed=False 时，也不会把原自定义名改写成「队伍1」
    merged, renamed = merge_synced_presets(
        existing,
        [{"slot": 1, "name": "队伍1", "name_confirmed": False, "members": ["Acheron", "Jiaoqiu"]}],
        complete=False,
    )
    assert renamed == {}
    assert merged[0]["name"] == "黄泉队"


def test_custom_trailblazer_name_resolves_and_preserves_techniques():
    mod, _, _, _, names = _load_preset_sync()
    roster_ocr = [
        (_box(250, 40), ("星宝", 0.99)),
        (_box(250, 95), ("记忆", 0.99)),
        (_box(660, 40), ("黄泉", 0.99)),
        (_box(660, 95), ("虚无", 0.99)),
    ]
    # 已配置自定义开拓者名时，结合命途与偏好性别直接映射为规范 ID
    assert mod.parse_roster_members(
        roster_ocr, character_names=names, trailblazer_name="星宝", prefer_caelum=False,
    ) == ["StelleRemembrance", "Acheron"]
    assert mod.parse_roster_members(
        roster_ocr, character_names=names, trailblazer_name="星宝", prefer_caelum=True,
    ) == ["CaelumRemembrance", "Acheron"]

    # 未配置自定义开拓者名、但旧预设库来自“导入现有配队”（含 Stelle/Caelum ID）时，
    # 首次同步扫出自定义昵称仍保留该号位秘技次数和开怪标记，且不会误继承给其他已知角色。
    existing = [
        {"name": "队伍1", "members": [["Acheron", -1], ["StelleRemembrance", 1]]},
        {"name": "队伍2", "members": [["CaelumImaginary", -1], ["Pela", 1]]},
        {"name": "队伍3", "members": [["StelleFuturePath", -1], ["Pela", 0]]},
    ]
    scanned = [
        {"slot": 1, "name": "队伍1", "members": ["Acheron", "未登记昵称"]},
        {"slot": 2, "name": "队伍2", "members": ["Bronya", "Pela"]},
        {"slot": 3, "name": "队伍3", "members": ["未登记昵称", "Pela"]},
    ]
    merged, _ = merge_synced_presets(existing, scanned, known_character_ids=set(names.keys()))
    assert merged[0]["members"] == [["Acheron", -1], ["未登记昵称", 1]]
    assert merged[1]["members"] == [["Bronya", 0], ["Pela", 1]]
    assert merged[2]["members"] == [["未登记昵称", -1], ["Pela", 0]]


def test_auto_sync_skips_gracefully_on_non_fatal_error(monkeypatch):
    fake_cfg = Mock()
    fake_cfg.get_value.side_effect = lambda key, default=None: True if key == "challenge_preset_auto_sync_enable" else default
    mod, _, _, _, _ = _load_preset_sync(cfg_mock=fake_cfg)
    monkeypatch.setattr(mod, "scan_in_game_preset_teams", Mock(side_effect=RuntimeError("临时 OCR 波动")))
    assert mod.auto_sync_on_game_entry() is False
    fake_cfg.set_values.assert_not_called()


def test_run_page_challenge_runs_only_enabled_modes_and_warns_when_none(monkeypatch):
    from contextlib import nullcontext
    from tasks import page_actions
    import tasks.challenge as challenge_pkg
    import tasks.base.task_steps as task_steps
    import module.logger as logger_mod

    called = []
    warn_mock = Mock()
    monkeypatch.setattr(challenge_pkg, "start", lambda mode: called.append(mode))
    monkeypatch.setattr(page_actions, "observe_step", lambda _step, fn: fn)
    monkeypatch.setattr(task_steps, "run_steps", lambda steps: [fn() for _, fn in steps] and True)
    monkeypatch.setattr(logger_mod.log, "warning", warn_mock)

    cfg = Mock()
    cfg.standalone_switches.return_value = nullcontext()
    # 仅启用混沌回忆与末日幻影 -> 按固定顺序只跑这俩
    state = {"forgottenhall_enable": True, "purefiction_enable": False, "apocalyptic_enable": True}
    cfg.get_value.side_effect = lambda key, default=False: state.get(key, default)
    assert page_actions.run_page("challenge", cfg, touch=False) is True
    assert called == ["memoryofchaos", "apocalyptic"]

    # 三个都启用 -> 按固定顺序依次运行
    called.clear()
    state = {"forgottenhall_enable": True, "purefiction_enable": True, "apocalyptic_enable": True}
    assert page_actions.run_page("challenge", cfg, touch=False) is True
    assert called == ["memoryofchaos", "purefiction", "apocalyptic"]

    # 三个都未启用 -> 提示至少启用一个模式，不执行任何挑战
    called.clear()
    warn_mock.reset_mock()
    state = {"forgottenhall_enable": False, "purefiction_enable": False, "apocalyptic_enable": False}
    assert page_actions.run_page("challenge", cfg, touch=False) is False
    assert called == []
    warn_mock.assert_called_once()
    assert "至少启用" in warn_mock.call_args.args[0]


def test_run_page_challenge_propagates_soft_failure_and_recovers_before_next_mode(monkeypatch):
    from contextlib import nullcontext
    from tasks import page_actions
    import tasks.challenge as challenge_pkg
    import tasks.base.task_steps as task_steps

    events = []
    def fake_start(mode):
        events.append(("start", mode))
        return mode != "memoryofchaos"  # 混沌回忆软失败，末日幻影成功

    fake_screen = Mock()
    fake_screen.change_to.side_effect = lambda target, **kw: events.append(("recover", target))
    monkeypatch.setattr(challenge_pkg, "start", fake_start)
    monkeypatch.setattr(page_actions, "observe_step", lambda _step, fn: fn)
    monkeypatch.setattr(task_steps, "screen", fake_screen)

    cfg = Mock()
    cfg.standalone_switches.return_value = nullcontext()
    state = {"forgottenhall_enable": True, "purefiction_enable": False, "apocalyptic_enable": True}
    cfg.get_value.side_effect = lambda key, default=False: state.get(key, default)

    assert page_actions.run_page("challenge", cfg, touch=False) is False
    assert events == [
        ("start", "memoryofchaos"),
        ("recover", "main"),
        ("start", "apocalyptic"),
    ]


def test_failed_tab_switch_resets_selected_and_reselects_next_tab(monkeypatch):
    """初始高亮在 02，切 01 发出点击后画面已切到 01 但超时失败；扫 02 时必须重新切回 02，不可把 01 错写为 slot 2。"""
    teams_db = {
        "01": ("黄泉队", [("黄泉", "虚无"), ("椒丘", "虚无")]),
        "02": ("流萤队", [("流萤", "毁灭"), ("阮·梅", "同谐")]),
    }

    class DelayedSwitchAuto:
        def __init__(self):
            self.selected = "02"
            self.positions = {}
            self.ocr_result = []

        def take_screenshot(self, crop=None):
            if crop == mod.TEAM_TABS:
                frame = Image.new("RGB", (930, 88))
                self.ocr_result = []
                self.positions = {}
                for idx, label in enumerate(("01", "02")):
                    center = 90 + idx * 140
                    if label == self.selected:
                        ImageDraw.Draw(frame).rectangle((center - 45, 76, center + 45, 78), fill="white")
                    box = ((center - 20, 14), (center + 20, 14), (center + 20, 49), (center - 20, 49))
                    self.ocr_result.append((box, (label, 0.99)))
                    self.positions[self.calculate_text_position(box, False)] = label
                return frame, (0, 0, 930, 88), 1
            name, members = teams_db[self.selected]
            if crop == mod.TEAM_NAME_TOP_LEFT:
                self.ocr_result = [(_box(60, 15), ("编队", 0.99)), (_box(120, 58), (name, 0.98))]
            elif crop == mod.ROSTER_SCAN:
                self.ocr_result = []
                for idx, (char_name, path) in enumerate(members):
                    x = 250 + idx * 420
                    self.ocr_result.append((_box(x, 35), (char_name, 0.99)))
                    self.ocr_result.append((_box(x, 90), (path, 0.99)))
            else:
                self.ocr_result = []
            return Image.new("RGB", (100, 100)), (0, 0, 100, 100), 1

        def perform_ocr(self, *, raise_on_error=False):
            pass

        def calculate_text_position(self, box, relative=False):
            return box[0], box[2]

        def click_element_with_pos(self, pos):
            return True

        def find_element(self, target, *args, **kwargs):
            return True

    fake_auto = DelayedSwitchAuto()
    fake_screen = Mock()
    fake_cfg = Mock()
    fake_cfg.get_value.side_effect = lambda key, default=None: default
    mod, _, _, _, _ = _load_preset_sync(auto_mock=fake_auto, screen_mock=fake_screen, cfg_mock=fake_cfg)

    choose_calls = []

    def fake_choose_tab(auto_obj, label, tabs, selected, deadline, crop):
        choose_calls.append((label, selected))
        if label == "01":
            # 模拟点击已触发游戏切到 01，但确认等待超时返回 False
            auto_obj.selected = "01"
            return False
        auto_obj.selected = label
        return True

    monkeypatch.setattr(mod, "_choose_tab", fake_choose_tab)
    monkeypatch.setattr(mod, "drag_list", Mock(return_value=True))
    monkeypatch.setattr(mod, "time", SimpleNamespace(sleep=Mock(), monotonic=lambda: 0.0, time=lambda: 1700001000))

    result = mod.scan_in_game_preset_teams()
    assert result.complete is False
    # 扫 02 时 selected 已被重置为 None，因此一定会再次调用 _choose_tab 切回 02
    assert choose_calls == [("01", "02"), ("02", None)]
    assert len(result.teams) == 1
    assert result.teams[0]["slot"] == 2
    assert result.teams[0]["name"] == "流萤队"
    assert result.teams[0]["members"] == ["Firefly", "RuanMei"]


def test_incomplete_merge_clears_stale_slot_on_preserved_entries():
    existing = [
        {"slot": 1, "name": "黄泉队", "members": [["Acheron", -1], ["Jiaoqiu", 1]]},
        {"slot": 2, "name": "流萤队", "members": [["Firefly", -1], ["RuanMei", 2]]},
    ]
    # 不完整扫描只确认了 slot 2 现在是黄泉队，未扫到流萤队
    scanned = [
        {"slot": 2, "name": "黄泉队", "members": ["Acheron", "Jiaoqiu"]},
    ]
    merged, renamed = merge_synced_presets(existing, scanned, complete=False)
    assert renamed == {}
    assert merged == [
        {"slot": 2, "name": "黄泉队", "members": [["Acheron", -1], ["Jiaoqiu", 1]]},
        {"name": "流萤队", "members": [["Firefly", -1], ["RuanMei", 2]]},
    ]


def test_character_resolution_does_not_fuzzy_swallow_short_names_or_chinese_prefix():
    mod, _, _, _, names = _load_preset_sync()
    extended_names = {**names, "Tingyun": "停云"}

    # 3 字自定义昵称 / 未收录新角色不会被误吞为 2 字老角色
    assert mod.resolve_character_identifier("流萤厨", "同谐", extended_names) == "流萤厨"
    assert mod.resolve_character_identifier("黄泉厨", "记忆", extended_names) == "黄泉厨"
    assert mod.resolve_character_identifier("大佩拉", "虚无", extended_names) == "大佩拉"
    assert mod.resolve_character_identifier("小停云", "同谐", extended_names) == "小停云"
    # 4 字昵称不会被跨长度误吞为 3 字角色
    assert mod.resolve_character_identifier("大黑塔厨", "智识", extended_names) == "大黑塔厨"
    # 等长 >= 4 字形近 OCR 错别字仍可容错
    assert mod.resolve_character_identifier("布洛妮亚", "同谐", extended_names) == "Bronya"
    # 图标被误读成非汉字前缀字符时仍能识别
    assert mod.resolve_character_identifier("o黄泉", "虚无", extended_names) == "Acheron"
    assert mod.resolve_character_identifier("1佩拉", "虚无", extended_names) == "Pela"


def test_sync_preset_teams_rejects_duplicate_character_within_team(monkeypatch):
    from tasks.challenge.presets import validate_preset_library

    existing = [
        {"slot": 1, "name": "黄泉队", "members": [["Acheron", -1], ["Jiaoqiu", 1]]},
        {"slot": 2, "name": "流萤队", "members": [["Firefly", -1], ["RuanMei", 1]]},
    ]
    saved_state = {
        "challenge_preset_teams": existing,
        "challenge_preset_sync_timestamp": 1600000000,
    }
    fake_cfg = Mock()
    fake_cfg.get_value.side_effect = lambda key, default=None: saved_state.get(key, default)
    mod, _, _, _, _ = _load_preset_sync(cfg_mock=fake_cfg)

    # 情况 1：唯一扫描到的队伍含重复角色 -> 不写回，保留原配置，返回 False
    monkeypatch.setattr(
        mod,
        "scan_in_game_preset_teams",
        Mock(return_value=mod.PresetScanResult(
            teams=[{"slot": 2, "name": "流萤队", "name_confirmed": True, "members": ["Firefly", "Firefly"]}],
            complete=True,
        )),
    )
    assert mod.sync_preset_teams() is False
    fake_cfg.set_values.assert_not_called()

    # 情况 2：部分队伍合法、另一队伍含重复角色 -> 跳过非法队伍、降级不完整写回，确保写回结果可通过库校验
    monkeypatch.setattr(
        mod,
        "scan_in_game_preset_teams",
        Mock(return_value=mod.PresetScanResult(
            teams=[
                {"slot": 1, "name": "黄泉队", "name_confirmed": True, "members": ["Acheron", "Jiaoqiu"]},
                {"slot": 2, "name": "流萤队", "name_confirmed": True, "members": ["Firefly", "Firefly"]},
            ],
            complete=True,
        )),
    )
    assert mod.sync_preset_teams() is False
    fake_cfg.set_values.assert_called_once()
    updates = fake_cfg.set_values.call_args.args[0]
    assert validate_preset_library(updates["challenge_preset_teams"]) is None
    assert "challenge_preset_sync_timestamp" not in updates
    by_name = {entry["name"]: entry for entry in updates["challenge_preset_teams"]}
    assert by_name["流萤队"]["members"] == [["Firefly", -1], ["RuanMei", 1]]


def test_scan_skips_team_with_duplicate_characters_and_marks_incomplete(monkeypatch):
    class DuplicateMemberAuto:
        def __init__(self):
            self.selected = "01"
            self.positions = {}
            self.ocr_result = []

        def take_screenshot(self, crop=None):
            if crop == mod.TEAM_TABS:
                frame = Image.new("RGB", (930, 88))
                self.ocr_result = []
                self.positions = {}
                center = 90
                ImageDraw.Draw(frame).rectangle((center - 45, 76, center + 45, 78), fill="white")
                box = ((center - 20, 14), (center + 20, 14), (center + 20, 49), (center - 20, 49))
                self.ocr_result.append((box, ("01", 0.99)))
                self.positions[self.calculate_text_position(box, False)] = "01"
                return frame, (0, 0, 930, 88), 1
            if crop == mod.TEAM_NAME_TOP_LEFT:
                self.ocr_result = [(_box(60, 15), ("编队", 0.99)), (_box(120, 58), ("异常流萤队", 0.98))]
            elif crop == mod.ROSTER_SCAN:
                self.ocr_result = [
                    (_box(250, 35), ("流萤", 0.99)),
                    (_box(250, 90), ("毁灭", 0.99)),
                    (_box(660, 35), ("流萤", 0.99)),
                    (_box(660, 90), ("毁灭", 0.99)),
                ]
            else:
                self.ocr_result = []
            return Image.new("RGB", (100, 100)), (0, 0, 100, 100), 1

        def perform_ocr(self, *, raise_on_error=False):
            pass

        def calculate_text_position(self, box, relative=False):
            return box[0], box[2]

        def click_element_with_pos(self, pos):
            return True

        def find_element(self, target, *args, **kwargs):
            return True

    fake_auto = DuplicateMemberAuto()
    fake_screen = Mock()
    fake_cfg = Mock()
    fake_cfg.get_value.side_effect = lambda key, default=None: default
    mod, _, _, _, _ = _load_preset_sync(auto_mock=fake_auto, screen_mock=fake_screen, cfg_mock=fake_cfg)
    monkeypatch.setattr(mod, "drag_list", Mock(return_value=True))
    monkeypatch.setattr(mod, "time", SimpleNamespace(sleep=Mock(), monotonic=lambda: 0.0, time=lambda: 1700001000))

    result = mod.scan_in_game_preset_teams()
    assert result.teams == []
    assert result.complete is False
    assert any("重复角色" in issue for issue in result.issues)


def test_merge_synced_presets_handles_chained_rename_swapped_names_and_swapped_slots():
    # 1) 链式改名（复用旧队名）：slot 2 改「击破队」，slot 1 改「流萤队」
    existing = [
        {"slot": 1, "name": "黄泉队", "members": [["Acheron", -1], ["Jiaoqiu", 1]]},
        {"slot": 2, "name": "流萤队", "members": [["Firefly", -1], ["RuanMei", 2]]},
    ]
    scanned_chain = [
        {"slot": 1, "name": "流萤队", "members": ["Acheron", "Jiaoqiu"]},
        {"slot": 2, "name": "击破队", "members": ["Firefly", "RuanMei"]},
    ]
    merged, renamed = merge_synced_presets(existing, scanned_chain)
    assert renamed == {"黄泉队": "流萤队", "流萤队": "击破队"}
    assert merged == [
        {"slot": 1, "name": "流萤队", "members": [["Acheron", -1], ["Jiaoqiu", 1]]},
        {"slot": 2, "name": "击破队", "members": [["Firefly", -1], ["RuanMei", 2]]},
    ]

    cfg = Mock()
    values = {
        "challenge_preset_teams": existing,
        "forgottenhall_preset_team1": "黄泉队",
        "forgottenhall_preset_team2": "流萤队",
    }
    cfg.get_value.side_effect = lambda key, default=None: values.get(key, default)
    updates, _ = build_synced_config_updates(cfg, scanned_chain, timestamp=1700000500)
    assert updates["forgottenhall_preset_team1"] == "流萤队"
    assert updates["forgottenhall_preset_team2"] == "击破队"

    # 2) 两队互换队名（即便两队共享一名辅助角色，也能按槽位+更高重合度精确匹配）
    existing_shared = [
        {"slot": 1, "name": "黄泉队", "members": [["Acheron", -1], ["Jiaoqiu", 1], ["Pela", 1]]},
        {"slot": 2, "name": "流萤队", "members": [["Firefly", -1], ["RuanMei", 2], ["Pela", 0]]},
    ]
    scanned_swap_names = [
        {"slot": 1, "name": "流萤队", "members": ["Acheron", "Jiaoqiu", "Pela"]},
        {"slot": 2, "name": "黄泉队", "members": ["Firefly", "RuanMei", "Pela"]},
    ]
    merged_swap, renamed_swap = merge_synced_presets(existing_shared, scanned_swap_names)
    assert renamed_swap == {"黄泉队": "流萤队", "流萤队": "黄泉队"}
    assert merged_swap == [
        {"slot": 1, "name": "流萤队", "members": [["Acheron", -1], ["Jiaoqiu", 1], ["Pela", 1]]},
        {"slot": 2, "name": "黄泉队", "members": [["Firefly", -1], ["RuanMei", 2], ["Pela", 0]]},
    ]
    cfg_swap = Mock()
    values_swap = {
        "challenge_preset_teams": existing_shared,
        "purefiction_preset_team1": "黄泉队",
        "purefiction_preset_team2": "流萤队",
    }
    cfg_swap.get_value.side_effect = lambda key, default=None: values_swap.get(key, default)
    updates_swap, _ = build_synced_config_updates(cfg_swap, scanned_swap_names, timestamp=1700000600)
    assert updates_swap["purefiction_preset_team1"] == "流萤队"
    assert updates_swap["purefiction_preset_team2"] == "黄泉队"

    # 3) 两队整队互换槽位（队名与成员一起移动）：保留秘技且不产生虚假改名
    scanned_swap_slots = [
        {"slot": 1, "name": "流萤队", "members": ["Firefly", "RuanMei", "Pela"]},
        {"slot": 2, "name": "黄泉队", "members": ["Acheron", "Jiaoqiu", "Pela"]},
    ]
    merged_moved, renamed_moved = merge_synced_presets(existing_shared, scanned_swap_slots)
    assert renamed_moved == {}
    assert merged_moved == [
        {"slot": 1, "name": "流萤队", "members": [["Firefly", -1], ["RuanMei", 2], ["Pela", 0]]},
        {"slot": 2, "name": "黄泉队", "members": [["Acheron", -1], ["Jiaoqiu", 1], ["Pela", 1]]},
    ]


@pytest.mark.parametrize("exc_cls", [KeyboardInterrupt])
def test_scan_skips_restore_main_on_base_exception_interrupt(exc_cls, monkeypatch):
    from utils.pause import RunStopRequested

    for interrupt in (exc_cls, RunStopRequested):
        fake_screen = Mock()
        fake_screen.change_to.side_effect = [interrupt()]
        fake_cfg = Mock()
        fake_cfg.get_value.side_effect = lambda key, default=None: default
        mod, _, _, _, _ = _load_preset_sync(screen_mock=fake_screen, cfg_mock=fake_cfg)
        with pytest.raises(interrupt):
            mod.scan_in_game_preset_teams()
        # 仅尝试进入 configure_team，中断后不得再调用 restore_main("main")
        assert fake_screen.change_to.call_count == 1
        fake_screen.change_to.assert_called_once_with("configure_team")

    # 若在普通异常进入 finally 时恰好收到停止指令，pause_ctl.check_stop() 也会阻止再调用 restore_main
    fake_screen = Mock()
    fake_screen.change_to.side_effect = [RuntimeError("导航失败")]
    fake_cfg = Mock()
    fake_cfg.get_value.side_effect = lambda key, default=None: default
    mod, _, _, _, _ = _load_preset_sync(screen_mock=fake_screen, cfg_mock=fake_cfg)
    monkeypatch.setattr(mod.pause_ctl, "check_stop", Mock(side_effect=RunStopRequested()))
    with pytest.raises(RunStopRequested):
        mod.scan_in_game_preset_teams()
    assert fake_screen.change_to.call_count == 1
    fake_screen.change_to.assert_called_once_with("configure_team")


def test_ocr_error_and_normalized_name_collision_enter_incomplete_flow(monkeypatch):
    existing = [
        {"slot": 1, "name": "黄泉队", "members": [["Acheron", -1], ["Jiaoqiu", 1]]},
        {"slot": 2, "name": "旧二队", "members": [["Firefly", -1], ["RuanMei", 2]]},
    ]

    class OcrErrorOnSlot1Auto:
        def __init__(self):
            self.selected = "01"
            self.positions = {}
            self.ocr_result = []
            self._fail_roster = False

        def take_screenshot(self, crop=None):
            self._fail_roster = False
            if crop == mod.TEAM_TABS:
                frame = Image.new("RGB", (930, 88))
                self.ocr_result = []
                self.positions = {}
                for idx, label in enumerate(("01", "02")):
                    center = 90 + idx * 140
                    if label == self.selected:
                        ImageDraw.Draw(frame).rectangle((center - 45, 76, center + 45, 78), fill="white")
                    box = ((center - 20, 14), (center + 20, 14), (center + 20, 49), (center - 20, 49))
                    self.ocr_result.append((box, (label, 0.99)))
                    self.positions[self.calculate_text_position(box, False)] = label
                return frame, (0, 0, 930, 88), 1
            if crop == mod.ROSTER_SCAN and self.selected == "01":
                self._fail_roster = True
                self.ocr_result = []
            elif crop == mod.ROSTER_SCAN and self.selected == "02":
                self.ocr_result = [
                    (_box(250, 35), ("流萤", 0.99)),
                    (_box(250, 90), ("毁灭", 0.99)),
                    (_box(660, 35), ("阮·梅", 0.99)),
                    (_box(660, 90), ("同谐", 0.99)),
                ]
            elif crop == mod.TEAM_NAME_TOP_LEFT and self.selected == "02":
                self.ocr_result = [(_box(60, 15), ("编队", 0.99)), (_box(120, 58), ("旧二队", 0.98))]
            else:
                self.ocr_result = []
            return Image.new("RGB", (100, 100)), (0, 0, 100, 100), 1

        def perform_ocr(self, *, raise_on_error=False):
            # 模拟真实 Automation.perform_ocr：默认吞异常置空，仅 raise_on_error=True 时抛出
            if self._fail_roster:
                self.ocr_result = []
                if raise_on_error:
                    raise RuntimeError("OCR 推理异常")

        def calculate_text_position(self, box, relative=False):
            return box[0], box[2]

        def click_element_with_pos(self, pos):
            if pos in self.positions:
                self.selected = self.positions[pos]
            return True

        def find_element(self, target, *args, **kwargs):
            return True

    state = {"challenge_preset_teams": existing, "challenge_preset_sync_timestamp": 1600000000}
    fake_cfg = Mock()
    fake_cfg.get_value.side_effect = lambda key, default=None: state.get(key, default)
    mod, _, _, _, _ = _load_preset_sync(auto_mock=OcrErrorOnSlot1Auto(), screen_mock=Mock(), cfg_mock=fake_cfg)
    monkeypatch.setattr(mod, "drag_list", Mock(return_value=True))
    monkeypatch.setattr(mod, "time", SimpleNamespace(sleep=Mock(), monotonic=lambda: 0.0, time=lambda: 1700002000))
    monkeypatch.setitem(mod._choose_tab.__globals__, "time", SimpleNamespace(sleep=Mock(), monotonic=lambda: 0.0))

    # 1) 01 号编队成员 OCR 异常：不得当成空队做 complete 全量覆盖，必须保留旧「黄泉队」
    assert mod.sync_preset_teams(allow_skip_on_error=True) is False
    updates = fake_cfg.set_values.call_args.args[0]
    assert "challenge_preset_sync_timestamp" not in updates
    by_name = {entry["name"]: entry for entry in updates["challenge_preset_teams"]}
    assert by_name["黄泉队"]["members"] == [["Acheron", -1], ["Jiaoqiu", 1]]
    assert by_name["旧二队"]["members"] == [["Firefly", -1], ["RuanMei", 2]]

    # 2) 队名归一化碰撞（例如游戏内「黄泉队」与「黄泉队！」都归一化为「黄泉队」）：
    # 更新能明确匹配的「黄泉队」，并保留未能明确匹配的「旧二队」
    fake_cfg.set_values.reset_mock()
    monkeypatch.setattr(
        mod,
        "scan_in_game_preset_teams",
        Mock(return_value=mod.PresetScanResult(
            teams=[
                {"slot": 1, "name": "黄泉队", "name_confirmed": True, "members": ["Acheron", "Pela"]},
                {"slot": 2, "name": "黄泉队", "name_confirmed": True, "members": ["Firefly", "RuanMei"]},
            ],
            complete=True,
        )),
    )
    assert mod.sync_preset_teams(allow_skip_on_error=True) is False
    collision_updates = fake_cfg.set_values.call_args.args[0]
    assert "challenge_preset_sync_timestamp" not in collision_updates
    collision_by_name = {entry["name"]: entry for entry in collision_updates["challenge_preset_teams"]}
    assert collision_by_name["黄泉队"]["members"] == [["Acheron", -1], ["Pela", 0]]
    assert collision_by_name["旧二队"]["members"] == [["Firefly", -1], ["RuanMei", 2]]

    # 3) 重名且槽号与成员证据冲突（旧 2 号「黄泉队」移到 1 号，2 号变成零重合的同名变体）：
    # 保留原「黄泉队」及秘技设置不被零重合队伍覆盖，同时正常更新无歧义的其他编队
    moved_existing = [
        {"slot": 2, "name": "黄泉队", "members": [["Acheron", -1], ["Jiaoqiu", 1]]},
        {"slot": 3, "name": "旧三队", "members": [["Bronya", -1], ["Pela", 2]]},
    ]
    merged_conflict, renamed_conflict = merge_synced_presets(
        moved_existing,
        [
            {"slot": 1, "name": "黄泉队", "name_confirmed": True, "members": ["Acheron", "Jiaoqiu"]},
            {"slot": 2, "name": "黄泉队", "name_confirmed": True, "members": ["Firefly", "RuanMei"]},
            {"slot": 3, "name": "旧三队", "name_confirmed": True, "members": ["Bronya", "Tingyun"]},
        ],
        complete=False,
        known_character_ids={"Acheron", "Jiaoqiu", "Firefly", "RuanMei", "Bronya", "Pela", "Tingyun"},
    )
    assert renamed_conflict == {}
    conflict_by_name = {entry["name"]: entry for entry in merged_conflict}
    assert conflict_by_name["黄泉队"] == {"slot": 2, "name": "黄泉队", "members": [["Acheron", -1], ["Jiaoqiu", 1]]}
    assert conflict_by_name["旧三队"]["members"] == [["Bronya", -1], ["Tingyun", 0]]


def test_multi_account_shared_plan_skips_auto_sync_and_independent_plan_isolates(tmp_path, monkeypatch):
    from module.accounts import layers, runtime
    from module.accounts.store import AccountStore
    from module.config import config as config_module
    from module.config.config import Config
    from utils import paths
    from utils.registry import gameaccount

    monkeypatch.delenv("MARCH7TH_CONFIG_READONLY", raising=False)
    monkeypatch.delenv("MARCH7TH_DESKTOP_TWIN", raising=False)
    monkeypatch.delenv(paths.RECOVERY_ENV, raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(config_module, "_DIAG_FILE", str(tmp_path / "diag.log"))
    monkeypatch.setattr(Config, "_readonly", False)
    monkeypatch.setattr(layers, "server_for_path", lambda _p: "cn")
    monkeypatch.setattr(runtime, "server_for_path", lambda _p: "cn")

    uid_a, uid_b = "100000789", "100000456"
    store = AccountStore(tmp_path / "accounts", role="ui")
    for uid in (uid_a, uid_b):
        reg_file = store.path(uid, "login.reg")
        reg_file.parent.mkdir(parents=True)
        reg_file.write_bytes((
            f"Windows Registry Editor Version 5.00\r\n\r\n[HKEY_CURRENT_USER\\{gameaccount.reg_path_cn}]\r\n"
            f'"{gameaccount.uid_key}"=dword:{int(uid):08x}\r\n'
        ).encode("utf-16"))
    store.index()

    real_cfg = object.__new__(Config)
    Config.__init__(
        real_cfg,
        "assets/config/version.txt",
        "assets/config/config.example.yaml",
        str(tmp_path / "config.yaml"),
    )
    presets_a = [{"slot": 1, "name": "黄泉队", "members": [["Acheron", -1], ["Jiaoqiu", 1]]}]
    real_cfg.set_values({
        "control_backend": "local",
        "challenge_preset_auto_sync_enable": True,
        "challenge_preset_teams": presets_a,
        "forgottenhall_preset_enable": True,
        "forgottenhall_preset_team1": "黄泉队",
    })
    layers.set_enabled(store, real_cfg, True, logged_uid=uid_a)

    mod, _, _, _, _ = _load_preset_sync(cfg_mock=real_cfg)
    scan_mock = Mock(return_value=mod.PresetScanResult(
        teams=[{"slot": 1, "name": "飞霄队", "name_confirmed": True, "members": ["Bronya", "Pela"]}],
        complete=True,
    ))
    monkeypatch.setattr(mod, "scan_in_game_preset_teams", scan_mock)

    # 1) 甲乙共用默认「共享方案」：切到乙自动同步时应跳过并提示使用独立方案，不覆盖甲的预设与引用
    task_store = AccountStore(tmp_path / "accounts", role="task")
    real_cfg.bind_account(uid_b, runtime=True, store=task_store)
    real_cfg._account_layer.verify_identity = lambda: None
    assert mod.auto_sync_on_game_entry() is False
    scan_mock.assert_not_called()
    assert any("独立方案" in c.args[0] for c in mod.log.warning.call_args_list)

    real_cfg.bind_account(uid_a, runtime=True, store=task_store)
    assert real_cfg.get_value("challenge_preset_teams") == presets_a
    assert real_cfg.get_value("forgottenhall_preset_team1") == "黄泉队"

    # 2) 乙切换为「独立方案」后可独立自动同步写回，切回甲仍完整保留甲原配置
    store.update(uid_b, plan="independent")
    real_cfg.bind_account(uid_b, runtime=True, store=task_store)
    real_cfg._account_layer.verify_identity = lambda: None
    assert mod.auto_sync_on_game_entry() is True
    assert real_cfg.get_value("forgottenhall_preset_team1") == "飞霄队"
    assert real_cfg.get_value("challenge_preset_teams")[0]["name"] == "飞霄队"

    real_cfg.bind_account(uid_a, runtime=True, store=task_store)
    assert real_cfg.get_value("challenge_preset_teams") == presets_a
    assert real_cfg.get_value("forgottenhall_preset_team1") == "黄泉队"
