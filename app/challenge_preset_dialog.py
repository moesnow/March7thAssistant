"""逐光捡金游戏内「预设编队库」管理弹窗与设置卡。"""

from copy import deepcopy
import datetime

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    ComboBox,
    EditableComboBox,
    InfoBar,
    InfoBarPosition,
    LineEdit,
    MessageBox,
    PushButton,
    SettingCard,
)

from app.card.messagebox_custom import _cleanup_infobars, setup_completer
from app.common.scroll_dialog import SplitFadeDialogMixin, available_host_size, build_scroll_area
from module.config import cfg
from module.localization import get_character_names, tr
from module.search.setting_text import technique_labels
from tasks.challenge.presets import (
    MAX_TEAM_SLOTS,
    build_manual_preset_updates,
    collect_existing_challenge_teams,
    compact_preset_members,
    format_preset_members_summary,
    next_default_preset_name,
    normalize_preset_library,
    validate_preset_library_detail,
)


def translate_preset_error(code: str, params: dict, character_names: dict | None = None) -> str:
    """把预设编队校验错误码渲染为当前界面语言（全部使用静态字面量 tr() 便于提取翻译）。"""
    data = dict(params or {})
    if "character" in data and character_names:
        data["character"] = character_names.get(data["character"], data["character"])
    templates = {
        "invalid_entry": tr("预设编队格式无效。"),
        "empty_name": tr("预设编队名称不能为空。"),
        "invalid_slots_count": tr("预设编队「{name}」需要包含 1 至 4 个槽位。"),
        "invalid_slot_format": tr("预设编队「{name}」的槽位格式无效。"),
        "invalid_member_or_technique": tr("预设编队「{name}」的成员或秘技配置无效。"),
        "duplicate_member_in_preset": tr("预设编队「{name}」内不能重复配置同一角色。"),
        "too_many_starters": tr("预设编队「{name}」只允许一名角色配置为“秘技 / 开怪”。"),
        "duplicate_preset_name": tr("预设编队名称「{name}」重复，请保持与游戏内唯一的名称。"),
        "team_unselected": tr("队伍{index}未选择预设编队。"),
        "team_missing": tr("队伍{index}指定的预设编队「{name}」不存在，请先在预设编队库中添加。"),
        "team_duplicate_preset": tr("出战队伍不能重复选择同一预设编队「{name}」。"),
        "team_duplicate_character": tr("出战预设编队之间存在重复角色：{character}。"),
    }
    return templates.get(code, tr("预设编队格式无效。")).format(**data)


