"""专项任务的目录：限时活动和奖励领完就不用再开的玩法。

它们不加入完整运行，在侧栏「专项任务」页单独运行。这里的文字都是中文原文（msgid），显示时再 tr()；
翻译工具按位置读取 SpecialTask 的说明、菜单名和运行前须知（见 tools/i18n 的 constructors）。
"""
from dataclasses import dataclass
from datetime import date

from module.content_pages import PAGE_BY_ID


@dataclass(frozen=True)
class SpecialTask:
    id: str  # 也是 module.content_pages 里的页面 ID
    description: str
    actions: tuple[str, ...]  # 任务 ID，第一项是「立即运行」默认执行的
    labels: tuple[str, ...]  # 和 actions 一一对应的菜单名
    notes: tuple[str, ...] = ()  # 运行前要自己确认、程序判断不了的事
    requires: tuple[str, ...] = ("local", "pc")  # 程序能核对的条件：local 本地客户端，pc 电脑版游戏界面
    ends: date | None = None  # 限时活动按公告的结束日期；常驻玩法留空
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

    def ended(self, today=None):
        return self.ends is not None and (today or date.today()) > self.ends


SPECIAL_TASKS = (
    SpecialTask(
        "unknowable",
        "用权杖构筑挑战分形档案和庸众集，领取一次性奖励。",
        ("unknowable", "unknowabletemp"),
        ("按设置运行", "中途接管"),
        ("1 号位放远程普攻角色", "游戏语言用简体中文", "庸众集要先在游戏里完成「混沌涟漪」剧情"),
        requires=("pc",),
        doc="doc:Unknowable",
    ),
)
BY_ID = {task.id: task for task in SPECIAL_TASKS}
BY_ACTION = {action: task for task in SPECIAL_TASKS for action in task.actions}
