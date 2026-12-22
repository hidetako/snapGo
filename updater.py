# -*- coding: utf-8 -*-
"""
SnapGo 自動更新
GitHub Releases の最新版を確認し、インストーラー(SnapGo-Setup-x.y.z.exe)を
ダウンロード → SHA256SUMS.txt で検証 → サイレント実行して自分を更新する。
"""
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request

from PyQt5.QtCore import QObject, QThread, QTimer, QSettings, pyqtSignal

# ★ 自分のリポジトリ (owner/repo) に変更する
GITHUB_REPO = "hidetako/snapgo"

API_LATEST = "https://api.github.com/repos/%s/releases/latest"
ASSET_RE = re.compile(r"^SnapGo-Setup-(\d+\.\d+\.\d+)\.exe$")
SUMS_NAME = "SHA256SUMS.txt"
USER_AGENT = "SnapGo-Updater"
CHECK_INTERVAL_MS = 24 * 60 * 60 * 1000   # 24時間ごと
FIRST_CHECK_DELAY_MS = 30 * 1000           # 起動30秒後
RETRY_BUSY_MS = 60 * 1000                  # キャプチャ中なら1分後に再試行
INSTALL_DELAY_MS = 3 * 1000                 # 予告してからインストールを始めるまで
RETRY_INSTALL_SEC = 24 * 60 * 60           # 同じ版の自動インストールは1日1回まで
MAX_LOG_BYTES = 1024 * 1024

log = logging.getLogger("snapgo")


def log_path():
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    d = os.path.join(base, "SnapGo")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "snapgo.log")


def setup_logging():
    """%LOCALAPPDATA%\\SnapGo\\snapgo.log に動作記録を残す（更新トラブルの切り分け用）"""
    try:
        path = log_path()
        if os.path.exists(path) and os.path.getsize(path) > MAX_LOG_BYTES:
            try:
                os.replace(path, path + ".old")     # 際限なく増えないように、1 世代だけ残す
            except OSError:
                pass                                # ほかの SnapGo が開いている。次の起動で
        handler = logging.FileHandler(path, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        log.addHandler(handler)
        log.setLevel(logging.INFO)
    except Exception:
        pass


def _now():
    import datetime
    return datetime.datetime.now().strftime("%H:%M")


def parse_version(text):
    nums = [int(x) for x in re.findall(r"\d+", text or "")[:3]]
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums)


def is_frozen():
    return bool(getattr(sys, "frozen", False))


class UpdateInfo:
    def __init__(self, version, html_url, asset_name=None, asset_url=None, sha256=None):
        self.version = version
        self.html_url = html_url
        self.asset_name = asset_name
        self.asset_url = asset_url
        self.sha256 = sha256

    @property
    def installable(self):
        return bool(self.asset_url and self.sha256)


def _open(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                               "Accept": "application/vnd.github+json, */*"})
    return urllib.request.urlopen(req, timeout=timeout)


def _is_ssl_error(ex):
    import ssl
    return isinstance(ex, ssl.SSLError) or isinstance(getattr(ex, "reason", None), ssl.SSLError)


def _curl_path():
    """Windows 10 1803 以降に同梱の curl.exe（Windows の証明書ストアで検証する）"""
    if sys.platform != "win32":
        return None
    p = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "curl.exe")
    return p if os.path.exists(p) else None


