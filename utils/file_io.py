import configparser
import glob
import os
import shutil
import stat
import sys
import tarfile
import time
import zipfile
from collections.abc import Callable
from contextvars import ContextVar
from subprocess import CREATE_NO_WINDOW, PIPE, STDOUT, call, run
from tempfile import NamedTemporaryFile

import requests
import win32api
import win32security

CONFIG = {}
download_progress: ContextVar[Callable[[int, int], None] | None] = ContextVar("download_progress", default=None)
ask_user: ContextVar[Callable[..., int] | None] = ContextVar("ask_user", default=None)


class HiddenPrints:
    def __enter__(self):
        self._original_stdout = sys.stdout
        sys.stdout = open(os.devnull, "w")

    def __exit__(self, exc_type, exc_val, exc_tb):
        sys.stdout.close()
        sys.stdout = self._original_stdout


def send2trash(path: str) -> int:
    """https://pypi.org/project/Send2Trash"""
    from ctypes import Structure, addressof, byref, c_uint, create_unicode_buffer, windll
    from ctypes.wintypes import BOOL, HWND, LPCWSTR, UINT

    class SHFILEOPSTRUCTW(Structure):
        _fields_ = [
            ("hwnd", HWND),
            ("wFunc", UINT),
            ("pFrom", LPCWSTR),
            ("pTo", LPCWSTR),
            ("fFlags", c_uint),
            ("fAnyOperationsAborted", BOOL),
            ("hNameMappings", c_uint),
            ("lpszProgressTitle", LPCWSTR),
        ]

    shell32 = windll.shell32
    SHFileOperationW = shell32.SHFileOperationW
    FO_DELETE = 3
    FOF_SILENT = 4
    FOF_NOCONFIRMATION = 16
    FOF_ALLOWUNDO = 64
    FOF_NOERRORUI = 1024

    fileop = SHFILEOPSTRUCTW()
    fileop.hwnd = 0
    fileop.wFunc = FO_DELETE
    buffer = create_unicode_buffer(path, len(path) + 2)
    fileop.pFrom = LPCWSTR(addressof(buffer))
    fileop.pTo = None
    fileop.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_NOERRORUI | FOF_SILENT
    fileop.fAnyOperationsAborted = 0
    fileop.hNameMappings = 0
    fileop.lpszProgressTitle = None
    result = SHFileOperationW(byref(fileop))
    return result or int(fileop.fAnyOperationsAborted)


def read_config(path: str) -> dict:
    # 路径合法性检测
    if not os.path.isfile(path):
        print(f"配置文件不存在：{path}")
        return {}
    config = configparser.ConfigParser()
    config.optionxform = str  # key case sensitive
    try:
        config.read(path, encoding="utf-8")
    except Exception as e:
        print(e)
        print(f"配置文件有误：{path}")
        return {}
    return config._sections


def update_config(path: str) -> int:
    global CONFIG
    CONFIG = read_config(path)
    if "common" not in CONFIG:
        return -1
    # 将proxy配置项转换为字典格式
    if CONFIG["common"].get("proxy"):
        CONFIG["common"]["proxy_dict"] = {
            "http": CONFIG["common"]["proxy"],
            "https": CONFIG["common"]["proxy"],
        }
    else:
        CONFIG["common"]["proxy_dict"] = {}
    return 0


def get_config(section: str, key: str, default="", verbose=True) -> str:
    global CONFIG
    if section in CONFIG:
        return CONFIG[section].get(key, default)
    else:
        if verbose:
            print(f"配置文件中 {section} 项不存在！")
        return ""


def get_whitelist(section: str, default: str = "") -> list[str]:
    value = get_config(section, "whitelist") or default
    return [item.strip() for item in value.split(",") if item.strip()]


def _confirm(question: str) -> bool:
    while True:
        answer = input(f"{question} (Y/N) ").strip().upper()
        if answer in ("Y", "N"):
            return answer == "Y"


