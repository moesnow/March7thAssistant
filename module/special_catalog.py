"""专项任务的目录：限时活动和奖励领完就不用再开的玩法。

它们不加入完整运行，在侧栏「专项任务」页单独运行。这里的文字都是中文原文（msgid），显示时再 tr()；
翻译工具按位置读取 SpecialTask 的说明、菜单名和运行前须知（见 tools/i18n 的 constructors）。
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from module.content_pages import PAGE_BY_ID

# 活动公告按国服服务器时间（北京时间）写结束时间。
SERVER_TIME = timezone(timedelta(hours=8))


def now():
    """现在的服务器时间，判断限时活动结束了没有都以它为准。"""
    return datetime.now(SERVER_TIME)


@dataclass(frozen=True)
class SpecialTask:
    id: str  # 也是 module.content_pages 里的页面 ID
    description: str
    actions: tuple[str, ...]  # 任务 ID，第一项是「立即运行」默认执行的
    labels: tuple[str, ...]  # 和 actions 一一对应的菜单名
    notes: tuple[str, ...] = ()  # 运行前要自己确认、程序判断不了的事
    requires: tuple[str, ...] = ("local", "pc")  # 程序能核对的条件：local 本地客户端，pc 电脑版游戏界面
    ends: datetime | None = None  # 限时活动按公告的结束时间（服务器时间）；常驻玩法留空
    doc: str = ""  # 「完整说明」的链接

    @property
    def page(self):
        return PAGE_BY_ID[self.id]

    @property
    def name(self):
        return self.page.name

    @property
    def icon(self):
        return self.page.icon

    @property
    def action(self):
        return self.actions[0]

    @property
    def menu(self):
        return tuple(zip(self.actions, self.labels))

    @property
    def done_key(self):
        """标为已领完的时间（按账号保存），0 表示还没领完。"""
        return f"{self.id}_done_at"

    def ended(self, at=None):
        return self.ends is not None and (at or now()) > self.ends

    def days_left(self, at=None):
        """离结束还剩几天，按服务器时间的日期算；0 表示今天结束。"""
        today = (at or now()).astimezone(SERVER_TIME).date()
        return (self.ends.astimezone(SERVER_TIME).date() - today).days

    @property
    def deadline(self):
        """页头显示的截止时间，和公告一样按服务器时间写。"""
        return self.ends.astimezone(SERVER_TIME).strftime("%m-%d %H:%M")


SPECIAL_TASKS = (
    # 限时活动排在前面，过了结束时间会自动收进「已领完 · 已结束」。
    SpecialTask(
        "dreamland",
        "自动完成「二相乐园游梦记」（「嗯呢」乐园交响！）：推进剧情 10 关、无尽模式第 3 波、基地趣闻与狸狸情报网帖子，并领取奖励。",
        ("dreamland",),
        ("立即运行",),
        (
            "需先解锁「深潜探索」中的「二维市区」",
            "打完 3-4 后尾声「回旋」需手动跑图找艾莲，程序会在此停住提示，跑完后再运行一次即可继续无尽与领奖",
            "中途异常或停止时，处理完当前画面后再运行即可按实时进度接续（已通关卡不重打；无尽模式停在局内会先结算再补波次）",
            "游戏语言用简体中文，先停在大世界、活动札记或活动界面内",
        ),
        requires=("pc",),
        ends=datetime(2027, 2, 1, 3, 59, tzinfo=SERVER_TIME),
    ),
    SpecialTask(
        "kitchen",
        "自动完成「剧场版绒绒号：欢闹厨房」：升级店铺、营业到终局，再到神的甜品店营业一轮。",
        ("kitchen",),
        ("立即运行",),
        ("先进入游戏，停在大世界、活动札记或厨房里", "游戏语言用简体中文"),
        requires=("pc",),
        ends=datetime(2026, 12, 23, 3, 59, tzinfo=SERVER_TIME),
    ),
    SpecialTask(
        "unknowable",
        "用权杖构筑挑战分形档案和庸众集，领取一次性奖励。",
        ("unknowable", "unknowabletemp"),
        ("按设置运行", "中途接管"),
        ("推荐1号位放少女体型远程普攻角色", "游戏语言用简体中文", "庸众集要先在游戏里完成「混沌涟漪」剧情"),
        requires=("pc",),
        doc="doc:Unknowable",
    ),
)
BY_ID = {task.id: task for task in SPECIAL_TASKS}
BY_ACTION = {action: task for task in SPECIAL_TASKS for action in task.actions}
