import json
import os
import sys
from collections.abc import Callable
from subprocess import CalledProcessError
from tempfile import TemporaryDirectory

import requests
import win32security

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.append(ROOT_DIR)
from utils import file_io

GITHUB_API = "https://api.github.com"


def _version_compare(a: str, b: str, split="."):
    """
    a > b: 1
    a < b: -1
    a = b: 0
    """
    a = "".join(list(filter(lambda x: x in f"0123456789{split}", a)))
    b = "".join(list(filter(lambda x: x in f"0123456789{split}", b)))
    a_list = list(map(int, list(filter(str.isdigit, a.split(split)))))
    b_list = list(map(int, list(filter(str.isdigit, b.split(split)))))
    diff = len(a_list) - len(b_list)
    if diff > 0:
        b_list.extend([0] * diff)
    elif diff < 0:
        a_list.extend([0] * (0 - diff))

    for i in range(len(a_list)):
        if a_list[i] != b_list[i]:
            return 1 if a_list[i] > b_list[i] else -1
    return 0


def oauth_test(oauth_token: str, proxy_dict: dict = None):
    """
    0: OAuth ok
    1: no OAuth
    -1: failed
    """
    api = f"{GITHUB_API}/rate_limit"
    headers = {"Authorization": f"token {oauth_token}"}
    if proxy_dict is None:
        proxy_dict = {}
    try:
        response = requests.get(api, headers=headers, allow_redirects=False, proxies=proxy_dict, timeout=10)
    except requests.exceptions.ReadTimeout:
        print("Request timeout")
        return -1
    except Exception as e:
        print(e)
        return -1
    if response.status_code == requests.codes.ok:
        json_dict = json.loads(response.content)
        limit = json_dict["resources"]["core"]["limit"]
        return 0 if int(limit) >= 5000 else 1
    else:
        print(f"Request failed: {response.status_code}")
        return -1


