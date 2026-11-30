"""逐光捡金的星启与游戏内预设编队配置。"""

from copy import deepcopy

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QStackedWidget
from qfluentwidgets import (
    MessageBox, BodyLabel, ComboBox, EditableComboBox, Pivot,
    SettingCard, PushButton, CheckBox, InfoBar, InfoBarPosition,
)

from app.card.messagebox_custom import setup_completer, _cleanup_infobars
from app.challenge_preset_dialog import ChallengePresetTeamsDialog, translate_preset_error
from app.common.scroll_dialog import SplitFadeDialogMixin, available_host_size, build_scroll_area
from app.components.ascii_spin_box import AsciiSpinBox
from module.config import cfg
from module.localization import tr, get_character_names
from module.search.setting_text import technique_labels
from tasks.challenge.presets import (
    MAX_TEAM_SLOTS,
    build_manual_preset_updates,
    find_preset_entry,
    format_preset_members_summary,
    normalize_preset_library,
    validate_preset_library_detail,
    validate_preset_selection_detail,
)


def _get_level_range(prefix, highest_level):
    """读取关卡范围，兼容单元素旧配置；保存前不改动原配置。"""
    default = [highest_level, highest_level]
    levels = cfg.get_value(f"{prefix}_level", default)
    if (not isinstance(levels, (list, tuple)) or len(levels) not in (1, 2)
            or any(not isinstance(level, int) or isinstance(level, bool) for level in levels)):
        return default
    # 单元素表示仅挑战该关；边界与数字输入框一致，倒序范围仍交由保存校验。
    return [max(1, min(level, highest_level)) for level in (levels[0], levels[-1])]


