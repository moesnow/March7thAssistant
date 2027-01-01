"""Release 清单脚本的命令行入口：管道固定用 UTF-8，不随系统代码页变化。"""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


UPDATE_DIR = Path(__file__).resolve().parents[3] / "module" / "update"


def run_script(name: str, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    # 复现英文 Windows（CI）的管道编码，本机不论什么系统都能测到。
    env = {**os.environ, "PYTHONIOENCODING": "cp1252"}
    return subprocess.run(
        [sys.executable, str(UPDATE_DIR / name), *args],
        input=stdin, env=env, capture_output=True, text=True, encoding="utf-8", check=False,
    )


@pytest.mark.parametrize("name", ["announcement_manifest.py", "redemption_manifest.py", "release_manifest.py"])
def test_help_prints_chinese(name: str):
    result = run_script(name, "--help")
    assert result.returncode == 0, result.stderr
    assert "注释" in result.stdout


def test_verify_reads_utf8_release_json(tmp_path: Path):
    announcements = tmp_path / "announcements.json"
    announcements.write_text("[]", encoding="utf-8")
    # 「名」的 UTF-8 字节里有 cp1252 没定义的值，按系统代码页读会直接报错。
    release = json.dumps({"body": "改名日志"}, ensure_ascii=False)
    result = run_script("announcement_manifest.py", "verify", "--announcements", str(announcements), stdin=release)
    assert result.returncode == 0, result.stderr
