"""逐光捡金「预设编队库」管理弹窗与下拉选队交互测试。"""

from copy import deepcopy
import sys
from unittest.mock import Mock

import pytest
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QWidget
from qfluentwidgets import CheckBox

from app import challenge_config_dialog as config_module
from app import challenge_preset_dialog as preset_module


pytestmark = pytest.mark.skipif(
    sys.platform != "win32",
    reason="GUI 测试仅在 Windows 平台运行",
)


@pytest.fixture
def preset_env(qtbot, monkeypatch):
    presets = [
        {"name": "黄泉队", "members": [["char0", -1], ["char1", 1]]},
        {"name": "流萤队", "members": [["char2", -1], ["char3", 1]]},
        {"name": "飞霄队", "members": [["char4", -1], ["", 1]]},
        {"name": "冲突队", "members": [["char0", 0], ["char5", -1]]},
    ]
    data = {
        "challenge_preset_teams": deepcopy(presets),
        "purefiction_level": [3, 4],
        "purefiction_stellar_enable": False,
        "purefiction_preset_enable": False,
        "purefiction_preset_team1": "",
        "purefiction_preset_team2": "",
        "purefiction_preset_team3": "",
        "purefiction_timestamp": 123,
        "purefiction_team1": [["char0", -1], ["char1", 1]],
        "purefiction_team2": [["char2", -1], ["char3", 1]],
        "purefiction_team3": [["char4", -1]],
        "forgottenhall_team1": [["char0", -1], ["char1", 1]],
        "forgottenhall_team2": [["char6", -1]],
    }
    config = Mock()
    config.get_value.side_effect = lambda key, default=None: deepcopy(data.get(key, default))
    config.set_value.side_effect = lambda key, value: data.__setitem__(key, deepcopy(value))
    config.set_values.side_effect = lambda values: data.update(deepcopy(values))
    characters = {f"char{i}": f"角色{i}" for i in range(12)}
    for mod in (config_module, preset_module):
        monkeypatch.setattr(mod, "cfg", config)
        monkeypatch.setattr(mod, "get_character_names", lambda: characters)
        monkeypatch.setattr(mod.InfoBar, "error", Mock())
        monkeypatch.setattr(mod.InfoBar, "success", Mock())
        monkeypatch.setattr(mod.InfoBar, "info", Mock())
    parent = QWidget()
    parent.resize(952, 635)
    qtbot.addWidget(parent)
    return data, config, parent


def test_preset_library_dialog_add_import_edit_and_validate(preset_env, qtbot):
    data, config, parent = preset_env
    data["challenge_preset_teams"] = []
    dialog = preset_module.ChallengePresetTeamsDialog(parent)
    qtbot.addWidget(dialog)

    assert dialog.values() == []
    assert dialog.empty_label.isVisible() or not dialog.name_edit.isVisible()

    # 新增编队并填写自定义新角色与 4 号位开怪
    dialog._add_preset()
    assert dialog.name_edit.text() == "队伍1"
    dialog.name_edit.setText("自定义新队")
    dialog.slot_rows[0][0].setText("未收录新角色")
    dialog.slot_rows[0][1].setCurrentIndex(dialog.slot_rows[0][1].findData(1))
    dialog.slot_rows[3][0].setCurrentText("")
    dialog.slot_rows[3][1].setCurrentIndex(dialog.slot_rows[3][1].findData(-1))
    assert dialog.validate_inputs()
    assert dialog.values() == [{
        "name": "自定义新队",
        "members": [["未收录新角色", 1], ["", 0], ["", 0], ["", -1]],
    }]

    # 导入现有三模式去重后的配队，并验证切换回自定义编队时新角色名完整回显
    dialog._import_existing_teams()
    imported = dialog.values()
    assert len(imported) == 5  # 原 1 个 + 去重后的 4 个现有配队
    assert dialog.validate_inputs()
    dialog.preset_selector.setCurrentIndex(0)
    assert dialog.slot_rows[0][0].text() == "未收录新角色"
    dialog.preset_selector.setCurrentIndex(1)

    # 重复名称应被拦截
    dialog.name_edit.setText("自定义新队")
    assert not dialog.validate_inputs()

    # 删除当前后恢复合法
    dialog._delete_current_preset()
    assert dialog.validate_inputs()


def test_preset_card_saves_syncs_and_refreshes_summary(preset_env, qtbot, monkeypatch):
    data, config, parent = preset_env
    data["challenge_preset_teams"] = []
    data["challenge_preset_sync_timestamp"] = 0
    card = preset_module.ChallengePresetTeamsCard(QIcon(), "游戏内预设编队库", parent)
    qtbot.addWidget(card)
    assert "尚未同步" in card.contentLabel.text()

    start_mock = Mock()
    import tasks.base.tasks as base_tasks
    monkeypatch.setattr(base_tasks, "start_task", start_mock)
    card._sync()
    start_mock.assert_called_once_with("preset_sync")

    fake_dialog = Mock()
    fake_dialog.exec.return_value = True
    fake_dialog.values.return_value = [
        {"name": "黄泉队", "members": [["char0", -1]]},
        {"name": "流萤队", "members": [["char2", -1]]},
    ]
    fake_dialog.renamed_map.return_value = {}
    monkeypatch.setattr(preset_module, "ChallengePresetTeamsDialog", Mock(return_value=fake_dialog))
    data["challenge_preset_sync_timestamp"] = 1700000000
    card._edit()

    config.set_values.assert_called_once_with({"challenge_preset_teams": fake_dialog.values.return_value})
    assert "已录入 2 个编队" in card.contentLabel.text()
    assert "黄泉队" in card.contentLabel.text()