class ChallengePresetTeamsDialog(SplitFadeDialogMixin, MessageBox):
    """集中录入并维护游戏内「预设编队」名称、成员组成与 1~4 号位秘技配置。"""

    def __init__(self, parent=None, presets=None):
        super().__init__(tr("管理游戏内预设编队"), "", parent)
        self.template = get_character_names()
        self._reverse_template = {value: key for key, value in self.template.items()}
        self.techniques = technique_labels()
        self._drafts = normalize_preset_library(
            cfg.get_value("challenge_preset_teams", []) if presets is None else presets
        )
        self._draft_origins = [entry.get("name", "") for entry in self._drafts]
        self._current_index = 0 if self._drafts else -1

        self.textLayout.removeWidget(self.contentLabel)
        self.contentLabel.hide()
        self.yesButton.setText(tr("保存"))
        self.cancelButton.setText(tr("取消"))

        content = QWidget(self)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        selector_row = QHBoxLayout()
        selector_row.addWidget(BodyLabel(tr("当前编队"), content))
        self.preset_selector = ComboBox(content)
        self.preset_selector.setMinimumWidth(240)
        self.preset_selector.currentIndexChanged.connect(self._on_preset_selected)
        selector_row.addWidget(self.preset_selector, 1)
        layout.addLayout(selector_row)

        action_row = QHBoxLayout()
        self.add_button = PushButton(tr("新增编队"), content)
        self.import_button = PushButton(tr("导入现有配队"), content)
        self.delete_button = PushButton(tr("删除当前"), content)
        self.add_button.clicked.connect(self._add_preset)
        self.import_button.clicked.connect(self._import_existing_teams)
        self.delete_button.clicked.connect(self._delete_current_preset)
        action_row.addWidget(self.add_button)
        action_row.addWidget(self.import_button)
        action_row.addWidget(self.delete_button)
        action_row.addStretch()
        layout.addLayout(action_row)

        self.empty_label = BodyLabel(
            tr("暂无预设编队。点击「新增编队」手动录入，或点击「导入现有配队」从当前混沌回忆 / 虚构叙事 / 末日幻影配队一键导入。"),
            content,
        )
        self.empty_label.setWordWrap(True)
        layout.addWidget(self.empty_label)

        name_row = QHBoxLayout()
        self.name_label = BodyLabel(tr("编队名称"), content)
        self.name_edit = LineEdit(content)
        self.name_edit.setPlaceholderText(tr("与游戏内“预设编队”名称一致，例如：队伍1"))
        self.name_edit.textChanged.connect(self._on_name_changed)
        name_row.addWidget(self.name_label)
        name_row.addWidget(self.name_edit, 1)
        layout.addLayout(name_row)

        self.slot_rows = []
        self._slot_labels = []
        for slot in range(MAX_TEAM_SLOTS):
            row = QHBoxLayout()
            label = BodyLabel(tr("{index}号位").format(index=slot + 1), content)
            character = EditableComboBox(content)
            character.setMinimumWidth(180)
            character.addItems([""] + list(self.template.values()))
            setup_completer(character, list(self.template.values()))
            character.setPlaceholderText(tr("选填角色（可留空或输入新角色名）"))
            technique = ComboBox(content)
            technique.setMinimumWidth(135)
            for value, text in self.techniques.items():
                technique.addItem(text, userData=value)
            technique.setCurrentIndex(technique.findData(0))
            row.addWidget(label)
            row.addWidget(character, 1)
            row.addWidget(technique)
            layout.addLayout(row)
            self._slot_labels.append(label)
            self.slot_rows.append((character, technique))

        self.notice_label = BodyLabel(
            tr("编队名称需与游戏内「预设编队」列表完全一致；角色留空时仍按 1~4 号位顺序释放秘技，填写角色可自动检查跨队重复。"),
            content,
        )
        self.notice_label.setWordWrap(True)
        layout.addWidget(self.notice_label)

        self._rebuild_selector()
        self._load_current_into_editor()

        width, height = available_host_size(parent)
        self._scroll = build_scroll_area(content, width, height, chrome_height=170)
        self.textLayout.addWidget(self._scroll)

    def _entry_display_text(self, index: int, entry: dict) -> str:
        name = entry.get("name") or tr("未命名编队")
        summary = format_preset_members_summary(
            entry.get("members", ()),
            self.template,
            empty_label=tr("{count} 槽位（仅按站位放秘技）"),
        )
        return f"{index + 1}. {name}（{summary}）"

    def _rebuild_selector(self):
        with QSignalBlocker(self.preset_selector):
            self.preset_selector.clear()
            for index, entry in enumerate(self._drafts):
                self.preset_selector.addItem(self._entry_display_text(index, entry), userData=index)
            if 0 <= self._current_index < len(self._drafts):
                self.preset_selector.setCurrentIndex(self._current_index)

    def _commit_editor_to_draft(self):
        if not 0 <= self._current_index < len(self._drafts):
            return
        raw_slots = []
        for character, technique in self.slot_rows:
            text = character.text().strip()
            char_id = self._reverse_template.get(text, text)
            tech = technique.currentData()
            raw_slots.append([char_id, 0 if tech is None else tech])
        updated = {
            "name": self.name_edit.text().strip(),
            "members": compact_preset_members(raw_slots),
        }
        slot_num = self._drafts[self._current_index].get("slot")
        if isinstance(slot_num, int) and not isinstance(slot_num, bool) and slot_num > 0:
            updated["slot"] = slot_num
        self._drafts[self._current_index] = updated
        if 0 <= self._current_index < self.preset_selector.count():
            self.preset_selector.setItemText(
                self._current_index,
                self._entry_display_text(self._current_index, self._drafts[self._current_index]),
            )

    def _set_editor_visible(self, visible: bool):
        self.empty_label.setVisible(not visible)
        self.name_label.setVisible(visible)
        self.name_edit.setVisible(visible)
        self.delete_button.setEnabled(visible)
        self.preset_selector.setEnabled(visible)
        for label, (character, technique) in zip(self._slot_labels, self.slot_rows):
            label.setVisible(visible)
            character.setVisible(visible)
            technique.setVisible(visible)

    def _load_current_into_editor(self):
        has_item = 0 <= self._current_index < len(self._drafts)
        self._set_editor_visible(has_item)
        if not has_item:
            return
        entry = self._drafts[self._current_index]
        with QSignalBlocker(self.name_edit):
            self.name_edit.setText(entry.get("name", ""))
        members = entry.get("members", ())
        for slot, (character, technique) in enumerate(self.slot_rows):
            raw, count = members[slot] if slot < len(members) else ("", 0)
            display = self.template.get(raw, raw)
            with QSignalBlocker(character):
                if character.findText(display) >= 0:
                    character.setCurrentText(display)
                else:
                    character.setCurrentIndex(-1)
                    character.setText(display)
            with QSignalBlocker(technique):
                idx = technique.findData(count)
                technique.setCurrentIndex(idx if idx >= 0 else technique.findData(0))

    def _on_preset_selected(self, index: int):
        if index < 0 or index >= len(self._drafts):
            return
        if index == self._current_index:
            return
        self._commit_editor_to_draft()
        self._current_index = index
        self._load_current_into_editor()

    def _on_name_changed(self, text: str):
        if not 0 <= self._current_index < len(self._drafts):
            return
        self._drafts[self._current_index]["name"] = text.strip()
        if 0 <= self._current_index < self.preset_selector.count():
            self.preset_selector.setItemText(
                self._current_index,
                self._entry_display_text(self._current_index, self._drafts[self._current_index]),
            )

    def _add_preset(self):
        self._commit_editor_to_draft()
        name = next_default_preset_name(entry.get("name", "") for entry in self._drafts)
        self._drafts.append({"name": name, "members": [["", -1]]})
        self._draft_origins.append("")
        self._current_index = len(self._drafts) - 1
        self._rebuild_selector()
        self._load_current_into_editor()

    def _import_existing_teams(self):
        self._commit_editor_to_draft()
        existing_teams = collect_existing_challenge_teams(cfg)
        existing_signatures = {
            tuple((str(slot[0]).strip(), slot[1]) for slot in entry.get("members", ()))
            for entry in self._drafts
        }
        added = 0
        for members in existing_teams:
            compacted = compact_preset_members(members)
            signature = tuple((slot[0], slot[1]) for slot in compacted)
            if signature in existing_signatures:
                continue
            name = next_default_preset_name(entry.get("name", "") for entry in self._drafts)
            self._drafts.append({"name": name, "members": compacted})
            self._draft_origins.append("")
            existing_signatures.add(signature)
            added += 1
        if added:
            self._current_index = len(self._drafts) - added
            self._rebuild_selector()
            self._load_current_into_editor()
            InfoBar.success(
                title=tr("已导入现有配队"),
                content=tr("共导入 {count} 个编队，请核对编队名称是否与游戏内一致。").format(count=added),
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=3000,
                parent=self,
            )
        else:
            InfoBar.info(
                title=tr("没有新的配队可导入"),
                content=tr("现有配队均已在预设编队库中，或尚未配置有效队伍。"),
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=2500,
                parent=self,
            )

    def _delete_current_preset(self):
        if not 0 <= self._current_index < len(self._drafts):
            return
        self._drafts.pop(self._current_index)
        self._draft_origins.pop(self._current_index)
        if not self._drafts:
            self._current_index = -1
        else:
            self._current_index = min(self._current_index, len(self._drafts) - 1)
        self._rebuild_selector()
        self._load_current_into_editor()

    def values(self) -> list[dict]:
        self._commit_editor_to_draft()
        return deepcopy(self._drafts)

    def renamed_map(self) -> dict[str, str]:
        """返回本次编辑中被改名的既有编队映射 ``{旧名称: 新名称}``。"""
        self._commit_editor_to_draft()
        renamed: dict[str, str] = {}
        for origin, entry in zip(self._draft_origins, self._drafts):
            old_name = str(origin or "").strip()
            new_name = str(entry.get("name", "") or "").strip()
            if old_name and new_name and old_name != new_name:
                renamed[old_name] = new_name
        return renamed

    def validate_inputs(self) -> bool:
        detail = validate_preset_library_detail(self.values())
        if detail is not None:
            error_text = translate_preset_error(*detail, character_names=self.template)
            InfoBar.error(
                title=tr("输入错误"),
                content=error_text,
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=3000,
                parent=self,
            )
            return False
        return True

    def accept(self):
        if self.validate_inputs():
            _cleanup_infobars(self)
            super().accept()

    def reject(self):
        _cleanup_infobars(self)
        super().reject()


