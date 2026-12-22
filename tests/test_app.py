# -*- coding: utf-8 -*-
import os
import subprocess
import sys

import pytest
from PyQt5.QtCore import QCoreApplication, QEvent, QPoint, QRect, QSettings
from PyQt5.QtTest import QTest

import snapgo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def sn(app, tmp_path, monkeypatch):
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "conf"))
    monkeypatch.setattr(snapgo, "QSettings", lambda org, name: QSettings(
        str(tmp_path / "snapgo.ini"), QSettings.IniFormat))
    s = snapgo.SnapGo(app, str(tmp_path / "shots"), tray=False, auto_update=False)
    s.tray_mode = True          # トレイの部品は作らずに、常駐時の流れだけを試す
    return s


def flush(app):
    for _ in range(3):
        app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def test_capture_can_be_repeated(sn, app):
    for _ in range(3):
        sn.capture()
        ov = sn.overlay
        assert ov is not None
        ov.sel = QRect(0, 0, 100, 100)
        ov.phase = "edit"
        ov.finish(copy=True, save=True)
        assert sn.overlay is None       # 閉じたら、すぐ次を撮れる
        flush(app)
        assert sn.closing == []
    assert len(os.listdir(sn.save_dir)) == 3    # 同じ秒に撮っても上書きしない


def test_closing_right_after_a_message_is_safe(sn, app):
    sn.capture()
    sn.overlay.save_self_capture()
    sn.overlay.cancel()
    flush(app)
    QTest.qWait(50)


def test_last_tool_color_width_are_remembered(sn, app):
    sn.capture()
    ov = sn.overlay
    ov.set_tool("arrow")
    ov.set_color("#007aff")
    ov.set_width(7)
    ov.cancel()
    flush(app)
    sn.capture()
    ov = sn.overlay
    assert (ov.tool, ov.color.name(), ov.width_) == ("arrow", "#007aff", 7)
    ov.cancel()
    flush(app)


def test_capture_failure_is_reported_not_fatal(sn, monkeypatch):
    errors = []
    monkeypatch.setattr(sn, "on_error", errors.append)
    monkeypatch.setattr(snapgo, "grab_virtual_desktop", lambda: 1 / 0)
    sn.capture()
    assert sn.overlay is None and len(errors) == 1


def test_open_save_dir_before_first_save(sn, monkeypatch):
    opened = []
    monkeypatch.setattr(os, "startfile", opened.append, raising=False)
    sn.open_save_dir()
    assert opened == [sn.save_dir] and os.path.isdir(sn.save_dir)


def test_exception_in_a_slot_does_not_kill_the_app(tmp_path):
    code = (
        "import sys; sys.path.insert(0, %r)\n"
        "from PyQt5.QtWidgets import QApplication, QAction\n"
        "import snapgo\n"
        "app = QApplication([]); errs = []\n"
        "snapgo.install_excepthook(errs.append)\n"
        "a = QAction('x'); a.triggered.connect(lambda: open('/no/such/file'))\n"
        "a.trigger(); a.trigger()\n"
        "assert len(errs) == 1, errs\n"
        "print('alive')\n" % ROOT)
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       env=dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONIOENCODING="utf-8"))
    assert r.returncode == 0 and "alive" in r.stdout, r.stderr


def test_hotkey_parsing():
    assert snapgo.parse_hotkey("ctrl+shift+a") == (0x4006, 0x41)
    for same in ("printscreen", "PrintScreen", "PrtSc"):
        assert snapgo.is_printscreen(same)
    assert not snapgo.is_printscreen("ctrl+printscreen")
    for bad in ("a", "shift+a", "space", "ctrl", "ctrl+あ", "foo", ""):
        with pytest.raises(ValueError):
            snapgo.parse_hotkey(bad)
