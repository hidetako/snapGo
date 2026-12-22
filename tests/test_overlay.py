# -*- coding: utf-8 -*-
import os

import pytest
from PyQt5.QtCore import QEvent, QPoint, QRect, Qt
from PyQt5.QtGui import QColor, QKeyEvent
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

import snapgo


def kinds(ov):
    return [s.kind for s in ov.shapes]


def rect_shape():
    return snapgo.Shape("rect", "#ff0000", 3, [QPoint(200, 200), QPoint(300, 300)])


def type_text(ov, text="abc"):
    ov.set_tool("text")
    QTest.mouseClick(ov, Qt.LeftButton, pos=QPoint(300, 300))
    assert ov.text_input is not None
    QTest.keyClicks(ov.text_input, text)
    return ov.text_input


# ---- 文字入力 ----
def test_enter_in_text_only_commits_text(make_overlay):
    ov = make_overlay()
    QTest.keyClick(type_text(ov), Qt.Key_Return)
    assert kinds(ov) == ["text"]
    assert ov.confirm is None, "文字の確定なのに「閉じますか？」が出た"


def test_escape_in_text_discards_text(make_overlay):
    ov = make_overlay()
    QTest.keyClick(type_text(ov), Qt.Key_Escape)
    assert kinds(ov) == []
    assert ov.results == []


def test_text_font_follows_slider(make_overlay):
    ov = make_overlay()
    ti = type_text(ov)
    ov.toolbar.slider.setValue(10)
    assert ov.text_input is ti
    assert ti.font().pixelSize() == snapgo.text_font(10).pixelSize()


# ---- ツールバー ----
@pytest.mark.parametrize("where", ["disabled_button", "gap"])
def test_click_on_toolbar_does_not_draw_or_reselect(make_overlay, where):
    # 画面いっぱいの選択では、ツールバーは選択範囲の中に重なる
    ov = make_overlay(sel=QRect(0, 0, 1600, 900))
    ov.set_tool("number")
    if where == "disabled_button":
        assert not ov.toolbar.redo_btn.isEnabled()
        pos = ov.toolbar.redo_btn.geometry().center()
    else:
        pos = QPoint(2, 2)
    target = ov.toolbar.childAt(pos) or ov.toolbar
    QTest.mouseClick(target, Qt.LeftButton, pos=target.mapFrom(ov.toolbar, pos))
    assert kinds(ov) == []


def test_toolbar_stays_on_the_monitor_of_the_selection(make_overlay, monkeypatch):
    # 左 1000x600 / 右 1600x900。左の低いモニター全体を選ぶと、下は「どの画面でもない場所」
    left, right = QRect(0, 0, 1000, 600), QRect(1000, 0, 1600, 900)

    class Scr:
        def __init__(self, g):
            self._g = g

        def geometry(self):
            return self._g

        def logicalDotsPerInch(self):
            return 96.0

    monkeypatch.setattr(snapgo.QGuiApplication, "screens", staticmethod(lambda: [Scr(left), Scr(right)]))
    monkeypatch.setattr(snapgo.QGuiApplication, "screenAt",
                        staticmethod(lambda p: Scr(left if left.contains(p) else right)))
    ov = make_overlay(size=(2600, 900), sel=None)
    QTest.mouseClick(ov, Qt.LeftButton, pos=QPoint(500, 300))
    assert ov.sel == left
    assert left.contains(ov.toolbar.geometry()), ov.toolbar.geometry()


# ---- 閉じる前の確認 ----
def key(ov, k, auto=False):
    QApplication.sendEvent(ov, QKeyEvent(QEvent.KeyPress, k, Qt.NoModifier, "", auto))


def test_holding_escape_does_not_discard(make_overlay):
    ov = make_overlay()
    ov.add_shape(rect_shape())
    key(ov, Qt.Key_Escape)
    for _ in range(5):
        key(ov, Qt.Key_Escape, auto=True)
    assert ov.results == []
    key(ov, Qt.Key_Escape)
    assert ov.results == [(None, False)]


