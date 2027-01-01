"""用仓库中的头像模拟四列角色列表、惯性偏移和选中遮罩。"""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np
from PIL import Image

import pytest

from tasks.base import list_drag
from tasks.challenge import character_list


class Roster:
    def __init__(self):
        self.offset = 76
        self.row = {'DanHeng': 0, 'March7th': 4, 'CastoriceGossamerFlutter': 8, 'Himeko': 12}
        self.selected = []
        self.attempts = []
        self.drags = []
        self.interrupt = 0
        self.ignore = 0
        self.thumb = True
        self.origin = 12
        self.captured = 0
        self.templates = {name: np.array(Image.open(f'assets/images/share/character/{name}.png').convert('RGB'))
                          for name in self.row}

    def take_screenshot(self, crop):
        assert crop == character_list.LIST_CROP
        self.captured += 1
        pixels = np.full((766, 560, 3), 35, np.uint8)
        for name, row in self.row.items():
            y = self.origin + row * 158 - self.offset
            avatar = self.templates[name].copy()
            h, w = avatar.shape[:2]
            if name in self.selected:
                avatar[:] = avatar * .68
                avatar[73:101] = 220
            if -h < y < 766:
                pixels[max(y, 0):y+h, 18:18+w] = avatar[max(0, -y):766-y]
        if self.thumb:
            top = self.origin + round(self.offset * 214 / 766)
            pixels[self.origin:765, 545:549] = 58
            pixels[top:top+214, 545:549] = 200
        self.screenshot = Image.fromarray(pixels)
        return self.screenshot, (30, 166, 560, 766), 1

    def find_element(self, path, kind, threshold, *, relative, take_screenshot):
        assert kind == 'image' and relative and not take_screenshot
        avatar = self.templates[Path(path).stem]
        h, w = avatar.shape[:2]
        _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(
            np.asarray(self.screenshot), avatar, cv2.TM_CCOEFF_NORMED))
        if score >= threshold:
            return (x, y), (x+w, y+h)

    def drag_mouse(self, start, end, duration, end_pause):
        assert start[0] == end[0] == 430 / 1920
        assert all(166 < point[1] * 1080 < 932 for point in (start, end))
        assert end_pause > 0
        distance = round((start[1] - end[1]) * 1080)
        self.drags.append(distance)
        # 模拟真实手势会将当前截图替换为全屏，拖动后必须重新捕获列表。
        self.screenshot = Image.new('RGB', (1920, 1080))
        # 往回拖和正向拖的实际距离不同。
        self.offset = min(1930, max(0, self.offset + distance + 23))
        return len(self.drags) != self.interrupt

    def click_element(self, path, kind, threshold, crop):
        self.take_screenshot(crop)
        assert self.find_element(path, kind, threshold, relative=True, take_screenshot=False)
        name = Path(path).stem
        self.attempts.append(name)
        if self.ignore:
            self.ignore -= 1
        else:
            self.selected.append(name)
        return True


@pytest.fixture
def roster(monkeypatch):
    clock = SimpleNamespace(sleep=Mock())
    monkeypatch.setattr(character_list, 'time', clock)
    monkeypatch.setattr(list_drag, 'time', clock)
    return Roster()


@pytest.mark.parametrize('origin', [12, 24])
def test_index_teams_once_and_scroll_back_to_clipped_first_row(roster, origin):
    roster.origin = origin
    picker = character_list.CharacterList(roster)
    first = [['CastoriceGossamerFlutter', 1], ['DanHeng', -1]]
    second = [['Himeko', 1], ['March7th', -1]]
    picker.begin(first, second)
    picker._scan = Mock(wraps=picker._scan)
    assert picker.select(first)
    assert roster.drags[0] < 0 and set(picker.positions) == set(roster.row)
    assert picker.select(second)
    assert roster.selected == [c for c, _ in first + second]
    assert picker._scan.call_count == 1
    assert roster.offset > 0  # 不强制回顶
    roster.selected.clear()
    picker.begin(first, second)
    assert picker.select(first)
    assert picker._scan.call_count == 1


def test_list_reordered_between_teams_recovers_without_clicking_old_position(roster):
    picker = character_list.CharacterList(roster)
    first, second = [['DanHeng', -1]], [['Himeko', -1]]
    picker.begin(first, second)
    assert picker.select(first)
    roster.row['Himeko'], roster.row['March7th'] = 4, 12
    assert picker.select(second)
    assert roster.selected == ['DanHeng', 'Himeko']


