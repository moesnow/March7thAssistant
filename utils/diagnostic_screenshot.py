"""只在排查包的临时目录内生成去标识的失败截图。"""
import logging
from pathlib import Path
import re

from PIL import Image, ImageDraw

from utils import paths
from utils.data_files import linked
from utils.privacy import mask_pc_frame, mask_touch_frame


_LOGIN = re.compile(
    r"登[录錄入陆]|[账帐賬帳][户戶号號]|用[户戶]名|使用者名稱|手機號|手机号|邮箱|信箱|驗證|验证|密[码碼]|扫码|掃碼|"
    r"兑换码|兌換碼|rede(?:em|mption) code|"
    r"user\s*name|sign\s*in|log\s*in|account|password|verification\s*code|"
    r"サインイン|ログイン|パスワード|アカウント|認証|로그인|계정|인증|비밀번호", re.I)


def _login_failure(record):
    return bool(record.get("login_required") or str(record.get("reason", "")).startswith("account_")
                or record.get("task") == "redemption" or record.get("screenshot_step") == "redemption"
                or _LOGIN.search(str(record.get("error") or "")))


def _local_ocr(image):
    # 仅使用已经存在的模型，显式传路径避免 RapidOCR 自动下载或改动游戏的 OCR 配置。
    import rapidocr

    root = Path(rapidocr.__file__).parent / "models"
    # Windows 打包时只保留预加载的 MOBILE 模型，源码安装则可能只有随包提供的 infer 模型。
    stems = {"Det": "ch_PP-OCRv4_det", "Rec": "ch_PP-OCRv4_rec", "Cls": "ch_ppocr_mobile_v2.0_cls"}
    for variant in ("mobile", "infer"):
        models = {key: root / f"{stem}_{variant}.onnx" for key, stem in stems.items()}
        if all(model.is_file() for model in models.values()):
            break
    else:
        return None
    params = {f"{key}.model_path": str(model) for key, model in models.items()}
    params.update({"Global.use_cls": False, "Global.log_level": "error",
                   "EngineConfig.onnxruntime.intra_op_num_threads": 2})
    rows = rapidocr.RapidOCR(params=params)(image).to_json()
    return [(row["box"], (row["txt"], row["score"])) for row in rows or ()]


def _mask(image, scrub, login=False, layout=None):
    import cv2
    import numpy as np

    w, h = image.size
    # 先定位二维码，避免局部遮挡后无法检测。无需解码登录信息。
    found, boxes = cv2.QRCodeDetector().detectMulti(np.asarray(image.convert("L")))
    try:
        lines = None if login else _local_ocr(image)
    except Exception as exc:
        logging.getLogger(__name__).warning("截图文字识别不可用，改用整图打码（%s）", type(exc).__name__)
        lines = None
    login = login or any(_LOGIN.search(text) for _, (text, _) in lines or ())
    if not lines or login:
        # 登录框的标签和输入内容可能分属不同文字框。只保留布局，避免漏出整行凭据。
        size = (max(1, min(64, w // 20)), max(1, min(36, h // 20)))
        image.paste(image.resize(size, Image.Resampling.BOX).resize(image.size, Image.Resampling.NEAREST))
    draw = ImageDraw.Draw(image)
    # 电脑版和触屏版的 UID 位置不同，按配置里的界面版面遮；读不到配置时两套都遮。
    if layout != "pc_1080":
        mask_touch_frame(image, lines or None, cloud=True)
    if layout != "touch_720":
        mask_pc_frame(image, lines or None)

    def cover(points):
        xs, ys = zip(*points)
        draw.rectangle((min(xs) - 10, min(ys) - 6, max(xs) + 10, max(ys) + 6), fill="black")

    for box, (text, _) in lines or ():
        if scrub(text) != text or re.search(r"@|账号|帐号|验证码|密码|手机号|邮箱|token|password", text, re.I):
            cover(box)
    if found:
        for box in boxes:
            cover(box)
    return "masked" if lines and not login else "pixelated"


def export_screenshot(directory, raw_path, destination, scrub, *, record=None, legacy_directory=None, layout=None):
    """只接受错误截图目录的直属图片；记录里的路径不能用来读取任意本机文件。

    layout 是配置里的界面版面（pc_1080 或 touch_720），决定遮哪些位置；None 表示读不到配置。
    """
    if not isinstance(raw_path, str) or not raw_path or "\0" in raw_path:
        return "unavailable"
    path = Path(raw_path)
    if ".." in path.parts or ":" in path.name or path.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
        return "unavailable"
    # 迁移整体移动 logs，不会重写旧记录中的绝对路径。旧路径只用于比对目录，从不打开。
    relative = Path(paths.LOGS) / paths.SCREENSHOTS
    if path.parent not in (directory, legacy_directory, Path("."), relative, Path(paths.USERDATA) / relative):
        return "unavailable"
    source = directory / path.name
    try:
        if linked(directory) or linked(source) or not source.is_file():
            return "unavailable"
        with Image.open(source, formats=("PNG", "JPEG", "WEBP", "BMP")) as original:
            if original.width * original.height > 16_777_216:
                return "unavailable"
            image = Image.new("RGB", original.size)
            rgba = original.convert("RGBA")
            image.paste(rgba, mask=rgba.getchannel("A"))
        image.info.clear()  # 去掉 EXIF、PNG 文本、色彩配置等原图附带信息。
        status = _mask(image, scrub, _login_failure(record or {}), layout)
        image.save(destination, format="PNG")
        return status
    except Exception as exc:
        # 截图损坏或脱敏失败时保留其他日志，绝不回退到原图。
        logging.getLogger(__name__).warning("未能导出脱敏失败截图（%s）", type(exc).__name__)
        destination.unlink(missing_ok=True)
        return "unavailable"