class ChallengePresetTeamsCard(SettingCard):
    """逐光捡金页顶部的游戏内预设编队库管理卡（支持一键同步与手动编辑）。"""

    def __init__(self, icon, title, parent=None):
        self.dialog_title = title
        super().__init__(icon, title, "", parent)
        self.sync_button = PushButton(tr("立即同步"), self)
        self.button = PushButton(tr("管理"), self)
        self.hBoxLayout.addWidget(self.sync_button, 0, Qt.AlignmentFlag.AlignRight)
        self.hBoxLayout.addSpacing(8)
        self.hBoxLayout.addWidget(self.button, 0, Qt.AlignmentFlag.AlignRight)
        self.hBoxLayout.addSpacing(16)
        self.sync_button.clicked.connect(self._sync)
        self.button.clicked.connect(self._edit)
        self.refresh()

    def refresh(self):
        presets = normalize_preset_library(cfg.get_value("challenge_preset_teams", []))
        names = [entry["name"] for entry in presets if entry.get("name")]
        if not names:
            description = tr("尚未同步预设编队；可点击「立即同步」读取游戏内编队、点击「管理」手动录入，或开启自动同步")
        else:
            preview = "、".join(names[:4]) + ("…" if len(names) > 4 else "")
            sync_ts = cfg.get_value("challenge_preset_sync_timestamp", 0)
            sync_time = ""
            if isinstance(sync_ts, (int, float)) and not isinstance(sync_ts, bool) and sync_ts > 0:
                try:
                    sync_time = f"（{datetime.datetime.fromtimestamp(sync_ts).strftime('%m-%d %H:%M')}）"
                except (OSError, OverflowError, ValueError):
                    sync_time = ""
            description = tr("已录入 {count} 个编队{sync_time}：{names}").format(
                count=len(names), sync_time=sync_time, names=preview,
            )
        self.contentLabel.setText(description)

    def _sync(self):
        from tasks.base.tasks import start_task
        start_task("preset_sync")

    def _edit(self):
        dialog = ChallengePresetTeamsDialog(self.window())
        if dialog.exec():
            updates = build_manual_preset_updates(cfg, dialog.values(), dialog.renamed_map())
            cfg.set_values(updates)
            self.refresh()
