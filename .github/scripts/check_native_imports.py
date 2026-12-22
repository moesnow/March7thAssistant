"""导入当前环境里所有带二进制扩展的依赖，确认这个平台的轮子既装得上也加载得了。

CI 在 Linux ARM64 上运行（.github/workflows/13.check_arm64_dependencies.yml）：以前出现过依赖没有 ARM64 的轮子，
Docker 和源码运行的用户装不上。纯 Python 的包与平台无关，这里不导入（其中有的在没有显示器的环境里一导入就报错）。
"""
import importlib
import importlib.metadata as metadata
import sys

NATIVE_SUFFIXES = (".so", ".pyd", ".dylib")
SKIPPED_NAMES = {"test", "tests", "docs", "examples", "benchmarks"}
# 只导入包本身不会加载 Qt 的动态库，再导入这几个模块确认 Qt 能在这个平台上加载。
EXTRA_MODULES = {"PySide6": ("PySide6.QtCore", "PySide6.QtGui", "PySide6.QtWidgets")}


def top_level_modules(dist):
    """按实际安装的文件找顶层模块；top_level.txt 不可靠（pywin32、shiboken6 都列了导入不了的旧名字）。"""
    names = set()
    for file in dist.files or ():
        head = file.parts[0] if file.parts else ""
        if head.endswith((".dist-info", ".data")) or head in ("..", "__pycache__", "bin"):
            continue
        if len(file.parts) > 1:
            names.add(head)
        elif head.endswith(".py"):
            names.add(head[:-3])
        elif head.endswith(NATIVE_SUFFIXES):
            names.add(head.split(".")[0])
    return {name for name in names if name.isidentifier() and name not in SKIPPED_NAMES}


def main():
    native, failures = {}, []
    for dist in metadata.distributions():
        if any(str(file).endswith(NATIVE_SUFFIXES) for file in dist.files or ()):
            native[dist.metadata["Name"]] = top_level_modules(dist)
    modules = sorted({name for names in native.values() for name in names})
    for base, extras in EXTRA_MODULES.items():
        if base in modules:
            modules += extras
    for name in modules:
        try:
            importlib.import_module(name)
        except Exception as error:  # 任何导入错误都要列出来，不在第一个就停
            failures.append(f"{name}: {type(error).__name__}: {error}")
    print(f"{len(native)} 个带二进制扩展的依赖，导入 {len(modules)} 个模块：{', '.join(sorted(native))}")
    if failures:
        print("导入失败：", *failures, sep="\n  ", file=sys.stderr)
        return 1
    print("全部导入成功")
    return 0


if __name__ == "__main__":
    sys.exit(main())