class ChallengeConfigDialog(SplitFadeDialogMixin, MessageBox):
    def __init__(self, title, prefix, highest_level, parent=None):
        super().__init__(title, "", parent)
        self.prefix = prefix
        self.highest_level = highest_level
        self.template = get_character_names()
        self.techniques = technique_labels()
        self.textLayout.removeWidget(self.contentLabel)
        self.contentLabel.hide()
        self.yesButton.setText(tr("保存"))
        self.cancelButton.setText(tr("取消"))

        content = QWidget(self)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        level_row = QHBoxLayout()
        level_row.addWidget(BodyLabel(tr("关卡范围"), content))
        level_row.addStretch()
        self.first_level = AsciiSpinBox(content)
        self.last_level = AsciiSpinBox(content)
        levels = _get_level_range(prefix, highest_level)
        for box, value in zip((self.first_level, self.last_level), levels):
            box.setRange(1, highest_level)
            box.setValue(value)
            box.setMinimumWidth(100)
        level_row.addWidget(self.first_level)
        level_row.addWidget(BodyLabel(tr("至"), content))
        level_row.addWidget(self.last_level)
        layout.addLayout(level_row)

        self.stellar_enable = None
        if prefix in ("purefiction", "forgottenhall", "apocalyptic"):
            self.stellar_enable = CheckBox(tr("启用星启模式"), content)
            self.stellar_enable.setChecked(bool(cfg.get_value(f"{prefix}_stellar_enable", False)))
            layout.addWidget(self.stellar_enable)

        self._presets = normalize_preset_library(cfg.get_value("challenge_preset_teams", []))
        mode_row = QHBoxLayout()
        mode_row.addWidget(BodyLabel(tr("配队方式"), content))
        mode_row.addStretch()
        self.team_mode = ComboBox(content)
        self.team_mode.setMinimumWidth(180)
        self.team_mode.addItem(tr("按角色选择（默认）"), userData=False)
        self.team_mode.addItem(tr("使用游戏内预设编队"), userData=True)
        preset_enabled = bool(cfg.get_value(f"{prefix}_preset_enable", False))
        self.team_mode.setCurrentIndex(self.team_mode.findData(preset_enabled))
        self.team_mode.currentIndexChanged.connect(self._update_team_mode)
        mode_row.addWidget(self.team_mode)
        self.manage_presets_button = PushButton(tr("管理预设编队"), content)
        self.manage_presets_button.clicked.connect(self._manage_presets)
        mode_row.addWidget(self.manage_presets_button)
        layout.addLayout(mode_row)

        self.tabs = Pivot(content)
        self.pages = QStackedWidget(content)
        self.tabs.currentItemChanged.connect(self._on_team_changed)
        self.team_rows = []
        self._character_widgets = []
        self.preset_combos = []
        self.preset_previews = []
        self.preset_member_rows = []
        self._preset_header_widgets = []
        for index in range(3):
            page = QWidget(content)
            rows = []
            char_widgets = []
            page_layout = QVBoxLayout(page)
            page_layout.setContentsMargins(0, 8, 0, 8)
            if index == 2 and self.stellar_enable is not None:
                page_layout.addWidget(BodyLabel(tr("队伍三仅用于星启模式"), page))

            preset_row = QHBoxLayout()
            preset_label = BodyLabel(tr("预设编队"), page)
            preset_combo = ComboBox(page)
            preset_combo.setMinimumWidth(260)
            preset_combo.currentIndexChanged.connect(lambda _idx, team_idx=index: self._refresh_preset_preview(team_idx))
            preset_row.addWidget(preset_label)
            preset_row.addWidget(preset_combo, 1)
            page_layout.addLayout(preset_row)
            preset_preview = BodyLabel("", page)
            preset_preview.setWordWrap(True)
            page_layout.addWidget(preset_preview)
            self.preset_combos.append(preset_combo)
            self.preset_previews.append(preset_preview)
            self._preset_header_widgets.append((preset_label, preset_combo))

            member_rows = []
            for slot in range(MAX_TEAM_SLOTS):
                m_row = QHBoxLayout()
                m_slot_label = BodyLabel(tr("{index}号位").format(index=slot + 1), page)
                m_char_label = BodyLabel("", page)
                m_char_label.setMinimumWidth(180)
                m_tech = ComboBox(page)
                m_tech.setMinimumWidth(135)
                for value, text in self.techniques.items():
                    m_tech.addItem(text, userData=value)
                m_tech.setCurrentIndex(m_tech.findData(0))
                m_tech.currentIndexChanged.connect(
                    lambda _idx, team_idx=index, slot_idx=slot: self._on_preset_technique_changed(team_idx, slot_idx)
                )
                m_row.addWidget(m_slot_label)
                m_row.addWidget(m_char_label, 1)
                m_row.addWidget(m_tech)
                page_layout.addLayout(m_row)
                member_rows.append((m_slot_label, m_char_label, m_tech))
            self.preset_member_rows.append(member_rows)

            team = cfg.get_value(f"{prefix}_team{index + 1}", []) or []
            if index == 2 and not team:
                team = [["DanHeng", -1]]
            for slot in range(4):
                row = QHBoxLayout()
                slot_label = BodyLabel(tr("{index}号位").format(index=slot + 1), page)
                row.addWidget(slot_label)
                character = EditableComboBox(page)
                character.setMinimumWidth(180)
                character.addItems([""] + list(self.template.values()))
                raw, count = team[slot] if slot < len(team) else ("", 0)
                character.setCurrentText(self.template.get(raw, raw))
                setup_completer(character, list(self.template.values()))
                technique = ComboBox(page)
                technique.setMinimumWidth(135)
                for value, text in self.techniques.items():
                    technique.addItem(text, userData=value)
                technique.setCurrentIndex(technique.findData(count))
                row.addWidget(character, 1)
                row.addWidget(technique)
                page_layout.addLayout(row)
                rows.append((character, technique))
                char_widgets.extend((slot_label, character, technique))
            self.team_rows.append(rows)
            self._character_widgets.append(char_widgets)
            self.pages.addWidget(page)
            self.tabs.addItem(
                routeKey=f"team{index + 1}", text=tr("队伍{index}").format(index=index + 1),
            )
        self._populate_preset_combos([
            str(cfg.get_value(f"{prefix}_preset_team{index + 1}", "") or "").strip()
            for index in range(3)
        ])
        layout.addWidget(self.tabs)
        layout.addWidget(self.pages)
        self.swap = ComboBox(content)
        self.swap.addItem(tr("交换队伍"), userData=None)
        for first, second in ((0, 1), (0, 2), (1, 2)):
            self.swap.addItem(
                tr("队伍{first} ↔ 队伍{second}").format(first=first + 1, second=second + 1),
                userData=(first, second),
            )
        self.swap.currentIndexChanged.connect(self._swap_selected)
        layout.addWidget(self.swap, alignment=Qt.AlignmentFlag.AlignLeft)
        self.notice_label = BodyLabel(tr("每个队伍只允许一名角色配置为“秘技 / 开怪”"), content)
        self.notice_label.setWordWrap(True)
        layout.addWidget(self.notice_label)
        self._update_team_mode()
        self.select_team(0)

        width, height = available_host_size(parent)
        self._scroll = build_scroll_area(content, width, height, chrome_height=170)
        self.textLayout.addWidget(self._scroll)

    def is_preset_mode(self):
        return bool(self.team_mode.currentData())

    def _populate_preset_combos(self, selected_names=None):
        names = (
            [str(combo.currentData() or "").strip() for combo in self.preset_combos]
            if selected_names is None else list(selected_names)
        )
        known_names = [entry["name"] for entry in self._presets if entry.get("name")]
        for index, (combo, selected) in enumerate(zip(self.preset_combos, names)):
            with QSignalBlocker(combo):
                combo.clear()
                combo.addItem(tr("请选择预设编队"), userData="")
                for entry in self._presets:
                    name = entry.get("name", "")
                    if not name:
                        continue
                    summary = format_preset_members_summary(
                        entry.get("members", ()),
                        self.template,
                        empty_label=tr("{count} 槽位（仅按站位放秘技）"),
                    )
                    combo.addItem(f"{name}（{summary}）", userData=name)
                if selected and selected not in known_names:
                    combo.addItem(f"{selected}（{tr('未在预设库中')}）", userData=selected)
                target_idx = combo.findData(selected)
                combo.setCurrentIndex(target_idx if target_idx >= 0 else 0)
            self._refresh_preset_preview(index)

    def _find_draft_preset(self, name):
        target = str(name or "").strip()
        for entry in self._presets:
            if str(entry.get("name", "") or "").strip() == target:
                return entry
        return None

    def _on_preset_technique_changed(self, team_idx, slot_idx):
        name = str(self.preset_combos[team_idx].currentData() or "").strip()
        entry = self._find_draft_preset(name)
        if entry is None:
            return
        members = entry.get("members", [])
        if not 0 <= slot_idx < len(members):
            return
        tech = self.preset_member_rows[team_idx][slot_idx][2].currentData()
        members[slot_idx][1] = 0 if tech is None else tech
        # 若其他队伍标签页恰好也选中了同一个预设，实时同步其秘技下拉框
        for other_idx in range(len(self.preset_combos)):
            if other_idx != team_idx and str(self.preset_combos[other_idx].currentData() or "").strip() == name:
                self._refresh_preset_preview(other_idx)

    def _refresh_preset_preview(self, index):
        preset_mode = self.is_preset_mode()
        name = str(self.preset_combos[index].currentData() or "").strip()
        label = self.preset_previews[index]
        member_rows = self.preset_member_rows[index]

        if not preset_mode:
            label.setVisible(False)
            for slot_label, char_label, tech_combo in member_rows:
                slot_label.setVisible(False)
                char_label.setVisible(False)
                tech_combo.setVisible(False)
            return

        entry = find_preset_entry(self._presets, name) if name else None
        if not self._presets:
            label.setText(tr("尚未同步预设编队；请先在逐光捡金页点击「立即同步」或开启自动同步，也可点击上方「管理预设编队」手动录入。"))
            label.setVisible(True)
        elif not name:
            label.setText(tr("请从下拉列表中选择一个游戏内预设编队。"))
            label.setVisible(True)
        elif entry is None:
            label.setText(tr("预设编队「{name}」已不在预设库中，请重新选择或同步游戏内编队。").format(name=name))
            label.setVisible(True)
        else:
            members = entry.get("members", ())
            lines = []
            for slot, (character, count) in enumerate(members, 1):
                char_text = self.template.get(character, character) if character else tr("未指定角色")
                tech_text = self.techniques.get(count, str(count))
                lines.append(tr("{slot}号位：{character}（{technique}）").format(
                    slot=slot, character=char_text, technique=tech_text,
                ))
            label.setText("\n".join(lines))
            label.setVisible(False)
            for slot_idx, (slot_label, char_label, tech_combo) in enumerate(member_rows):
                visible = slot_idx < len(members)
                slot_label.setVisible(visible)
                char_label.setVisible(visible)
                tech_combo.setVisible(visible)
                if visible:
                    character, count = members[slot_idx]
                    char_text = self.template.get(character, character) if character else tr("未指定角色")
                    char_label.setText(char_text)
                    with QSignalBlocker(tech_combo):
                        pos = tech_combo.findData(count)
                        tech_combo.setCurrentIndex(pos if pos >= 0 else tech_combo.findData(0))
            return

        for slot_label, char_label, tech_combo in member_rows:
            slot_label.setVisible(False)
            char_label.setVisible(False)
            tech_combo.setVisible(False)

    def _update_team_mode(self):
        preset_mode = self.is_preset_mode()
        self.manage_presets_button.setVisible(preset_mode)
        for index, (char_widgets, header_widgets) in enumerate(zip(self._character_widgets, self._preset_header_widgets)):
            for widget in char_widgets:
                widget.setVisible(not preset_mode)
            for widget in header_widgets:
                widget.setVisible(preset_mode)
            self._refresh_preset_preview(index)
        self.notice_label.setText(
            tr("选择游戏内预设编队后可直接调整各号位秘技顺序；每个队伍只允许一名角色配置为“秘技 / 开怪”")
            if preset_mode else tr("每个队伍只允许一名角色配置为“秘技 / 开怪”")
        )

    def _manage_presets(self):
        dialog = ChallengePresetTeamsDialog(self.parentWidget() or self.window(), presets=self._presets)
        if dialog.exec():
            updated = dialog.values()
            renamed = dialog.renamed_map()
            cfg.set_values(build_manual_preset_updates(cfg, updated, renamed))
            self._presets = normalize_preset_library(updated)
            current_selected = [
                renamed.get(str(combo.currentData() or "").strip(), str(combo.currentData() or "").strip())
                for combo in self.preset_combos
            ]
            self._populate_preset_combos(current_selected)

    def select_team(self, index):
        self.tabs.setCurrentItem(f"team{index + 1}")

    def _on_team_changed(self, route_key):
        self.pages.setCurrentIndex(int(route_key.removeprefix('team')) - 1)

    def _swap_selected(self, index):
        pair = self.swap.itemData(index)
        if pair is None:
            return
        if self.is_preset_mode():
            left_combo, right_combo = self.preset_combos[pair[0]], self.preset_combos[pair[1]]
            left_val, right_val = left_combo.currentData(), right_combo.currentData()
            left_combo.setCurrentIndex(max(0, left_combo.findData(right_val)))
            right_combo.setCurrentIndex(max(0, right_combo.findData(left_val)))
        else:
            for left, right in zip(self.team_rows[pair[0]], self.team_rows[pair[1]]):
                character, technique = left
                other_character, other_technique = right
                raw, count = character.text(), technique.currentIndex()
                character.setCurrentText(other_character.text())
                technique.setCurrentIndex(other_technique.currentIndex())
                other_character.setCurrentText(raw)
                other_technique.setCurrentIndex(count)
        self.swap.setCurrentIndex(0)

    def values(self):
        reverse = {value: key for key, value in self.template.items()}
        values = {f"{self.prefix}_level": [self.first_level.value(), self.last_level.value()]}
        if self.stellar_enable is not None:
            values[f"{self.prefix}_stellar_enable"] = self.stellar_enable.isChecked()
        values[f"{self.prefix}_preset_enable"] = self.is_preset_mode()
        for index, combo in enumerate(self.preset_combos, 1):
            values[f"{self.prefix}_preset_team{index}"] = str(combo.currentData() or "").strip()
        if self.is_preset_mode():
            values["challenge_preset_teams"] = deepcopy(self._presets)
        for index, rows in enumerate(self.team_rows, 1):
            team = [[reverse.get(character.text(), character.text()), technique.currentData()]
                    for character, technique in rows if character.text().strip()]
            values[f"{self.prefix}_team{index}"] = team
        return values

    def validate_inputs(self):
        error = None
        if self.first_level.value() > self.last_level.value():
            error = tr("关卡范围的起始值不能大于结束值。")
        team_count = 3 if (self.stellar_enable is not None and self.stellar_enable.isChecked()
                           and self.last_level.value() == self.highest_level) else 2
        if error is None and self.is_preset_mode():
            selected = [str(combo.currentData() or "").strip() for combo in self.preset_combos]
            preset_detail = validate_preset_selection_detail(self._presets, selected, active_count=team_count)
            if preset_detail is None:
                preset_detail = validate_preset_library_detail(self._presets)
            if preset_detail is not None:
                error = translate_preset_error(*preset_detail, character_names=self.template)
        elif error is None:
            seen = set()
            for index, rows in enumerate(self.team_rows[:team_count], 1):
                selected_rows = [(character, technique) for character, technique in rows if character.text().strip()]
                characters = [character.text() for character, _ in selected_rows]
                if not characters or any(c not in self.template.values() for c in characters):
                    error = tr("请为队伍{index}选择1至4名有效角色。").format(index=index)
                    break
                if len(set(characters)) != len(characters) or seen.intersection(characters):
                    error = tr("出战队伍不能重复使用同一角色。")
                    break
                if sum(technique.currentData() == -1 for _, technique in selected_rows) > 1:
                    error = tr("每个队伍只允许一名角色配置为“秘技 / 开怪”")
                    break
                seen.update(characters)
        if error:
            InfoBar.error(title=tr("输入错误"), content=error, orient=Qt.Horizontal,
                          isClosable=True, position=InfoBarPosition.TOP, duration=3000, parent=self)
            return False
        return True

    def accept(self):
        if self.validate_inputs():
            _cleanup_infobars(self)
            super().accept()

    def reject(self):
        _cleanup_infobars(self)
        super().reject()


