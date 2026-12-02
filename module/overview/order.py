"""总览「调整顺序」的草稿。只有保存会写入设置；和默认顺序相同时存空列表，以后默认顺序变了也跟着变。"""
from contextlib import contextmanager
from pathlib import Path

from module.localization import tr
from . import plan

# 已停用的三星光锥叠加不在列表里显示，保存时按默认位置排回末日幻影后面。
HIDDEN = ("lc3",)


@contextmanager
def _edit_lock(config):
    if hasattr(config, "config_path") and hasattr(config, "_load_config"):
        from utils.data_files import data_lock
        with data_lock(Path(config.config_path).absolute().parent, name=".overview-order.lock", timeout=0.5):
            config._load_config(save=False)
            yield
    else:
        yield


class OrderEditor:
    def __init__(self, config):
        self._config = config
        self._original = plan.unit_order(config)
        self.items = [key for key in self._original if key not in HIDDEN]

    def can_move(self, index, offset):
        """每日实训留在日常准备后面：清体力、历战余响和借支援完成的实训卡片要先做完。"""
        destination = index + offset
        if not (0 <= index < len(self.items) and 0 <= destination < len(self.items)):
            return False
        moved = list(self.items)
        moved.insert(destination, moved.pop(index))
        return moved.index("prepare") < moved.index("daily")

    def move(self, index, offset):
        if not self.can_move(index, offset):
            raise IndexError("完整运行顺序的位置无效")
        self.items.insert(index + offset, self.items.pop(index))

    def reset(self):
        self.items = [key for key in plan.ORDER_UNITS if key not in HIDDEN]

    def order(self):
        return plan.order_units(self.items)

    def is_default(self):
        return self.order() == plan.ORDER_UNITS

    def save(self):
        order = self.order()
        if getattr(self._config, "writes_suspended", False) or getattr(self._config, "_readonly", False):
            raise ValueError(tr("配置写入已暂停，请恢复后再保存。"))
        with _edit_lock(self._config):
            if plan.unit_order(self._config) != self._original:
                raise ValueError(tr("完整运行顺序已在其他窗口修改，请重新打开调整。"))
            self._config.set_value(plan.ORDER_KEY, [] if order == plan.ORDER_UNITS else list(order))
        self._original = order