def terminate_process(name: str, verbose: bool = False) -> None:
    command = ["tasklist", "/FI", f"IMAGENAME eq {name}"]
    while b"PID" in run(command, stdout=PIPE, check=True, creationflags=CREATE_NO_WINDOW).stdout:
        if ask := ask_user.get():
            detail = "请先保存工作并关闭程序。强制结束会关闭所有同名进程。"
            if ask(f"{name} 正在运行", detail, "重新检查", "强制结束") == 0:
                continue
        elif verbose and not _confirm(f"{name} 正在运行，是否结束进程？"):
            return
        run(["taskkill", "/F", "/IM", name], check=True, creationflags=CREATE_NO_WINDOW)
        return


def getFileProperties(fname: str) -> dict:
    """
    Read all properties of the given file return them as a dictionary.
    """
    propNames = (
        "Comments",
        "InternalName",
        "ProductName",
        "CompanyName",
        "LegalCopyright",
        "ProductVersion",
        "FileDescription",
        "LegalTrademarks",
        "PrivateBuild",
        "FileVersion",
        "OriginalFilename",
        "SpecialBuild",
    )

    props = {"FixedFileInfo": None, "StringFileInfo": None, "FileVersion": None}

    try:
        # backslash as parm returns dictionary of numeric info corresponding to VS_FIXEDFILEINFO struc
        fixedInfo = win32api.GetFileVersionInfo(fname, "\\")
        props["FixedFileInfo"] = fixedInfo
        props["FileVersion"] = "%d.%d.%d.%d" % (
            fixedInfo["FileVersionMS"] / 65536,
            fixedInfo["FileVersionMS"] % 65536,
            fixedInfo["FileVersionLS"] / 65536,
            fixedInfo["FileVersionLS"] % 65536,
        )

        # \VarFileInfo\Translation returns list of available (language, codepage)
        # pairs that can be used to retreive string info. We are using only the first pair.
        lang, codepage = win32api.GetFileVersionInfo(fname, "\\VarFileInfo\\Translation")[0]

        # any other must be of the form \StringfileInfo\%04X%04X\parm_name, middle
        # two are language/codepage pair returned from above

        strInfo = {}
        for propName in propNames:
            strInfoPath = "\\StringFileInfo\\%04X%04X\\%s" % (lang, codepage, propName)
            ## print str_info
            strInfo[propName] = win32api.GetFileVersionInfo(fname, strInfoPath)

        props["StringFileInfo"] = strInfo
    except (win32api.error, IndexError, OSError):
        pass

    return props


def get_exe_version(path: str) -> str:
    return getFileProperties(path)["FileVersion"] or "0.0.0.0"


def get_product_version(path: str, product_name: str = "") -> str:
    info = getFileProperties(path)["StringFileInfo"] or {}
    if product_name and info.get("ProductName") != product_name:
        return ""
    return (info.get("ProductVersion") or "").partition("+")[0]


def get_cli_version(path: str) -> str:
    name = os.path.splitext(os.path.basename(path))[0]
    try:
        result = run([path, "-v"], stdout=PIPE, stderr=STDOUT, creationflags=CREATE_NO_WINDOW)
    except OSError as e:
        print(f"{name} 版本读取失败：{e}")
        return "0.0.0.0"
    fields = result.stdout.decode(errors="replace").partition("\n")[0].split()
    if result.returncode == 0 and len(fields) >= 2 and fields[0] == name:
        return fields[1]
    print(f"未找到 {name} 本地版本！")
    return "0.0.0.0"


def cut_dir(src_dir: str, dest_dir: str, remove_old_dir: bool = True) -> int:
    # 路径合法性检测
    if not os.path.isdir(src_dir):
        print(f"源目录不存在：{src_dir}")
        return -1
    if not os.path.isdir(dest_dir):
        print(f"目标目录不存在：{dest_dir}")
        return -1

    for item in os.listdir(src_dir):
        full_path = os.path.join(src_dir, item)
        shutil.move(full_path, dest_dir)
    if remove_old_dir:
        mode = os.stat(src_dir).st_mode
        if not mode & stat.S_IWRITE:
            os.chmod(src_dir, mode | stat.S_IWRITE)
        os.rmdir(src_dir)
    return 0


