import os
import sys
from functools import partial

sys.path.append("..")
import utils.file_io as file_io
from utils.github_release import GitHubRelease

# https://github.com/git-for-windows/git

ID = "portablegit"
REPO = "git-for-windows/git"
TMP_DIR = os.environ.get("TEMP")
FILENAME = "git-cmd.exe"

app = GitHubRelease(REPO, file_io.get_product_version)
init = partial(app.init, ID, FILENAME, fuzzy=True)


def write_git_version(version: str):
    if version.startswith("v"):
        version = version[1:]
    if not version.endswith("\n"):
        version += "\n"
    path = os.path.join(app.local_dir, ".cmderver")
    try:
        with open(path, "w") as f:
            f.write(version)
    except Exception as e:
        print(f"{path} 写入失败：{e}")


def update(verbose: bool = True) -> int:
    tmp_file = os.path.join(TMP_DIR, app.release_file_name)
    if file_io.downloader(app.release_file_url, tmp_file, file_io.get_config("common", "proxy_dict"), verbose=verbose):
        return -1
    whitelist = file_io.get_whitelist(ID)
    if file_io.empty_dir_interact(app.local_dir, True, whitelist, verbose=verbose) != 0:
        return -1
    file_io.unpack(tmp_file, app.local_dir)
    app.local_version = app.get_version(app.exe_path)
    if app.is_latest() == 1:
        os.remove(tmp_file)
        write_git_version(app.latest_version)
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
