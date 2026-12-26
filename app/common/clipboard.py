"""Qt 界面中需要确认复制结果的操作。"""
from PySide6.QtGui import QGuiApplication


def copy_text(text: str) -> bool:
    """setText 不返回结果，读回确认内容，允许系统转换换行符。"""
    try:
        clipboard = QGuiApplication.clipboard()
        if clipboard is None:
            return False
        clipboard.setText(text)
        return clipboard.text().replace("\r\n", "\n") == text.replace("\r\n", "\n")
    except RuntimeError:
        return False
