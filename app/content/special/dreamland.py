"""二相乐园游梦记专项任务页面设置项。"""
from app.card.switchsettingcard1 import SwitchSettingCard1
from app.common.icon import UiIcon
from module.localization import tr


def build(host):
    host.dreamlandSkipStoryCard = SwitchSettingCard1(
        UiIcon.PEOPLE_CHAT,
        tr("跳过剧情"),
        tr("开启后自动跳过活动过场、剧情对话与趣闻；默认关闭，遇到剧情时等待看完后自动继续。本期剧情挺有意思的，不建议跳过"),
        "dreamland_skip_story",
        parent=host.card_parent,
    )
    return host.finish("dreamland")