def test_manual_preset_rename_migrates_challenge_references_and_open_config_dialog(preset_env, qtbot, monkeypatch):
    data, config, parent = preset_env
    data["forgottenhall_preset_team1"] = "黄泉队"
    data["purefiction_preset_enable"] = True
    data["purefiction_preset_team1"] = "黄泉队"
    data["purefiction_preset_team2"] = "流萤队"
    data["apocalyptic_preset_team3"] = "黄泉队"

    # 1) 在管理弹窗中直接把“黄泉队”改名为“黄泉新队”，验证 renamed_map 与卡片保存同步三模式引用
    dialog = preset_module.ChallengePresetTeamsDialog(parent)
    qtbot.addWidget(dialog)
    dialog.name_edit.setText("黄泉新队")
    assert dialog.validate_inputs()
    assert dialog.renamed_map() == {"黄泉队": "黄泉新队"}

    dialog.exec = Mock(return_value=True)
    monkeypatch.setattr(preset_module, "ChallengePresetTeamsDialog", Mock(return_value=dialog))
    card = preset_module.ChallengePresetTeamsCard(QIcon(), "游戏内预设编队库", parent)
    qtbot.addWidget(card)
    card._edit()

    assert data["forgottenhall_preset_team1"] == "黄泉新队"
    assert data["purefiction_preset_team1"] == "黄泉新队"
    assert data["purefiction_preset_team2"] == "流萤队"
    assert data["apocalyptic_preset_team3"] == "黄泉新队"

    # 2) 在已打开的挑战配置弹窗内点击“管理预设编队”改名，当前下拉选项也同步刷新为新名称
    cfg_dialog = config_module.ChallengeConfigDialog("虚构叙事配置", "purefiction", 4, parent)
    qtbot.addWidget(cfg_dialog)
    assert cfg_dialog.preset_combos[0].currentData() == "黄泉新队"

    nested_dialog = Mock()
    nested_dialog.exec.return_value = True
    nested_dialog.values.return_value = [
        {"name": "终极黄泉队", "members": [["char0", -1], ["char1", 1]]},
        {"name": "流萤队", "members": [["char2", -1], ["char3", 1]]},
    ]
    nested_dialog.renamed_map.return_value = {"黄泉新队": "终极黄泉队"}
    monkeypatch.setattr(config_module, "ChallengePresetTeamsDialog", Mock(return_value=nested_dialog))
    cfg_dialog._manage_presets()

    assert data["forgottenhall_preset_team1"] == "终极黄泉队"
    assert data["purefiction_preset_team1"] == "终极黄泉队"
    assert cfg_dialog.preset_combos[0].currentData() == "终极黄泉队"
    assert cfg_dialog.preset_combos[1].currentData() == "流萤队"