def test_click_while_confirming_only_dismisses(make_overlay):
    ov = make_overlay()
    ov.set_tool("number")
    key(ov, Qt.Key_Return)
    QTest.mouseClick(ov, Qt.LeftButton, pos=QPoint(400, 300))
    assert ov.confirm is None
    assert kinds(ov) == []


def test_close_can_be_confirmed_with_mouse(make_overlay):
    ov = make_overlay()
    ov.add_shape(rect_shape())
    ov.cancel_requested()
    ov.cancel_requested()      # ✕ のダブルクリックでは破棄しない
    assert ov.results == []
    QTest.mouseClick(ov.confirm_bar.no, Qt.LeftButton)
    assert ov.results == [] and ov.confirm is None
    ov.cancel_requested()
    QTest.mouseClick(ov.confirm_bar.yes, Qt.LeftButton)
    assert ov.results == [(None, False)]


def test_enter_twice_copies(make_overlay):
    ov = make_overlay()
    key(ov, Qt.Key_Return)
    assert ov.results == []
    key(ov, Qt.Key_Return)
    assert ov.results == [(None, True)]


def test_alt_f4_asks_before_discarding(make_overlay):
    ov = make_overlay()
    ov.add_shape(rect_shape())
    ov.close()
    assert ov.isVisible() and ov.confirm[0] == "cancel" and ov.results == []
    ov2 = make_overlay()        # 何も描いていなければ、そのまま終わる（結果も通知される）
    ov2.close()
    assert ov2.results == [(None, False)]


# ---- 描画操作 ----
def test_fast_clicks_place_every_number(make_overlay):
    ov = make_overlay()
    ov.set_tool("number")
    p = QPoint(400, 300)
    for _ in range(2):      # 素早い連打の偶数回目は、ダブルクリックとして届く
        QTest.mouseClick(ov, Qt.LeftButton, pos=p)
        QTest.mouseDClick(ov, Qt.LeftButton, pos=p)
        QTest.mouseRelease(ov, Qt.LeftButton, pos=p)
    assert [s.number for s in ov.shapes] == [1, 2, 3, 4]


def test_double_click_to_pick_the_screen_leaves_no_dot(make_overlay):
    ov = make_overlay(sel=None)
    p = QPoint(400, 300)
    QTest.mouseClick(ov, Qt.LeftButton, pos=p)
    QTest.mouseDClick(ov, Qt.LeftButton, pos=p)
    QTest.mouseRelease(ov, Qt.LeftButton, pos=p)
    assert ov.phase == "edit" and ov.shapes == []


def test_reselect_keeps_the_tool_and_the_drawing(make_overlay):
    ov = make_overlay()
    ov.add_shape(rect_shape())
    ov.set_tool("arrow")
    ov.reselect()
    QTest.mousePress(ov, Qt.LeftButton, pos=QPoint(50, 50))
    QTest.mouseMove(ov, QPoint(500, 400))
    QTest.mouseRelease(ov, Qt.LeftButton, pos=QPoint(500, 400))
    assert ov.phase == "edit" and ov.tool == "arrow" and kinds(ov) == ["rect"]


def test_undo_redo_is_reflected_in_the_output(make_overlay):
    ov = make_overlay(sel=QRect(0, 0, 1600, 900))
    ov.add_shape(snapgo.Shape("redact", "#ff0000", 3, [QPoint(10, 10), QPoint(50, 50)]))
    at = lambda: ov.render_result().toImage().pixelColor(30, 30).name()
    assert at() == "#000000"
    ov.undo()
    assert at() == "#ffffff"
    ov.redo_()
    assert at() == "#000000"