@pytest.mark.parametrize('interrupt', [1, 2, 3])
def test_interrupted_drag_never_starts_clicking(roster, interrupt):
    roster.interrupt = interrupt
    picker = character_list.CharacterList(roster)
    assert not picker.select([['DanHeng', 0], ['Himeko', -1]])
    assert len(roster.drags) == interrupt
    assert not roster.attempts


def test_single_missing_character_stops_before_any_click(roster):
    del roster.row['Himeko']
    picker = character_list.CharacterList(roster)
    assert not picker.select([['DanHeng', 0], ['Himeko', 1]])
    assert len(roster.drags) <= 4 * character_list.MAX_DRAGS
    assert not roster.attempts


@pytest.mark.parametrize('ignored', [1, 2])
def test_retry_only_unchanged_unselected_avatar(roster, ignored):
    roster.ignore = ignored
    picker = character_list.CharacterList(roster)
    assert picker.select([['DanHeng', 0]]) is (ignored == 1)
    assert roster.attempts == ['DanHeng', 'DanHeng']


def test_missing_thumb_uses_stationary_list_and_full_avatars(roster):
    roster.thumb = False
    picker = character_list.CharacterList(roster)
    assert picker.select([['March7th', 1], ['DanHeng', 0]])
    assert roster.selected == ['March7th', 'DanHeng']


def test_stellar_third_team_recovers_clipped_yaoguang_from_index(roster):
    roster.origin = 24
    roster.row['YaoGuang'] = roster.row.pop('DanHeng')
    roster.templates['YaoGuang'] = np.array(Image.open('assets/images/share/character/YaoGuang.png').convert('RGB'))
    picker = character_list.CharacterList(roster)
    teams = [[['March7th', -1]], [['CastoriceGossamerFlutter', -1]], [['Himeko', -1], ['YaoGuang', 1]]]
    picker.begin(*teams)
    picker._scan = Mock(wraps=picker._scan)
    assert picker.select(teams[0])
    assert picker.select(teams[1])

    # 模拟选完第三队首人后列表回滚不足，爻光只露出下半张脸。
    locate = picker._locate

    def locate_next(name):
        if name == 'YaoGuang':
            assert roster.selected[-1] == 'Himeko'
            roster.offset = 85
            assert picker._match(name, picker._capture()) is None
        return locate(name)

    picker._locate = locate_next
    assert picker.select(teams[2])
    assert roster.selected == ['March7th', 'CastoriceGossamerFlutter', 'Himeko', 'YaoGuang']
    assert picker._scan.call_count == 1
    assert roster.drags[-1] < 0 and roster.offset == 0


@pytest.mark.parametrize('origin, shift', [(12, 8), (24, 12)])
def test_join_uses_click_frame_when_list_moves_after_locating(roster, origin, shift):
    roster.origin = origin
    roster.offset = 0
    click = roster.click_element

    def click_after_scroll(*args, **kwargs):
        # 定位后列表又移动了一小段，点击重新截图时头像仍完整可见。
        roster.offset += shift
        return click(*args, **kwargs)

    roster.click_element = click_after_scroll
    assert character_list.CharacterList(roster).select([['DanHeng', 0]])
    assert roster.attempts == ['DanHeng']
    assert roster.selected == ['DanHeng']


@pytest.mark.parametrize('status', ['not_found', 'dispatch_failed'])
def test_missing_avatar_in_click_frame_retries_only_if_no_input_sent(roster, status):
    click = roster.click_element

    def lose_target(*args, **kwargs):
        # 点击时首行已被裁切，只有明确未发送点击才允许重新定位。
        roster.offset = 85
        roster.take_screenshot(character_list.LIST_CROP)
        roster.last_click_status = status
        roster.click_element = click
        return False

    roster.click_element = lose_target
    assert character_list.CharacterList(roster).select([['DanHeng', 0]]) is (status == 'not_found')
    assert roster.attempts == (['DanHeng'] if status == 'not_found' else [])


