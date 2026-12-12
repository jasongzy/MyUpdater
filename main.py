import os
import sys
import threading
from concurrent.futures import CancelledError, Future
from contextlib import redirect_stdout
from functools import partial
from io import StringIO
from time import strftime

from PySide6.QtCore import (
    QEvent,
    QFileSystemWatcher,
    QObject,
    QProcess,
    QPropertyAnimation,
    Qt,
    QThreadPool,
    QTimer,
    QUrl,
    Signal,
    Slot,
)
from PySide6.QtGui import QCloseEvent, QDesktopServices, QFont, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

import apps
from utils import file_io
from widgets import RES_DIR, ROOT_DIR, STATES, UPDATING, AppRow, IconButton, apply_theme, columns, label

FROZEN = getattr(sys, "frozen", False)
CONFIG_PATH = os.path.abspath("config.ini")
if not os.path.isfile(CONFIG_PATH):
    CONFIG_PATH = os.path.join(os.path.dirname(sys.executable) if FROZEN else ROOT_DIR, "config.ini")


class TaskOutput(threading.local):
    buffer = None

    def write(self, text: str) -> int:
        stream = self.buffer or sys.__stdout__
        return stream.write(text) if stream else len(text)

    def flush(self) -> None:
        if sys.__stdout__:
            sys.__stdout__.flush()


output = TaskOutput()