class ChallengeConfigCard(SettingCard):
    def __init__(self, icon, title, prefix, highest_level, parent=None):
        self.prefix = prefix
        self.highest_level = highest_level
        self.dialog_title = title
        super().__init__(icon, title, "", parent)
        self.button = PushButton(tr("配置"), self)
        self.hBoxLayout.addWidget(self.button, 0, Qt.AlignmentFlag.AlignRight)
        self.hBoxLayout.addSpacing(16)
        self.button.clicked.connect(self._edit)
        self.refresh()

    def refresh(self):
        first, last = _get_level_range(self.prefix, self.highest_level)
        description = f"{tr('关卡范围')} {first}–{last}"
        if self.prefix in ("purefiction", "forgottenhall", "apocalyptic"):
            mode = tr("星启模式") if cfg.get_value(f"{self.prefix}_stellar_enable", False) else tr("常规模式")
            description += f" · {mode}"
            if cfg.get_value(f"{self.prefix}_preset_enable", False):
                description += f" · {tr('预设编队')}"
        self.contentLabel.setText(description)

    def _edit(self):
        dialog = ChallengeConfigDialog(self.dialog_title, self.prefix, self.highest_level, self.window())
        if dialog.exec():
            values = dialog.values()
            range_changed = values[f"{self.prefix}_level"] != cfg.get_value(
                f"{self.prefix}_level", [self.highest_level, self.highest_level])
            mode_changed = (self.prefix in ("purefiction", "forgottenhall", "apocalyptic") and
                            values[f"{self.prefix}_stellar_enable"] != bool(
                                cfg.get_value(f"{self.prefix}_stellar_enable", False)))
            if range_changed or mode_changed:
                values[f"{self.prefix}_timestamp"] = 0
            cfg.set_values(values)
            self.refresh()
