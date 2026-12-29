import time
import requests
import concurrent.futures
from module.config import cfg


class FastestMirror:
    @staticmethod
    def get_github_mirror(download_url):
        return f"{download_url}"

    @staticmethod
    def get_github_api_mirror(user, repo, latest=True):
        if latest:
            return f"https://api.github.com/repos/{user}/{repo}/releases/latest"
        return f"https://api.github.com/repos/{user}/{repo}/releases"

    @staticmethod
    def get_pypi_mirror(timeout=5):
        return FastestMirror.find_fastest_mirror(cfg.pypi_mirror_urls, timeout)

    @staticmethod
    def find_fastest_mirror(mirror_urls, timeout=5):
        """测速并找到最快的镜像。"""
        def check_mirror(mirror_url):
            try:
                start_time = time.monotonic()
                response = requests.head(mirror_url, timeout=timeout, allow_redirects=True)
                end_time = time.monotonic()
                if response.status_code == 200:
                    return mirror_url, end_time - start_time
            except Exception:
                pass
            return None, None

        with concurrent.futures.ThreadPoolExecutor() as executor:
            futures = [executor.submit(check_mirror, url) for url in mirror_urls]
            fastest_mirror, _ = min((future.result() for future in concurrent.futures.as_completed(futures)), key=lambda x: (x[1] is not None, x[1]), default=(None, None))

        return fastest_mirror if fastest_mirror else mirror_urls[0]
