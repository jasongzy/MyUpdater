import os
import sys
from functools import partial
from tempfile import NamedTemporaryFile

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(ROOT_DIR)
import utils.file_io as file_io
from utils.github_release import GitHubRelease

# https://github.com/Ray-lea/Argus

ID = "argus"
REPO = "Ray-lea/Argus"
FILENAME = "Argus_x64.exe"

app = GitHubRelease(REPO)
init = partial(app.init, ID, FILENAME)


def update(verbose: bool = True) -> int:
    try:
        with NamedTemporaryFile(dir=app.local_dir, prefix="Argus_", suffix=".tmp", delete=False) as tmp:
            tmp_file = tmp.name
        try:
            proxy = file_io.get_config("common", "proxy_dict")
            if file_io.downloader(app.release_file_url, tmp_file, proxy, verbose=verbose, overwrite=True):
                return -1
            info = file_io.getFileProperties(tmp_file)
            if (info["StringFileInfo"] or {}).get("ProductVersion") != app.latest_version.removeprefix("v"):
                print("校验失败，请重新下载！")
                return -1
            if os.path.isfile(app.exe_path) and file_io.send2trash(os.path.abspath(app.exe_path)):
                print(f"旧版 {FILENAME} 移入回收站失败。")
                return -1
            os.rename(tmp_file, app.exe_path)
            app.local_version = info["FileVersion"]
        finally:
            if os.path.exists(tmp_file):
                os.remove(tmp_file)
    except OSError as e:
        print(f"{file_io.get_config(ID, 'name', ID)} 更新失败：{e}")
        return -1
    print(f"{file_io.get_config(ID, 'name', ID)} {app.local_version} 更新成功！")
    return 0


if __name__ == "__main__":
    if file_io.update_config(os.path.join(ROOT_DIR, "config.ini")):
        sys.exit(1)
    init()
    app.update_interact(update)