def test_challenge_config_dialog_preset_dropdown_inline_techniques_swap_and_card_label(preset_env, qtbot, monkeypatch):
    data, config, parent = preset_env
    dialog = config_module.ChallengeConfigDialog("虚构叙事配置", "purefiction", 4, parent)
    qtbot.addWidget(dialog)

    # 仅保留原有星启 CheckBox，不破坏既有控件约定
    assert len(dialog.findChildren(CheckBox)) == 1
    assert not dialog.is_preset_mode()

    # 切换到预设编队模式
    dialog.team_mode.setCurrentIndex(dialog.team_mode.findData(True))
    assert dialog.is_preset_mode()
    assert not dialog.validate_inputs()  # 尚未选择编队

    # 下拉选择队伍 1、队伍 2，并验证内嵌角色槽位与秘技编辑
    dialog.preset_combos[0].setCurrentIndex(dialog.preset_combos[0].findData("黄泉队"))
    assert dialog.preset_previews[0].text() == ""
    assert not dialog.preset_previews[0].isVisible()
    assert dialog.preset_member_rows[0][0][1].text() == "角色0"
    assert dialog.preset_member_rows[0][1][1].text() == "角色1"
    # 直接在弹窗内调整 2 号位秘技次数（先试双开怪被拦，再改为秘技 2 次通过）
    dialog.preset_combos[1].setCurrentIndex(dialog.preset_combos[1].findData("流萤队"))
    dialog.preset_member_rows[0][1][2].setCurrentIndex(dialog.preset_member_rows[0][1][2].findData(-1))
    assert not dialog.validate_inputs()
    # 即便把队伍 1 切换成别的编队，已被改坏的未选中预设「黄泉队」也不应被静默保存
    dialog.preset_combos[0].setCurrentIndex(dialog.preset_combos[0].findData("飞霄队"))
    assert not dialog.validate_inputs()
    dialog.preset_combos[0].setCurrentIndex(dialog.preset_combos[0].findData("黄泉队"))
    dialog.preset_member_rows[0][1][2].setCurrentIndex(dialog.preset_member_rows[0][1][2].findData(2))
    assert dialog.validate_inputs()

    # 跨队重复角色校验
    dialog.preset_combos[1].setCurrentIndex(dialog.preset_combos[1].findData("冲突队"))
    assert not dialog.validate_inputs()
    dialog.preset_combos[1].setCurrentIndex(dialog.preset_combos[1].findData("流萤队"))
    assert dialog.validate_inputs()

    # 交换队伍 1 与队伍 2
    dialog.swap.setCurrentIndex(1)
    assert dialog.values()["purefiction_preset_team1"] == "流萤队"
    assert dialog.values()["purefiction_preset_team2"] == "黄泉队"

    # 开启星启模式并含最高关时校验第三队
    dialog.stellar_enable.setChecked(True)
    assert not dialog.validate_inputs()
    dialog.preset_combos[2].setCurrentIndex(dialog.preset_combos[2].findData("飞霄队"))
    assert dialog.validate_inputs()

    # 窗口尺寸适配宿主 952x635
    parent.show()
    dialog.show()
    qtbot.wait(250)
    assert dialog.widget.height() <= parent.height()
    assert dialog.widget.width() <= parent.width()
    assert dialog.yesButton.isVisible()
    assert dialog.cancelButton.isVisible()

    # 保存后一并持久化内嵌修改的秘技配置，且设置卡显示“预设编队”标记
    dialog.exec = Mock(return_value=True)
    monkeypatch.setattr(config_module, "ChallengeConfigDialog", Mock(return_value=dialog))
    card = config_module.ChallengeConfigCard(QIcon(), "虚构叙事配置", "purefiction", 4, parent)
    qtbot.addWidget(card)
    card._edit()

    assert data["purefiction_preset_enable"] is True
    assert data["purefiction_preset_team1"] == "流萤队"
    assert data["purefiction_preset_team2"] == "黄泉队"
    assert data["purefiction_preset_team3"] == "飞霄队"
    saved_huangquan = next(item for item in data["challenge_preset_teams"] if item["name"] == "黄泉队")
    assert saved_huangquan["members"] == [["char0", -1], ["char1", 2]]
    assert config_module.tr("预设编队") in card.contentLabel.text()


def test_challenge_task_header_warns_when_no_mode_enabled(qtbot, monkeypatch):
    from types import SimpleNamespace
    from PySide6.QtCore import QObject, Signal
    from app.content import task_model as model_mod
    from app.pages import tasks as tasks_page_mod
    from module.task_catalog import BY_ID, TASK_MENUS

    assert TASK_MENUS["challenge"]["challenge"] == "运行已启用的模式 ⭐"

    class Overview(QObject):
        changed = Signal(object)

    state = {
        "forgottenhall_enable": False,
        "purefiction_enable": False,
        "apocalyptic_enable": False,
    }
    fake_cfg = Mock()
    fake_cfg._account_binding_blocked = False
    fake_cfg.get_value.side_effect = lambda key, default=None: state.get(key, default)

    window = QWidget()
    qtbot.addWidget(window)
    window._onStartTask = Mock()
    overview = Overview()
    overview.config = fake_cfg
    overview.snapshot = SimpleNamespace(plan=())
    overview.request_refresh = Mock()
    overview.launch_shortcut = Mock(return_value=True)

    model = model_mod.TaskModel(window, overview)
    monkeypatch.setattr(model, "available", lambda _task_id: True)
    monkeypatch.setattr(model_mod, "available_actions", lambda _cfg: {"forgottenhall", "purefiction", "apocalyptic"})
    warn_mock = Mock()
    monkeypatch.setattr(tasks_page_mod, "show_notice", warn_mock)

    header = tasks_page_mod.TaskHeader(BY_ID["challenge"], model, window)
    qtbot.addWidget(header)

    # 三个模式都未启用时，点击默认运行或“运行已启用的模式”应提示至少启用一个模式且不启动任务
    header._run(None)
    window._onStartTask.assert_not_called()
    warn_mock.assert_called_once()
    assert warn_mock.call_args.args[0] == tasks_page_mod.NoticeLevel.WARNING
    assert "至少启用" in warn_mock.call_args.kwargs["title"]
    assert "至少一个模式" in warn_mock.call_args.args[1]

    # 单点某个具体模式仍可直接运行
    header._run("forgottenhall")
    overview.launch_shortcut.assert_called_once_with("forgottenhall")

    # 启用其中一个模式后，默认运行正常触发 challenge 页面动作
    state["purefiction_enable"] = True
    warn_mock.reset_mock()
    header._run("challenge")
    warn_mock.assert_not_called()
    window._onStartTask.assert_called_once()
    assert window._onStartTask.call_args.args[0]["page_task"] == "challenge"
