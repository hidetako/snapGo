#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SnapGo - Windows 画面キャプチャ + その場で書き込み（注釈）ツール

  python snapgo.py              1回だけキャプチャして終了（ショートカット起動向け）
  python snapgo.py --tray       タスクトレイに常駐し、PrintScreen キーで起動
  python snapgo.py --tray --hotkey ctrl+shift+a   ホットキーを変更

操作:
  ドラッグ            範囲選択（クリックだけ → そのモニター全体）
  ツールバー / キー    S:選択移動  P:ペン  H:蛍光  L:直線  A:矢印  R:矩形
                      E:楕円  T:文字  N:番号  M:モザイク  B:黒塗り
  Ctrl+Z / Ctrl+Y     元に戻す / やり直し
  Enter               コピーして閉じる（確認表示 → もう一度 Enter で実行）
  Ctrl+C              コピーして閉じる（即時）
  Ctrl+S              PNG保存(＋コピー)して閉じる
  Ctrl+Shift+S        保存先を指定して保存
  Esc                 キャンセル（書き込みがあれば確認）
  右クリック          メニュー（コピー / 保存 / 選び直し / 元に戻す / 破棄）
  F12                 この画面自体（選択枠・ツールバー込み）を PNG 保存（資料用）
"""
import sys
import os
import datetime
import argparse
import subprocess
import time

os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "0")

from PyQt5.QtCore import (Qt, QRect, QPoint, QPointF, QRectF, QLineF, QTimer, QSettings,
                          QAbstractNativeEventFilter, pyqtSignal, QLockFile)
from PyQt5.QtGui import (QPixmap, QPainter, QPen, QColor, QBrush, QCursor, QFont,
                         QGuiApplication, QIcon, QPainterPath, QPolygonF,
                         QFontMetrics, QRegion)
from PyQt5.QtWidgets import (QApplication, QWidget, QToolButton, QHBoxLayout,
                             QLineEdit, QFileDialog, QSystemTrayIcon, QMenu,
                             QAction, QSlider, QFrame, QButtonGroup, QLabel, QGridLayout)

import updater

APP_NAME = "SnapGo"
__version__ = "1.3.0"
DEFAULT_HOTKEY = "printscreen"

TOOLS = [  # (id, ラベル, ツールチップ, キー)
    ("select", "選択", "範囲の選択・移動 (S)", Qt.Key_S),
    ("pen", "ペン", "フリーハンド (P)", Qt.Key_P),
    ("highlight", "蛍光", "マーカー (H)", Qt.Key_H),
    ("line", "直線", "直線 (L)", Qt.Key_L),
    ("arrow", "矢印", "矢印 (A)", Qt.Key_A),
    ("rect", "矩形", "四角 (R)", Qt.Key_R),
    ("ellipse", "楕円", "楕円 (E)", Qt.Key_E),
    ("text", "文字", "テキスト (T)", Qt.Key_T),
    ("number", "番号", "連番バッジ (N)", Qt.Key_N),
    ("mosaic", "モザイク", "モザイク。見えにくくする (M)\n氏名・ID などを確実に隠すときは「黒塗り」", Qt.Key_M),
    ("redact", "黒塗り", "黒く塗りつぶす。元の内容は画像に残らない (B)", Qt.Key_B),
]
DRAW_TOOLS = [t[0] for t in TOOLS if t[0] != "select"]
COLORS = ["#ff3b30", "#ff9500", "#ffd60a", "#34c759",
          "#007aff", "#af52de", "#000000", "#ffffff"]


# ----------------------------------------------------------------------------
# 図形データと描画
# ----------------------------------------------------------------------------
class Shape:
    def __init__(self, kind, color, width, pts=None, text=None, number=None):
        self.kind = kind
        self.color = QColor(color)
        self.width = width
        self.pts = pts or []
        self.text = text
        self.number = number


def _arrow_head(p1, p2, size):
    line = QLineF(QPointF(p1), QPointF(p2))
    if line.length() == 0:
        return None
    base = line.pointAt(max(0.0, 1 - size / line.length()))
    n = line.normalVector().unitVector()
    dx, dy = (n.dx() * size * 0.45, n.dy() * size * 0.45)
    return QPolygonF([QPointF(p2), base + QPointF(dx, dy), base - QPointF(dx, dy)])


def draw_shape(p, s, base):
    """painter p の座標系はスクリーンショット座標。base は元画像(モザイク用)。"""
    if not s.pts:
        return
    p.save()
    pen = QPen(s.color, s.width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    k = s.kind

    if k == "pen":
        path = QPainterPath(QPointF(s.pts[0]))
        for q in s.pts[1:]:
            path.lineTo(QPointF(q))
        p.drawPath(path)

    elif k == "highlight":
        c = QColor(s.color)
        c.setAlpha(110)
        p.setPen(QPen(c, s.width * 4, Qt.SolidLine, Qt.FlatCap, Qt.RoundJoin))
        p.setCompositionMode(QPainter.CompositionMode_Multiply)
        path = QPainterPath(QPointF(s.pts[0]))
        for q in s.pts[1:]:
            path.lineTo(QPointF(q))
        p.drawPath(path)

    elif k in ("line", "arrow") and len(s.pts) >= 2:
        a, b = s.pts[0], s.pts[-1]
        head = _arrow_head(a, b, 12 + s.width * 3) if k == "arrow" else None
        if head:
            # 線は矢じりの付け根まで（先端まで引くと、太い線では先が丸くつぶれる）
            p.drawLine(QPointF(a), (head[1] + head[2]) / 2)
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(s.color))
            p.drawPolygon(head)
        else:
            p.drawLine(a, b)

    elif k in ("rect", "ellipse") and len(s.pts) >= 2:
        r = rect_between(s.pts[0], s.pts[-1])
        if k == "rect":
            p.drawRect(r)
        else:
            p.drawEllipse(r)

    elif k == "mosaic" and len(s.pts) >= 2:
        r = rect_covering(s.pts[0], s.pts[-1]).intersected(base.rect())
        if not r.isEmpty():
            block = mosaic_block(r, s.width)
            # 平均色にする（FastTransformation だと元画像の 1 画素がそのまま残る）
            small = base.copy(r).scaled(max(1, r.width() // block), max(1, r.height() // block),
                                        Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            p.setRenderHint(QPainter.SmoothPixmapTransform, False)
            p.drawPixmap(r, small.scaled(r.size(), Qt.IgnoreAspectRatio, Qt.FastTransformation))

    elif k == "redact" and len(s.pts) >= 2:
        p.fillRect(rect_covering(s.pts[0], s.pts[-1]), Qt.black)

    elif k == "text" and s.text:
        f = text_font(s.width)
        p.setFont(f)
        # 読みやすさのため白い縁取り
        path = QPainterPath()
        path.addText(QPointF(s.pts[0]), f, s.text)
        p.setPen(QPen(QColor(255, 255, 255, 200), 3))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(s.color))
        p.drawPath(path)

    elif k == "number":
        r = 10 + s.width * 2
        c = QPointF(s.pts[0])
        p.setPen(QPen(QColor(255, 255, 255), 2))
        p.setBrush(QBrush(s.color))
        p.drawEllipse(c, r, r)
        f = QFont()
        f.setBold(True)
        f.setPixelSize(int(r * 1.2))
        p.setFont(f)
        p.setPen(QColor(255, 255, 255) if s.color.lightness() < 160 else QColor(0, 0, 0))
        p.drawText(QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r), Qt.AlignCenter, str(s.number))

    p.restore()


def text_font(width):
    f = QFont()
    f.setBold(True)
    f.setPixelSize(14 + width * 4)
    return f


def mosaic_block(r, width):
    """
    モザイク 1 マスの大きさ。細い設定でも文字が読めないよう下限を設け、
    大きな文字を囲んだときは囲んだ範囲の短辺に合わせてマスも大きくする。
    """
    return max(14 + width * 2, min(64, min(r.width(), r.height()) // 4))


def rect_covering(a, b):
    """2点を両端とも含む矩形。どの向きにドラッグしても同じ範囲になる"""
    r = rect_between(a, b)
    return r.adjusted(0, 0, 1, 1)


def rect_between(a, b):
    """2点を対角とする矩形（QRect(a, b) と違い、幅=|dx| になる）"""
    x1, x2 = sorted((a.x(), b.x()))
    y1, y2 = sorted((a.y(), b.y()))
    return QRect(x1, y1, x2 - x1, y2 - y1)


# ----------------------------------------------------------------------------
# スクリーンショット（全モニター）
# ----------------------------------------------------------------------------
def grab_virtual_desktop():
    screens = QGuiApplication.screens()
    vg = QRect()
    for s in screens:
        vg = vg.united(s.geometry())
    canvas = QPixmap(vg.size())
    canvas.fill(Qt.black)
    p = QPainter(canvas)
    for s in screens:
        pm = s.grabWindow(0)
        g = s.geometry()
        if pm.size() != g.size():  # DPI差などでサイズが違う場合は合わせる
            pm = pm.scaled(g.size(), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        p.drawPixmap(g.topLeft() - vg.topLeft(), pm)
    p.end()
    return canvas, vg


def screen_for(rect):
    """rect（仮想デスクトップ座標）と最も重なる画面。重ならなければ最も近い画面"""
    def score(scr):
        g = scr.geometry()
        i = g.intersected(rect)
        d = g.center() - rect.center()
        return (i.width() * i.height() if not i.isEmpty() else 0, -(d.x() ** 2 + d.y() ** 2))
    return max(QGuiApplication.screens(), key=score)


def ui_scale(screen):
    """画面の拡大率（125% なら 1.25）。Qt の自動拡大は切ってあるので、部品の大きさは自分で合わせる"""
    return max(1.0, min(3.0, screen.logicalDotsPerInch() / 96.0))


def unique_path(path):
    """同名のファイルがあれば _2, _3 … を付ける"""
    base, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(path):
        path = "%s_%d%s" % (base, n, ext)
        n += 1
    return path


# ----------------------------------------------------------------------------
# UI部品
# ----------------------------------------------------------------------------
class TextInput(QLineEdit):
    committed = pyqtSignal(str)
    cancelled = pyqtSignal()

    def __init__(self, parent, color, width, anchor):
        super().__init__(parent)
        self.anchor = QPoint(anchor)      # 文字の左下（ベースライン）
        self.apply_color(QColor(color))
        self.textChanged.connect(self._fit)
        self.apply_width(width)

    def apply_color(self, color):
        self.setStyleSheet(
            "QLineEdit{background:rgba(255,255,255,200);color:%s;border:1px dashed #666;padding:2px;}"
            % color.name())

    def apply_width(self, width):
        self.setFont(text_font(width))
        self._fit()

    def _fit(self, *_):
        """入力した文字が全部見えるよう、欄を広げる"""
        fm = QFontMetrics(self.font())
        w = max(160, fm.horizontalAdvance(self.text()) + fm.height())
        self.resize(min(w, max(160, self.parent().width_px() - self.anchor.x())), self.sizeHint().height())
        self.move(self.anchor.x(), self.anchor.y() - fm.ascent() - 3)

    def keyPressEvent(self, e):
        # どちらもここで止める。親（オーバーレイ）へ流れると、文字の確定だけのつもりの Enter で
        # 「閉じますか？」が出てしまう
        if e.key() == Qt.Key_Escape:
            self.cancelled.emit()
            return
        if e.key() in (Qt.Key_Return, Qt.Key_Enter):
            if not e.isAutoRepeat():
                self.committed.emit(self.text())
            return
        super().keyPressEvent(e)

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        if self.isVisible():
            self.committed.emit(self.text())


class ConfirmBar(QFrame):
    """「閉じますか？」の確認。キーでもマウスでも答えられる"""
    accepted = pyqtSignal()
    rejected = pyqtSignal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setCursor(Qt.ArrowCursor)
        lay = QHBoxLayout(self)
        self.label = QLabel(self)
        self.yes = QToolButton(self)
        self.no = QToolButton(self)
        self.no.setText("戻る")
        self.yes.clicked.connect(self.accepted)
        self.no.clicked.connect(self.rejected)
        for w in (self.label, self.yes, self.no):
            lay.addWidget(w)
        self.hide()

    def ask(self, text, yes_text, bounds, scale, avoid):
        self.setStyleSheet("""
            QFrame{background:#0a84ff;border-radius:%(r)dpx;}
            QLabel{color:white;font-size:%(f)dpx;font-weight:bold;padding:%(p)dpx;}
            QToolButton{color:#0a5cb8;background:white;border:0;border-radius:4px;
                        font-size:%(f)dpx;padding:%(p)dpx %(q)dpx;}
            QToolButton:hover{background:#dcecff;}
        """ % {"r": 8 * scale, "f": 15 * scale, "p": 5 * scale, "q": 12 * scale})
        self.label.setText(text)
        self.yes.setText(yes_text)
        self.layout().activate()
        self.adjustSize()
        self.move(bounds.center().x() - self.width() // 2,
                  bounds.bottom() - int(110 * scale))
        if self.geometry().intersects(avoid):       # ツールバーに重ねない
            self.move(self.x(), avoid.top() - self.height() - 8)
        self.show()
        self.raise_()

    def mousePressEvent(self, e):
        e.accept()      # 下の画面に描いてしまわないように


class Toolbar(QFrame):
    def __init__(self, overlay):
        super().__init__(overlay)
        self.ov = overlay
        self.setFrameShape(QFrame.StyledPanel)
        self.setCursor(Qt.ArrowCursor)
        self.setToolTip("余白をドラッグすると動かせます")
        self.scale = 0
        self.drag_from = None
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(6, 4, 6, 4)
        self.grid.setHorizontalSpacing(3)
        self.grid.setVerticalSpacing(4)
        self.row1, self.row2, self.row3 = [], [], []   # 画面幅が足りない時は2〜3段にする

        self.tool_group = QButtonGroup(self)
        self.tool_btns = {}
        for tid, label, tip, _ in TOOLS:
            b = QToolButton(self)
            b.setText(label)
            b.setToolTip(tip)
            b.setCheckable(True)
            b.clicked.connect(lambda _c, t=tid: self.ov.set_tool(t))
            self.tool_group.addButton(b)
            self.tool_btns[tid] = b
            self.row1.append(b)

        self.row2.append(self._sep())
        self.color_group = QButtonGroup(self)
        self.color_btns = {}
        for c in COLORS:
            b = QToolButton(self)
            b.setObjectName("color")
            b.setCheckable(True)
            b.setToolTip(c)
            b.setStyleSheet("QToolButton#color{background:%s;}" % c)
            b.clicked.connect(lambda _c, col=c: self.ov.set_color(col))
            self.color_group.addButton(b)
            self.color_btns[c] = b
            self.row2.append(b)

        self.row2.append(self._sep())
        self.slider = QSlider(Qt.Horizontal, self)
        self.slider.setRange(1, 12)
        self.slider.setFocusPolicy(Qt.NoFocus)   # 文字の入力中に触っても、入力を終わらせない
        self.slider.setToolTip("線の太さ / 文字サイズ")
        self.slider.valueChanged.connect(self.ov.set_width)
        self.row2.append(self.slider)

        self.row3.append(self._sep())
        self.undo_btn = QToolButton(self)
        self.undo_btn.setText("↶ 戻る")
        self.undo_btn.setToolTip("ひとつ前の書き込みを取り消す (Ctrl+Z)")
        self.undo_btn.clicked.connect(self.ov.undo)
        self.row3.append(self.undo_btn)
        self.redo_btn = QToolButton(self)
        self.redo_btn.setText("進む ↷")
        self.redo_btn.setToolTip("取り消した書き込みをやり直す (Ctrl+Y)")
        self.redo_btn.clicked.connect(self.ov.redo_)
        self.row3.append(self.redo_btn)
        self.row3.append(self._sep())
        for text, tip, cb in [
            ("コピー", "クリップボードへコピーして閉じる (Enter / Ctrl+C)", lambda: self.ov.finish(copy=True)),
            ("保存", "PNG保存して閉じる (Ctrl+S)", lambda: self.ov.finish(copy=True, save=True)),
            ("✕", "キャンセル (Esc)", self.ov.cancel_requested),
        ]:
            b = QToolButton(self)
            b.setText(text)
            b.setToolTip(tip)
            b.clicked.connect(cb)
            self.row3.append(b)

        self.rows = 0
        self.set_scale(1.0)
        self.set_rows(1)
        self.adjustSize()
        self.hide()

    def set_scale(self, k):
        if k == self.scale:
            return
        self.scale = k
        self.setStyleSheet("""
            QFrame{background:#2b2b2b;border:1px solid #555;border-radius:6px;}
            QToolButton{color:#eee;background:transparent;border:1px solid transparent;
                        border-radius:4px;padding:%(p)dpx %(q)dpx;font-size:%(f)dpx;}
            QToolButton:hover{background:#444;}
            QToolButton:checked{background:#0a84ff;color:white;}
            QToolButton:disabled{color:#666;}
            QToolButton#color{min-width:%(c)dpx;max-width:%(c)dpx;min-height:%(c)dpx;max-height:%(c)dpx;
                              padding:0;border:2px solid #2b2b2b;border-radius:%(r)dpx;}
            QToolButton#color:checked{border:2px solid white;}
            QToolTip{color:#222;background:#ffffe1;border:1px solid #888;border-radius:0;}
        """ % {"p": 4 * k, "q": 7 * k, "f": 12 * k, "c": 18 * k, "r": 9 * k})
        self.slider.setFixedWidth(int(70 * k))

    # ツールバーの余白や、押せない（灰色の）ボタンの上のクリックは、ここで受け止める。
    # 受け止めないと下の画面に届き、番号が置かれたり範囲が選び直しになったりする
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.drag_from = e.globalPos() - self.pos()
        e.accept()

    def mouseDoubleClickEvent(self, e):
        self.mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self.drag_from is not None:
            b = self.ov.monitor_of(self.ov.sel)
            q = e.globalPos() - self.drag_from
            self.move(max(b.left(), min(q.x(), b.right() - self.width() + 1)),
                      max(b.top(), min(q.y(), b.bottom() - self.height() + 1)))
        e.accept()

    def mouseReleaseEvent(self, e):
        self.drag_from = None
        e.accept()

    def set_rows(self, n):
        if n == self.rows:
            return
        self.rows = n
        groups = [self.row1, self.row2, self.row3]
        for g in groups:
            for w in g:
                self.grid.removeWidget(w)
                w.hide()
        if n == 1:
            lines = [self.row1 + self.row2 + self.row3]
        elif n == 2:
            lines = [self.row1, self.row2 + self.row3]
        else:
            lines = [self.row1, self.row2, self.row3]
        for r, line in enumerate(lines):
            col = 0
            for i, w in enumerate(line):
                if i == 0 and isinstance(w, QFrame) and w.frameShape() == QFrame.VLine:
                    continue  # 行頭の区切り線は表示しない
                self.grid.addWidget(w, r, col)
                w.show()
                col += 1
        self.grid.activate()
        self.adjustSize()

    def _sep(self):
        f = QFrame(self)
        f.setFrameShape(QFrame.VLine)
        f.setStyleSheet("color:#555;")
        return f

    def sync_history(self):
        self.undo_btn.setEnabled(bool(self.ov.shapes))
        self.redo_btn.setEnabled(bool(self.ov.redo_stack))

    def sync(self):
        self.sync_history()
        self.tool_btns[self.ov.tool].setChecked(True)
        b = self.color_btns.get(self.ov.color.name())
        if b:
            b.setChecked(True)
        self.slider.blockSignals(True)
        self.slider.setValue(self.ov.width)
        self.slider.blockSignals(False)

    def place(self, sel, bounds, scale=1.0):
        """bounds（選択範囲のある画面）からはみ出さない位置に置く"""
        self.set_scale(scale)
        for n in (1, 2, 3):
            self.set_rows(n)
            if self.sizeHint().width() + 8 <= bounds.width():
                break
        self.adjustSize()
        w, h = self.width(), self.height()
        x = sel.center().x() - w // 2
        x = max(bounds.left() + 4, min(x, bounds.right() - w - 4))
        if sel.bottom() + 8 + h <= bounds.bottom():
            y = sel.bottom() + 8
        elif sel.top() - 8 - h >= bounds.top():
            y = sel.top() - 8 - h
        else:
            y = sel.bottom() - h - 8
        self.move(x, y)


# ----------------------------------------------------------------------------
# オーバーレイ（全画面に半透明で被せ、その上で選択・描画）
# ----------------------------------------------------------------------------
class Overlay(QWidget):
    def __init__(self, shot, vgeo, save_dir, on_done, prefs=None):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setGeometry(vgeo)
        self.vgeo = vgeo
        self.setMouseTracking(True)
        self.setCursor(Qt.CrossCursor)
        self.setFocusPolicy(Qt.StrongFocus)

        self.shot = shot
        self.save_dir = save_dir
        self.on_done = on_done

        self.phase = "select"           # select -> edit
        self.sel = QRect()
        self.origin = None
        self.move_origin = None
        self.move_start_sel = None

        self.shapes = []
        self.redo_stack = []
        self.cur = None
        prefs = prefs or {}       # 前回使った道具・色・太さ
        self.tool = prefs.get("tool") if prefs.get("tool") in DRAW_TOOLS else "pen"
        self.draw_tool = self.tool        # 「選択」のあとに戻る道具
        self.color = QColor(prefs.get("color") if prefs.get("color") in COLORS else COLORS[0])
        self.width_ = max(1, min(12, int(prefs.get("width", 3))))
        self.counter = 1
        self.text_input = None
        self.mouse_pos = QCursor.pos() - vgeo.topLeft()
        self.after_select_click = False   # 範囲を決めた直後（ダブルクリックの 2 回目を描画にしない）
        self.finished = False
        self.layer = None         # 元画像＋描き終えた図形（変わったときだけ描き直す）
        self.flash_text = ""      # 画面下部に一時表示するメッセージ
        self.flash_timer = QTimer(self)
        self.flash_timer.setSingleShot(True)
        self.flash_timer.timeout.connect(self._clear_flash)
        self.confirm = None       # ("copy" | "cancel", 表示文) 確認待ち

        self.toolbar = Toolbar(self)
        self.toolbar.sync()
        self.confirm_bar = ConfirmBar(self)
        self.confirm_bar.accepted.connect(self._confirm_yes)
        self.confirm_bar.rejected.connect(self.dismiss_confirm)

    # ---- 画面（モニター） ----
    def _screen_of(self, rect):
        return screen_for(rect.translated(self.vgeo.topLeft()))

    def monitor_of(self, rect):
        """rect のあるモニターの範囲（このウィジェットの座標）"""
        return self._screen_of(rect).geometry().translated(-self.vgeo.topLeft())

    def current_area(self):
        """メッセージを出す場所の基準: 選択範囲、まだ無ければマウスの位置"""
        return QRect(self.mouse_pos, self.mouse_pos) if self.sel.isNull() else self.sel

    def place_toolbar(self):
        self.toolbar.place(self.sel, self.monitor_of(self.sel), ui_scale(self._screen_of(self.sel)))

    # ---- 設定 ----
    def set_tool(self, t):
        self.commit_text()
        self.dismiss_confirm()
        self.tool = t
        if t != "select":
            self.draw_tool = t
        self.setCursor(Qt.ArrowCursor if t == "select" else Qt.CrossCursor)
        self.toolbar.sync()

    def set_color(self, c):
        self.color = QColor(c)
        if self.text_input:
            self.text_input.apply_color(self.color)
        self.toolbar.sync()

    def set_width(self, w):
        self.width_ = int(w)
        if self.text_input:
            self.text_input.apply_width(self.width_)

    @property
    def width(self):
        return self.width_

    # ---- 編集操作 ----
    def undo(self):
        self.commit_text()
        if self.shapes:
            s = self.shapes.pop()
            self.redo_stack.append(s)
            if s.kind == "number":
                self.counter = max(1, self.counter - 1)
            self.layer = None
            self.toolbar.sync_history()
            self.update()

    def redo_(self):
        if self.redo_stack:
            s = self.redo_stack.pop()
            self.shapes.append(s)
            if s.kind == "number":
                self.counter += 1
            self.layer = None
            self.toolbar.sync_history()
            self.update()

    def add_shape(self, s):
        self.shapes.append(s)
        self.layer = None
        self.redo_stack.clear()
        self.toolbar.sync_history()
        self.update()

    # ---- テキスト入力 ----
    def begin_text(self, pos):
        self.commit_text()
        ti = TextInput(self, self.color, self.width_, pos)
        ti.show()
        ti.setFocus()
        ti.committed.connect(self._text_done)
        ti.cancelled.connect(self._text_cancel)
        self.text_input = ti

    def _text_done(self, text):
        ti, self.text_input = self.text_input, None
        if ti is None:      # 欄を閉じるときのフォーカス移動で、もう一度呼ばれることがある
            return
        ti.hide()
        ti.deleteLater()
        if text.strip():
            self.add_shape(Shape("text", self.color, self.width_, [ti.anchor], text=text))
        self.setFocus()

    def _text_cancel(self):
        ti, self.text_input = self.text_input, None
        if ti:
            ti.hide()
            ti.deleteLater()
        self.setFocus()

    def commit_text(self):
        if self.text_input:
            QGuiApplication.inputMethod().commit()    # 日本語の変換途中の文字も取りこぼさない
        if self.text_input:
            self._text_done(self.text_input.text())

    # ---- マウス ----
    def mousePressEvent(self, e):
        pos = e.pos()
        self.after_select_click = False
        if self.confirm:
            self.dismiss_confirm()      # 確認を取り消すだけ。そのクリックでは描かない
            return
        if self.dragging():
            return                      # ドラッグ中に別のボタンが押されても、描きかけを崩さない
        if e.button() == Qt.RightButton:
            self.show_context_menu(e.globalPos())
            return
        if e.button() != Qt.LeftButton:
            return
        if self.text_input:
            self.commit_text()
            return

        if self.phase == "select" or (self.tool == "select" and not self.sel.contains(pos)):
            self.phase = "select"
            self.toolbar.hide()
            self.origin = pos
            self.sel = QRect(pos, pos)
            self.update()
            return

        if self.tool == "select":
            self.move_origin = pos
            self.move_start_sel = QRect(self.sel)
            return

        if not self.sel.contains(pos):
            return

        if self.tool == "text":
            self.begin_text(pos)
        elif self.tool == "number":
            self.add_shape(Shape("number", self.color, self.width_, [pos], number=self.counter))
            self.counter += 1
        else:
            self.cur = Shape(self.tool, self.color, self.width_, [pos])
        self.update()

    def dragging(self):
        return self.origin is not None or self.move_origin is not None or self.cur is not None

    def mouseMoveEvent(self, e):
        pos = e.pos()
        self.mouse_pos = pos
        if not self.dragging() and self.phase != "select":
            return      # 動かしただけなら描き直さない
        if self.origin is not None:
            self.sel = rect_between(self.origin, pos)
        elif self.move_origin is not None:
            d = pos - self.move_origin
            r = self.move_start_sel.translated(d)
            # 画面外へ出ないよう制限
            r.moveLeft(max(0, min(r.left(), self.width_px() - r.width())))
            r.moveTop(max(0, min(r.top(), self.height_px() - r.height())))
            self.sel = r
        elif self.cur is not None:
            if self.cur.kind in ("pen", "highlight"):
                self.cur.pts.append(pos)
            else:
                if len(self.cur.pts) == 1:
                    self.cur.pts.append(pos)
                else:
                    self.cur.pts[-1] = pos
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        pos = e.pos()
        if self.origin is not None:
            self.origin = None
            if self.sel.width() < 4 or self.sel.height() < 4:
                # クリックのみ: そのモニター全体を選択
                scr = QGuiApplication.screenAt(pos + self.vgeo.topLeft())
                g = scr.geometry() if scr else self.vgeo
                self.sel = g.translated(-self.vgeo.topLeft())
            self.phase = "edit"
            if self.tool == "select":
                self.set_tool(self.draw_tool)
            self.after_select_click = True
            self.place_toolbar()
            self.toolbar.show()
            self.toolbar.raise_()
        elif self.move_origin is not None:
            self.move_origin = None
            self.place_toolbar()
        elif self.cur is not None:
            s, self.cur = self.cur, None
            if len(s.pts) >= 2 or s.kind in ("pen", "highlight"):
                if len(s.pts) == 1:
                    s.pts.append(s.pts[0] + QPoint(1, 0))
                self.add_shape(s)
        self.update()

    def mouseDoubleClickEvent(self, e):
        if self.phase == "edit" and self.tool == "select" and self.sel.contains(e.pos()):
            self.finish(copy=True)
        elif self.after_select_click:
            self.after_select_click = False
        else:
            # 素早い連続クリックの 2 回目はダブルクリックとして届く。普通のクリックと同じに扱う
            self.mousePressEvent(e)

    def width_px(self):
        return self.rect().width()

    def height_px(self):
        return self.rect().height()

    # ---- キー ----
    def keyPressEvent(self, e):
        k, m = e.key(), e.modifiers()
        ctrl = bool(m & Qt.ControlModifier)
        shift = bool(m & Qt.ShiftModifier)
        if e.isAutoRepeat() and k in (Qt.Key_Escape, Qt.Key_Return, Qt.Key_Enter):
            return      # 長押しで確認を通り抜けないように
        if self.confirm:
            if k in (Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt, Qt.Key_Meta):
                return
            yes = {"copy": (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Y),
                   "cancel": (Qt.Key_Escape, Qt.Key_Y)}[self.confirm[0]]
            if k in yes:
                self._confirm_yes()
            else:
                self.dismiss_confirm()      # それ以外のキーは「戻る」
            return
        if k == Qt.Key_F12:
            self.save_self_capture()
        elif k == Qt.Key_Escape:
            self.cancel_requested()
        elif k in (Qt.Key_Return, Qt.Key_Enter):
            if self.phase == "edit":
                self.ask_confirm("copy")
        elif ctrl and k == Qt.Key_C and self.phase == "edit":
            self.finish(copy=True)
        elif ctrl and k == Qt.Key_S and self.phase == "edit":
            self.finish(copy=True, save=True, ask_path=shift)
        elif ctrl and k == Qt.Key_Z:
            self.redo_() if shift else self.undo()
        elif ctrl and k == Qt.Key_Y:
            self.redo_()
        elif not ctrl and self.phase == "edit":
            for tid, _, _, key in TOOLS:
                if k == key:
                    self.set_tool(tid)
                    break
        else:
            super().keyPressEvent(e)

    # ---- 描画 ----
    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.drawPixmap(0, 0, self.composed())

        # 選択外を暗くする
        dim = QRegion(self.rect())
        if not self.sel.isNull():
            dim = dim.subtracted(QRegion(self.sel))
        p.save()
        p.setClipRegion(dim)
        p.fillRect(self.rect(), QColor(0, 0, 0, 120))
        p.restore()

        # 描いている途中の図形（選択範囲内にクリップ）
        if not self.sel.isNull():
            if self.cur:
                p.save()
                p.setClipRect(self.sel)
                draw_shape(p, self.cur, self.shot)
                p.restore()

            # 選択枠とサイズ表示
            p.setPen(QPen(QColor("#0a84ff"), 1, Qt.SolidLine))
            p.setBrush(Qt.NoBrush)
            p.drawRect(self.sel.adjusted(0, 0, -1, -1))
            label = "%d × %d" % (self.sel.width(), self.sel.height())
            k, mon = ui_scale(self._screen_of(self.sel)), self.monitor_of(self.sel)
            fm = self._ui_font(p, 12 * k)
            tw, th = fm.horizontalAdvance(label) + int(10 * k), int(18 * k)
            ty = self.sel.top() - th - 4
            if ty < mon.top():
                ty = self.sel.top() + 4
            tx = max(mon.left(), min(self.sel.left(), mon.right() - tw))
            p.fillRect(QRect(tx, ty, tw, th), QColor(0, 0, 0, 170))
            p.setPen(Qt.white)
            p.drawText(QRect(tx, ty, tw, th), Qt.AlignCenter, label)
        elif self.phase == "select" and self.rect().contains(self.mouse_pos):
            # 選択前は十字ガイド
            p.setPen(QPen(QColor(255, 255, 255, 120), 1, Qt.DashLine))
            p.drawLine(self.mouse_pos.x(), 0, self.mouse_pos.x(), self.height_px())
            p.drawLine(0, self.mouse_pos.y(), self.width_px(), self.mouse_pos.y())
            self._message(p, "ドラッグで範囲選択 / クリックで画面全体 / Esc でキャンセル", top=True)
        if self.flash_text:
            self._message(p, self.flash_text)
        p.end()

    def composed(self):
        """元画像に、描き終えた図形を重ねたもの。図形が変わるまで使い回す"""
        if not self.shapes:
            return self.shot
        if self.layer is None:
            self.layer = QPixmap(self.shot)
            p = QPainter(self.layer)
            p.setRenderHint(QPainter.Antialiasing)
            for s in self.shapes:
                draw_shape(p, s, self.shot)
            p.end()
        return self.layer

    @staticmethod
    def _ui_font(p, px):
        f = QFont()
        f.setPixelSize(int(px))
        p.setFont(f)
        return QFontMetrics(f)

    def _message(self, p, text, top=False):
        """操作しているモニターの上端か下端の中央に、一行のメッセージを出す"""
        area = self.current_area()
        k, mon = ui_scale(self._screen_of(area)), self.monitor_of(area)
        fm = self._ui_font(p, 14 * k)
        text = fm.elidedText(text, Qt.ElideMiddle, mon.width() - int(48 * k))
        w, h = fm.horizontalAdvance(text) + int(24 * k), int(30 * k)
        y = mon.top() + int(20 * k) if top else mon.bottom() - int(60 * k)
        r = QRect(mon.center().x() - w // 2, y, w, h)
        p.fillRect(r, QColor(0, 0, 0, 190))
        p.setPen(Qt.white)
        p.drawText(r, Qt.AlignCenter, text)

    # ---- 出力 ----
    def render_result(self):
        return self.composed().copy(self.sel)

    CONFIRM = {
        "copy": ("クリップボードにコピーして閉じますか？  （Enter: はい / Esc: 戻る）", "コピーして閉じる"),
        "cancel": ("書き込みを破棄して閉じますか？  （Esc: はい / その他のキー: 戻る）", "破棄して閉じる"),
    }

    def ask_confirm(self, kind):
        self.commit_text()
        text, yes = self.CONFIRM[kind]
        self.confirm = (kind, text)
        area = self.current_area()
        self.confirm_bar.ask(text, yes, self.monitor_of(area), ui_scale(self._screen_of(area)),
                             self.toolbar.geometry() if self.toolbar.isVisible() else QRect())

    def dismiss_confirm(self):
        self.confirm = None
        self.confirm_bar.hide()

    def _confirm_yes(self):
        kind = self.confirm[0] if self.confirm else None
        self.dismiss_confirm()
        if kind == "copy":
            self.finish(copy=True)
        elif kind == "cancel":
            self.cancel()

    def cancel_requested(self):
        """Esc / ✕: 書き込みがあれば確認してから閉じる"""
        if self.text_input:
            self._text_cancel()
            return
        if self.shapes or self.cur:
            self.ask_confirm("cancel")
        else:
            self.cancel()

    def reselect(self):
        """範囲を選び直す（書き込みは残る）"""
        self.commit_text()
        self.phase = "select"
        self.toolbar.hide()
        self.sel = QRect()
        self.set_tool("select")
        self.setCursor(Qt.CrossCursor)
        self.update()

    def show_context_menu(self, global_pos):
        self.commit_text()
        m = QMenu(self)
        if self.phase == "edit":
            m.addAction("コピーして閉じる\tEnter", lambda: self.finish(copy=True))
            m.addAction("PNG 保存して閉じる\tCtrl+S", lambda: self.finish(copy=True, save=True))
            m.addAction("名前を付けて保存…\tCtrl+Shift+S", lambda: self.finish(copy=True, save=True, ask_path=True))
            m.addSeparator()
            m.addAction("範囲を選び直す", self.reselect)
            m.addAction("元に戻す\tCtrl+Z", self.undo).setEnabled(bool(self.shapes))
            m.addAction("やり直し\tCtrl+Y", self.redo_).setEnabled(bool(self.redo_stack))
            m.addSeparator()
        m.addAction("書き込みを破棄して閉じる\tEsc" if self.shapes else "閉じる\tEsc", self.cancel_requested)
        m.exec_(global_pos)

    def flash(self, text, msec=2500):
        self.flash_text = text
        self.update()
        self.flash_timer.start(msec)

    def _clear_flash(self):
        self.flash_text = ""
        self.update()

    def save_self_capture(self):
        """資料用: いま画面に表示されている状態（暗転・選択枠・ツールバー込み）を保存"""
        self.flash_text = ""
        self.repaint()
        QApplication.processEvents()
        # 1) 画面そのものを取り込む（表示どおりに写る）
        try:
            pm, _vg = grab_virtual_desktop()
        except Exception:
            pm = None
        # 2) 取れなかった場合はウィジェットを描画して保存
        if pm is None or pm.isNull():
            pm = self.grab()
        path = self.default_path("snapgo-overlay")
        if self._save(pm, path):
            self.flash("画面を保存しました: %s" % path)
        updater.log.info("self capture (%dx%d) -> %s", pm.width(), pm.height(), path)

    def default_path(self, prefix="snip"):
        name = datetime.datetime.now().strftime(prefix + "_%Y%m%d_%H%M%S.png")
        return unique_path(os.path.join(self.save_dir, name))

    def _save(self, pm, path):
        """保存する。できなければ画面に出して False（閉じずに、書き込みを残す）"""
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            ok = pm.save(path)
            reason = "書き込めない場所か、扱えない形式です"
        except OSError as ex:
            ok, reason = False, ex.strerror or str(ex)
        if not ok:
            updater.log.warning("save failed: %s (%s)", path, reason)
            self.flash("保存できませんでした（%s）: %s" % (reason, path), 6000)
        return ok

    def _ask_path(self):
        path = self.default_path()
        try:
            os.makedirs(self.save_dir, exist_ok=True)
        except OSError:
            path = os.path.basename(path)       # 保存先フォルダーが使えなくても、選ぶ画面は出す
        path, flt = QFileDialog.getSaveFileName(self, "保存", path, "PNG (*.png);;JPEG (*.jpg)")
        if path and not os.path.splitext(path)[1]:
            path = unique_path(path + (".jpg" if "jpg" in flt else ".png"))
        return path

    def finish(self, copy=True, save=False, ask_path=False):
        self.commit_text()
        if self.sel.isEmpty():
            return
        out = self.render_result()
        path = None
        if save:
            if ask_path:
                self.toolbar.hide()
                path = self._ask_path()
                self.toolbar.show()
                if not path:
                    return
            else:
                path = self.default_path()
            if not self._save(out, path):
                return
        if copy:
            QApplication.clipboard().setPixmap(out)
        self._end(path, copy)

    def cancel(self):
        self._end(None, False)

    def _end(self, path, copied):
        if self.finished:
            return
        self.finished = True
        self.hide()
        self.on_done(path, copied)
        self.close()

    def closeEvent(self, e):
        if self.finished:
            super().closeEvent(e)
        else:                       # Alt+F4 など。書き込みがあれば確認する
            e.ignore()
            self.commit_text()
            self.cancel_requested()


# ----------------------------------------------------------------------------
# Windows グローバルホットキー
# ----------------------------------------------------------------------------
MODS = {"ctrl": 0x0002, "control": 0x0002, "alt": 0x0001, "shift": 0x0004, "win": 0x0008}
VKS = {"printscreen": 0x2C, "prtsc": 0x2C, "space": 0x20, "insert": 0x2D}
for _i in range(1, 13):
    VKS["f%d" % _i] = 0x6F + _i


def parse_hotkey(text):
    mods, vk = 0x4000, None  # MOD_NOREPEAT
    plain_char = False
    for part in text.lower().replace(" ", "").split("+"):
        if part in MODS:
            mods |= MODS[part]
        elif part in VKS:
            vk, plain_char = VKS[part], part == "space"
        elif len(part) == 1 and part.isascii() and part.isalnum():
            vk, plain_char = ord(part.upper()), True
        else:
            raise ValueError("不明なキー: %s" % part)
    if vk is None:
        raise ValueError("キーが指定されていません: %s" % text)
    if plain_char and not mods & (MODS["ctrl"] | MODS["alt"] | MODS["win"]):
        # そのまま登録すると、どのアプリでもその文字が打てなくなる
        raise ValueError("文字キーには ctrl / alt / win を付けてください: %s" % text)
    return mods, vk


def is_printscreen(text):
    """修飾キーなしの PrintScreen か（書き方は printscreen / PrtSc などを問わない）"""
    return parse_hotkey(text) == (0x4000, VKS["printscreen"])


class HotkeyFilter(QAbstractNativeEventFilter):
    """RegisterHotKey 方式: WM_HOTKEY を受け取る"""
    WM_HOTKEY = 0x0312

    def __init__(self, callback):
        super().__init__()
        self.callback = callback

    def nativeEventFilter(self, event_type, message):
        if event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            import ctypes.wintypes
            msg = ctypes.wintypes.MSG.from_address(int(message))
            if msg.message == self.WM_HOTKEY:
                updater.log.info("WM_HOTKEY received")
                QTimer.singleShot(0, self.callback)
                return True, 0
        return False, 0


class Hotkey:
    """
    グローバルホットキー。
    1) RegisterHotKey を試す
    2) 失敗（Snipping Tool や旧 SnipNote が PrtSc を先取りしている）なら
       低レベルキーボードフック (WH_KEYBOARD_LL) で同じキーを横取りする
    3) どちらも失敗したら 10 秒ごとに再試行する（旧アプリが終了すれば取れる）
    prefer_hook: 先にフックを試す。Windows が PrintScreen を Snipping Tool に割り当てている間は、
    RegisterHotKey は成功するのにキーが届かないため。
    """
    RETRY_MS = 10 * 1000

    def __init__(self, app, hotkey_text, callback, on_change=None, prefer_hook=False):
        import ctypes
        import ctypes.wintypes as wt
        self.app = app
        self.callback = callback
        self.on_change = on_change
        self.prefer_hook = prefer_hook
        self.mods, self.vk = parse_hotkey(hotkey_text)
        self.method = None
        self.hook = None
        self.user32 = ctypes.windll.user32
        self.kernel32 = ctypes.windll.kernel32
        self.ctypes, self.wt = ctypes, wt
        self.filter = HotkeyFilter(callback)
        app.installNativeEventFilter(self.filter)
        self.timer = QTimer()
        self.timer.setInterval(self.RETRY_MS)
        self.timer.timeout.connect(self._retry)
        self.acquire()

    def acquire(self):
        ways = [self._try_register, self._try_hook]
        if self.prefer_hook:
            ways.reverse()
        for way in ways:
            method = way()
            if method:
                self._set_method(method)
                return True
        self._set_method(None)
        self.timer.start()
        return False

    def _try_register(self):
        if self.user32.RegisterHotKey(None, 1, self.mods, self.vk):
            return "RegisterHotKey"
        updater.log.info("RegisterHotKey failed (err=%s)", self.kernel32.GetLastError())
        return None

    def _try_hook(self):
        try:
            self._install_hook()
            return "KeyboardHook"
        except Exception as ex:
            updater.log.warning("keyboard hook failed: %s", ex)
            return None

    def _retry(self):
        if self.method is None and self.acquire():
            self.timer.stop()

    def _set_method(self, method):
        self.method = method
        updater.log.info("hotkey method: %s", method or "none (retrying)")
        if self.on_change:
            self.on_change(method)

    def _install_hook(self):
        ctypes, wt = self.ctypes, self.wt
        WH_KEYBOARD_LL = 13
        WM_KEYDOWN, WM_SYSKEYDOWN = 0x0100, 0x0104
        LRESULT = ctypes.c_ssize_t
        HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)

        class KBDLLHOOKSTRUCT(ctypes.Structure):
            _fields_ = [("vkCode", wt.DWORD), ("scanCode", wt.DWORD), ("flags", wt.DWORD),
                        ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_void_p)]

        u = self.user32
        u.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD]
        u.SetWindowsHookExW.restype = wt.HHOOK
        u.CallNextHookEx.argtypes = [wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM]
        u.CallNextHookEx.restype = LRESULT
        u.UnhookWindowsHookEx.argtypes = [wt.HHOOK]
        u.GetAsyncKeyState.argtypes = [ctypes.c_int]
        u.GetAsyncKeyState.restype = ctypes.c_short
        self.kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
        self.kernel32.GetModuleHandleW.restype = wt.HMODULE

        need_ctrl = bool(self.mods & 0x0002)
        need_alt = bool(self.mods & 0x0001)
        need_shift = bool(self.mods & 0x0004)
        need_win = bool(self.mods & 0x0008)

        def down(vk):
            return bool(u.GetAsyncKeyState(vk) & 0x8000)

        def proc(n_code, w_param, l_param):
            try:
                if n_code == 0 and w_param in (WM_KEYDOWN, WM_SYSKEYDOWN):
                    kb = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                    if kb.vkCode == self.vk:
                        if (down(0x11) == need_ctrl and down(0x12) == need_alt and
                                down(0x10) == need_shift and
                                (down(0x5B) or down(0x5C)) == need_win):
                            updater.log.info("hook: hotkey pressed")
                            QTimer.singleShot(0, self.callback)
                            return 1  # 他アプリ(OneDrive等)へ渡さない
            except Exception as ex:  # フック内で例外を漏らさない
                updater.log.warning("hook error: %s", ex)
            return u.CallNextHookEx(self.hook, n_code, w_param, l_param)

        self._proc = HOOKPROC(proc)  # GC されないよう保持
        hmod = self.kernel32.GetModuleHandleW(None)
        self.hook = u.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc, hmod, 0)
        if not self.hook:
            raise OSError("SetWindowsHookEx failed (err=%s)" % self.kernel32.GetLastError())

    def release(self):
        self.timer.stop()
        if self.method == "RegisterHotKey":
            self.user32.UnregisterHotKey(None, 1)
        elif self.hook:
            self.user32.UnhookWindowsHookEx(self.hook)
            self.hook = None


def kill_legacy_processes():
    """旧名 SnipNote の常駐を終了させる（PrintScreen を握ったままになるため）"""
    if sys.platform != "win32":
        return
    for image in ("SnipNote.exe",):
        try:
            r = subprocess.run(["taskkill", "/F", "/IM", image], capture_output=True,
                               creationflags=subprocess.CREATE_NO_WINDOW, timeout=10)
            if r.returncode == 0:
                updater.log.info("terminated legacy process %s", image)
        except Exception as ex:
            updater.log.warning("taskkill %s failed: %s", image, ex)


def windows_prtsc_snipping_state():
    """
    Windows の「PrintScreen キーで Snipping Tool を開く」設定。
    戻り値: "on" / "off" / "unset"（Windows 11 では未設定 = ON 扱い）/ None（取得不可）
    Windows 10 では未設定 = OFF なので "off" を返す
    """
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Keyboard") as k:
            try:
                val, _ = winreg.QueryValueEx(k, "PrintScreenKeyForSnippingEnabled")
                return "on" if int(val) == 1 else "off"
            except FileNotFoundError:
                return "unset" if sys.getwindowsversion().platform_version[2] >= 22000 else "off"
    except Exception:
        return None


def windows_prtsc_snipping_disable():
    """設定を OFF にする（HKCU なので管理者権限不要。反映にはサインインし直しが必要）"""
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Keyboard") as k:
        winreg.SetValueEx(k, "PrintScreenKeyForSnippingEnabled", 0, winreg.REG_DWORD, 0)


# ----------------------------------------------------------------------------
# アプリ本体
# ----------------------------------------------------------------------------
def install_excepthook(on_error):
    """
    処理の途中で例外が出ても、常駐ごと落ちないようにする。
    （PyQt5 は、受け止められなかった例外があるとプロセスを強制終了する）
    """
    last = [float("-inf")]

    def hook(etype, ex, tb):
        updater.log.error("unhandled exception", exc_info=(etype, ex, tb))
        if time.monotonic() - last[0] > 10:     # 描画中の例外などで通知が続かないように
            last[0] = time.monotonic()
            on_error("%s: %s" % (etype.__name__, ex))
    sys.excepthook = hook


def make_icon():
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QColor("#0a84ff"), 6))
    p.setBrush(QColor(255, 255, 255, 230))
    p.drawRoundedRect(8, 12, 48, 40, 6, 6)
    p.setPen(QPen(QColor("#ff3b30"), 6, Qt.SolidLine, Qt.RoundCap))
    p.drawLine(18, 42, 46, 22)
    p.end()
    return QIcon(pm)


class SnapGo:
    def __init__(self, app, save_dir, tray=False, hotkey=DEFAULT_HOTKEY, auto_update=True):
        self.app = app
        self.save_dir = save_dir
        self.tray_mode = tray
        self.overlay = None
        self.tray = None
        self.hotkey = hotkey
        self.on_toast_click = None
        self.closing = []         # 閉じる途中のオーバーレイ（Qt が破棄するまで参照を残す）
        self.settings = QSettings(APP_NAME, APP_NAME)
        self.updater = updater.AutoUpdater(__version__, lambda: self.overlay is not None, parent=app)
        self.updater.status.connect(self._notify)
        self.updater.offer.connect(
            lambda title, msg: self._notify(title, msg, False, on_click=self.updater.open_download_page))
        app.aboutToQuit.connect(self.updater.stop)
        self.updater.quit_requested.connect(self.app.quit)
        if tray:
            self._setup_tray()
            if auto_update:
                self.updater.start()

    def _refresh_prtsc_action(self):
        """割り当て済みならグレーアウト、未割り当てなら押せる状態にする"""
        if not self.prtsc_action:
            return
        state = windows_prtsc_snipping_state()
        if state == "off":
            if self._prtsc_changed:
                text = "PrintScreen は SnapGo に割り当て済み（サインインし直すと反映）"
            else:
                text = "PrintScreen は SnapGo に割り当て済み"
            self.prtsc_action.setText(text)
            self.prtsc_action.setEnabled(False)
        else:
            self.prtsc_action.setText("PrintScreen を SnapGo に割り当てる（Windows 設定を変更）")
            self.prtsc_action.setEnabled(True)

    def _fix_prtsc_setting(self):
        try:
            windows_prtsc_snipping_disable()
            self._prtsc_changed = True
            self._refresh_prtsc_action()
            updater.log.info("set PrintScreenKeyForSnippingEnabled=0")
            self._notify(APP_NAME, "Windows の設定を変更しました。サインアウトしてサインインし直すと PrintScreen が SnapGo で使えます。", False)
        except Exception as ex:
            updater.log.warning("failed to set PrtSc setting: %s", ex)
            self._notify(APP_NAME, "設定を変更できませんでした: %s\n設定 > アクセシビリティ > キーボード で OFF にしてください。" % ex, True)

    def _on_hotkey_method(self, method):
        if not self.tray:
            return
        label = {"RegisterHotKey": "待受中", "KeyboardHook": "待受中 (フック)", None: "登録失敗・再試行中"}[method]
        self.tray.setToolTip("%s - %s %s" % (APP_NAME, self.hotkey.upper(), label))
        if hasattr(self, "hotkey_action"):
            self.hotkey_action.setText("%s: %s" % (self.hotkey.upper(), label))

    def _notify(self, title, msg, warning=False, msec=6000, on_click=None):
        if self.tray:
            self.on_toast_click = on_click
            self.tray.showMessage(title, msg,
                                  QSystemTrayIcon.Warning if warning else QSystemTrayIcon.Information, msec)

    def _toast_clicked(self):
        if self.on_toast_click:
            self.on_toast_click()

    def on_error(self, msg):
        self._notify(APP_NAME, "エラーが発生しました: %s\nクリックするとログを開きます。" % msg, True,
                     on_click=self.open_log)

    def open_log(self):
        if hasattr(os, "startfile"):
            os.startfile(updater.log_path())

    def open_save_dir(self):
        try:
            os.makedirs(self.save_dir, exist_ok=True)     # まだ一度も保存していないと、フォルダーが無い
            if hasattr(os, "startfile"):
                os.startfile(self.save_dir)
        except OSError as ex:
            self._notify(APP_NAME, "保存フォルダを開けません: %s" % ex, True)

    def reveal(self, path):
        if sys.platform == "win32":
            subprocess.Popen('explorer.exe /select,"%s"' % os.path.normpath(path))

    def _setup_tray(self):
        self.tray = QSystemTrayIcon(make_icon(), self.app)
        menu = QMenu()
        a = QAction("キャプチャ (%s)" % self.hotkey.upper(), menu)
        # メニューが消えるのを待ってから撮る（待たないと、消えかけのメニューが写り込む）
        a.triggered.connect(lambda: QTimer.singleShot(250, self.capture))
        menu.addAction(a)
        b = QAction("保存フォルダを開く", menu)
        b.triggered.connect(self.open_save_dir)
        menu.addAction(b)
        lg = QAction("ログを開く", menu)
        lg.triggered.connect(self.open_log)
        menu.addAction(lg)
        menu.addSeparator()
        v = QAction("バージョン %s%s" % (__version__, "" if updater.is_frozen() else " (ソース実行)"), menu)
        v.setEnabled(False)
        menu.addAction(v)
        self.hotkey_action = QAction("%s: 未登録" % self.hotkey.upper(), menu)
        self.hotkey_action.setEnabled(False)
        menu.addAction(self.hotkey_action)
        self.prtsc_action = None
        self._prtsc_changed = False   # このセッション中に設定を変更した（サインインし直し待ち）
        if sys.platform == "win32" and is_printscreen(self.hotkey):
            self.prtsc_action = QAction(menu)
            self.prtsc_action.triggered.connect(self._fix_prtsc_setting)
            menu.addAction(self.prtsc_action)
            self._refresh_prtsc_action()
            # Windows の設定画面で切り替えた場合にも追従するよう、開くたびに読み直す
            menu.aboutToShow.connect(self._refresh_prtsc_action)
        self.state_action = QAction("状態: 待機中", menu)
        self.state_action.setEnabled(False)
        menu.addAction(self.state_action)
        self.updater.state.connect(lambda t: self.state_action.setText("状態: " + t))
        c = QAction("今すぐ更新を確認", menu)
        c.triggered.connect(lambda: self.updater.check(manual=True))
        menu.addAction(c)
        au = QAction("自動更新", menu)
        au.setCheckable(True)
        au.setChecked(self.updater.enabled)
        au.setEnabled(updater.is_frozen())
        au.toggled.connect(lambda on: setattr(self.updater, "enabled", on))
        menu.addAction(au)
        menu.addSeparator()
        q = QAction("終了", menu)
        q.triggered.connect(self.app.quit)
        menu.addAction(q)
        self.tray.setContextMenu(menu)
        self.tray.messageClicked.connect(self._toast_clicked)
        self.tray.setToolTip("%s - %s でキャプチャ" % (APP_NAME, self.hotkey.upper()))
        self.tray.activated.connect(lambda r: self.capture() if r == QSystemTrayIcon.Trigger else None)
        self.tray.show()
        if sys.platform == "win32":
            kill_legacy_processes()
            state = windows_prtsc_snipping_state() if is_printscreen(self.hotkey) else None
            self.hk = Hotkey(self.app, self.hotkey, self.capture, on_change=self._on_hotkey_method,
                             prefer_hook=state in ("on", "unset"))
            self.app.aboutToQuit.connect(self.hk.release)
            if self.hk.method is None:
                self._notify(
                    APP_NAME,
                    "%s を登録できませんでした。他のアプリが使用中の可能性があります。10 秒ごとに再試行します。"
                    % self.hotkey.upper(), True, 8000)
            if is_printscreen(self.hotkey):
                updater.log.info("windows PrtSc->SnippingTool setting: %s", state)
                if state in ("on", "unset") and self.hk.method != "KeyboardHook":
                    self._notify(
                        APP_NAME,
                        "Windows が PrintScreen を Snipping Tool に割り当てています。\n"
                        "トレイメニューの「PrintScreen を SnapGo に割り当てる」を実行し、サインインし直してください。",
                        True, 15000)

    def capture(self):
        if self.overlay is not None:
            updater.log.info("capture ignored: overlay already open")
            return
        try:
            shot, vg = grab_virtual_desktop()
            updater.log.info("capture: %dx%d", vg.width(), vg.height())
            prefs = {k: self.settings.value(k) for k in ("tool", "color")}
            prefs["width"] = self.settings.value("width", 3, type=int)
            ov = Overlay(shot, vg, self.save_dir, self._done, prefs)
        except Exception as ex:
            updater.log.exception("capture failed")
            self.on_error("%s: %s" % (type(ex).__name__, ex))
            if not self.tray_mode:
                self.app.quit()
            return
        self.overlay = ov
        ov.show()
        ov.raise_()
        ov.activateWindow()
        ov.setFocus()

    def _done(self, path, copied):
        ov, self.overlay = self.overlay, None
        self.closing.append(ov)
        ov.destroyed.connect(lambda: self.closing.remove(ov))
        self.settings.setValue("tool", ov.draw_tool)
        self.settings.setValue("color", ov.color.name())
        self.settings.setValue("width", ov.width_)
        if path:
            self._notify(APP_NAME, "保存しました: %s" % path, msec=3000, on_click=lambda: self.reveal(path))
        elif copied:
            self._notify(APP_NAME, "クリップボードにコピーしました", msec=1500)
        if not self.tray_mode:
            # クリップボードへの受け渡しを完了させてから終了
            QTimer.singleShot(400, self.app.quit)
        else:
            QTimer.singleShot(0, self.updater.try_install)  # 更新待ちがあればここで実行


def main():
    ap = argparse.ArgumentParser(description="画面キャプチャ＋その場で注釈")
    ap.add_argument("--tray", action="store_true", help="タスクトレイに常駐してホットキー待機")
    ap.add_argument("--hotkey", default=DEFAULT_HOTKEY,
                    help="常駐時のホットキー (既定: printscreen。例: ctrl+shift+a, win+shift+f9)")
    ap.add_argument("--dir", default=os.path.join(os.path.expanduser("~"), "Pictures", "Screenshots"),
                    help="保存先フォルダ")
    ap.add_argument("--no-update", action="store_true", help="自動更新の確認を行わない")
    ap.add_argument("--version", action="version", version="%s %s" % (APP_NAME, __version__))
    ap.add_argument("--check-update", action="store_true", help="更新確認の結果を表示して終了（診断用）")
    args = ap.parse_args()

    updater.setup_logging()
    updater.log.info("start v%s frozen=%s args=%s", __version__, updater.is_frozen(), sys.argv[1:])

    if args.check_update:
        try:
            info = updater.fetch_latest()
            msg = "current=%s latest=%s asset=%s sha256=%s repo=%s" % (
                __version__, info.version, info.asset_name, (info.sha256 or "")[:12], updater.GITHUB_REPO)
        except Exception as ex:
            msg = "check failed: %s: %s (repo=%s)" % (type(ex).__name__, ex, updater.GITHUB_REPO)
        updater.log.info(msg)
        if sys.stdout:
            print(msg)
        return

    bad_hotkey = None
    try:
        parse_hotkey(args.hotkey)
    except ValueError as ex:
        bad_hotkey = str(ex)
        updater.log.warning("bad --hotkey: %s; using %s", ex, DEFAULT_HOTKEY)
        args.hotkey = DEFAULT_HOTKEY

    QApplication.setAttribute(Qt.AA_DisableHighDpiScaling, True)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)

    app.setApplicationVersion(__version__)

    # 常駐は 1 つだけ（更新後の再起動が二重に走っても 2 つ目は即終了）
    lock = None
    if args.tray:
        lock = QLockFile(os.path.join(os.path.dirname(updater.log_path()), "instance.lock"))
        lock.setStaleLockTime(0)
        if not lock.tryLock(200):
            updater.log.info("another instance is running; exiting")
            return

    sn = SnapGo(app, args.dir, tray=args.tray, hotkey=args.hotkey, auto_update=not args.no_update)
    app._instance_lock = lock  # 参照を保持（GC されるとロック解除）
    install_excepthook(sn.on_error)
    if bad_hotkey:
        sn._notify(APP_NAME, "%s\n代わりに PrintScreen を使います。" % bad_hotkey, True)
    if not args.tray:
        QTimer.singleShot(50, sn.capture)
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
