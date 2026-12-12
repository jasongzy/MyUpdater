import os
import sys

sys.path.append("..")
import utils.file_io as file_io
from utils.github_release import GitHubRelease

# https://github.com/kmvan/x-prober

ID = "xprober"
REPO = "kmvan/x-prober"

app = GitHubRelease(REPO)


def get_prober_version():
    local_version = "0.0.0.0"
    global current_filename
    current_filename = None
    for item in os.listdir(app.local_dir):
        if item.startswith("xprober_") and (not item.endswith(".old")):
            current_filename = item
    if not current_filename:
        print("未找到 X Prober 本地版本！")
    else:
        version = os.path.splitext(current_filename)[0].split("_")[1]
        if version:
            local_version = version
        else:
            print("未找到 X Prober 本地版本！")
    return local_version


def init(check_release: bool = True) -> None:
    app.local_dir = file_io.get_config(ID, "path")
    if not os.path.isdir(app.local_dir):
        print(f'本地目录配置有误："{app.local_dir}" 不存在！')
        return
    app.local_version = get_prober_version()
    if current_filename:
        app.exe_path = os.path.join(app.local_dir, current_filename)
    if check_release:
        app.check_app_release(ID)


def update(verbose: bool = True) -> int:
    old_exist = bool(current_filename)
    if old_exist:
        old_file = os.path.join(app.local_dir, current_filename)
    new_file = os.path.join(app.local_dir, f"xprober_{app.latest_version}.php")
    if file_io.downloader(app.release_file_url, new_file, file_io.get_config("common", "proxy_dict"), verbose=verbose):
        return -1
    if old_exist:
        file_io.send2trash(old_file)
    app.local_version = get_prober_version()
    if app.is_latest() == 1:
        print(f"{file_io.get_config(ID, 'name', ID)} {app.local_version} 更新成功！")
        return 0
    else:
        print("校验失败，请重新下载！")
        return -1


if __name__ == "__main__":
    if file_io.update_config("../config.ini"):
        sys.exit(1)
    init()
    app.update_interact(update)