class GitHubRelease:
    local_dir = ""
    exe_path = ""
    local_version = ""

    repo = ""
    repo_url = ""
    release_file_name = ""

    latest_version = ""
    release_assets = []
    release_body = ""
    release_file_url = ""

    version_str_processor = None

    def __init__(self, repo: str, get_version: Callable[[str], str] = file_io.get_exe_version):
        self.repo = repo
        self.repo_url = f"https://github.com/{repo}"
        self.get_version = get_version

    def init(
        self, app_id: str, filename: str, check_release: bool = True, *, fuzzy: bool = False, keep_v: bool = False
    ) -> None:
        self.local_dir = file_io.get_config(app_id, "path")
        self.exe_path = os.path.join(self.local_dir, filename)
        self.local_version = "0.0.0.0"
        if not os.path.isdir(self.local_dir):
            print(f'本地目录配置有误："{self.local_dir}" 不存在！')
            return
        if os.path.isfile(self.exe_path):
            self.local_version = self.get_version(self.exe_path) or self.local_version
        if check_release:
            self.check_app_release(app_id, fuzzy=fuzzy, keep_v=keep_v)

    def check_app_release(self, app_id: str, *, fuzzy: bool = False, keep_v: bool = False) -> None:
        try:
            include_pre = int(file_io.get_config(app_id, "pre_release") or 0)
        except ValueError:
            print(f"[{app_id}] Pre-release 开关配置有误")
            include_pre = 0
        self.release_file_name = file_io.get_config(app_id, "release_file")
        self.check_release(
            include_pre,
            file_io.get_config("common", "proxy_dict"),
            file_io.get_config("common", "github_oauth"),
        )
        if self.latest_version and "$" in self.release_file_name:
            self.release_file_url = self.get_download_url(fuzzy=fuzzy, version_replace=not fuzzy, keep_v=keep_v)

    def check_release(self, include_pre: bool = False, proxy_dict: dict = None, oauth_token: str = "") -> None:
        self.latest_version = self.release_file_url = self.release_body = ""
        self.release_assets = []
        api = f"{GITHUB_API}/repos/{self.repo}/releases"
        headers = {"Authorization": f"token {oauth_token}"} if oauth_token else {}
        if not include_pre:
            api += "/latest"
        if proxy_dict is None:
            proxy_dict = {}
        try:
            response = requests.get(api, headers=headers, allow_redirects=False, proxies=proxy_dict, timeout=10)
        except requests.exceptions.ReadTimeout:
            print("Request timeout")
            return
        except Exception as e:
            print(e)
            return
        if response.status_code == requests.codes.ok:
            json_dict = json.loads(response.content)
            if isinstance(json_dict, list):
                json_dict = json_dict[0]
            self.latest_version = json_dict["tag_name"]
            self.release_assets: "list[dict[str, str]]" = json_dict["assets"]
            self.release_body = json_dict["body"]
            if self.release_file_name and "$" not in self.release_file_name:
                self.release_file_url = self.get_download_url()
        else:
            print(f"Request failed: {response.status_code}")

    def print_assets(self):
        for item in self.release_assets:
            print(item["name"], end="\t")
            print(" | ", end="")
            print("{:.2f} MB".format(int(item["size"]) / 1024 / 1024))

    def get_download_url_by(self, value, key="name"):
        for item in self.release_assets:
            if item[key] == value:
                return item["browser_download_url"]
        return ""

    def get_download_url(self, fuzzy=False, version_replace=False, placeholder="$", keep_v=False):
        if fuzzy:  # 实际版本号与文件名并不总是一致，可以采用模糊查找
            release_file_name_prefix, release_file_name_suffix = self.release_file_name.split(placeholder, 1)
            for item in self.release_assets:
                filename = item["name"]
                if filename.startswith(release_file_name_prefix) and filename.endswith(release_file_name_suffix):
                    self.release_file_name = filename
                    return item["browser_download_url"]
            return ""
        else:
            if version_replace:  # Release 文件名包含版本号，在配置文件中用符号代替
                assert not fuzzy, "模糊查找与版本号替换不能同时使用！"
                latest_version = self.latest_version
                if latest_version.startswith("v") and not keep_v:
                    latest_version = latest_version[1:]
                self.release_file_name = self.release_file_name.replace(placeholder, latest_version)
            return self.get_download_url_by(self.release_file_name, "name")

    def is_latest(self, verbose=False):
        if not self.local_version:
            if verbose:
                print("本地版本号不存在，无法进行版本比对！")
            return -1
        if not self.latest_version:
            if verbose:
                print("最新版本号不存在，无法进行版本比对！")
            return -2
        if self.version_str_processor is None:
            diff = _version_compare(self.local_version, self.latest_version)
        else:
            diff = _version_compare(
                self.version_str_processor(self.local_version), self.version_str_processor(self.latest_version)
            )
        if diff == 0:
            if verbose:
                print("已为最新版本！")
            return 1
        elif diff > 0:
            if verbose:
                print("本地版本高于最新版本！")
            return 1
        else:
            if verbose:
                print("非最新版！")
                print(f"最新版本：{self.latest_version}")
                print("Release 文件如下：")
                print("-" * 40)
                self.print_assets()
                print("-" * 40)
                if self.release_file_url:
                    print(f"其中 {self.release_file_name} 的下载链接为：")
                    print(self.release_file_url)
                else:
                    print(f"未找到指定的 Release 文件！（{self.release_file_name}）")
            return -2 if not self.release_file_url else 0

    def _matches_release(self, version: str) -> bool:
        expected = self.latest_version.removeprefix("v")
        if not version or not expected:
            return False
        if self.version_str_processor:
            return self.version_str_processor(version) == self.version_str_processor(expected)
        return version == expected or (expected.count(".") == 2 and version == expected + ".0")

    def update_zip(self, app_id: str, verbose: bool = True, default_whitelist: str = "") -> int:
        if not os.path.isdir(self.local_dir):
            print(f'本地目录配置有误："{self.local_dir}" 不存在！')
            return -1
        if not self.release_file_url:
            print(f"未找到指定的 Release 文件！（{self.release_file_name}）")
            return -1
        name = file_io.get_config(app_id, "name", app_id)
        local_dir = os.path.abspath(self.local_dir)
        filename = os.path.basename(self.exe_path)
        whitelist = {os.path.normcase(item) for item in file_io.get_whitelist(app_id, default_whitelist)}
        whitelist.discard(os.path.normcase(filename))
        try:
            with TemporaryDirectory() as tmp, TemporaryDirectory(dir=os.path.dirname(local_dir)) as staged:
                archive = os.path.join(tmp, "release.zip")
                proxy = file_io.get_config("common", "proxy_dict")
                if file_io.downloader(self.release_file_url, archive, proxy, verbose=verbose):
                    return -1
                file_io.copy_acl(local_dir, staged)
                if file_io.unpack_zip(archive, staged):
                    return -1
                exe_path = os.path.join(staged, filename)
                version = self.get_version(exe_path) if os.path.isfile(exe_path) else ""
                if not self._matches_release(version):
                    print("校验失败，请重新下载！")
                    return -1
                file_io.replace_dir(staged, local_dir, whitelist)
                self.local_version = version
        except (OSError, win32security.error, CalledProcessError) as e:
            print(f"{name} 更新失败：{e}")
            return -1
        print(f"{name} {self.local_version} 更新成功！")
        return 0

    def update_interact(self, update):
        print(f"本地版本：{self.local_version}")
        if self.is_latest(verbose=True) == 0:
            while True:
                print("是否下载更新？(Y/N) ", end="")
                choice = input().upper()
                if choice == "N":
                    break
                elif choice == "Y":
                    if not update():
                        break