def downloader(
    url: str, file_path: str, proxy_dict: dict = None, verbose: bool = True, *, overwrite: bool = False
) -> int:
    dest_dir = os.path.dirname(file_path)
    if not os.path.isdir(dest_dir):
        print(f"目标目录不存在：{dest_dir}")
        return -1
    if os.path.isdir(file_path):
        print("目标路径错误！请输入文件路径，而非目录")
        return -1
    progress = download_progress.get()
    if not overwrite and os.path.isfile(file_path):
        if ask := ask_user.get():
            info = os.stat(file_path)
            modified = time.strftime("%Y-%m-%d %H:%M", time.localtime(info.st_mtime))
            detail = f"{file_path}\n{info.st_size / 1024**2:.2f} MB  ·  {modified}"
            if not info.st_size:
                ask("已有文件为空", detail, "重新下载")
            elif ask("已有同名文件，请确认来源和版本", detail, "重新下载", "使用已有文件") == 1:
                current = os.stat(file_path)
                if current.st_size != info.st_size or current.st_mtime_ns != info.st_mtime_ns:
                    print(f"文件已变更，请重新确认：{file_path}")
                    return -1
                if progress:
                    progress(info.st_size, info.st_size)
                print(f"使用已有文件：{file_path}")
                return 0
        elif verbose and not _confirm("目标文件已存在，是否覆盖？"):
            return 0 if _confirm("是否直接使用已存在的文件？") else -1

    start = time.monotonic()
    tmp_path = ""
    try:
        with requests.get(url, stream=True, proxies=proxy_dict, timeout=10) as response:
            if response.status_code != requests.codes.ok:
                print(f"下载链接请求失败！响应状态码：{response.status_code}")
                return -1
            size = int(response.headers.get("content-length", 0))
            if size <= 0:
                print("下载链接有误！")
                return -1
            print(f"[文件大小]: {size / 1024**2:.2f} MB")
            received = next_report = 0
            with NamedTemporaryFile(dir=dest_dir, delete=False) as tmp:
                tmp_path = tmp.name
                for data in response.iter_content(chunk_size=65536):
                    tmp.write(data)
                    received += len(data)
                    if progress:
                        now = time.monotonic()
                        if now >= next_report and received < size:
                            progress(received, size)
                            next_report = now + 0.1
                    else:
                        percent = received * 100 / size
                        if verbose or percent >= next_report:
                            print(f"\r[下载进度]: {'>' * int(percent / 2)}{percent:.2f}%", end="")
                            next_report = (int(percent / 10) + 1) * 10
            if received != size:
                print("下载文件大小不符！")
                return -1
            os.replace(tmp_path, file_path)
    except (requests.RequestException, OSError, ValueError) as e:
        print(f"下载失败：{e}")
        return -1
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)
    if progress:
        progress(received, size)
    else:
        print()
    print(f"下载完成！用时 {time.monotonic() - start:.2f} 秒")
    return 0


def downloader_idm(exe_path: str, url: str, file_path: str):
    # 路径合法性检测
    dest_dir = os.path.dirname(file_path)
    file_name = os.path.basename(file_path)
    if not os.path.exists(dest_dir):
        print(f"目标目录不存在：{dest_dir}")
        return -1
    if os.path.isdir(file_path):
        print("目标路径错误！请输入文件路径，而非目录")
        return -1
    if not os.path.exists(exe_path):
        print("IDMan.exe 不存在！")
        return -1

    # 先结束已存在的IDM进程，否则下载命令可能会出错
    terminate_process("idman.exe")
    call([exe_path, "/d", url, "/p", dest_dir, "/f", file_name, "/n", "/q"])
    # call([exe_path, "/s"])
    return 0


