import os
import sys
from functools import partial

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(ROOT_DIR)
import utils.file_io as file_io
from utils.github_release import GitHubRelease

# https://github.com/localsend/localsend

ID = "localsend"
FILENAME = "localsend_app.exe"


def get_localsend_version(exe_path: str) -> str:
    return file_io.get_product_version(exe_path, "LocalSend")


app = GitHubRelease("localsend/localsend", get_localsend_version)
init = partial(app.init, ID, FILENAME)
update = partial(app.update_zip, ID, default_whitelist="settings.json")

if __name__ == "__main__":
    if file_io.update_config(os.path.join(ROOT_DIR, "config.ini")):
        sys.exit(1)
    init()
    app.update_interact(update)
