import gzip
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from module.ocr.ocr import OCR, matches_game_text
from tools.update_game_text import config_strings, generate, pc_text


def test_offline_generator_preserves_ids_and_quarantines_ambiguity(tmp_path):
    archive = tmp_path / "aligned.gz"
    chs = {"18446744073709551614": "确认", "2": "确认", "3": "点击进入", "4": "剧情", "5": "缺日语"}
    jp = {"18446744073709551614": "OK", "2": "終了する",
          "3": "{LAYOUT_MOBILE#タップ}{LAYOUT_KEYBOARD#クリック}して進む", "4": "台詞"}
    terms = {"确认", "点击进入", "缺日语"}
    count, result, pending = generate(chs, jp, terms, {}, archive)
    assert count == 4
    assert result == {"点击进入": ["クリックして進む"]}
    assert pending == {"确认": ["OK", "終了する"]}
    with gzip.open(archive, "rt", encoding="utf8") as stream:
        assert json.loads(next(stream)) == ["18446744073709551614", "确认", "OK"]
    _, result, pending = generate(chs, jp, terms, {"确认": ["OK"], "点击进入": []}, archive)
    assert result == {"确认": ["OK"]}
    assert not pending


def test_window_title_follows_local_game_language_without_overwriting_config(monkeypatch):
    from module.config import cfg

    settings = dict(game_title_name="崩坏：星穹铁道", game_language="ja_JP",
                    ui_profile="pc_1080", control_backend="local")
    monkeypatch.setattr(cfg, "config", settings)
    assert cfg.game_title_name == cfg.get_value("game_title_name") == "崩壊：スターレイル"
    assert settings["game_title_name"] == "崩坏：星穹铁道"
    settings["control_backend"] = "cloud"
    assert cfg.game_title_name == "崩坏：星穹铁道"
    settings.update(control_backend="local", game_language="zh_CN")
    assert cfg.game_title_name == "崩坏：星穹铁道"
    settings.update(game_language="ja_JP", game_title_name="Custom")
    assert cfg.game_title_name == "Custom"


@pytest.mark.parametrize("first,second", [
    ("崩坏：星穹铁道", "崩壊：スターレイル"),
    ("崩壊：スターレイル", "崩坏：星穹铁道"),
])
def test_game_window_follows_title_changes_and_prefers_configured_title(first, second):
    from utils.game_window import find_game_window

    windows = {}
    gui = SimpleNamespace(FindWindow=lambda cls, title: windows.get((cls, title), 0))
    assert not find_game_window(gui, first)
    windows["UnityWndClass", second] = 101
    windows["OtherClass", first] = 102
    assert find_game_window(gui, first) == (101 if first == "崩壊：スターレイル" else 0)
    windows["UnityWndClass", first] = 103
    assert find_game_window(gui, first) == 103
    assert not find_game_window(gui, "custom")
    windows["UnityWndClass", "custom"] = 104
    assert find_game_window(gui, "custom") == 104


def test_config_and_keyboard_text():
    assert "领取" in set(config_strings({"actions_list": ["auto.click_element('领取', 'text')"]}))
    assert pc_text("<color=#fff>奖励</color>") == "奖励"


@pytest.mark.parametrize("profile,backend,lang", [
    ("pc_1080", "local", "zh_CN"), ("touch_720", "adb", "ja_JP"), ("pc_1080", "cloud", "ja_JP")
])
def test_default_and_unsupported_modes_keep_original_params(profile, backend, lang):
    engine = OCR(Mock())
    engine._cfg = SimpleNamespace(ui_profile=profile, control_backend=backend, game_language=lang)
    params = {}
    engine._configure_game_text(params)
    assert params == {} and engine.game_text is None
    assert matches_game_text("已领取", "领取", True, engine.game_text)
    assert not matches_game_text("一括受取", "全部领取", False, engine.game_text)


def test_model_and_aliases_keep_raw_result_and_target(monkeypatch):
    from rapidocr import LangRec, OCRVersion
    from module.automation.automation import Automation
    from module.ocr import ocr

    engine = OCR(Mock(), {"direct": {"受取": "错误替换"}})
    engine._cfg = SimpleNamespace(game_language="ja_JP")
    params = {}
    engine._configure_game_text(params)
    assert params["Rec.lang_type"] == LangRec.CH
    assert params["Rec.ocr_version"] == OCRVersion.PPOCRV5
    assert Path(params["Rec.model_path"]).name == "ch_PP-OCRv5_rec_mobile.onnx"
    assert Path(params["Rec.model_path"]).is_file()
    assert engine.replace_strings([{"txt": "受取", "score": 1}])[0]["txt"] == "受取"
    aliases = engine.game_text
    assert matches_game_text("ディリー訓練", "每日实训", False, aliases)
    assert matches_game_text("疑似花萼 (金)", "拟造花萼（金）", False, aliases)
    assert matches_game_text("依頼が進行中じゃぞ", "委托正在进行中", True, aliases)
    assert not matches_game_text("終了する", "确认", False, aliases)
    assert not matches_game_text("受取済", "领取", True, aliases)
    assert not matches_game_text("一括受取", "领取", True, aliases)
    monkeypatch.setattr(ocr, "game_text", aliases)
    auto = SimpleNamespace(ocr_result=[("box", ("一括受取", 0.95))], logger=Mock(),
                           calculate_text_position=lambda box, relative: (box, relative))
    for target in ("全部领取", "一键领取"):
        assert Automation.search_text_in_ocr_results(auto, [target], False, True) == ("box", True)
        assert auto.matched_text == target
        assert Automation.is_text_match(auto, "一括受取", [target], False) == (True, target)
    assert auto.ocr_result == [("box", ("一括受取", 0.95))]


def test_support_owner_uses_literal_name_even_when_it_is_a_character(monkeypatch):
    from module.automation.automation import Automation
    from module.ocr import ocr
    from tasks.power.policy import SupportNameSearch

    monkeypatch.setattr(ocr, "game_text", {"白厄": ["ファイノン"]})
    auto = object.__new__(Automation)
    auto.logger = Mock()
    auto._is_debug_enabled = lambda: False
    auto.take_screenshot = Mock(return_value=True)
    auto.perform_ocr = Mock()
    auto.calculate_text_position = lambda box, relative: box
    first = ((10, 10), (50, 20))
    second = ((10, 30), (50, 40))
    auto.ocr_result = [(first, ("ファイノン", 0.99)), (second, ("白厄", 0.99))]
    assert auto.find_element("白厄", "text", include=True) == first
    assert SupportNameSearch().find_owner(auto, "白厄", "白厄", (0, 0, 1, 1)) == second
