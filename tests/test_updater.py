# -*- coding: utf-8 -*-
import hashlib
import http.server
import json
import os
import threading

import pytest
from PyQt5.QtCore import QSettings
from PyQt5.QtTest import QSignalSpy, QTest

import updater as up

NAME = "SnapGo-Setup-9.9.9.exe"


@pytest.fixture
def server(tmp_path, monkeypatch):
    root = tmp_path / "www"
    root.mkdir()
    payload = os.urandom(3 * 1024 * 1024)
    (root / NAME).write_bytes(payload)
    (root / up.SUMS_NAME).write_text("%s  %s\n" % (hashlib.sha256(payload).hexdigest(), NAME))

    class H(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=str(root), **k)

        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path != "/latest":
                return super().do_GET()
            base = "http://127.0.0.1:%d/" % self.server.server_port
            body = json.dumps({"tag_name": "v9.9.9", "html_url": base, "assets": [
                {"name": n, "browser_download_url": base + n} for n in (NAME, up.SUMS_NAME)]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    dl = tmp_path / "dl"
    dl.mkdir()
    monkeypatch.setattr(up, "download_dir", lambda: str(dl))
    for k in ("http_proxy", "HTTP_PROXY"):
        monkeypatch.delenv(k, raising=False)
    srv.root, srv.dl, srv.api = root, dl, "http://127.0.0.1:%d/latest" % srv.server_port
    yield srv
    srv.shutdown()


def run_worker(server, current):
    w = up.UpdateWorker(current, api_base=server.api)
    spies = {n: QSignalSpy(getattr(w, n)) for n in ("ready", "failed", "no_update", "found")}
    w.start()
    assert w.wait(10000)
    QTest.qWait(20)
    return {n: list(s[0]) for n, s in spies.items() if len(s)}


def test_download_and_verify(app, server):
    (server.dl / "SnapGo-Setup-1.0.0.exe").write_bytes(b"old")
    got = run_worker(server, "1.0.0")
    assert list(got) == ["ready"]
    assert os.listdir(server.dl) == [NAME]      # 古いインストーラーは残さない


def test_same_version_is_not_an_update(app, server):
    assert list(run_worker(server, "9.9.9")) == ["no_update"]


def test_tampered_installer_is_rejected(app, server):
    (server.root / NAME).write_bytes(b"evil")
    got = run_worker(server, "1.0.0")
    assert list(got) == ["failed"] and "SHA256" in got["failed"][0]
    assert not (server.dl / NAME).exists()


@pytest.fixture
def au(app, tmp_path, monkeypatch):
    monkeypatch.setattr(up, "QSettings", lambda *a: QSettings(str(tmp_path / "u.ini"), QSettings.IniFormat))
    launched = []
    monkeypatch.setattr(up, "launch_installer", launched.append)
    monkeypatch.setattr(up, "RETRY_BUSY_MS", 100)
    monkeypatch.setattr(up, "INSTALL_DELAY_MS", 400)
    busy = [False]
    a = up.AutoUpdater("1.0.0", lambda: busy[0])
    a.launched, a.busy = launched, busy
    return a


def test_capture_started_during_the_countdown_is_not_lost(au):
    quits = QSignalSpy(au.quit_requested)
    au._on_ready(up.UpdateInfo("9.9.9", "u"), "setup.exe")
    QTest.qWait(100)
    au.busy[0] = True           # 「数秒後に再起動します」の間に PrintScreen
    QTest.qWait(700)
    assert au.launched == [] and len(quits) == 0
    au.busy[0] = False
    QTest.qWait(900)
    assert au.launched == ["setup.exe"] and len(quits) == 1


def test_failed_install_is_not_repeated_forever(au):
    info = up.UpdateInfo("9.9.9", "u")
    au.pending = (info, "setup.exe")
    au._install_now()
    assert au.launched == ["setup.exe"]
    # 再起動したが、版は 1.0.0 のまま（インストールに失敗していた）
    au._on_ready(info, "setup.exe")
    QTest.qWait(700)
    assert au.launched == ["setup.exe"], "再起動と失敗を繰り返す"
    au.manual = True            # 手動なら、もう一度試せる
    au._on_ready(info, "setup.exe")
    QTest.qWait(700)
    assert len(au.launched) == 2


def test_auto_check_respects_switch(au, monkeypatch):
    called = []
    monkeypatch.setattr(au, "check", lambda manual=False: called.append(manual))
    au.enabled = False
    au._auto_check()
    assert called == []
    au.enabled = True
    au._auto_check()
    assert called == [False]


def test_apply_script_is_ascii_and_paths_go_through_env(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(up, "download_dir", lambda: str(tmp_path))
    monkeypatch.setattr(up, "start_menu_shortcut", lambda: None)
    monkeypatch.setattr(up.subprocess, "Popen", lambda args, **k: seen.update(args=args, **k))
    up.launch_installer("C:\\Users\\髙橋 100%\\setup.exe")
    (tmp_path / "apply_update.cmd").read_bytes().decode("ascii")
    assert seen["env"]["SNAPGO_SETUP"] == "C:\\Users\\髙橋 100%\\setup.exe"
    assert "SNAPGO_LNK" not in seen["env"]