def test_toolbar_can_be_dragged_within_the_monitor(make_overlay):
    ov = make_overlay()
    tb = ov.toolbar
    before = tb.pos()
    QTest.mousePress(tb, Qt.LeftButton, pos=QPoint(2, 2))
    from PyQt5.QtGui import QMouseEvent
    from PyQt5.QtCore import QPointF
    to = tb.mapToGlobal(QPoint(2, 2)) - QPoint(0, 300)
    QApplication.sendEvent(tb, QMouseEvent(QEvent.MouseMove, QPointF(2, -298), QPointF(to),
                                           Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
    QTest.mouseRelease(tb, Qt.LeftButton)
    assert tb.y() == before.y() - 300


@pytest.mark.parametrize("kind", ["mosaic", "redact"])
@pytest.mark.parametrize("px", [16, 36, 90])
def test_hidden_text_is_not_left_in_the_image(make_overlay, kind, px):
    """最も細い設定でも、隠した範囲の中に元の細かい形が残らない"""
    from PyQt5.QtGui import QFont, QPainter, QPixmap
    shot = QPixmap(900, 200)
    shot.fill(Qt.white)
    p = QPainter(shot)
    f = QFont()
    f.setPixelSize(px)
    p.setFont(f)
    p.drawText(QRect(20, 20, 860, 160), Qt.AlignLeft, "0012345")
    p.end()
    h = int(px * 1.3)
    ov = make_overlay(size=(900, 200), sel=QRect(0, 0, 900, 200), shot=shot)
    ov.add_shape(snapgo.Shape(kind, "#ff0000", 1, [QPoint(15, 18), QPoint(600, 20 + h)]))
    img = ov.render_result().toImage()
    colors = {img.pixel(x, y) for x in range(15, 601) for y in range(18, 21 + h)}
    if kind == "redact":
        assert colors == {QColor("black").rgb()}
    else:
        changes = sum(img.pixel(x, 18 + h // 2) != img.pixel(x + 1, 18 + h // 2) for x in range(15, 600))
        assert changes <= 586 // 16 + 1
        rows = sum(img.pixel(30, y) != img.pixel(30, y + 1) for y in range(18, 20 + h))
        assert rows <= 4      # 1 行の文字の高さに、マスは数段しか入らない


def test_right_click_while_drawing_keeps_the_stroke(make_overlay, monkeypatch):
    ov = make_overlay()
    opened = []
    monkeypatch.setattr(ov, "show_context_menu", lambda pos: opened.append(pos))
    QTest.mousePress(ov, Qt.LeftButton, pos=QPoint(200, 200))
    QTest.mouseMove(ov, QPoint(300, 300))
    QTest.mousePress(ov, Qt.RightButton, pos=QPoint(300, 300))
    assert opened == []


@pytest.mark.parametrize("a,b", [((200, 200), (260, 240)), ((260, 240), (200, 200))])
def test_mosaic_covers_the_dragged_area_in_any_direction(make_overlay, a, b):
    from PyQt5.QtGui import QPainter, QPixmap
    shot = QPixmap(400, 400)
    shot.fill(QColor("white"))
    p = QPainter(shot)
    p.setPen(QColor("black"))
    for x in range(0, 400, 2):      # 縦縞: 隠れていなければ縞が残る
        p.drawLine(x, 0, x, 400)
    p.end()
    ov = make_overlay(size=(400, 400), sel=QRect(0, 0, 400, 400), shot=shot)
    ov.add_shape(snapgo.Shape("mosaic", "#000000", 1, [QPoint(*a), QPoint(*b)]))
    img, src = ov.render_result().toImage(), shot.toImage()
    row = [img.pixel(x, 200) for x in range(200, 261)]
    assert row != [src.pixel(x, 200) for x in range(200, 261)], "端の 1 px が隠れていない"


# ---- 保存 ----
def test_failed_save_keeps_the_work(make_overlay, tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    ov = make_overlay(save_dir=blocker / "sub")     # フォルダーを作れない場所
    ov.add_shape(rect_shape())
    try:
        ov.finish(copy=True, save=True)
    except OSError:
        pytest.fail("保存できないと例外でアプリごと落ちる")
    assert ov.results == [], "保存に失敗したのに閉じた"
    assert ov.isVisible()


def test_unknown_extension_is_not_reported_as_saved(make_overlay, tmp_path, monkeypatch):
    target = tmp_path / "noext"
    monkeypatch.setattr(snapgo.QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (str(target), "")))
    ov = make_overlay()
    ov.finish(copy=True, save=True, ask_path=True)
    if ov.results:
        assert os.path.exists(ov.results[0][0]), "保存されていないのに「保存しました」になる"