class MainWindow(QWidget):
    completed = Signal(str, str, str)
    progress = Signal(str, float, float)
    question = Signal(str, object, str, str, tuple)

    def __init__(self) -> None:
        super().__init__(objectName="window")
        self.setWindowTitle("果酱的软件更新器")
        self.setWindowIcon(QIcon(os.path.join(RES_DIR, "juice.ico")))
        self.resize(1040, min(722, self.screen().availableGeometry().height() - 60))
        self.setMinimumSize(860, 490)
        self.closing = self.restart = False
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(8)
        self.completed.connect(self.finish)
        self.progress.connect(self.update_progress)
        self.question.connect(self.ask)
        self.rows = {}
        self.modules = {}
        self.active = set()
        self.processed = 0
        self.last_check = ""

        body = QVBoxLayout(self)
        body.setContentsMargins(20, 18, 20, 10)
        body.setSpacing(10)
        top = QHBoxLayout()
        heading = QVBoxLayout()
        heading.setSpacing(9)
        heading.addWidget(QLabel("软件更新", objectName="title"))
        counts = QHBoxLayout()
        counts.setSpacing(12)
        self.overall = QProgressBar(objectName="overall", textVisible=False, accessibleName="任务进度")
        self.overall.setFixedSize(144, 6)
        self.counter = QLabel(objectName="counter")
        self.available = QLabel(objectName="available")
        self.summary = QLabel(objectName="summary")
        counts.addWidget(self.overall)
        counts.addWidget(self.counter)
        counts.addWidget(self.available)
        counts.addWidget(self.summary, 1)
        heading.addLayout(counts)
        top.addLayout(heading, 1)
        self.refresh = IconButton("检查更新", "\ue895", "refresh")
        self.refresh.setFixedSize(118, 38)
        self.refresh.clicked.connect(self.check_all)
        QShortcut(QKeySequence.StandardKey.Refresh, self, activated=self.refresh.click)
        top.addWidget(self.refresh)
        body.addLayout(top)

        sheet = QFrame(objectName="sheet")
        table = QVBoxLayout(sheet)
        table.setContentsMargins(1, 1, 1, 6)
        table.setSpacing(0)
        header = QFrame(objectName="header")
        header.setFixedHeight(36)
        operations = label("操作")
        operations.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        columns(header, label("应用"), label("版本"), label("状态"), operations)
        header.layout().setContentsMargins(18, 0, 28, 0)
        table.addWidget(header)
        self.scroll = QScrollArea(widgetResizable=True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        content = QWidget(objectName="list")
        listing = QVBoxLayout(content)
        listing.setContentsMargins(0, 0, 0, 0)
        listing.setSpacing(0)
        for key, config in sorted(file_io.CONFIG.items()):
            if key == "common" or config.get("enabled") == "0":
                continue
            module = apps.app_dict.get(config.get("module", key))
            if module is None or module.ID != key:
                raise ValueError(f"[{key}] 应用模块配置有误")
            self.modules[key] = module
            directory = config.get("path", "")
            row = AppRow(
                config.get("name", key),
                config.get("logo", f"logo_{key}.png"),
                module.app.repo,
                module.app.repo_url,
                directory,
                os.path.join(directory, getattr(module, "FILENAME", "")),
            )
            row.action.clicked.connect(partial(self.start, key))
            row.resumed.connect(self.summarize)
            listing.addWidget(row)
            self.rows[key] = row
        listing.addStretch()
        self.scroll.setWidget(content)
        table.addWidget(self.scroll)
        body.addWidget(sheet, 1)

        footer = QHBoxLayout()
        self.activity = IconButton("活动记录", "\ue70d", "activity", checkable=True)
        self.activity.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.activity.setFixedSize(90, 28)
        self.activity.toggled.connect(self.show_log)
        footer.addWidget(self.activity)
        footer.addStretch()
        self.stamp = QLabel(objectName="stamp")
        footer.addWidget(self.stamp)
        body.addLayout(footer)
        self.log = QPlainTextEdit(readOnly=True, maximumBlockCount=300)
        self.log.setAccessibleName("活动记录")
        self.log.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.log.setMaximumHeight(0)
        self.slide = QPropertyAnimation(self.log, b"maximumHeight", self, duration=160)
        body.addWidget(self.log)
        self.watcher = QFileSystemWatcher([CONFIG_PATH], self)
        self.changed = QTimer(self, singleShot=True, interval=400)
        self.changed.timeout.connect(self.config_changed)
        self.watcher.fileChanged.connect(lambda: self.changed.start())
        self.summarize()
        self.keyboard_navigation = False
        QApplication.instance().installEventFilter(self)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        kind = event.type()
        if kind == QEvent.Type.KeyPress:
            if event.key() in (
                Qt.Key.Key_Tab,
                Qt.Key.Key_Backtab,
                Qt.Key.Key_Left,
                Qt.Key.Key_Right,
                Qt.Key.Key_Up,
                Qt.Key.Key_Down,
            ):
                self.keyboard_navigation = True
            return False
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.TouchBegin, QEvent.Type.Wheel):
            self.keyboard_navigation = False
            obj = self.focusWidget()
        elif kind not in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
            return False
        if isinstance(obj, QWidget) and obj.window() is self:
            # Qt also reports TabFocusReason when a focused button is hidden or disabled.
            visible = (
                kind == QEvent.Type.FocusIn
                and self.keyboard_navigation
                and event.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason)
            )
            target = self.scroll.parentWidget() if obj is self.scroll else obj
            if bool(target.property("keyboardFocus")) != visible:
                target.setProperty("keyboardFocus", visible)
                target.style().polish(target)
                target.update()
        return False

    def show_log(self, show: bool) -> None:
        self.activity.glyph.setText("\ue70e" if show else "\ue70d")
        self.log.setFocusPolicy(Qt.FocusPolicy.StrongFocus if show else Qt.FocusPolicy.NoFocus)
        self.slide.stop()
        self.slide.setStartValue(self.log.maximumHeight())
        self.slide.setEndValue(136 if show else 0)
        self.slide.start()

    def record(self, text: str) -> None:
        self.log.appendPlainText(f"{strftime('%H:%M:%S')}    {text}")

    def show_progress(self, text: str, value: int = 0, total: int = 0) -> None:
        self.overall.setVisible(bool(text))
        self.counter.setVisible(bool(text))
        self.counter.setText(text)
        if text:
            self.overall.setRange(0, total)
            self.overall.setValue(value)

    def summarize(self) -> None:
        states = [row.state for row in self.rows.values()]
        checking = states.count("checking")
        waiting = states.count("waiting")
        pending = checking + sum(state in UPDATING for state in states)
        ready = states.count("ready")
        failed = states.count("check_failed") + states.count("update_failed")
        total = self.processed + pending
        if pending == waiting:
            self.show_progress("")
        elif total > 1:
            self.show_progress(f"已处理 {self.processed} / {total}", self.processed, total)
        else:
            self.show_progress("正在检查" if checking else "正在更新")

        self.available.setVisible(bool(ready))
        self.available.setText(f"{ready} 项可更新" if ready else "")
        counts = []
        if waiting:
            counts.append(f"{waiting} 项等待确认")
        if failed:
            counts.append(f"{failed} 项异常")
        if not states:
            counts.append("请在 config.ini 中启用应用")
        elif not pending and not ready and not failed:
            counts.append("全部应用已是最新")
        self.summary.setText("   ·   ".join(counts))
        self.refresh.setEnabled(bool(states) and not checking and len(self.active) < len(states))
        self.refresh.set_caption("检查中…" if checking else "检查更新")
        if states:
            self.stamp.setText(f"共 {len(states)} 款应用" + (f"   ·   {self.last_check}" if self.last_check else ""))

    def check_all(self) -> None:
        self.processed = 0
        for key in self.rows:
            if key not in self.active:
                self.start(key, check=True)
        self.summarize()

    def start(self, key: str, *, check: bool = False) -> None:
        if self.closing or key in self.active:
            return
        row = self.rows[key]
        self.active.add(key)
        checking = check or row.state == "check_failed"
        if checking:
            row.latest = ""
            row.set_state("checking")
        else:
            row.set_state("starting")
            self.record(f"{row.name}    开始更新")
        self.pool.start(partial(self.run_task, key, checking))
        if not check:
            self.summarize()

    def ask_worker(self, key: str, title: str, detail: str, *choices: str) -> int:
        future = Future()
        self.pool.releaseThread()
        self.question.emit(key, future, title, detail, choices)
        try:
            return future.result()
        finally:
            self.pool.reserveThread()

    def run_task(self, key: str, check: bool) -> None:
        module = self.modules[key]
        app = module.app
        state = "check_failed" if check else "update_failed"
        output.buffer = StringIO()
        progress = file_io.download_progress.set(partial(self.progress.emit, key))
        prompt = file_io.ask_user.set(partial(self.ask_worker, key))
        try:
            if self.closing and check:
                return
            if check:
                app.latest_version = app.release_file_url = ""
                module.init()
                result = app.is_latest()
                if result == 1:
                    state = "latest"
                elif result in (0, -1) and app.release_file_url:
                    state = "ready"
                elif app.latest_version:
                    print(f"未找到指定的 Release 文件：{app.release_file_name}")
            elif module.update(verbose=False) == 0:
                if not os.path.isfile(app.exe_path):
                    module.init(check_release=False)
                state = "done"
        except CancelledError:
            print("已取消更新")
            state = "ready"
        except Exception as e:
            print(f"{type(e).__name__}: {e}")
        finally:
            file_io.ask_user.reset(prompt)
            file_io.download_progress.reset(progress)
            detail = output.buffer.getvalue().strip()
            output.buffer = None
            self.completed.emit(key, state, detail)

    @Slot(str, object, str, str, tuple)
    def ask(self, key: str, future: Future, title: str, detail: str, choices: tuple[str, ...]) -> None:
        if self.closing:
            future.cancel()
            return
        row = self.rows[key]
        row.ask(future, title, detail, choices)
        self.summarize()
        QTimer.singleShot(0, lambda: self.scroll.ensureWidgetVisible(row))

    @Slot(str, float, float)
    def update_progress(self, key: str, received: float, total: float) -> None:
        percent = self.rows[key].progress(received, total)
        if len(self.active) == 1 and not self.processed:
            if percent == 100:
                self.show_progress("正在安装")
            else:
                self.show_progress(f"正在下载 {percent}%", percent, 100)

    @Slot(str, str, str)
    def finish(self, key: str, state: str, detail: str) -> None:
        self.active.remove(key)
        self.processed = self.processed + 1 if self.active else 0
        row = self.rows[key]
        checking = row.state == "checking"
        app = self.modules[key].app
        row.local = "未知" if app.local_version == "0.0.0.0" else app.local_version
        row.latest = app.latest_version
        row.exe = app.exe_path
        row.set_state(state, detail.splitlines()[-1] if detail else "")
        if detail or not checking or state == "check_failed":
            self.record(f"{row.name}    {detail or STATES[state][0]}")
        if checking and not any(r.state == "checking" for r in self.rows.values()):
            self.last_check = "上次检查 " + strftime("%H:%M:%S")
            ready = sum(r.state == "ready" for r in self.rows.values())
            self.record(f"检查完成，{ready} 项可更新" if ready else "检查完成")
        self.summarize()
        if self.closing and not self.active:
            self.close()

    def config_changed(self) -> None:
        if self.closing:
            return
        if CONFIG_PATH not in self.watcher.files():
            self.watcher.addPath(CONFIG_PATH)
        reply = QMessageBox.question(self, "配置文件已修改", "重启后应用新配置，是否现在重启？")
        if reply == QMessageBox.StandardButton.Yes:
            self.restart = True
            self.close()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.active:
            event.ignore()
            self.closing = True
            self.setEnabled(False)
            self.setWindowTitle("正在等待任务结束…")
            for row in self.rows.values():
                if row.prompt:
                    row.answer(None)
            return
        if self.restart:
            args = [] if FROZEN else [os.path.abspath(__file__)]
            if not QProcess.startDetached(sys.executable, args, os.getcwd())[0]:
                QMessageBox.warning(self, "重启失败", "请手动重新启动软件更新器。")
        event.accept()


if __name__ == "__main__":
    app = QApplication([sys.argv[0], "-platform", "windows:fontengine=freetype", *sys.argv[1:]])
    os.environ.pop("QT_PLUGIN_PATH", None)
    font = app.font()
    font.setHintingPreference(QFont.HintingPreference.PreferVerticalHinting)
    app.setFont(font)
    try:
        if file_io.update_config(CONFIG_PATH):
            raise ValueError(f"请检查配置文件及 [common] 节。\n{CONFIG_PATH}")
        window = MainWindow()
    except ValueError as error:
        QMessageBox.critical(None, "配置错误", str(error))
        if os.path.isfile(CONFIG_PATH):
            QDesktopServices.openUrl(QUrl.fromLocalFile(CONFIG_PATH))
        sys.exit(1)
    apply_theme(app.styleHints().colorScheme())
    app.styleHints().colorSchemeChanged.connect(apply_theme)
    window.show()
    QTimer.singleShot(0, window.check_all)
    with redirect_stdout(output):
        sys.exit(app.exec())
