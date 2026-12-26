"""首次配置中可修正的选择和未能完整应用的设置。"""
from module.overview.run_data import Outcome


class InvalidSelection(ValueError):
    """保存前检查发现的选项问题，区别于读写配置时的 ValueError。"""


class SetupWarning(Outcome):
    """需要用户先处理的限制或部分结果，仍停留在当前步骤。"""

    def __init__(self, text: str):
        super().__init__(False, text)
