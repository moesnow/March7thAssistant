"""生成日语 OCR 词典。仓库根目录运行 python tools/update_game_text.py。

首次运行下载固定版本并缓存到 temp/game_text，也可用 --maps 指定离线 TextMap
目录。全量对齐结果和歧义清单仅供开发查阅，运行时不下载或解析原始游戏数据。
"""
import argparse
import ast
import gzip
import hashlib
import json
import re
import sys
import urllib.request
from collections import defaultdict
from pathlib import Path

from ruamel.yaml import YAML

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from utils.paths import GAME_TEXT_CACHE

CACHE = ROOT / GAME_TEXT_CACHE
VERSION = "dde48a7383175f4f12782d145f57c3054d3a5c93"
HASHES = {
    "CHS": "6d88b483b2167584519c4720f393338ad79209588de0cb0a5e8b827102cbda6d",
    "JP": "9ff3a36cf56e4909c497be296e367a4e2b02bd575e8f978555dd0d74ec18794a",
}
OUTPUT = ROOT / "assets/config/game_text_ja.json"


def read_map(lang, folder):
    name = f"TextMap{lang}.json"
    if folder:
        return json.loads((folder / name).read_bytes())
    path = CACHE / VERSION / name
    if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == HASHES[lang]:
        return json.loads(path.read_bytes())
    url = f"https://raw.githubusercontent.com/DimbreathBot/TurnBasedGameData/{VERSION}/TextMap/{name}"
    with urllib.request.urlopen(url, timeout=120) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != HASHES[lang]:
        raise ValueError(f"{name} 校验失败")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return json.loads(data)


def literals(code):
    for node in ast.walk(ast.parse(code)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.value


def config_strings(obj):
    if isinstance(obj, dict):
        for key, value in obj.items():
            yield key
            yield from config_strings(value)
    elif isinstance(obj, list):
        for item in obj:
            yield from config_strings(item)
    elif isinstance(obj, str):
        if "_element(" in obj:
            yield from literals(obj.strip())
        else:
            yield from (s.strip() for s in obj.split(";"))


def project_terms():
    terms = set()
    for folder in ("tasks", "module"):
        for path in (ROOT / folder).rglob("*.py"):
            terms.update(literals(path.read_text(encoding="utf-8-sig")))
    config = ROOT / "assets/config"
    for name in ("character_names", "instance_names", "instance_drops", "screens", "task_mappings"):
        terms.update(config_strings(json.loads((config / f"{name}.json").read_bytes())))
    for path in (config / "workflows").rglob("workflow.yaml"):
        terms.update(config_strings(YAML(typ="safe").load(path)))
    # 单字常为截断的 OCR 关键词，在剧情中命中同字不能证明译文适用。
    return {s for s in terms if isinstance(s, str) and len(s) > 1 and re.search(r"[\u3400-\u9fff]", s)}


def pc_text(s):
    # 同一条游戏文本可能同时携带手柄、触屏和键鼠版本。
    s = re.sub(r"\{LAYOUT_(\w+)#([^{}]*)\}", lambda m: m[2] if m[1] == "KEYBOARD" else "", s)
    return re.sub(r"</?(?:color|size|b|i)(?:=[^>]*)?>", "", s).strip()


def generate(chs, jp, terms, overrides, archive):
    pairs = defaultdict(set)
    count = 0
    with gzip.open(archive, "wt", encoding="utf-8", compresslevel=3) as stream:
        for key, original in chs.items():
            if key not in jp:
                continue
            translated = jp[key]
            stream.write(json.dumps([key, original, translated], ensure_ascii=False) + "\n")
            count += 1
            cn = pc_text(original)
            if cn in terms:
                ja = pc_text(translated)
                if ja and not re.search(r"[{}<>]|#\d|\\n", ja):
                    pairs[cn].add(ja)
    if not count:
        raise ValueError("没有可对齐的中日文本，请检查 TextMap 版本")
    # 保留所有候选供复核。多译词未经筛选不能直接用于点击。
    pending = {s: sorted(pairs[s]) for s in terms - overrides.keys() if len(pairs[s]) > 1}
    result = {s: sorted(v) for s, v in pairs.items() if len(v) == 1}
    for s, values in overrides.items():
        if not isinstance(values, list) or not all(isinstance(v, str) and v.strip() for v in values):
            raise ValueError(f"无效的日语别名 {s}")
        if values:
            result[s] = values
        else:
            result.pop(s, None)
    return count, result, pending


def update(maps=None, *, check=False):
    CACHE.mkdir(parents=True, exist_ok=True)
    overrides = json.loads((ROOT / "assets/config/game_text_overrides.json").read_bytes())["ja_JP"]
    count, result, pending = generate(read_map("CHS", maps), read_map("JP", maps),
                                      project_terms(), overrides, CACHE / "aligned.jsonl.gz")
    (CACHE / "ambiguous.json").write_text(json.dumps(pending, ensure_ascii=False, sort_keys=True, indent=2), encoding="utf8")
    lines = [json.dumps(s, ensure_ascii=False) + ": " + json.dumps(result[s], ensure_ascii=False) for s in sorted(result)]
    data = "{\n    " + ",\n    ".join(lines) + "\n}\n"
    if check:
        if OUTPUT.read_text(encoding="utf8") != data:
            raise SystemExit("请运行 python tools/update_game_text.py 更新词典")
    else:
        OUTPUT.write_text(data, encoding="utf8", newline="\n")
    print(f"对齐 {count} 条，生成 {len(result)} 词，未决多译 {len(pending)} 词。详见 {CACHE}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--maps", type=Path, help="同一版本的 TextMapCHS.json 和 TextMapJP.json 所在目录")
    parser.add_argument("--check", action="store_true", help="检查已提交词典是否最新")
    args = parser.parse_args()
    update(args.maps, check=args.check)