def unpack(file_path: str, dest_dir: str, *args, **kwargs):
    if file_path.endswith(".zip"):
        return unpack_zip(file_path, dest_dir, *args, **kwargs)
    elif file_path.endswith(".tar.gz"):
        return unpack_tz(file_path, dest_dir, *args, **kwargs)
    elif file_path.endswith(".exe"):
        return unpack_7z_exe(file_path, dest_dir, *args, **kwargs)
    # elif file_path.endswith(".7z"):
    else:
        if not file_path.endswith(".7z"):
            print(f"正在使用 7-Zip 解压非 '.7z' 文件：{file_path}")
        return unpack_7z(file_path, dest_dir, *args, exe_path=get_config("common", "7z_path"), **kwargs)
    # else:
    #     raise NotImplementedError(os.path.splitext(file_path)[-1])


def unpack_zip(file_path: str, dest_dir: str, encoding: str = None, *args, **kwargs):
    # 路径合法性检测
    if not os.path.exists(dest_dir):
        print(f"目标目录不存在：{dest_dir}")
        return -1
    try:
        with zipfile.ZipFile(file_path, "r") as zfile:
            zfile.extractall(path=dest_dir)
            print("解压成功！")
            if encoding is not None:
                filename_mapping = {name: name.encode("CP437").decode(encoding) for name in zfile.namelist()}
                for old_name, new_name in filename_mapping.items():
                    os.rename(os.path.join(dest_dir, old_name), os.path.join(dest_dir, new_name))
    except FileNotFoundError:
        print(f"文件不存在：{file_path}")
        return -1
    except zipfile.BadZipFile:
        print(f"文件损坏：{file_path}")
        return -1
    except Exception as e:
        print(e)
        return -1
    return 0


def unpack_tz(file_path: str, dest_dir: str, *args, **kwargs):
    # 路径合法性检测
    if not os.path.exists(dest_dir):
        print(f"目标目录不存在：{dest_dir}")
        return -1
    try:
        with tarfile.open(file_path, "r:gz") as zfile:
            zfile.extractall(path=dest_dir)
            print("解压成功！")
    except FileNotFoundError:
        print(f"文件不存在：{file_path}")
        return -1
    except tarfile.TarError:
        print(f"文件损坏：{file_path}")
        return -1
    except Exception as e:
        print(e)
        return -1
    return 0


def unpack_7z(file_path: str, dest_dir: str, exe_path: str, *args, **kwargs):
    # 路径合法性检测
    if not os.path.exists(dest_dir):
        print(f"目标目录不存在：{dest_dir}")
        return -1
    if not os.path.exists(exe_path):
        print(f"7z.exe 不存在：{exe_path}")
        return -1

    # cmd = f'exe_path x "{file_path}" -o"{dest_dir}"'
    # os.system(cmd)
    call([exe_path, "x", file_path, f"-o{dest_dir}", "-y"])
    print("解压成功！")
    return 0


def unpack_7z_exe(file_path: str, dest_dir: str, *args, **kwargs):
    # 路径合法性检测
    if not os.path.exists(dest_dir):
        print(f"目标目录不存在：{dest_dir}")
        return -1

    call([file_path, f"-o{dest_dir}", "-y"])
    print("解压成功！")
    return 0


def get_owner_sid(path: str) -> str:
    sd = win32security.GetNamedSecurityInfo(
        path, win32security.SE_FILE_OBJECT, win32security.OWNER_SECURITY_INFORMATION
    )
    return win32security.ConvertSidToStringSid(sd.GetSecurityDescriptorOwner())


def copy_acl(source: str, dest: str) -> None:
    flags = win32security.DACL_SECURITY_INFORMATION
    kind = win32security.SE_FILE_OBJECT
    sd = win32security.GetNamedSecurityInfo(source, kind, flags)
    if sd.GetSecurityDescriptorControl()[0] & win32security.SE_DACL_PROTECTED:
        flags |= win32security.PROTECTED_DACL_SECURITY_INFORMATION
    else:
        flags |= win32security.UNPROTECTED_DACL_SECURITY_INFORMATION
    win32security.SetNamedSecurityInfo(dest, kind, flags, None, None, sd.GetSecurityDescriptorDacl(), None)