def _curl_fetch(url, dest=None, timeout=60):
    """curl.exe でダウンロード。dest=None なら bytes を返す"""
    curl = _curl_path()
    if not curl:
        raise RuntimeError("curl.exe が見つかりません")
    args = [curl, "-sSL", "--fail", "--max-time", str(timeout), "-A", USER_AGENT,
            "-H", "Accept: application/vnd.github+json, */*", url]
    if dest:
        args += ["-o", dest]
    r = subprocess.run(args, capture_output=True, timeout=timeout + 10,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0:
        raise RuntimeError("curl failed (%s): %s" % (r.returncode, r.stderr.decode("utf-8", "replace").strip()[:200]))
    return None if dest else r.stdout


def _read_url(url, timeout=15):
    """URL の内容を bytes で返す。SSL 検証に失敗したら curl.exe (Windows 証明書ストア) で再試行"""
    try:
        with _open(url, timeout=timeout) as r:
            return r.read()
    except Exception as ex:
        if _is_ssl_error(ex) and _curl_path():
            log.warning("urllib SSL error (%s); retrying with curl.exe", ex)
            return _curl_fetch(url, timeout=timeout)
        raise


def parse_sums(text, name):
    for line in text.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[-1].lstrip("*") == name:
            return parts[0].lower()
    return None


def fetch_latest(repo=GITHUB_REPO, api_base=None):
    url = api_base if api_base else API_LATEST % repo
    data = json.loads(_read_url(url).decode("utf-8"))
    tag = data.get("tag_name") or data.get("name") or ""
    assets = data.get("assets") or []
    setup = next((a for a in assets if ASSET_RE.match(a.get("name", ""))), None)
    sums = next((a for a in assets if a.get("name") == SUMS_NAME), None)
    info = UpdateInfo(tag.lstrip("vV"), data.get("html_url", ""))
    if setup:
        info.asset_name = setup["name"]
        info.asset_url = setup["browser_download_url"]
        if sums:
            info.sha256 = parse_sums(_read_url(sums["browser_download_url"]).decode("utf-8", "replace"),
                                     setup["name"])
    return info


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def download(url, dest, progress=None):
    tmp = dest + ".part"
    try:
        _download_urllib(url, tmp, progress)
    except Exception as ex:
        if _is_ssl_error(ex) and _curl_path():
            log.warning("download SSL error (%s); retrying with curl.exe", ex)
            if progress:
                progress(0, 0)
            _curl_fetch(url, dest=tmp, timeout=600)
        else:
            raise
    os.replace(tmp, dest)
    return dest


def _download_urllib(url, tmp, progress=None):
    with _open(url, timeout=60) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        last = -1
        for chunk in iter(lambda: r.read(1024 * 256), b""):
            f.write(chunk)
            done += len(chunk)
            mb = done // (1024 * 1024)
            if progress and mb != last:
                last = mb
                progress(done, total)


def download_dir():
    d = os.path.join(tempfile.gettempdir(), "SnapGoUpdate")
    os.makedirs(d, exist_ok=True)
    return d


def start_menu_shortcut():
    """インストーラーが作るスタートメニューのショートカット（--tray 付き）"""
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None
    lnk = os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs", "SnapGo", "SnapGo.lnk")
    return lnk if os.path.exists(lnk) else None


APPLY_SCRIPT = """@echo off
"%SNAPGO_SETUP%" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP- /CLOSEAPPLICATIONS
"%SystemRoot%\\System32\\ping.exe" -n 3 127.0.0.1 >nul
if defined SNAPGO_LNK goto lnk
start "" "%SNAPGO_EXE%" --tray
exit /b
:lnk
start "" explorer.exe "%SNAPGO_LNK%"
"""


def launch_installer(path):
    """
    Inno Setup をサイレント実行し、終了後に SnapGo を起動し直す。
    インストーラー側も起動を試みるが、二重起動防止で 1 つだけ残る。
    場所は環境変数で渡し、スクリプトは ASCII だけにする
    （ユーザー名に日本語などが入っていても、文字コードの違いで壊れないように）。
    """
    lnk = start_menu_shortcut()
    env = dict(os.environ, SNAPGO_SETUP=path, SNAPGO_EXE=sys.executable,
               PYINSTALLER_RESET_ENVIRONMENT="1")   # 起動し直す SnapGo を、この実行の子と見なさせない
    env.pop("SNAPGO_LNK", None)
    if lnk:
        env["SNAPGO_LNK"] = lnk
    name = "apply_update.cmd"
    with open(os.path.join(download_dir(), name), "w", encoding="ascii", newline="\r\n") as f:
        f.write(APPLY_SCRIPT)
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    log.info("apply update: %s (restart via %s)", path, "shortcut" if lnk else "exe")
    return subprocess.Popen(["cmd", "/c", name], cwd=download_dir(), env=env,
                            close_fds=True, creationflags=flags)


def remove_old_installers(keep):
    """前の版のインストーラー（1 つ 30MB 弱）を残さない"""
    for name in os.listdir(download_dir()):
        if name != keep and re.match(r"^SnapGo-Setup-.*\.exe(\.part)?$", name):
            try:
                os.remove(os.path.join(download_dir(), name))
            except OSError:
                pass


class Interrupted(Exception):
    """アプリの終了でダウンロードを打ち切った"""


class UpdateWorker(QThread):
    """バックグラウンドで確認 (+ダウンロード・検証)"""
    progress = pyqtSignal(str)            # 進行状況（メニューの状態行・通知用）
    no_update = pyqtSignal()
    found = pyqtSignal(object)            # 新版あり（インストール不可 or ダウンロード無効）
    ready = pyqtSignal(object, str)       # 新版あり、検証済みインストーラーのパス
    failed = pyqtSignal(str)

    def __init__(self, current_version, repo=GITHUB_REPO, do_download=True, api_base=None):
        super().__init__()
        self.current = current_version
        self.repo = repo
        self.do_download = do_download
        self.api_base = api_base

    def run(self):
        try:
            log.info("update check: current=%s repo=%s", self.current, self.repo)
            self.progress.emit("更新を確認しています…")
            info = fetch_latest(self.repo, self.api_base)
            log.info("latest=%s asset=%s sha=%s", info.version, info.asset_name,
                     (info.sha256 or "")[:12])
            if parse_version(info.version) <= parse_version(self.current):
                self.no_update.emit()
                return
            if not (self.do_download and info.installable):
                self.found.emit(info)
                return
            dest = os.path.join(download_dir(), info.asset_name)
            if not (os.path.exists(dest) and sha256_file(dest) == info.sha256):
                self.progress.emit("v%s をダウンロードしています…" % info.version)
                remove_old_installers(info.asset_name)

                def on_progress(done, total):
                    if self.isInterruptionRequested():
                        raise Interrupted("終了のため中断")
                    if total:
                        self.progress.emit("v%s をダウンロード中 %.1f / %.1f MB" % (
                            info.version, done / 1048576, total / 1048576))
                    else:
                        self.progress.emit("v%s をダウンロード中 %.1f MB" % (info.version, done / 1048576))
                download(info.asset_url, dest, on_progress)
            self.progress.emit("v%s を検証しています (SHA-256)…" % info.version)
            actual = sha256_file(dest)
            if actual != info.sha256:
                os.remove(dest)
                raise ValueError("SHA256 が一致しません (期待 %s… / 実際 %s…)" % (info.sha256[:12], actual[:12]))
            log.info("installer ready: %s", dest)
            self.ready.emit(info, dest)
        except Exception as ex:  # ネットワーク不通などは通知のみ
            log.warning("update check failed: %s: %s", type(ex).__name__, ex)
            self.failed.emit("%s: %s" % (type(ex).__name__, ex))


class AutoUpdater(QObject):
    """
    アプリ側の司令塔。
    - 常駐時: 起動30秒後と24時間ごとに確認
    - 検証済みインストーラーが用意できたら、キャプチャ中でなければ実行して終了
    """
    status = pyqtSignal(str, str, bool)   # (title, message, is_warning) → トレイ通知
    offer = pyqtSignal(str, str)          # 手動更新の案内（クリックでダウンロードページを開く通知）
    state = pyqtSignal(str)               # 現在の状態（トレイメニューの「状態」行）
    quit_requested = pyqtSignal()

    def __init__(self, current_version, is_busy, repo=GITHUB_REPO, parent=None):
        super().__init__(parent)
        self.current = current_version
        self.is_busy = is_busy
        self.repo = repo
        self.settings = QSettings("SnapGo", "SnapGo")
        self.worker = None
        self.pending = None   # (info, path)
        self.manual = False
        self._state_text = "待機中"
        self._last_toast_key = None
        self.last_found = None
        self.timer = QTimer(self)
        self.timer.setInterval(CHECK_INTERVAL_MS)
        self.timer.timeout.connect(self._auto_check)
        self.retry = QTimer(self)             # キャプチャ中で待たせている更新の再試行
        self.retry.setSingleShot(True)
        self.retry.timeout.connect(self.try_install)

    # ---- 設定 ----
    @property
    def enabled(self):
        return self.settings.value("auto_update", True, type=bool)

    @enabled.setter
    def enabled(self, v):
        self.settings.setValue("auto_update", bool(v))
        if v and is_frozen():
            self.timer.start()
        else:
            self.timer.stop()

    def start(self):
        if is_frozen() and self.enabled:
            QTimer.singleShot(FIRST_CHECK_DELAY_MS, self._auto_check)
            self.timer.start()

    def stop(self):
        """アプリの終了時。確認中のスレッドを残したまま終わると、異常終了になる"""
        if self.worker is not None and self.worker.isRunning():
            self.worker.requestInterruption()
            if not self.worker.wait(3000):
                self.worker.terminate()
                self.worker.wait(1000)

    def _auto_check(self):
        if self.enabled:        # 起動後の 30 秒の間にオフにされていることもある
            self.check(manual=False)

    # ---- 確認 ----
    def check(self, manual=False):
        if self.worker is not None and self.worker.isRunning():
            return
        self.manual = manual
        self.worker = UpdateWorker(self.current, self.repo, do_download=is_frozen())
        self.worker.progress.connect(self._on_progress)
        self.worker.no_update.connect(self._on_none)
        self.worker.found.connect(self._on_found)
        self.worker.ready.connect(self._on_ready)
        self.worker.failed.connect(self._on_failed)
        self.worker.start()

    def _set_state(self, text):
        self._state_text = text
        self.state.emit(text)

    def _on_progress(self, text):
        self._set_state(text)
        # 段階が変わった最初の 1 回だけ通知（ダウンロードの MB 進行は通知しない）
        key = text.split(" ")[0] + ("DL" if "ダウンロード" in text else "")
        if getattr(self, "_last_toast_key", None) != key and "ダウンロード中" not in text:
            self._last_toast_key = key
            if self.manual or "ダウンロード" in text or "検証" in text:
                self.status.emit("SnapGo 更新", text, False)

    def _on_none(self):
        self._set_state("最新版です (v%s) ・最終確認 %s" % (self.current, _now()))
        self._last_toast_key = None
        if self.manual:
            self.status.emit("SnapGo", "最新版です (v%s)" % self.current, False)

    def _on_found(self, info):
        self.last_found = info
        self._set_state("新バージョン v%s あり（手動更新）" % info.version)
        how = "ダウンロードページを開くにはクリック" if not is_frozen() else "自動では更新できません。クリックしてダウンロードページから更新してください"
        self.offer.emit("SnapGo 新バージョン v%s" % info.version, how)

    def _on_ready(self, info, path):
        self.pending = (info, path)
        self._set_state("v%s の検証OK・インストール待ち" % info.version)
        self.try_install()

    def _on_failed(self, msg):
        self._set_state("更新確認に失敗 (%s)" % _now())
        self._last_toast_key = None
        if self.manual:
            self.status.emit("SnapGo 更新確認に失敗", msg, True)

    def _attempted_recently(self, version):
        return (self.settings.value("install_attempt_version", "") == version and
                0 <= time.time() - self.settings.value("install_attempt_at", 0.0, type=float) < RETRY_INSTALL_SEC)

    def _wait_for_capture(self):
        self._set_state("v%s のインストールはキャプチャ終了後に実行" % self.pending[0].version)
        self.retry.start(RETRY_BUSY_MS)

    def try_install(self):
        if not self.pending:
            return
        if self.is_busy():
            self._wait_for_capture()
            return
        version = self.pending[0].version
        if not self.manual and self._attempted_recently(version):
            # インストールしたのに版が上がっていない。続けると「再起動 → 失敗」を繰り返すので止める
            self.pending = None
            log.warning("install of v%s was attempted but did not take effect; not retrying automatically", version)
            self._set_state("v%s に更新できませんでした。「今すぐ更新を確認」で再試行" % version)
            return
        self._set_state("v%s をインストール中… 数秒後に再起動" % version)
        self.status.emit("SnapGo 更新", "v%s をインストールします。数秒後に自動で再起動します。" % version, False)
        QTimer.singleShot(INSTALL_DELAY_MS, self._install_now)

    def _install_now(self):
        if not self.pending:
            return
        if self.is_busy():      # 予告の 3 秒の間にキャプチャが始まった。書き込みを失わせない
            self._wait_for_capture()
            return
        info, path = self.pending
        self.pending = None
        self.settings.setValue("install_attempt_version", info.version)
        self.settings.setValue("install_attempt_at", time.time())
        self.settings.sync()
        self._run(path)

    def _run(self, path):
        try:
            launch_installer(path)
        except Exception as ex:
            log.exception("could not launch the installer")
            self._set_state("更新に失敗 (%s)" % _now())
            self.status.emit("SnapGo 更新に失敗", str(ex), True)
            return
        self.quit_requested.emit()

    def open_download_page(self):
        if self.last_found and self.last_found.html_url:
            import webbrowser
            webbrowser.open(self.last_found.html_url)
