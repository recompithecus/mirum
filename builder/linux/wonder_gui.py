"""Desktop front end for the Linux Builder. All compilation runs in a child process."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import sys

from PySide6.QtCore import Qt, QProcess, QThread, Signal, QUrl
from PySide6.QtGui import QColor, QFontDatabase, QIcon, QDesktopServices, QPalette
from PySide6.QtWidgets import (QApplication, QWidget, QLabel, QFrame, QVBoxLayout, QHBoxLayout,
                               QPushButton, QCheckBox, QFileDialog, QStackedWidget, QScrollArea,
                               QProgressBar, QPlainTextEdit, QMessageBox, QSizePolicy, QButtonGroup)

STYLE = """
QWidget { color:#f6f8fb; font-size:14px; font-family:"Segoe UI Variable Text","Segoe UI","Selawik","Noto Sans",sans-serif; }
QLabel#brand, QLabel#title, QLabel#step, QLabel#section, QLabel#drop, QPushButton#primary {
 font-family:"Bahnschrift SemiBold SemiConden","Bahnschrift SemiCondensed","Barlow Semi Condensed","Selawik",sans-serif;
 font-weight:600;
}
QWidget#window { background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #16181d,stop:0.55 #0e1013,stop:1 #08090b);
 border:1px solid #404349; border-radius:10px }
