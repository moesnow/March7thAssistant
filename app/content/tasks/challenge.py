from qfluentwidgets import FluentIcon as FIF

from app.common.icon import UiIcon
from app.card.expandable_switch_setting_card import ExpandableTimestampSwitchSettingCard
from app.card.switchsettingcard1 import SwitchSettingCard1
from app.challenge_config_dialog import ChallengeConfigCard
from app.challenge_preset_dialog import ChallengePresetTeamsCard
from module.localization import tr


def build(host):
    host.challengePresetAutoSyncCard = SwitchSettingCard1(
        FIF.SYNC,
        tr("进入游戏时自动同步预设编队"),
        tr("开启后，每次启动并进入游戏时自动识别「编队」页中的编队名称与 1~4 号位成员，并保留已设置的秘技顺序"),
        "challenge_preset_auto_sync_enable",
        parent=host.card_parent,
    )
    host.challengePresetTeamsCard = ChallengePresetTeamsCard(
        UiIcon.PEOPLE_TEAM,
        tr("游戏内预设编队库"),
        parent=host.card_parent,
    )
    host.forgottenhallEnableCard = ExpandableTimestampSwitchSettingCard(
        "forgottenhall_enable",
        "forgottenhall_timestamp",
        UiIcon.TARGET_ARROW,
        tr('启用混沌回忆'),
        tr("上次运行混沌回忆的时间"),
        "",
        parent=host.card_parent,
    )
    host.forgottenhallConfigCard = ChallengeConfigCard(
        UiIcon.PEOPLE_TEAM,
        tr("混沌回忆配置"), "forgottenhall", 12,
        parent=host.card_parent,
    )
    host.purefictionEnableCard = ExpandableTimestampSwitchSettingCard(
        "purefiction_enable",
        "purefiction_timestamp",
        UiIcon.TARGET_ARROW,
        tr('启用虚构叙事'),
        tr("上次运行虚构叙事的时间"),
        "",
        parent=host.card_parent,
    )
    host.purefictionConfigCard = ChallengeConfigCard(
        UiIcon.PEOPLE_TEAM,
        tr("虚构叙事配置"), "purefiction", 4,
        parent=host.card_parent,
    )
    host.ApocalypticEnableCard = ExpandableTimestampSwitchSettingCard(
        "apocalyptic_enable",
        "apocalyptic_timestamp",
        UiIcon.TARGET_ARROW,
        tr('启用末日幻影'),
        tr("上次运行末日幻影的时间"),
        "",
        parent=host.card_parent,
    )
    host.ApocalypticConfigCard = ChallengeConfigCard(
        UiIcon.PEOPLE_TEAM,
        tr("末日幻影配置"), "apocalyptic", 4,
        parent=host.card_parent,
    )
    return host.finish("challenge", (
        ("forgottenhallEnableCard", ('forgottenhallConfigCard',)),
        ("purefictionEnableCard", ('purefictionConfigCard',)),
        ("ApocalypticEnableCard", ('ApocalypticConfigCard',)),
    ))
