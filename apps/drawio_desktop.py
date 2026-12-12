import os
import sys
from functools import partial

sys.path.append("..")
import utils.file_io as file_io
from utils.github_release import GitHubRelease

# https://github.com/jgraph/drawio-desktop

ID = "drawio"
REPO = "jgraph/drawio-desktop"
FILENAME = "draw.io-windows-no-installer.exe"

app = GitHubRelease(REPO)
init = partial(app.init, ID, FILENAME)


def update(verbose: bool = True) -> int:
    file = os.path.join(app.local_dir, FILENAME)
    if os.path.isfile(file):
        file_io.send2trash(file)
    if file_io.downloader(app.release_file_url, file, file_io.get_config("common", "proxy_dict"), verbose=verbose):
        return -1
    app.local_version = app.get_version(app.exe_path)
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