QLabel, QScrollArea, QScrollArea > QWidget > QWidget {background:transparent;border:none}
QLabel#dim { color:#bcc5d2;font-size:12px }
QLabel#soft {color:#e2e7ee;font-size:13px}
QLabel#section {color:#bcc5d2;font-size:12px;font-weight:600}
QLabel#title {font-size:24px;font-weight:600}
QLabel#brand {font-size:30px;color:white}
QLabel#step {font-size:16px;font-weight:600}
QFrame#panel, QPushButton {background:rgba(255,255,255,46);border:1px solid rgba(255,255,255,56);border-radius:6px}
QPushButton {font-weight:600;padding:8px 15px;min-height:20px}
QPushButton:hover {background:rgba(255,255,255,66)}
QPushButton:focus {border:1px solid #85b1ff}
QPushButton:checked {background:rgba(31,88,210,65);border:1px solid #4e86ec}
QPushButton#primary {font-size:17px;background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #3d78e6,stop:1 #1f58d2);border:1px solid #769beb}
QPushButton#primary:hover {background:#477ee3}
QPushButton:disabled, QPushButton#primary:disabled {color:#a2a6af;background:#393b40;border:1px solid #4d5056}
QPushButton#chrome {background:transparent;border:none;padding:0;font-size:19px}
QPushButton#chrome:hover {background:#34373e}
QCheckBox {spacing:7px}
QCheckBox::indicator {width:14px;height:14px}
QCheckBox::indicator:unchecked {border:1px solid #a5adbb;border-radius:3px;background:#20242c}
QCheckBox::indicator:unchecked:hover {border:1px solid #85b1ff}
QProgressBar {border:0;background:#262932;border-radius:5px;height:10px}
QProgressBar::chunk {background:#3570e2;border-radius:5px}
QPlainTextEdit {background:#1d2026;border:1px solid #42454b;border-radius:6px;padding:10px;color:#e6ebf2;font:12px monospace}
QScrollBar:vertical {width:9px;background:transparent}
QScrollBar::handle:vertical {background:#616469;border-radius:4px;min-height:25px}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0}
QToolTip {background:#181b21;color:white;border:1px solid #666;padding:6px}
"""


def box(parent, horizontal=False, margin=0, gap=10):
    layout = (QHBoxLayout if horizontal else QVBoxLayout)(parent)
    layout.setContentsMargins(*((margin,) * 4 if isinstance(margin, int) else margin))
    layout.setSpacing(gap)
    return layout


def group(layout, horizontal=False, margin=0, gap=10, panel=False):
    frame = QFrame()
    if panel:
        frame.setObjectName("panel")
    layout.addWidget(frame)
    return box(frame, horizontal, margin, gap)


def label(layout, text="", style="", wrap=False, center=False):
    item = QLabel()
    item.setTextFormat(Qt.PlainText)
    item.setText(text)
    item.setObjectName(style)
    item.setWordWrap(wrap)
    if center:
        item.setAlignment(Qt.AlignCenter)
    layout.addWidget(item)
    return item


def button(layout, text, action, style=""):
    item = QPushButton(text)
    item.setObjectName(style)
    item.clicked.connect(lambda: action())
    item.setCursor(Qt.PointingHandCursor)
    layout.addWidget(item)
    return item


def short(item, text, width):
    item.setToolTip(text)
    item.setText(item.fontMetrics().elidedText(text, Qt.ElideMiddle, width))


class Update(QThread):
    downloading = Signal(str)

    def run(self):
        self.tag = self.parent().launcher.auto_update(self.parent().version, self.downloading.emit)


def load_fonts():
    if getattr(load_fonts, "loaded", False):
        return
    folder = Path(__file__).with_name("fonts")
    for name in ("selawk.ttf", "selawksb.ttf", "BarlowSemiCondensed-SemiBold.ttf"):
        if QFontDatabase.addApplicationFont(str(folder / name)) < 0:
            print(f"Cannot load Builder font {name}", file=sys.stderr)
    load_fonts.loaded = True


class Builder(QWidget):
    def __init__(self, launcher, args, version, updates):
        super().__init__()
        load_fonts()
        self.launcher, self.args, self.version = launcher, args, version
        self.config = Path(os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config") / "wondershot"
        self.settings = self.config / "builder.json"
        try:
            saved = json.loads(self.settings.read_text(encoding="utf-8"))
            if not isinstance(saved, dict):
                saved = {}
        except (OSError, ValueError):
            saved = {}
        self.folder = Path(saved.get("out") or args.out) if args.out == launcher.DEFAULT else args.out
        self.folder = self.folder.expanduser().resolve()
        self.game = saved.get("game") or ""
        self.busy = self.valid = self.cancelled = self.current = False
        self.process = None
        self.setWindowTitle("Wondershot Builder")
        self.setWindowIcon(QIcon(str(launcher.ROOT.parents[2] / "wondershot.png")))
        self.setObjectName("window")
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        self.setStyleSheet(STYLE)
        screen = QApplication.primaryScreen().availableGeometry()
        self.setMinimumSize(min(850, screen.width()), min(600, screen.height()))
        self.resize(min(976, screen.width()), min(776, screen.height()))
        self.move(screen.center() - self.rect().center())
        self.setAcceptDrops(True)
        outer = box(self, gap=0)
        banner = group(outer, True, (36, 12, 14, 12), 4)
        banner.parentWidget().setFixedHeight(92)
        branding = group(banner, margin=(0, 8, 0, 0), gap=0)
        label(branding, "WONDERSHOT", "brand")
        label(branding, "Super Mario Bros. Wonder – Builder", "soft")
        banner.addStretch()
        for text, fn in [("−", self.showMinimized), ("×", self.close)]:
            control = button(banner, text, fn, "chrome")
            control.setFixedSize(36, 32)
            banner.setAlignment(control, Qt.AlignTop)
        line = label(outer)
        line.setFixedHeight(1)
        line.setStyleSheet("background:#46484d;margin:0 36px")
        body = group(outer, True, (30, 22, 36, 26), 32)
        outer.setStretch(2, 1)
        rail = group(body, gap=6)
        rail.parentWidget().setFixedWidth(208)
        self.steps = []
        for title, sub in [("Your game", "Choose your copy"), ("Build tools", "Compiler and libraries"),
                           ("Build", "Recompile the game"), ("Play", "All set")]:
            row = group(rail, True, (14, 0, 12, 0), 0)
            row.parentWidget().setFixedHeight(56)
            desc = group(row, gap=0)
            desc.addStretch()
            label(desc, title, "step")
            note = label(desc, sub, "dim")
            desc.addStretch()
            row.addStretch()
            self.steps.append((row.parentWidget(), label(row, "", "step"), note))
        rail.addStretch()
        self.update_text = label(rail, "", "soft", True)
        label(rail, f"Wondershot {version}  ·  Linux", "dim", True)
        label(rail, "Not affiliated with or endorsed by Nintendo. Built on your own copy of the game, on your PC. Nothing of it is shared.", "dim", True)
        self.pages = QStackedWidget()
        body.addWidget(self.pages, 1)
        setup = self.page()
        heading = group(setup, True)
        label(heading, "Set up", "title")
        heading.addStretch()
        button(heading, "Delete build cache…", self.clear_cache)
        label(setup, "Wondershot is built right here on your PC from your own copy of Super Mario Bros. Wonder – Nintendo Switch 2 Edition. Point the builder at it and press Build.", "soft", True)
        drop = group(setup, margin=(12, 15, 12, 15), gap=4, panel=True)
        self.drop = label(drop, "Drop your game here", "drop", center=True)
        self.drop.setStyleSheet("font-size:19px;font-weight:600")
        self.source = label(drop, "a folder with exefs and romfs, or the game's .nup file", "dim", center=True)
        choose = group(drop, True, (0, 10, 0, 0))
        choose.addStretch()
        button(choose, "Choose folder…", lambda: self.choose(False))
        button(choose, "Choose .nup file…", lambda: self.choose(True))
        choose.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        inside = QWidget()
        scroll.setWidget(inside)
        setup.addWidget(scroll, 1)
        fields = box(inside, gap=10)
        status = group(fields, True, (14, 10, 14, 10), panel=True)
        self.dot = label(status, "−", center=True)
        self.dot.setFixedSize(20, 20)
        self.status = label(status, "Waiting for your game", "soft", True)
        status.setStretch(1, 1)
        installed = group(fields, True, (12, 7, 12, 7), panel=True)
        self.installed = installed.parentWidget()
        info = group(installed, gap=2)
        label(info, "Wondershot is installed here", "soft", True)
        self.installed_version = label(info, "", "dim", True)
        installed.setStretch(0, 1)
        self.play_controls(installed)
        label(fields, "INSTALL TO", "section")
        dest = group(fields, True)
        self.path = label(dest, "", "soft")
        self.path.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.path.setStyleSheet("background:#383b41;border:1px solid #54565b;border-radius:6px;padding:10px 14px")
        dest.setStretch(0, 1)
        button(dest, "Change…", self.change)
        label(fields, "GAME FILES", "section")
        choices = group(fields, True)
        self.modes = QButtonGroup(self)
        for i, (title, subtitle) in enumerate([("Keep them where they are", "Linked. Keep the dump in place."),
                                                ("Copy into the game folder", "Stands alone. Uses several GB more.")]):
            card = button(choices, "", self.save)
            card.clicked.connect(lambda: self.refresh_buttons())
            card.setCheckable(True)
            card.setAccessibleName(title)
            card.setFixedHeight(56)
            card.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            content = box(card, margin=(12, 5, 8, 5), gap=0)
            label(content, title).setStyleSheet("font-weight:600;font-size:13px")
            label(content, subtitle, "dim")
            self.modes.addButton(card, i)
        self.modes.button(int(bool(saved.get("copy")))).setChecked(True)
        label(fields, "BUILD WORKSPACE", "section")
        self.portable = QCheckBox("Store the build workspace in the install folder")
        self.portable.setChecked(bool(saved.get("portable", True)))
        self.portable.toggled.connect(self.save)
        fields.addWidget(self.portable)
        self.workspace = label(fields, "", "dim")
        fields.addStretch()
        foot = group(setup, True, gap=18)
        self.hint = label(foot, "", "dim", True)
        self.build = button(foot, "BUILD WONDERSHOT", self.primary, "primary")
        self.build.setFixedSize(min(320, self.width() // 3), 48)
        self.build.setEnabled(False)
        self.build_pages()
        self.refresh()
        self.verdict("Waiting for your game")
        self.updates = updates
        if updates and os.environ.get("APPIMAGE"):
            self.pages.setEnabled(False)
            self.update_text.setText("Checking for updates…")
            self.worker = Update(self)
            self.worker.downloading.connect(lambda tag: self.update_text.setText(f"Downloading {tag}…"))
            self.worker.finished.connect(self.updated)
            self.worker.start()
        else:
            self.ready()

    def page(self):
        page = QWidget()
        self.pages.addWidget(page)
        return box(page, gap=12)

    def play_controls(self, row):
        button(row, "Game settings", lambda: self.play(True))
        self.strip = button(row, "Play", self.strip_clicked, "primary")

    def strip_clicked(self):
        if self.current:
            self.start()
        else:
            self.play()

    def primary(self):
        if self.current:
            self.play()
        else:
            self.start()

    def build_pages(self):
        progress = self.page()
        label(progress, "Building…", "title")
        self.stage = label(progress, "", "soft", True)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        progress.addWidget(self.bar)
        self.percent = label(progress, "0%")
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(4000)
        progress.addWidget(self.log, 1)
        bottom = group(progress, True)
        label(bottom, "You can leave this running in the background. To resume a stopped build, press Build again.", "dim", True)
        button(bottom, "Cancel", self.cancel)
        done = self.page()
        done.addStretch()
        label(done, "Ready to play", "brand", center=True)
        self.done = label(done, "", "soft", True, True)
        play = button(done, "Play", self.play, "primary")
        play.setFixedSize(280, 52)
        done.setAlignment(play, Qt.AlignHCenter)
        row = group(done, True)
        row.addStretch()
        button(row, "Game settings", lambda: self.play(True))
        button(row, "Open folder", lambda: self.open(self.folder))
        button(row, "Build again", self.back)
        row.addStretch()
        done.addStretch()
        error = self.page()
        label(error, "Build stopped", "title")
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        error.addWidget(self.details, 1)
        row = group(error, True)
        button(row, "Open log folder", lambda: self.open(self.config))
        button(row, "Copy details", lambda: QApplication.clipboard().setText(self.details.toPlainText()))
        row.addStretch()
        button(row, "Back", self.back, "primary")

    def updated(self):
        tag = getattr(self.worker, "tag", None)
        self.update_text.clear()
        if tag:
            try:
                self.launcher.restart(Path(os.environ["APPIMAGE"]), tag)
            except OSError:
                self.update_text.setText("Update installed. Reopen the AppImage.")
        self.pages.setEnabled(True)
        self.ready()

    def ready(self):
        rebuild = self.launcher.rebuild_args(self.folder, self.version) if self.updates else None
        if rebuild:
            self.game = str(rebuild[0])
            self.modes.button(int(rebuild[1] == "copy")).setChecked(True)
            self.start()
        elif self.game:
            self.check(self.game)

    def step(self, active):
        for i, (row, mark, _) in enumerate(self.steps):
            row.setObjectName("current" if i == active else "inactive")
            row.setStyleSheet("QFrame#current {background:rgba(255,255,255,46);border-left:3px solid white;border-radius:6px}")
            mark.setText("✓" if i < active else str(i + 1))
            mark.setStyleSheet("color:#7fe0a8" if i < active else "color:#f6f8fb")

    def work(self):
        if self.portable.isChecked():
            return self.folder / "build-workspace"
        key = hashlib.sha256(os.fsencode(self.folder)).hexdigest()[:20]
        return Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local/share") / "wondershot" / key / "build-workspace"

    def save(self):
        short(self.workspace, str(self.work()), self.width() - 360)
        try:
            self.config.mkdir(mode=0o700, parents=True, exist_ok=True)
            data = dict(game=self.game, out=str(self.folder), copy=self.modes.checkedId() == 1,
                        portable=self.portable.isChecked())
            temp = self.settings.with_suffix(".tmp")
            temp.write_text(json.dumps(data), encoding="utf-8")
            temp.replace(self.settings)
        except OSError as exc:
            self.update_text.setText(f"Settings could not be saved. {exc}")

    def refresh(self):
        installed = all((self.folder / p).is_file() for p in ("wonder", "image.bin", "wonder_vk.so", "libSDL2-2.0.so.0"))
        self.installed.setVisible(installed)
        if installed:
            try:
                lines = (self.folder / "wondershot_version.txt").read_text(encoding="utf-8").splitlines()
                stamp = dict(line.split("=", 1) for line in lines if "=" in line)
            except (OSError, UnicodeError):
                stamp = {}
            version = stamp.get("version", "")
            built = stamp.get("built", "")
            self.installed_version.setText(" · ".join(filter(None, [version, "Built " + built if built else ""])))
            source = stamp.get("game")
            if not self.game and source and Path(source).exists():
                self.game = source
        self.refresh_buttons()
        short(self.path, str(self.folder), max(320, self.width() - 470))
        short(self.workspace, str(self.work()), self.width() - 360)
        self.step(1 if self.valid else 0)

    def refresh_buttons(self):
        """Update when this Builder is a newer release than the install, Rebuild when the choices differ, else Play."""
        installed = all((self.folder / p).is_file() for p in ("wonder", "image.bin", "wonder_vk.so", "libSDL2-2.0.so.0"))
        try:
            lines = (self.folder / "wondershot_version.txt").read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError):
            lines = []
        stamp = dict(line.split("=", 1) for line in lines if "=" in line)
        version, files, source = (stamp.get(k, "") for k in ("version", "files", "game"))
        tagged = self.launcher.builder.BUILDER_TAG.fullmatch
        # (a build from source has no release to compare: it can always be built again)
        outdated = not (tagged(version) and tagged(self.version)) or self.launcher.builder.newer(self.version, version)
        changed = bool(files and files != ("copy" if self.modes.checkedId() == 1 else "link")
                       or self.valid and source and Path(source).resolve() != Path(self.game).resolve())
        self.current = installed and not outdated and not changed
        self.build.setText("BUILD WONDERSHOT" if not installed else "UPDATE WONDERSHOT" if outdated else
                           "REBUILD WONDERSHOT" if changed else "PLAY")
        self.hint.setText("The first build takes a while (your PC recompiles the whole game). After that, just press Play." if not installed else
                          "Update recompiles only what changed." if outdated else
                          "Your choices differ from this install: rebuild to apply them." if changed else
                          "Wondershot is up to date.")
        self.build.setEnabled(self.current or self.valid)
        self.strip.setText("Rebuild" if self.current else "Play")
        self.strip.setEnabled(not self.current or self.valid)

    def verdict(self, text, state=0):
        self.valid = state == 1
        self.dot.setText(["−", "✓", "!"][state])
        color = ["#7c8aa0", "#268552", "#b54151"][state]
        self.dot.setStyleSheet(f"background:{color};border-radius:10px;color:white;font-weight:bold")
        self.status.setText(text)
        self.steps[0][2].setText("Found" if self.valid else "Choose your copy")
        self.refresh_buttons()
        self.step(1 if self.valid else 0)

    def choose(self, file):
        path = (QFileDialog.getOpenFileName(self, "Choose your game", "", "Game dump (*.nup *.NUP)")[0]
                if file else QFileDialog.getExistingDirectory(self, "Choose the folder with exefs and romfs"))
        if path:
            self.check(path)

    def change(self):
        path = QFileDialog.getExistingDirectory(self, "Choose where Wondershot goes", str(self.folder.parent))
        if path:
            self.folder = Path(path).resolve()
            if not (self.folder / "wonder").is_file() and any(
                    p.name != "build-workspace" or not p.is_dir() for p in self.folder.iterdir()):
                self.folder /= "Wondershot"
            previous = self.game
            self.refresh()
            self.save()
            if not previous and self.game:
                self.check(self.game)

    def clear_cache(self):
        work = self.work()
        cache = work / "sa"
        if not cache.is_dir() or work.is_symlink() or cache.is_symlink() or not (cache / "build").is_dir():
            QMessageBox.information(self, "Wondershot Builder", "No regular build cache found in this workspace.")
            return
        if QMessageBox.question(self, "Delete build cache", f"Delete compiled files in {cache}?\n\nYour saves and extracted game files will stay in place.",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            try:
                shutil.rmtree(cache)
            except OSError as exc:
                QMessageBox.warning(self, "Could not delete build cache", str(exc))

    def check(self, path):
        if self.busy:
            return
        self.game = str(path)
        self.drop.setText("Your game")
        short(self.source, self.game, self.width() - 405)
        self.verdict("Checking your game…")
        self.save()
        self.execute(["--check", "--game", self.game], True)

    def start(self):
        if self.busy or not self.game:
            return
        self.save()
        self.eta = ""
        self.warning = ""
        self.busy = True
        self.cancelled = False
        self.pages.setCurrentIndex(1)
        self.total_files = self.completed_files = 0
        self.step(1)
        self.stage.setText("Starting")
        self.bar.setValue(0)
        self.percent.setText("0%")
        self.log.clear()
        self.file = None
        try:
            self.file = (self.config / "build.log").open("w", encoding="utf-8")
        except OSError:
            pass
        self.execute(["--game", self.game, "--out", str(self.folder), "--work", str(self.work()),
                      "--jobs", str(self.args.jobs), "--game-files", "copy" if self.modes.checkedId() else "link"], False)

    def execute(self, args, checking):
        if self.process:
            self.process.kill()
        p = self.process = QProcess(self)
        p.setProcessChannelMode(QProcess.MergedChannels)
        if sys.platform == "linux":
            p.setUnixProcessParameters(QProcess.UnixProcessFlag.CreateNewSession)
        self.buffer = b""
        self.verdict_line = ""
        p.readyReadStandardOutput.connect(lambda: self.read(p, checking))
        p.finished.connect(lambda code, status: self.finished(p, checking, code))
        p.errorOccurred.connect(lambda error: self.finished(p, checking, 1) if error == QProcess.FailedToStart else None)
        p.start(sys.executable, ["-I", "-B", "-u", str(Path(__file__).with_name("wondershot.py")), "--no-update", *args])

    def read(self, p, checking, flush=False):
        if self.process is not p:
            return
        self.buffer += bytes(p.readAllStandardOutput())
        if flush:
            self.buffer += b"\n"
        while b"\n" in self.buffer:
            line, self.buffer = self.buffer.split(b"\n", 1)
            text = line.decode("utf-8", "replace").strip()
            if not text:
                continue
            if checking:
                self.verdict_line = text
                continue
            if text.startswith("@@progress "):
                try:
                    value = float(text.split()[1])
                    self.bar.setValue(int(value * 1000))
                    detail = f"    {self.completed_files} of {self.total_files} files" if self.total_files else self.eta
                    self.percent.setText(f"{value:.0%}" + detail)
                except (ValueError, IndexError, OverflowError):
                    pass
            elif text.startswith("@@files "):
                try:
                    self.completed_files, self.total_files = map(int, text.split()[1:])
                except ValueError:
                    self.completed_files = self.total_files = 0
            elif text.startswith("@@eta "):
                try:
                    seconds = max(0, int(float(text.split()[1])))
                    self.eta = f"    About {seconds // 60}:{seconds % 60:02d} remaining" if seconds else ""
                except (ValueError, IndexError, OverflowError):
                    self.eta = ""
            elif text.startswith("@@stage "):
                _, key, title = text.split(" ", 2)
                self.eta = ""
                self.completed_files = self.total_files = 0
                self.stage.setText(title)
                self.step(1 if key in ("tools", "dump") else 2)
            elif text.startswith("@@warn "):
                self.warning = text[7:]
                self.log.appendPlainText(self.warning)
                if self.file:
                    self.file.write(self.warning + "\n")
            elif not text.startswith("@@") or text.startswith("@@error"):
                self.log.appendPlainText(text)
                if self.file:
                    self.file.write(text + "\n")

    def finished(self, p, checking, code):
        p.deleteLater()
        if p is not self.process:
            return
        self.read(p, checking, True)
        self.process = None
        if checking:
            line = self.verdict_line
            ok = not code and line.startswith("@@check ok ")
            self.verdict(line.removeprefix("@@check ok ").removeprefix("@@check bad ") or "Unable to check the game.", 1 if ok else 2)
            return
        if self.file:
            self.file.close()
        self.busy = False
        if self.cancelled:
            self.back()
        elif code:
            self.details.setPlainText(self.log.toPlainText()[-6000:] or p.errorString())
            self.pages.setCurrentIndex(3)
        else:
            self.step(4)
            self.done.setText(f"Wondershot is in {self.folder}. " + (self.warning or "Plug in a controller or use your keyboard."))
            self.pages.setCurrentIndex(2)

    def cancel(self):
        if self.busy and self.process:
            self.cancelled = True
            p = self.process
            self.stage.setText("Stopping…")
            if sys.platform == "linux" and p.processId():
                try:
                    os.killpg(p.processId(), signal.SIGTERM)
                except ProcessLookupError:
                    p.terminate()
            else:
                p.terminate()

    def back(self):
        self.pages.setCurrentIndex(0)
        self.refresh()
        if self.game:
            self.check(self.game)

    def play(self, settings=False):
        import subprocess
        env = {k: v for k, v in os.environ.items() if k not in ("APPDIR", "APPIMAGE", "ARGV0", "OWD", "LONGSHOT_TOOLS", "WONDERSHOT_TOOLS")}
        env["LONGSHOT_NO_UPDATE_CHECK"] = "1"
        if settings:
            env["WONDER_MENU_AT_START"] = "1"
        try:
            subprocess.Popen([str(self.folder / "wonder")], cwd=self.folder, env=env, start_new_session=True)
        except OSError as exc:
            QMessageBox.warning(self, "Could not start Wondershot", str(exc))

    def open(self, path):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def dragEnterEvent(self, event):
        if self.pages.isEnabled() and not self.pages.currentIndex() and any(u.isLocalFile() for u in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        for url in event.mimeData().urls():
            if url.isLocalFile():
                self.check(url.toLocalFile())
                event.acceptProposedAction()
                return

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and event.position().y() < 92:
            self.windowHandle().startSystemMove()

    def closeEvent(self, event):
        if self.busy or (hasattr(self, "worker") and self.worker.isRunning()):
            event.ignore()
            if self.busy and QMessageBox.question(self, "Building Wondershot", "Cancel the current build?") == QMessageBox.Yes:
                self.cancel()
            return
        if self.process:
            self.process.kill()
            self.process.waitForFinished(2000)
        event.accept()


def run(launcher, args, version, updates):
    app = QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    palette = app.palette()
    for role, color in [(QPalette.Window, "#16181d"), (QPalette.Base, "#101216"),
                        (QPalette.AlternateBase, "#22252b"), (QPalette.Button, "#373a41"),
                        (QPalette.Text, "#f6f8fb"), (QPalette.WindowText, "#f6f8fb"),
                        (QPalette.ButtonText, "#f6f8fb"), (QPalette.Highlight, "#285ed2")]:
        palette.setColor(role, QColor(color))
    app.setPalette(palette)
    window = Builder(launcher, args, version, updates)
    window.show()
    return app.exec()
