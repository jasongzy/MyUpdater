import os
from concurrent.futures import Future
from functools import partial
from string import Template

from PySide6.QtCore import QEasingCurve, QMargins, QPropertyAnimation, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QMouseEvent, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
RES_DIR = os.path.join(ROOT_DIR, "res")
COLORS = {
    "bg": ("#f6f6f5", "#191b1d"),
    "paper": ("#ffffff", "#24272a"),
    "text": ("#212426", "#f0f1f3"),
    "dim": ("#626971", "#aab2bb"),
    "rule": ("#e4e5e7", "#383b40"),
    "edge": ("#d9dce0", "#474b51"),
    "brand": ("#ac450c", "#ffaf77"),
    "onbrand": ("#ffffff", "#351908"),
    "progress": ("#d8631f", "#ffa463"),
    "tint": ("#fff3e9", "#3c2e23"),
    "ready": ("#0757b6", "#90caff"),
    "install": ("#7229bd", "#d4abff"),
    "waiting": ("#835100", "#ffda72"),
    "success": ("#13704a", "#77d5a8"),
    "danger": ("#bf123b", "#ff9aaf"),
    "quiet": ("#f8f9fa", "#202225"),
    "track": ("#ebedf0", "#42474b"),
    "logo": ("transparent", "#e4e7eb"),
}
STATES = {
    "checking": ("正在检查", "\ue721", "dim"),
    "ready": ("发现更新", "\ue74a", "ready"),
    "latest": ("已是最新", "\ue930", "latest"),
    "starting": ("准备更新", "\ue895", "install"),
    "waiting": ("等待确认", "\ue946", "waiting"),
    "downloading": ("下载中", "", "download"),
    "installing": ("正在安装", "\ue7b8", "install"),
    "done": ("更新完成", "\ue930", "success"),
    "check_failed": ("检查失败", "\ue783", "danger"),
    "update_failed": ("更新失败", "\ue783", "danger"),
}
UPDATING = {"starting", "waiting", "downloading", "installing"}


def apply_theme(scheme: Qt.ColorScheme) -> None:
    dark = scheme == Qt.ColorScheme.Dark
    colors = {key: pair[dark] for key, pair in COLORS.items()}
    with open(os.path.join(ROOT_DIR, "style.qss"), encoding="utf-8") as f:
        QApplication.instance().setStyleSheet(Template(f.read()).substitute(colors))
    pixmap = QIcon(os.path.join(RES_DIR, "github.svg")).pixmap(48, 48)
    painter = QPainter(pixmap)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    painter.fillRect(pixmap.rect(), QColor(colors["dim"]))
    painter.end()
    icon = QIcon(pixmap)
    for window in QApplication.topLevelWidgets():
        for button in window.findChildren(QToolButton, "github"):
            button.setIcon(icon)


def label(text: str, role: str = "") -> QLabel:
    widget = QLabel(objectName=role)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setText(text)
    widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    return widget


def columns(parent: QWidget, identity: QWidget, version: QWidget, status: QWidget, actions: QWidget) -> None:
    layout = QHBoxLayout(parent)
    layout.setContentsMargins(18, 0, 14, 0)
    layout.setSpacing(16)
    layout.addWidget(identity, 15)
    layout.addWidget(version, 11)
    layout.addWidget(status, 10)
    actions.setFixedWidth(206)
    actions.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
    layout.addWidget(actions)


class IconButton(QPushButton):
    def __init__(self, text: str, glyph: str, name: str, *, checkable: bool = False) -> None:
        super().__init__(objectName=name, checkable=checkable)
        self.glyph = QLabel(glyph, objectName="glyph")
        self.caption = QLabel()
        self.set_caption(text)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setSpacing(8)
        for widget in (self.glyph, self.caption):
            widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            layout.addWidget(widget)

    def set_caption(self, text: str) -> None:
        self.caption.setText(text)
        self.setAccessibleName(text)


class Logo(QLabel):
    launch = Signal()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.launch.emit()


