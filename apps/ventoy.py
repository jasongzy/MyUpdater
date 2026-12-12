import os
import sys

sys.path.append("..")
import utils.file_io as file_io
from utils.github_release import GitHubRelease

# https://github.com/ventoy/Ventoy

ID = "ventoy"
REPO = "ventoy/Ventoy"
TMP_DIR = os.environ.get("TEMP")
FILENAME = "Ventoy2Disk.exe"

app = GitHubRelease(REPO)


def get_ventoy_version():
    path = os.path.join(app.local_dir, "ventoy/version")
    local_version = "0.0.0.0"
    try:
        with open(path, "r") as f:
            local_version = f.readline().replace("\n", "")
    except:
        print("未找到 Ventoy 本地版本！")
    return local_version


def init(check_release: bool = True) -> None:
    app.local_dir = file_io.get_config(ID, "path")
    if not os.path.isdir(app.local_dir):
        print(f'本地目录配置有误："{app.local_dir}" 不存在！')
        return
    app.exe_path = os.path.join(app.local_dir, FILENAME)
    app.local_version = get_ventoy_version()
    if check_release:
        app.check_app_release(ID)


def update(verbose: bool = True) -> int:
    tmp_file = os.path.join(TMP_DIR, app.release_file_name)
    if file_io.downloader(app.release_file_url, tmp_file, file_io.get_config("common", "proxy_dict"), verbose=verbose):
        return -1
    whitelist = file_io.get_whitelist(ID)
    if file_io.empty_dir_interact(app.local_dir, True, whitelist, verbose=verbose) != 0:
        return -1
    file_io.unpack(tmp_file, app.local_dir)
    file_io.cut_dir(
        os.path.join(app.local_dir, f"ventoy-{str(app.latest_version[1:])}"),
        app.local_dir,
    )
    app.local_version = get_ventoy_version()
    if app.is_latest() == 1:
        os.remove(tmp_file)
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