def test_input_failure_after_click_does_not_toggle_joined_character(roster):
    click = roster.click_element

    def interrupted(*args, **kwargs):
        click(*args, **kwargs)
        return False

    roster.click_element = interrupted
    assert character_list.CharacterList(roster).select([['DanHeng', 0]])
    assert roster.attempts == ['DanHeng']


def test_movement_without_team_badge_stops_instead_of_clicking_again(roster):
    def shift(*args, **kwargs):
        roster.attempts.append('shift')
        roster.offset += 25
        return True

    roster.click_element = shift
    assert not character_list.CharacterList(roster).select([['DanHeng', 0], ['March7th', 1]])
    assert roster.attempts == ['shift']


def test_sp_characters_are_not_matched_as_base_skins(roster):
    # 首屏只有独立角色知更鸟·晴歌/砂金·戏浪，原版在后续屏；扫描不能误匹配独立角色。
    roster.offset = 0
    roster.row = {
        'RobinSummeretto': 1,
        'AventurineWaveflair': 2,
        'Robin': 8,
        'Aventurine': 9,
    }
    roster.templates = {
        name: np.array(Image.open(f'assets/images/share/character/{name}.png').convert('RGB'))
        for name in roster.row
    }
    assert 'Robin' not in character_list.CharacterList.CHARACTER_SKIN_VARIANTS
    assert 'Aventurine' not in character_list.CharacterList.CHARACTER_SKIN_VARIANTS
    assert character_list.CharacterList(roster).select([['Robin', 0], ['Aventurine', 1]])
    assert roster.selected == ['Robin', 'Aventurine']
    assert 'RobinSummeretto' not in roster.attempts
    assert 'AventurineWaveflair' not in roster.attempts


def test_joined_accepts_dark_avatar_with_new_team_badge_and_rejects_false_positives():
    # 构造暗色头发/背景头像（如远坂凛），点击入队后上半部仅轻微变暗（~5 亮度），
    # 但底部新出现高对比度“队伍X”横条；同时验证悬停、已入队、未变暗和位移都不会误判。
    rng = np.random.default_rng(7)
    base = np.full((120, 120), 32, dtype=np.uint8)
    x, y = 60, 42
    top, left = y - 32, x - 42
    # 上半部带纹理的暗色头像（均亮度约 45），保证 NCC 有效且遮罩后绝对亮度差偏小
    pattern = rng.integers(28, 64, size=(48, 84), dtype=np.uint8)
    base[top:top + 48, left:left + 84] = pattern
    base[top + 58:top + 84, left:left + 84] = 35  # 点击前底部无高亮队伍条

    before = Image.fromarray(base, mode='L').convert('RGB')

    # 1) 真实入队：上半部略微变暗（~4.5），底部出现明亮队伍条（210）
    joined_arr = base.copy()
    joined_arr[top:top + 48, left:left + 84] = np.clip(pattern.astype(np.float32) - 4.5, 0, 255).astype(np.uint8)
    joined_arr[top + 58:top + 84, left:left + 84] = 210
    assert character_list._joined(before, Image.fromarray(joined_arr, mode='L').convert('RGB'), x, y)

    # 2) 仅悬停边框：底部无高亮队伍条 -> False
    hover_arr = base.copy()
    hover_arr[top:top + 2, left:left + 84] = 230
    assert not character_list._joined(before, Image.fromarray(hover_arr, mode='L').convert('RGB'), x, y)

    # 3) 上半部未变暗（如误闪烁/未套遮罩） -> False
    no_dim_arr = base.copy()
    no_dim_arr[top + 58:top + 84, left:left + 84] = 210
    assert not character_list._joined(before, Image.fromarray(no_dim_arr, mode='L').convert('RGB'), x, y)

    # 4) 点击前底部本就高亮（重复点击已入队头像） -> False
    already_bright = base.copy()
    already_bright[top + 58:top + 84, left:left + 84] = 200
    assert not character_list._joined(
        Image.fromarray(already_bright, mode='L').convert('RGB'),
        Image.fromarray(joined_arr, mode='L').convert('RGB'),
        x,
        y,
    )

    # 5) 列表发生位移导致头像不匹配 -> False
    shifted_arr = joined_arr.copy()
    shifted_arr[top:top + 48, left:left + 84] = rng.integers(20, 60, size=(48, 84), dtype=np.uint8)
    assert not character_list._joined(before, Image.fromarray(shifted_arr, mode='L').convert('RGB'), x, y)
