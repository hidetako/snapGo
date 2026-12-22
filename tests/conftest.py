# -*- coding: utf-8 -*-
"""画面の無い環境でも動くよう、Qt の offscreen で SnapGo を動かす。"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from PyQt5.QtCore import QRect, Qt
from PyQt5.QtGui import QPixmap
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

import snapgo


@pytest.fixture(scope="session")
def app():
    a = QApplication.instance() or QApplication([])
    a.setQuitOnLastWindowClosed(False)
    yield a


@pytest.fixture(autouse=True)
def no_hidden_exceptions(monkeypatch):
    """Qt のイベント処理の中で起きた例外も、テストの失敗にする"""
    import traceback
    errs = []
    monkeypatch.setattr(sys, "excepthook", lambda *a: errs.append("".join(traceback.format_exception(*a))))
    yield
    assert not errs, "\n".join(errs)


@pytest.fixture
def make_overlay(app, tmp_path):
    """選択済み（編集中）のオーバーレイを作る。結果は ov.results に (path, copied) で入る。"""
    made = []

    def _make(size=(1600, 900), sel=QRect(100, 100, 1200, 600), save_dir=None, shot=None):
        if shot is None:
            shot = QPixmap(*size)
            shot.fill(Qt.white)
        results = []
        ov = snapgo.Overlay(shot, QRect(0, 0, *size), str(save_dir or tmp_path / "out"),
                            lambda path, copied: results.append((path, copied)))
        ov.results = results
        ov.setAttribute(Qt.WA_DeleteOnClose, False)
        ov.show()
        ov.activateWindow()
        QTest.qWaitForWindowActive(ov)
        ov.setFocus()
        if sel is not None:
            ov.sel = QRect(sel)
            ov.phase = "edit"
            ov.toolbar.place(ov.sel, ov.rect())
            ov.toolbar.show()
        made.append(ov)
        return ov

    yield _make
    for ov in made:
        ov.hide()
        ov.deleteLater()
    app.processEvents()
