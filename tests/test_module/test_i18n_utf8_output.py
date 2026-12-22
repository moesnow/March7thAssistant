# coding:utf-8
"""工具输出编码守护：非 UTF-8 控制台（如 Windows CI 的 cp1252 管道）不得崩在中文输出上。"""
import io

from tools.i18n import ensure_utf8_output


class TestEnsureUtf8Output:
    def test_reconfigure_recovers_cjk_output(self):
        buf = io.BytesIO()
        stream = io.TextIOWrapper(buf, encoding="cp1252")
        ensure_utf8_output([stream])
        stream.write("警告: 测试")
        stream.flush()
        if stream.encoding != "utf-8":
            raise AssertionError("输出流应切换为 UTF-8")
        if "警告".encode("utf-8") not in buf.getvalue():
            raise AssertionError("中文应按 UTF-8 写出")

    def test_stream_without_reconfigure_is_safe(self):
        class Fake:
            def reconfigure(self, **kw):
                raise AttributeError("no reconfigure")

        ensure_utf8_output([Fake()])  # 不支持 reconfigure 的流不得抛异常

    def test_cli_check_survives_cp1252_stdout(self, monkeypatch):
        """回归：cp1252 环境下运行 check 不得因打印中文崩溃。

        这里只替换校验结果、不跑整套校验；仓库的翻译目录是否通过由 test_check_no_error 和 CI 的翻译作业负责。
        """
        import sys
        from tools.i18n import __main__ as cli

        for result, expected in ((([], ["文档译文缺失"]), 0), ((["位置占位符请改为命名占位符"], []), 1)):
            monkeypatch.setattr(cli, "run_checks", lambda result=result: result)
            out, err = io.BytesIO(), io.BytesIO()
            fake_out = io.TextIOWrapper(out, encoding="cp1252")
            fake_err = io.TextIOWrapper(err, encoding="cp1252")
            old_out, old_err = sys.stdout, sys.stderr
            try:
                sys.stdout, sys.stderr = fake_out, fake_err
                code = cli.main(["check"])
                fake_out.flush()
                fake_err.flush()
            finally:
                sys.stdout, sys.stderr = old_out, old_err
            if code != expected:
                raise AssertionError(f"check 应返回 {expected}，实际返回 {code}")
            printed = (out.getvalue() + err.getvalue()).decode("utf-8")
            if "校验" not in printed or (result[0] or result[1])[0] not in printed:
                raise AssertionError(f"中文结果应按 UTF-8 写出，实际输出：{printed!r}")
