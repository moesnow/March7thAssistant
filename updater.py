import os
import sys
from utils.paths import init_process_paths


# 更新器/清理器只是旁观进程：只读取配置、绝不写入。
# 必须在导入 module.*（连带 module.config）之前声明，避免启动时与主程序并发写配置。
os.environ["MARCH7TH_CONFIG_READONLY"] = "1"

init_process_paths(__file__)

from module.tls_compat import enable_system_trust_if_needed

enable_system_trust_if_needed()

from module.update.helper_app import main


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
