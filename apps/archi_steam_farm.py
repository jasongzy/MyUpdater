import os
import sys
from functools import partial

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(ROOT_DIR)
import utils.file_io as file_io
from utils.github_release import GitHubRelease

# https://github.com/JustArchiNET/ArchiSteamFarm

ID = "asf"
FILENAME = "ArchiSteamFarm.exe"
app = GitHubRelease("JustArchiNET/ArchiSteamFarm")
init = partial(app.init, ID, FILENAME)
update = partial(app.update_zip, ID)

if __name__ == "__main__":
    if file_io.update_config(os.path.join(ROOT_DIR, "config.ini")):
        sys.exit(1)
    init()
    app.update_interact(update)