def _copy_preserved(src: str, dest: str) -> None:
    if os.lstat(src).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise OSError(f"无法保留重解析点：{src}")
    if os.path.isdir(src):
        os.makedirs(dest, exist_ok=True)
        copy_acl(src, dest)
        for name in os.listdir(src):
            _copy_preserved(os.path.join(src, name), os.path.join(dest, name))
    else:
        with open(dest, "ab"):
            pass
        copy_acl(src, dest)
        shutil.copy2(src, dest)


def replace_dir(src_dir: str, dest_dir: str, whitelist: set[str]) -> None:
    for name in os.listdir(dest_dir):
        if os.path.normcase(name) in whitelist:
            _copy_preserved(os.path.join(dest_dir, name), os.path.join(src_dir, name))
    owner = get_owner_sid(dest_dir)
    if owner != get_owner_sid(src_dir):
        icacls = os.path.join(win32api.GetSystemDirectory(), "icacls.exe")
        run(
            [icacls, src_dir, "/setowner", f"*{owner}", "/T", "/L", "/Q"],
            check=True,
            creationflags=CREATE_NO_WINDOW,
        )
    backup = dest_dir + ".old"
    os.rename(dest_dir, backup)
    try:
        os.rename(src_dir, dest_dir)
    except OSError:
        os.rename(backup, dest_dir)
        raise
    if send2trash(backup):
        print(f"旧目录移入回收站失败：{backup}")


def empty_dir(dir_path: str, to_trash: bool = False, whitelist: list = None) -> int:
    # 路径合法性检测
    if not os.path.isdir(dir_path):
        print(f"目标目录不存在：{dir_path}")
        return -2

    if whitelist is None:
        whitelist = []

    if to_trash:
        if whitelist:
            tmp_dir = os.path.join(
                os.environ.get("TEMP"), f"updater_whitelist_{os.path.basename(dir_path)}_{time.time()}"
            )
            os.mkdir(tmp_dir)
            for item in os.listdir(dir_path):
                if item in whitelist:
                    shutil.move(os.path.join(dir_path, item), os.path.join(tmp_dir, item))
        failed = send2trash(dir_path)
        if failed:
            print(f"无法删除：{dir_path}")
        else:
            os.mkdir(dir_path)
        if whitelist:
            cut_dir(tmp_dir, dir_path)
        if failed:
            return -1
    else:
        for item in os.listdir(dir_path):
            if item in whitelist:
                continue
            full_path = os.path.join(dir_path, item)
            # full_path = full_path.replace("\\", "/")
            if os.path.isdir(full_path):
                try:
                    shutil.rmtree(full_path)
                except Exception as e:
                    print(f"无法删除：{full_path}")
                    print(e)
            else:
                try:
                    os.remove(full_path)
                except Exception as e:
                    print(f"无法删除：{full_path}")
                    print(e)
    now_list = os.listdir(dir_path)
    if now_list and (not set(now_list).issubset(set(whitelist))):
        print("某些文件无法删除！")
        return -1
    else:
        print(f"已清空：{dir_path}")
        if whitelist:
            print("忽略：", end="")
            print(whitelist)
        return 0


def empty_dir_interact(dir_path: str, to_trash: bool = False, whitelist: list = None, verbose: bool = True) -> int:
    ask = ask_user.get()
    if ask:
        detail = os.path.abspath(dir_path)
        if whitelist:
            detail += "\n保留：" + "、".join(whitelist)
        action = "移入回收站" if to_trash else "永久删除"
        ask(f"安装前将清空目录，旧文件将{action}", detail, "清空并继续")
    elif verbose and not _confirm(f'是否清空"{dir_path}"？'):
        return -1
    while True:
        result = empty_dir(dir_path, to_trash, whitelist)
        if result != -1:
            return result
        if ask:
            ask("清空目录失败", f"请关闭占用文件的程序后重试。\n{dir_path}", "重试")
        elif not verbose or not _confirm("是否重试？"):
            return -1


def fuzzy_search_file(path_pattern: str, index=-1):
    file_list = sorted(glob.glob(path_pattern, recursive=True))
    return file_list[index] if file_list else ""