class AppRow(QFrame):
    resumed = Signal()

    def __init__(self, name: str, logo: str, repo: str, url: str, directory: str, exe: str) -> None:
        super().__init__(objectName="row")
        self.name = name
        self.directory = directory
        self.exe = exe
        self.prompt = None
        self.local = self.latest = self.note = ""
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(0)
        line = QWidget()
        line.setFixedHeight(66)
        self.body.addWidget(line)

        identity = QWidget()
        heading = QHBoxLayout(identity)
        heading.setContentsMargins(0, 0, 0, 0)
        heading.setSpacing(12)
        self.logo = Logo()
        icon = QIcon(os.path.join(RES_DIR, logo))
        self.logo.setPixmap(icon.pixmap(QSize(34, 34), self.devicePixelRatio()))
        self.logo.setFixedSize(38, 38)
        self.logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.logo.setToolTip("双击启动 " + name)
        self.logo.launch.connect(self.launch)
        heading.addWidget(self.logo)
        names = QVBoxLayout()
        names.setSpacing(2)
        names.addWidget(label(name, "name"))
        names.addWidget(label(repo, "repo"))
        heading.addLayout(names, 1)
        heading.setAlignment(names, Qt.AlignmentFlag.AlignVCenter)
        identity.setToolTip(f"{name}\n{repo}")

        self.version = label("", "version")
        self.version.setWordWrap(True)
        self.version.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        status = QWidget()
        stack = QVBoxLayout(status)
        stack.setContentsMargins(0, 0, 0, 0)
        stack.setSpacing(6)
        stack.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self.status = QFrame(objectName="status")
        text = QHBoxLayout(self.status)
        text.setSpacing(8)
        self.glyph = QLabel(objectName="glyph")
        self.caption = QLabel(objectName="caption")
        self.percent = QLabel()
        text.addWidget(self.glyph)
        text.addWidget(self.caption)
        text.addStretch()
        text.addWidget(self.percent)
        stack.addWidget(self.status)
        self.bar = QProgressBar(textVisible=False)
        self.bar.setAccessibleName(name + " 下载进度")
        self.bar.setFixedHeight(5)
        self.bar.setRange(0, 1000)
        self.motion = QPropertyAnimation(self.bar, b"value", self)
        self.motion.setDuration(115)
        self.motion.setEasingCurve(QEasingCurve.Type.OutCubic)
        stack.addWidget(self.bar)

        actions = QWidget()
        tools = QHBoxLayout(actions)
        tools.setContentsMargins(0, 0, 0, 0)
        tools.setSpacing(3)
        tools.addStretch()
        self.action = QPushButton(objectName="action")
        self.action.setFixedSize(58, 30)
        tools.addWidget(self.action)
        tools.addSpacing(4)
        self.play = QToolButton(text="\ue768")
        self.play.clicked.connect(self.launch)
        folder = QToolButton(text="\ue8b7")
        folder.clicked.connect(lambda: self.open_url(QUrl.fromLocalFile(self.directory)))
        github = QToolButton(objectName="github", iconSize=QSize(14, 14))
        github.clicked.connect(lambda: self.open_url(QUrl(url)))
        self.more = QToolButton(text="\ue70d", checkable=True)
        self.more.toggled.connect(self.show_details)
        for button, title in (
            (self.play, "启动应用"),
            (folder, "打开目录"),
            (github, "打开 GitHub"),
            (self.more, "应用详情"),
        ):
            button.setFixedSize(32, 32)
            button.setAccessibleName(f"{title} {name}")
            button.setToolTip(title)
            tools.addWidget(button)
        folder.setToolTip(f"打开目录\n{directory}")
        folder.setEnabled(os.path.isdir(directory))
        github.setToolTip(f"打开 GitHub\n{url}")
        columns(line, identity, self.version, status, actions)
        self.details = label("", "details")
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.details.setWordWrap(True)
        self.details.hide()
        self.body.addWidget(self.details)
        self.set_state("checking")

    def launch(self) -> None:
        if not self.play.isEnabled():
            return
        try:
            path = os.path.abspath(self.exe)
            os.startfile(path, cwd=os.path.dirname(path))
        except OSError as e:
            QMessageBox.warning(self, self.name, str(e))

    def open_url(self, url: QUrl) -> None:
        if not QDesktopServices.openUrl(url):
            QMessageBox.warning(self, self.name, f"无法打开 {url.toDisplayString()}")

    def show_details(self, show: bool) -> None:
        self.more.setText("\ue70e" if show else "\ue70d")
        self.details.setVisible(show)
        if show:
            self.details.setText(
                f"本地版本    {self.local or '未知'}        最新版本    {self.latest or '待确认'}\n"
                f"安装目录    {self.directory}\n{self.note}".rstrip()
            )

    def set_state(self, state: str, note: str = "") -> None:
        self.state = state
        self.note = note
        title, glyph, tone = STATES[state]
        self.caption.setText(title)
        self.glyph.setText(glyph)
        self.glyph.setVisible(bool(glyph))
        self.status.setToolTip(note or title)
        for widget in (self.status, self.caption, self.glyph, self.percent, self.action):
            widget.setProperty("tone", tone)
            widget.style().polish(widget)
        downloading = state == "downloading"
        self.status.layout().setContentsMargins(QMargins() if downloading else QMargins(9, 4, 9, 4))
        policy = QSizePolicy.Policy.Preferred if downloading else QSizePolicy.Policy.Maximum
        self.status.setSizePolicy(policy, QSizePolicy.Policy.Preferred)
        self.percent.setVisible(downloading)
        self.bar.setVisible(downloading)
        if not downloading:
            self.motion.stop()
            self.bar.setValue(0)
        version = self.local or "—"
        if self.latest and state not in ("latest", "done", "checking"):
            version += "   →   " + self.latest
        self.version.setText(version)
        self.version.setToolTip(version)
        self.action.setVisible(state in ("ready", "check_failed", "update_failed"))
        self.action.setText("更新" if state == "ready" else "重试")
        self.action.setAccessibleName(f"{self.action.text()} {self.name}")
        self.play.setEnabled(state not in UPDATING and os.path.isfile(self.exe))
        self.play.setToolTip(f"启动应用\n{self.exe}")
        self.logo.setCursor(Qt.CursorShape.PointingHandCursor if self.play.isEnabled() else Qt.CursorShape.ArrowCursor)
        if self.more.isChecked():
            self.show_details(True)

    def progress(self, received: float, total: float) -> int:
        if received >= total:
            self.set_state("installing")
            return 100
        if self.state != "downloading":
            self.set_state("downloading")
        value = int(received * 1000 / total)
        percent = value // 10
        self.percent.setText(f"{percent}%")
        self.motion.stop()
        self.motion.setStartValue(self.bar.value())
        self.motion.setEndValue(value)
        self.motion.start()
        self.note = f"已下载 {received / 1024**2:.1f} / {total / 1024**2:.1f} MB"
        self.bar.setToolTip(self.note)
        if self.more.isChecked():
            self.show_details(True)
        return percent

    def ask(self, future: Future, title: str, detail: str, choices: tuple[str, ...]) -> None:
        self.previous_state = self.state
        self.set_state("waiting")
        self.prompt = future
        self.panel = QFrame(objectName="prompt")
        box = QVBoxLayout(self.panel)
        box.setContentsMargins(18, 12, 18, 12)
        box.addWidget(label(title, "question"))
        info = label(detail, "info")
        info.setWordWrap(True)
        info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box.addWidget(info)
        options = QHBoxLayout()
        for index, text in enumerate((*choices, "取消更新")):
            button = QPushButton(text, objectName="cancel" if index == len(choices) else "choice")
            button.clicked.connect(partial(self.answer, index if index < len(choices) else None))
            options.addWidget(button)
        options.addStretch()
        box.addLayout(options)
        self.body.addWidget(self.panel)

    def answer(self, index: int | None) -> None:
        future = self.prompt
        self.prompt = None
        self.panel.hide()
        self.panel.deleteLater()
        if index is None:
            future.cancel()
        else:
            self.set_state(self.previous_state)
            self.resumed.emit()
            future.set_result(index)
