from qfluentwidgets import FluentIcon as FIF

from app.card.comboboxsettingcard2 import ComboBoxSettingCard2
from app.card.expandable_switch_setting_card import ExpandableSwitchSettingCard
from app.card.rangesettingcard1 import RangeSettingCard1
from app.card.spinboxsettingcard1 import SpinBoxSettingCard1
from app.card.switchsettingcard1 import SwitchSettingCard1
from app.common.icon import UiIcon
from module.localization import tr
from module.search.setting_text import choice_texts


def build(host):
    host.unknowableModeCard = ComboBoxSettingCard2(
        "unknowable_mode",
        UiIcon.OPTIONS,
        tr("玩法"),
        tr("分形档案可以选难题和次数；庸众集按顺序挑战六关，跳过已打勾的关卡"),
        texts=choice_texts("unknowable_mode"),
        parent=host.card_parent,
    )
    host.unknowableTendencyCard = ComboBoxSettingCard2(
        "unknowable_tendency",
        UiIcon.TARGET,
        tr("演算倾向"),
        tr("新开局时选择；继续已有对局时沿用那一局的倾向"),
        texts=choice_texts("unknowable_tendency"),
        parent=host.card_parent,
    )
    host.unknowableTeamNumberCard = SpinBoxSettingCard1(
        "unknowable_team_number",
        UiIcon.PEOPLE_TEAM,
        tr("预设队伍"),
        tr("角色槽全空时下载这一队；已有角色就沿用当前编队"),
        default=1,
        minimum=1,
        maximum=19,
        parent=host.card_parent,
    )
    host.unknowableDifficultyCard = RangeSettingCard1(
        "unknowable_difficulty",
        [0, 6],
        UiIcon.GAUGE,
        tr("难题等级"),
        tr("没解锁时自动用已解锁的最高等级"),
        parent=host.card_parent,
    )
    host.unknowableCountCard = SpinBoxSettingCard1(
        "unknowable_count",
        UiIcon.REPEAT,
        tr("目标通关次数"),
        tr("只算通关，战败和重开不计"),
        default=1,
        minimum=1,
        maximum=99,
        parent=host.card_parent,
    )
    host.unknowableFourthPlaneCard = SwitchSettingCard1(
        UiIcon.CROWN,
        tr("挑战第四位面"),
        tr("第三位面获胜后继续；额外轮次不够时正常结算退出"),
        "unknowable_fourth_plane",
        parent=host.card_parent,
    )
    host.unknowableRetryDefeatCard = SwitchSettingCard1(
        UiIcon.REFRESH,
        tr("战败后继续下一轮"),
        tr("直到达到通关次数，不占用异常重开次数；每局重新计时"),
        "unknowable_retry_defeat",
        parent=host.card_parent,
    )
    host.unknowableWorkbenchCard = ExpandableSwitchSettingCard(
        "unknowable_workbench",
        UiIcon.CUBE,
        tr("使用造物调试台"),
        tr("改装权杖、合成和覆写组件，顺路推进「重整模型」累计目标"),
        parent=host.card_parent,
    )
    host.unknowableRewriteLimitCard = SpinBoxSettingCard1(
        "unknowable_rewrite_limit",
        FIF.EDIT,
        tr("本次最多覆写几次"),
        tr("0 表示不覆写；会先留够后面改装权杖要用的碎片"),
        default=20,
        minimum=0,
        maximum=99,
        parent=host.card_parent,
    )
    host.unknowableTimeLimitCard = SpinBoxSettingCard1(
        "unknowable_time_limit",
        UiIcon.TIMER,
        tr("单局时限"),
        tr("每局挑战的分钟数，0 表示不限时"),
        default=240,
        parent=host.card_parent,
    )
    host.unknowableMaxRestartsCard = SpinBoxSettingCard1(
        "unknowable_max_restarts",
        UiIcon.HISTORY,
        tr("异常重开上限"),
        tr("识别或操作出错、对局没法继续时，最多结算重开几次"),
        default=3,
        minimum=0,
        maximum=99,
        parent=host.card_parent,
    )
    return host.finish("unknowable", (
        ("unknowableWorkbenchCard", ("unknowableRewriteLimitCard",)),
    ))
