from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from PyQt6.QtCore import (
    QEasingCurve,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    QThread,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QAction,
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from cloud_client import APP_VERSION, CloudClient
from stats_store import ProfileStatsStore

PAD_MIME_TYPE = "application/x-soundboard-pad-id"


# =============================================================================
# Иконки и обложки для нового Spotify-интерфейса
# =============================================================================

def make_ui_icon(kind: str, color: str = "#E4E4E7", size: int = 18) -> QIcon:
    pm = QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)

    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    c = QColor(color)
    pen = QPen(c, 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)

    if kind in ("heart", "heart_filled"):
        path = QPainterPath()
        w, h = float(size), float(size)
        path.moveTo(w * 0.50, h * 0.80)
        path.cubicTo(w * 0.14, h * 0.56, w * 0.14, h * 0.24, w * 0.34, h * 0.22)
        path.cubicTo(w * 0.44, h * 0.21, w * 0.49, h * 0.29, w * 0.50, h * 0.34)
        path.cubicTo(w * 0.51, h * 0.29, w * 0.56, h * 0.21, w * 0.66, h * 0.22)
        path.cubicTo(w * 0.86, h * 0.24, w * 0.86, h * 0.56, w * 0.50, h * 0.80)
        if kind == "heart_filled":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(c)
        else:
            p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
    elif kind == "bell":
        p.setBrush(Qt.BrushStyle.NoBrush)
        path = QPainterPath()
        path.moveTo(size * 0.24, size * 0.68)
        path.lineTo(size * 0.28, size * 0.44)
        path.cubicTo(size * 0.28, size * 0.24, size * 0.72, size * 0.24, size * 0.72, size * 0.44)
        path.lineTo(size * 0.76, size * 0.68)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(QPointF(size * 0.18, size * 0.68), QPointF(size * 0.82, size * 0.68))
        p.drawArc(QRectF(size * 0.41, size * 0.68, size * 0.18, size * 0.16), 180 * 16, 180 * 16)
    elif kind == "history":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(size * 0.16, size * 0.16, size * 0.68, size * 0.68), 35 * 16, 290 * 16)
        p.drawLine(QPointF(size * 0.16, size * 0.34), QPointF(size * 0.20, size * 0.18))
        p.drawLine(QPointF(size * 0.16, size * 0.34), QPointF(size * 0.32, size * 0.34))
        p.drawLine(QPointF(size * 0.50, size * 0.30), QPointF(size * 0.50, size * 0.52))
        p.drawLine(QPointF(size * 0.50, size * 0.52), QPointF(size * 0.66, size * 0.60))
    elif kind == "user":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(size * 0.50, size * 0.34), size * 0.17, size * 0.17)
        p.drawArc(QRectF(size * 0.20, size * 0.56, size * 0.60, size * 0.42), 15 * 16, 150 * 16)
    elif kind == "home":
        p.setBrush(Qt.BrushStyle.NoBrush)
        path = QPainterPath()
        path.moveTo(size * 0.16, size * 0.48)
        path.lineTo(size * 0.50, size * 0.18)
        path.lineTo(size * 0.84, size * 0.48)
        path.lineTo(size * 0.76, size * 0.48)
        path.lineTo(size * 0.76, size * 0.82)
        path.lineTo(size * 0.24, size * 0.82)
        path.lineTo(size * 0.24, size * 0.48)
        path.closeSubpath()
        p.drawPath(path)
    elif kind == "back":
        p.drawLine(QPointF(size * 0.62, size * 0.22), QPointF(size * 0.34, size * 0.50))
        p.drawLine(QPointF(size * 0.34, size * 0.50), QPointF(size * 0.62, size * 0.78))
    elif kind == "expand_right":
        p.drawLine(QPointF(size * 0.22, size * 0.50), QPointF(size * 0.78, size * 0.50))
        p.drawLine(QPointF(size * 0.54, size * 0.26), QPointF(size * 0.78, size * 0.50))
        p.drawLine(QPointF(size * 0.54, size * 0.74), QPointF(size * 0.78, size * 0.50))
    elif kind == "collapse_left":
        p.drawLine(QPointF(size * 0.78, size * 0.50), QPointF(size * 0.22, size * 0.50))
        p.drawLine(QPointF(size * 0.46, size * 0.26), QPointF(size * 0.22, size * 0.50))
        p.drawLine(QPointF(size * 0.46, size * 0.74), QPointF(size * 0.22, size * 0.50))
    elif kind == "plus_circle":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QRectF(size * 0.12, size * 0.12, size * 0.76, size * 0.76))
        p.drawLine(QPointF(size * 0.32, size * 0.50), QPointF(size * 0.68, size * 0.50))
        p.drawLine(QPointF(size * 0.50, size * 0.32), QPointF(size * 0.50, size * 0.68))
    elif kind == "check_circle":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawEllipse(QRectF(size * 0.12, size * 0.12, size * 0.76, size * 0.76))
        p.setPen(QPen(QColor("#0D0E12"), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawLine(QPointF(size * 0.30, size * 0.52), QPointF(size * 0.44, size * 0.66))
        p.drawLine(QPointF(size * 0.44, size * 0.66), QPointF(size * 0.72, size * 0.36))
    elif kind == "music":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawLine(QPointF(size * 0.38, size * 0.72), QPointF(size * 0.38, size * 0.26))
        p.drawLine(QPointF(size * 0.38, size * 0.26), QPointF(size * 0.74, size * 0.20))
        p.drawLine(QPointF(size * 0.74, size * 0.20), QPointF(size * 0.74, size * 0.64))
        p.setBrush(c)
        p.drawEllipse(QPointF(size * 0.31, size * 0.74), size * 0.09, size * 0.08)
        p.drawEllipse(QPointF(size * 0.67, size * 0.66), size * 0.09, size * 0.08)
    elif kind == "local":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(size * 0.16, size * 0.20, size * 0.68, size * 0.60), 3.0, 3.0)
        p.drawLine(QPointF(size * 0.34, size * 0.50), QPointF(size * 0.66, size * 0.50))
        p.drawLine(QPointF(size * 0.50, size * 0.34), QPointF(size * 0.50, size * 0.66))
    elif kind == "close":
        p.drawLine(QPointF(size * 0.26, size * 0.26), QPointF(size * 0.74, size * 0.74))
        p.drawLine(QPointF(size * 0.74, size * 0.26), QPointF(size * 0.26, size * 0.74))
    elif kind == "win_min":
        p.setPen(QPen(c, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(size * 0.24, size * 0.50), QPointF(size * 0.76, size * 0.50))
    elif kind == "win_max":
        p.setPen(QPen(c, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(size * 0.23, size * 0.23, size * 0.54, size * 0.54), 1.8, 1.8)
    elif kind == "win_restore":
        p.setPen(QPen(c, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(size * 0.20, size * 0.30, size * 0.46, size * 0.46), 1.5, 1.5)
        p.drawLine(QPointF(size * 0.34, size * 0.30), QPointF(size * 0.34, size * 0.20))
        p.drawLine(QPointF(size * 0.34, size * 0.20), QPointF(size * 0.80, size * 0.20))
        p.drawLine(QPointF(size * 0.80, size * 0.20), QPointF(size * 0.80, size * 0.66))
        p.drawLine(QPointF(size * 0.80, size * 0.66), QPointF(size * 0.66, size * 0.66))
    elif kind == "win_close":
        p.setPen(QPen(c, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(size * 0.27, size * 0.27), QPointF(size * 0.73, size * 0.73))
        p.drawLine(QPointF(size * 0.73, size * 0.27), QPointF(size * 0.27, size * 0.73))
    elif kind == "users":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(size * 0.38, size * 0.34), size * 0.14, size * 0.14)
        p.drawArc(QRectF(size * 0.14, size * 0.54, size * 0.48, size * 0.36), 0, 180 * 16)
        p.drawEllipse(QPointF(size * 0.68, size * 0.37), size * 0.11, size * 0.11)
        p.drawArc(QRectF(size * 0.50, size * 0.56, size * 0.38, size * 0.30), 0, 180 * 16)

    p.end()
    return QIcon(pm)


def make_gradient_tile(
    c1: str,
    c2: str,
    size: int = 48,
    radius: float = 10.0,
    icon_kind: str = "",
    glyph: str = "",
    circle: bool = False,
) -> QPixmap:
    pm = QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    path = QPainterPath()
    if circle:
        path.addEllipse(QRectF(0, 0, size, size))
    else:
        path.addRoundedRect(QRectF(0, 0, size, size), radius, radius)
    p.setClipPath(path)

    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0.0, QColor(c1))
    grad.setColorAt(1.0, QColor(c2))
    p.fillRect(QRectF(0, 0, size, size), grad)

    # Лёгкий блик сверху
    hl = QLinearGradient(0, 0, 0, size * 0.55)
    hl.setColorAt(0.0, QColor(255, 255, 255, 38))
    hl.setColorAt(1.0, QColor(255, 255, 255, 0))
    p.fillRect(QRectF(0, 0, size, size * 0.55), hl)

    if icon_kind:
        ic_sz = max(16, int(size * 0.46))
        ic_pm = make_ui_icon(icon_kind, "#FFFFFF", ic_sz).pixmap(ic_sz, ic_sz)
        off = (size - ic_sz) / 2.0
        p.drawPixmap(QPointF(off, off), ic_pm)
    elif glyph:
        p.setPen(QColor("#FFFFFF"))
        font_sz = max(10, int(size * 0.34))
        p.setFont(QFont("Segoe UI", font_sz, QFont.Weight.Bold))
        p.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, glyph)

    p.end()
    return pm


def load_rounded_tile(
    image_path: str,
    size: int,
    radius: float,
    c1: str = "#6366F1",
    c2: str = "#EC4899",
    icon_kind: str = "music",
    circle: bool = False,
) -> QPixmap:
    if image_path and Path(image_path).is_file():
        src = QPixmap(image_path)
        if not src.isNull():
            scaled = src.scaled(
                size * 2,
                size * 2,
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            x = max(0, (scaled.width() - size * 2) // 2)
            y = max(0, (scaled.height() - size * 2) // 2)
            cropped = scaled.copy(x, y, size * 2, size * 2)
            out = QPixmap(size * 2, size * 2)
            out.setDevicePixelRatio(2.0)
            out.fill(Qt.GlobalColor.transparent)
            p = QPainter(out)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            path = QPainterPath()
            if circle:
                path.addEllipse(QRectF(0, 0, size, size))
            else:
                path.addRoundedRect(QRectF(0, 0, size, size), radius, radius)
            p.setClipPath(path)
            p.drawPixmap(QRectF(0, 0, size, size), cropped, QRectF(cropped.rect()))
            p.end()
            return out
    return make_gradient_tile(c1, c2, size=size, radius=radius, icon_kind=icon_kind, circle=circle)


# =============================================================================
# Левый сворачиваемый / растягиваемый сайдбар «Моя медиатека»
# =============================================================================

class LibraryEntryRow(QFrame):
    """Строка элемента медиатеки: поддерживает компактный режим (только иконка), обычный и расширенный."""

    clicked = pyqtSignal()
    pad_dropped = pyqtSignal(str)
    rename_requested = pyqtSignal()
    delete_requested = pyqtSignal()

    def __init__(
        self,
        title: str,
        subtitle: str,
        pixmap: QPixmap,
        is_playlist: bool = False,
        playlist_name: str = "",
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setObjectName("LibRow")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._title = title
        self._subtitle = subtitle
        self._pixmap = pixmap
        self._is_playlist = is_playlist
        self._playlist_name = playlist_name
        self._active = False
        self._mode = ""  # compact | normal | expanded
        self._drop_hover = False
        if is_playlist:
            self.setAcceptDrops(True)

        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(6, 6, 8, 6)
        self._layout.setSpacing(10)

        self._icon_lbl = QLabel()
        self._icon_lbl.setFixedSize(48, 48)
        self._icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._layout.addWidget(self._icon_lbl)

        self._text_box = QWidget()
        tb = QVBoxLayout(self._text_box)
        tb.setContentsMargins(0, 0, 0, 0)
        tb.setSpacing(2)
        self._title_lbl = QLabel(title)
        self._title_lbl.setObjectName("LibRowTitle")
        self._sub_lbl = QLabel(subtitle)
        self._sub_lbl.setObjectName("LibRowSub")
        tb.addWidget(self._title_lbl)
        tb.addWidget(self._sub_lbl)
        self._layout.addWidget(self._text_box, 1)

        self.setToolTip(f"{title}\n{subtitle}")
        self.set_mode("compact")

    def set_active(self, active: bool) -> None:
        self._active = active
        self.setProperty("active", active)
        self.style().unpolish(self)
        self.style().polish(self)

    def set_data(self, title: str, subtitle: str, pixmap: QPixmap) -> None:
        self._title = title
        self._subtitle = subtitle
        self._pixmap = pixmap
        self._title_lbl.setText(title)
        self._sub_lbl.setText(subtitle)
        self.setToolTip(f"{title}\n{subtitle}")
        self._apply_icon_size()

    def _apply_icon_size(self) -> None:
        sz = 46 if self._mode == "compact" else (48 if self._mode == "normal" else 64)
        self._icon_lbl.setFixedSize(sz, sz)
        scaled = self._pixmap.scaled(
            sz * 2, sz * 2,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        scaled.setDevicePixelRatio(2.0)
        self._icon_lbl.setPixmap(scaled)

    def set_mode(self, mode: str) -> None:
        self._mode = mode
        if mode == "compact":
            self._text_box.setVisible(False)
            self._layout.setContentsMargins(6, 5, 6, 5)
            self._layout.setSpacing(0)
            self.setFixedHeight(56)
            self._title_lbl.setStyleSheet("")
            self._sub_lbl.setStyleSheet("")
        elif mode == "normal":
            self._text_box.setVisible(True)
            self._layout.setContentsMargins(8, 6, 10, 6)
            self._layout.setSpacing(10)
            self.setFixedHeight(60)
            self._title_lbl.setStyleSheet("font-size: 13px; font-weight: 700;")
            self._sub_lbl.setStyleSheet("font-size: 11px;")
        else:  # expanded
            self._text_box.setVisible(True)
            self._layout.setContentsMargins(12, 10, 14, 10)
            self._layout.setSpacing(14)
            self.setFixedHeight(84)
            self._title_lbl.setStyleSheet("font-size: 16px; font-weight: 800;")
            self._sub_lbl.setStyleSheet("font-size: 13px;")
        self._apply_icon_size()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)

    def contextMenuEvent(self, event) -> None:
        if not self._is_playlist:
            return
        menu = QMenu(self)
        act_ren = QAction("Переименовать плейлист", self)
        act_del = QAction("Удалить плейлист", self)
        act_ren.triggered.connect(self.rename_requested.emit)
        act_del.triggered.connect(self.delete_requested.emit)
        menu.addAction(act_ren)
        menu.addAction(act_del)
        menu.exec(event.globalPos())

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if self._is_playlist and event.mimeData().hasFormat(PAD_MIME_TYPE):
            self._drop_hover = True
            self.setProperty("dropHover", True)
            self.style().unpolish(self)
            self.style().polish(self)
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self._drop_hover = False
        self.setProperty("dropHover", False)
        self.style().unpolish(self)
        self.style().polish(self)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self._drop_hover = False
        self.setProperty("dropHover", False)
        self.style().unpolish(self)
        self.style().polish(self)
        if self._is_playlist and event.mimeData().hasFormat(PAD_MIME_TYPE):
            pid = bytes(event.mimeData().data(PAD_MIME_TYPE)).decode("utf-8", errors="ignore")
            if pid:
                self.pad_dropped.emit(pid)
            event.acceptProposedAction()
        else:
            event.ignore()


class LibrarySidebar(QFrame):
    """Левая панель «Моя медиатека»: по умолчанию тонкая полоска иконок (~74px),
    растягивается вправо перетягиванием границы или разворачивается почти на весь экран."""

    fav_clicked = pyqtSignal()
    local_clicked = pyqtSignal()
    playlist_clicked = pyqtSignal(str)
    shared_playlist_clicked = pyqtSignal(str)
    create_playlist_clicked = pyqtSignal()
    pad_dropped_on_playlist = pyqtSignal(str, str)
    playlist_rename_requested = pyqtSignal(str)
    playlist_delete_requested = pyqtSignal(str)
    expand_toggle_requested = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setMinimumWidth(72)
        self._mode = ""  # compact | normal | expanded
        self._is_fullscreen_expanded = False
        self._playlist_rows: Dict[str, LibraryEntryRow] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 12, 8, 10)
        root.setSpacing(8)

        # Заголовок (виден в normal и expanded режимах; в compact — только кнопка +)
        self._hdr_widget = QWidget()
        hl = QHBoxLayout(self._hdr_widget)
        hl.setContentsMargins(4, 2, 2, 4)
        hl.setSpacing(6)

        self._create_btn = QPushButton(" + Создать")
        self._create_btn.setObjectName("LibCreateBtn")
        self._create_btn.setFixedHeight(30)
        self._create_btn.setToolTip("Создать новый плейлист")
        self._create_btn.clicked.connect(self.create_playlist_clicked.emit)
        hl.addWidget(self._create_btn)

        self._title_lbl = QLabel("Моя медиатека")
        self._title_lbl.setObjectName("LibHeaderTitle")
        hl.addWidget(self._title_lbl)
        hl.addStretch()

        self._expand_btn = QPushButton()
        self._expand_btn.setObjectName("GhostIconBtn")
        self._expand_btn.setFixedSize(28, 28)
        self._expand_btn.setIcon(make_ui_icon("expand_right", "#9CA3AF", 16))
        self._expand_btn.setToolTip("Развернуть медиатеку почти на весь экран")
        self._expand_btn.clicked.connect(self.expand_toggle_requested.emit)
        hl.addWidget(self._expand_btn)

        root.addWidget(self._hdr_widget)

        # Компактная кнопка создания плейлиста (только в compact режиме)
        self._compact_add_btn = QPushButton()
        self._compact_add_btn.setObjectName("GhostIconBtn")
        self._compact_add_btn.setFixedSize(46, 36)
        self._compact_add_btn.setIcon(make_ui_icon("plus_circle", "#9CA3AF", 20))
        self._compact_add_btn.setIconSize(QSize(20, 20))
        self._compact_add_btn.setToolTip("Создать плейлист (или потяните правую границу вправо)")
        self._compact_add_btn.clicked.connect(self.create_playlist_clicked.emit)
        self._compact_add_wrap = QHBoxLayout()
        self._compact_add_wrap.setContentsMargins(0, 0, 0, 0)
        self._compact_add_wrap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._compact_add_wrap.addWidget(self._compact_add_btn)
        root.addLayout(self._compact_add_wrap)

        # Прокручиваемый список: Любимые треки, Локалка, Плейлисты
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        inner.setObjectName("LibScrollCanvas")
        self._list_layout = QVBoxLayout(inner)
        self._list_layout.setContentsMargins(0, 2, 0, 8)
        self._list_layout.setSpacing(6)
        self._list_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        fav_pm = make_gradient_tile("#6366F1", "#EC4899", size=64, radius=10.0, icon_kind="heart_filled")
        self._fav_row = LibraryEntryRow("Любимые треки", "Плейлист · 0 треков", fav_pm, is_playlist=False)
        self._fav_row.clicked.connect(self.fav_clicked.emit)
        self._list_layout.addWidget(self._fav_row)

        loc_pm = make_gradient_tile("#10B981", "#0EA5E9", size=64, radius=10.0, icon_kind="local")
        self._local_row = LibraryEntryRow("Локалка", "Моя панель и файлы · 0", loc_pm, is_playlist=False)
        self._local_row.clicked.connect(self.local_clicked.emit)
        self._list_layout.addWidget(self._local_row)

        self._playlists_container = QVBoxLayout()
        self._playlists_container.setContentsMargins(0, 2, 0, 0)
        self._playlists_container.setSpacing(6)
        self._list_layout.addLayout(self._playlists_container)

        scroll.setWidget(inner)
        root.addWidget(scroll, 1)

        self.apply_width_mode(74)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.apply_width_mode(event.size().width())

    def apply_width_mode(self, width: int) -> None:
        if width <= 135:
            new_mode = "compact"
        elif width >= 470:
            new_mode = "expanded"
        else:
            new_mode = "normal"

        if new_mode == self._mode:
            return
        self._mode = new_mode
        is_compact = (new_mode == "compact")
        self._hdr_widget.setVisible(not is_compact)
        self._compact_add_btn.setVisible(is_compact)
        self._expand_btn.setIcon(
            make_ui_icon("collapse_left" if new_mode == "expanded" else "expand_right", "#D4D4D8", 16)
        )
        self._expand_btn.setToolTip(
            "Вернуть обычный размер" if new_mode == "expanded" else "Развернуть медиатеку почти на весь экран"
        )

        self._fav_row.set_mode(new_mode)
        self._local_row.set_mode(new_mode)
        for row in self._playlist_rows.values():
            row.set_mode(new_mode)

    def refresh_items(
        self,
        fav_count: int,
        local_count: int,
        playlists: List[Tuple[str, int, str]],  # (name, count, first_cover_path)
        author_name: str,
        active_tab: str,
        active_playlist: Optional[str],
        shared_playlists: Optional[List[dict]] = None,
        active_shared_id: Optional[str] = None,
    ) -> None:
        fav_pm = make_gradient_tile("#6366F1", "#EC4899", size=64, radius=10.0, icon_kind="heart_filled")
        self._fav_row.set_data("Любимые треки", f"Избранные · {fav_count} треков", fav_pm)
        self._fav_row.set_active(active_tab == "fav")

        loc_pm = make_gradient_tile("#10B981", "#0EA5E9", size=64, radius=10.0, icon_kind="local")
        self._local_row.set_data("Локалка", f"Локальные файлы · {local_count}", loc_pm)
        self._local_row.set_active(active_tab == "all")

        while self._playlists_container.count():
            it = self._playlists_container.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
        self._playlist_rows.clear()

        palette = [
            ("#8B5CF6", "#3B82F6"),
            ("#F59E0B", "#EF4444"),
            ("#EC4899", "#8B5CF6"),
            ("#14B8A6", "#6366F1"),
            ("#F97316", "#DB2777"),
        ]
        for idx, (pl_name, count, first_cover) in enumerate(playlists):
            c1, c2 = palette[idx % len(palette)]
            pm = load_rounded_tile(first_cover, size=64, radius=10.0, c1=c1, c2=c2, icon_kind="music")
            sub = f"Плейлист · {author_name} · {count} треков"
            row = LibraryEntryRow(pl_name, sub, pm, is_playlist=True, playlist_name=pl_name)
            row.set_mode(self._mode)
            row.set_active(active_tab == "playlist" and active_playlist == pl_name)
            row.clicked.connect(lambda name=pl_name: self.playlist_clicked.emit(name))
            row.pad_dropped.connect(lambda pid, name=pl_name: self.pad_dropped_on_playlist.emit(pid, name))
            row.rename_requested.connect(lambda name=pl_name: self.playlist_rename_requested.emit(name))
            row.delete_requested.connect(lambda name=pl_name: self.playlist_delete_requested.emit(name))
            self._playlists_container.addWidget(row)
            self._playlist_rows[pl_name] = row

        for sp in (shared_playlists or []):
            sp_id = str(sp.get("id") or "")
            sp_name = str(sp.get("name") or "Общий плейлист")
            tcnt = int(sp.get("track_count") or 0)
            mcnt = len(sp.get("members") or [])
            pm = make_gradient_tile("#0EA5E9", "#8B5CF6", size=64, radius=10.0, icon_kind="users")
            sub = f"Общий · {tcnt} треков · {mcnt} уч."
            row = LibraryEntryRow(sp_name, sub, pm, is_playlist=False)
            row.set_mode(self._mode)
            row.set_active(active_tab == "shared_playlist" and active_shared_id == sp_id)
            row.clicked.connect(lambda pid=sp_id: self.shared_playlist_clicked.emit(pid))
            self._playlists_container.addWidget(row)
            self._playlist_rows[f"__sp__:{sp_id}"] = row


# =============================================================================
# Полноширинная нижняя панель плеера (Spotify-style)
# =============================================================================

class SpotifyBottomBar(QFrame):
    """Современная нижняя панель играющей песни на всю ширину:
    Сверху — тонкая полноширинная полоса перемотки во всю ширину окна;
    Ниже — слева обложка 56×56 + название + исполнитель + кнопка `+`,
    по центру — Shuffle / Назад / белая круглая Play-Pause / Вперёд / Автовоспроизведение + время,
    справа — Караоке, Громкость в пилюле, Мини-плеер, Игровой режим (HUD) и Стоп все."""

    prev_clicked = pyqtSignal()
    play_pause_clicked = pyqtSignal()
    next_clicked = pyqtSignal()
    stop_all_clicked = pyqtSignal()
    seek_requested = pyqtSignal(float)
    autoplay_toggled = pyqtSignal(bool)
    shuffle_toggled = pyqtSignal(bool)
    karaoke_clicked = pyqtSignal()
    mini_mode_clicked = pyqtSignal()
    game_mode_clicked = pyqtSignal()
    volume_changed = pyqtSignal(int)
    mute_clicked = pyqtSignal()
    add_to_library_requested = pyqtSignal(QPoint)
    locate_clicked = pyqtSignal()
    track_info_clicked = pyqtSignal()

    def __init__(self, make_icon_fn: Callable, click_slider_cls, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("SpotifyBottomBar")
        self.setFixedHeight(104)
        self._make_icon = make_icon_fn
        self._duration = 0.0
        self._dragging = False
        self._is_playing = False
        self._is_open = True

        root = QHBoxLayout(self)
        root.setContentsMargins(18, 10, 18, 10)
        root.setSpacing(16)

        # --- ЛЕВАЯ ЧАСТЬ: Увеличенное окошко информации о песне (Обложка 66×66 + Текст + Кнопка `+`) ---
        left_wrap = QWidget()
        left_wrap.setMinimumWidth(290)
        left_wrap.setMaximumWidth(420)
        ll = QHBoxLayout(left_wrap)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(14)

        self._cover_lbl = QLabel()
        self._cover_lbl.setFixedSize(66, 66)
        self._cover_lbl.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cover_lbl.setToolTip("Открыть страницу песни и текст")
        self._cover_lbl.setPixmap(make_gradient_tile("#18181B", "#09090B", size=66, radius=10.0, icon_kind="music"))
        self._cover_lbl.mousePressEvent = lambda _e: self.track_info_clicked.emit()
        ll.addWidget(self._cover_lbl)

        txt_col = QVBoxLayout()
        txt_col.setSpacing(4)
        txt_col.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self._title_lbl = QLabel("Ничего не играет")
        self._title_lbl.setObjectName("NowPlayingTitle")
        self._title_lbl.setStyleSheet("font-size: 15px; font-weight: 700;")
        self._title_lbl.setCursor(Qt.CursorShape.PointingHandCursor)
        self._title_lbl.setToolTip("Открыть страницу песни и текст")
        self._title_lbl.mousePressEvent = lambda _e: self.track_info_clicked.emit()
        self._artist_lbl = QLabel("Выберите трек или чарт")
        self._artist_lbl.setObjectName("NowPlayingArtist")
        self._artist_lbl.setStyleSheet("font-size: 12.5px;")
        self._artist_lbl.setCursor(Qt.CursorShape.PointingHandCursor)
        self._artist_lbl.setToolTip("Открыть страницу песни и текст")
        self._artist_lbl.mousePressEvent = lambda _e: self.track_info_clicked.emit()
        txt_col.addWidget(self._title_lbl)
        txt_col.addWidget(self._artist_lbl)
        ll.addLayout(txt_col, 1)

        self._add_btn = QPushButton()
        self._add_btn.setObjectName("GhostIconBtn")
        self._add_btn.setFixedSize(36, 36)
        self._add_btn.setIcon(make_ui_icon("plus_circle", "#D4D4D8", 21))
        self._add_btn.setIconSize(QSize(21, 21))
        self._add_btn.setToolTip("Добавить в Любимые треки или Плейлист")
        self._add_btn.clicked.connect(self._on_add_clicked)
        ll.addWidget(self._add_btn)

        root.addWidget(left_wrap, 3)

        # --- ЦЕНТРАЛЬНАЯ ЧАСТЬ: Кнопки управления + Красивый слайдер как в мини-режиме ---
        center_col = QVBoxLayout()
        center_col.setContentsMargins(0, 0, 0, 0)
        center_col.setSpacing(8)
        center_col.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(10)
        ctrl_row.addStretch()

        self._shuffle_btn = QPushButton()
        self._shuffle_btn.setObjectName("ModeToggleBtn")
        self._shuffle_btn.setCheckable(True)
        self._shuffle_btn.setFixedSize(30, 30)
        self._shuffle_btn.setIcon(self._make_icon("shuffle", "#9CA3AF", 15))
        self._shuffle_btn.setToolTip("Перемешать (Shuffle)")
        self._shuffle_btn.toggled.connect(self.shuffle_toggled.emit)
        ctrl_row.addWidget(self._shuffle_btn)

        self._prev_btn = QPushButton()
        self._prev_btn.setObjectName("GhostIconBtn")
        self._prev_btn.setFixedSize(34, 34)
        self._prev_btn.setIcon(self._make_icon("prev", "#F4F4F5", 16))
        self._prev_btn.setToolTip("Предыдущий трек")
        self._prev_btn.clicked.connect(self.prev_clicked.emit)
        ctrl_row.addWidget(self._prev_btn)

        self._play_btn = QPushButton()
        self._play_btn.setObjectName("WhitePlayCircleBtn")
        self._play_btn.setFixedSize(42, 42)
        self._play_btn.setIcon(self._make_icon("play", "#09090B", 17))
        self._play_btn.setToolTip("Пауза / Продолжить")
        self._play_btn.clicked.connect(self.play_pause_clicked.emit)
        ctrl_row.addWidget(self._play_btn)

        self._next_btn = QPushButton()
        self._next_btn.setObjectName("GhostIconBtn")
        self._next_btn.setFixedSize(34, 34)
        self._next_btn.setIcon(self._make_icon("next", "#F4F4F5", 16))
        self._next_btn.setToolTip("Следующий трек")
        self._next_btn.clicked.connect(self.next_clicked.emit)
        ctrl_row.addWidget(self._next_btn)

        self._autoplay_btn = QPushButton()
        self._autoplay_btn.setObjectName("ModeToggleBtn")
        self._autoplay_btn.setCheckable(True)
        self._autoplay_btn.setChecked(True)
        self._autoplay_btn.setFixedSize(30, 30)
        self._autoplay_btn.setIcon(self._make_icon("repeat", "#9CA3AF", 15))
        self._autoplay_btn.setToolTip("Автовоспроизведение следующего трека")
        self._autoplay_btn.toggled.connect(self.autoplay_toggled.emit)
        ctrl_row.addWidget(self._autoplay_btn)

        ctrl_row.addStretch()
        center_col.addLayout(ctrl_row)

        seek_row = QHBoxLayout()
        seek_row.setSpacing(10)
        self._pos_lbl = QLabel("0:00")
        self._pos_lbl.setObjectName("TimeLabel")
        self._pos_lbl.setFixedWidth(38)
        self._pos_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        seek_row.addWidget(self._pos_lbl)

        self._slider = click_slider_cls(Qt.Orientation.Horizontal)
        self._slider.setRange(0, 1000)
        self._slider.setValue(0)
        self._slider.sliderPressed.connect(self._on_slider_pressed)
        self._slider.sliderReleased.connect(self._on_slider_released)
        self._slider.sliderMoved.connect(self._on_slider_moved)
        seek_row.addWidget(self._slider, 1)

        self._dur_lbl = QLabel("0:00")
        self._dur_lbl.setObjectName("TimeLabel")
        self._dur_lbl.setFixedWidth(38)
        seek_row.addWidget(self._dur_lbl)
        center_col.addLayout(seek_row)

        root.addLayout(center_col, 4)

        # --- ПРАВАЯ ЧАСТЬ: Караоке + Громкость в пилюле + Мини-плеер + HUD + Стоп ---
        right_wrap = QWidget()
        right_wrap.setMinimumWidth(310)
        rl = QHBoxLayout(right_wrap)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(6)
        rl.addStretch()

        self._karaoke_btn = QPushButton()
        self._karaoke_btn.setObjectName("GhostIconBtn")
        self._karaoke_btn.setFixedSize(32, 32)
        self._karaoke_btn.setIcon(self._make_icon("mic", "#C084FC", 16))
        self._karaoke_btn.setToolTip("Караоке (текст текущей песни)")
        self._karaoke_btn.clicked.connect(self.karaoke_clicked.emit)
        rl.addWidget(self._karaoke_btn)

        vol_pill = QFrame()
        vol_pill.setObjectName("VolumePill")
        vol_pill.setFixedHeight(34)
        vpl = QHBoxLayout(vol_pill)
        vpl.setContentsMargins(6, 2, 8, 2)
        vpl.setSpacing(5)

        self._mute_btn = QPushButton()
        self._mute_btn.setObjectName("GhostIconBtn")
        self._mute_btn.setFixedSize(26, 26)
        self._mute_btn.setIcon(self._make_icon("volume_on", "#D4D4D8", 15))
        self._mute_btn.setToolTip("Выключить / включить звук")
        self._mute_btn.clicked.connect(self.mute_clicked.emit)
        vpl.addWidget(self._mute_btn)

        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(85)
        self.volume_slider.setFixedWidth(80)
        self.volume_slider.valueChanged.connect(self._on_vol_slider)
        vpl.addWidget(self.volume_slider)

        self._vol_lbl = QLabel("85%")
        self._vol_lbl.setObjectName("TimeLabel")
        self._vol_lbl.setFixedWidth(34)
        self._vol_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        vpl.addWidget(self._vol_lbl)
        rl.addWidget(vol_pill)

        self._mini_btn = QPushButton()
        self._mini_btn.setObjectName("GhostIconBtn")
        self._mini_btn.setFixedSize(30, 30)
        self._mini_btn.setIcon(self._make_icon("mini", "#D4D4D8", 15))
        self._mini_btn.setToolTip("Мини-плеер")
        self._mini_btn.clicked.connect(self.mini_mode_clicked.emit)
        rl.addWidget(self._mini_btn)

        self._game_btn = QPushButton()
        self._game_btn.setObjectName("GhostIconBtn")
        self._game_btn.setFixedSize(30, 30)
        self._game_btn.setIcon(self._make_icon("gamepad", "#A5B4FC", 15))
        self._game_btn.setToolTip("Игровой режим (HUD поверх игр)")
        self._game_btn.clicked.connect(self.game_mode_clicked.emit)
        rl.addWidget(self._game_btn)

        self._stop_btn = QPushButton()
        self._stop_btn.setObjectName("GhostIconBtn")
        self._stop_btn.setFixedSize(28, 28)
        self._stop_btn.setIcon(self._make_icon("stop", "#F43F5E", 13))
        self._stop_btn.setToolTip("Стоп все звуки")
        self._stop_btn.clicked.connect(self.stop_all_clicked.emit)
        rl.addWidget(self._stop_btn)

        root.addWidget(right_wrap, 3)

    def _on_add_clicked(self) -> None:
        pt = self._add_btn.mapToGlobal(QPoint(0, 0))
        self.add_to_library_requested.emit(pt)

    def _on_vol_slider(self, value: int) -> None:
        self._vol_lbl.setText(f"{value}%")
        self.volume_changed.emit(value)

    def set_volume_ui(self, value: int, muted: bool = False) -> None:
        self.volume_slider.blockSignals(True)
        self.volume_slider.setValue(value)
        self.volume_slider.blockSignals(False)
        self._vol_lbl.setText(f"{value}%")
        self._mute_btn.setIcon(self._make_icon("volume_off" if muted else "volume_on", "#A1A1AA", 16))

    def sync_modes(self, autoplay: bool, shuffle: bool) -> None:
        self._autoplay_btn.blockSignals(True)
        self._autoplay_btn.setChecked(autoplay)
        self._autoplay_btn.blockSignals(False)
        self._shuffle_btn.blockSignals(True)
        self._shuffle_btn.setChecked(shuffle)
        self._shuffle_btn.blockSignals(False)

    def set_open(self, _open: bool) -> None:
        self._is_open = True

    def _on_slider_pressed(self) -> None:
        self._dragging = True

    def _on_slider_moved(self, val: int) -> None:
        if self._duration > 0:
            sec = (val / 1000.0) * self._duration
            self._pos_lbl.setText(self._fmt(sec))

    def _on_slider_released(self) -> None:
        self._dragging = False
        if self._duration > 0:
            sec = (self._slider.value() / 1000.0) * self._duration
            self.seek_requested.emit(sec)

    @staticmethod
    def _fmt(seconds: float) -> str:
        s = max(0, int(seconds))
        return f"{s // 60}:{s % 60:02d}"

    def update_track(self, pad, pos: float, dur: float, is_playing: bool, saved_anywhere: bool = False, phase: float = 0.0) -> None:
        self._duration = dur
        self._is_playing = is_playing
        if hasattr(self._slider, "set_anim"):
            self._slider.set_anim(is_playing, phase)
        if pad is None:
            self._title_lbl.setText("Ничего не играет")
            self._artist_lbl.setText("Выберите трек или чарт")
            self._pos_lbl.setText("0:00")
            self._dur_lbl.setText("0:00")
            self._slider.setValue(0)
            self._play_btn.setIcon(self._make_icon("play", "#09090B", 17))
            self._add_btn.setIcon(make_ui_icon("plus_circle", "#71717A", 20))
            return

        fm_t = self._title_lbl.fontMetrics()
        self._title_lbl.setText(fm_t.elidedText(pad.name, Qt.TextElideMode.ElideRight, 260))
        sub = pad.artist or "Локальный трек"
        self._artist_lbl.setText(self._artist_lbl.fontMetrics().elidedText(sub, Qt.TextElideMode.ElideRight, 260))

        pm = load_rounded_tile(pad.cover_path, size=66, radius=10.0, c1=pad.color or "#27272A", c2="#09090B", icon_kind="music")
        self._cover_lbl.setPixmap(pm)

        self._play_btn.setIcon(self._make_icon("pause" if is_playing else "play", "#09090B", 17))
        if saved_anywhere or getattr(pad, "favorite", False):
            self._add_btn.setIcon(make_ui_icon("check_circle", "#10B981", 20))
        else:
            self._add_btn.setIcon(make_ui_icon("plus_circle", "#D4D4D8", 20))

        self._dur_lbl.setText(self._fmt(dur))
        if not self._dragging:
            self._pos_lbl.setText(self._fmt(pos))
            if dur > 0:
                self._slider.blockSignals(True)
                self._slider.setValue(min(1000, max(0, int((pos / dur) * 1000))))
                self._slider.blockSignals(False)


# =============================================================================
# Главный экран с большими кубиками чартов и популярных исполнителей
# =============================================================================

HOME_CHART_CUBES = [
    {
        "id": "for_you",
        "title": "Моя Волна · Для тебя",
        "subtitle": "Персональные рекомендации по вкусу",
        "c1": "#0EA5E9",
        "c2": "#6366F1",
        "glyph": "WAVE",
        "tag": "РЕКОМЕНДАЦИИ",
    },
    {
        "id": "ru_chart",
        "title": "Топ чартов России",
        "subtitle": "Главные хиты РФ прямо сейчас",
        "c1": "#EF4444",
        "c2": "#3B82F6",
        "glyph": "RU TOP",
        "tag": "ЧАРТ",
    },
    {
        "id": "en_chart",
        "title": "Англоязычный топ",
        "subtitle": "Мировые чарты и Billboard хиты",
        "c1": "#6366F1",
        "c2": "#06B6D4",
        "glyph": "GLOBAL",
        "tag": "ЧАРТ",
    },
    {
        "id": "en_songs",
        "title": "Англоязычные песни",
        "subtitle": "Pop, R&B и трендовые треки",
        "c1": "#10B981",
        "c2": "#0EA5E9",
        "glyph": "EN",
        "tag": "ПОДБОРКА",
    },
    {
        "id": "phonk",
        "title": "Фонк",
        "subtitle": "Drift, Brazilian & Aggressive Phonk",
        "c1": "#9333EA",
        "c2": "#F43F5E",
        "glyph": "PHONK",
        "tag": "ЖАНР",
    },
    {
        "id": "electro",
        "title": "Электроника & Клуб",
        "subtitle": "House, EDM, драйв для катки",
        "c1": "#F59E0B",
        "c2": "#EA580C",
        "glyph": "EDM",
        "tag": "ЖАНР",
    },
]

POPULAR_ARTISTS = [
    {"name": "madk1d", "tag": "СНГ · Рэп", "c1": "#18181B", "c2": "#38BDF8"},
    {"name": "MACAN", "tag": "СНГ · Хип-хоп", "c1": "#6366F1", "c2": "#1E1B4B"},
    {"name": "Miyagi & Эндшпиль", "tag": "СНГ · Рэп", "c1": "#0F766E", "c2": "#134E4A"},
    {"name": "The Weeknd", "tag": "Global · R&B / Pop", "c1": "#DC2626", "c2": "#450A0A"},
    {"name": "Billie Eilish", "tag": "Global · Alt Pop", "c1": "#16A34A", "c2": "#052E16"},
    {"name": "Баста", "tag": "СНГ · Классика", "c1": "#D97706", "c2": "#451A03"},
    {"name": "Travis Scott", "tag": "Global · Trap", "c1": "#7C3AED", "c2": "#2E1065"},
    {"name": "Big Baby Tape", "tag": "СНГ · Трэп", "c1": "#E11D48", "c2": "#4C0519"},
]


def make_user_avatar_tile(image_path: str = "", size: int = 44) -> QPixmap:
    """Строгий чёрно-белый аватар пользователя (чёрный круг, белый силуэт) или пользовательское фото."""
    if image_path and Path(image_path).is_file():
        return load_rounded_tile(image_path, size=size, radius=size / 2.0, c1="#09090B", c2="#09090B", icon_kind="user", circle=True)
    pm = QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor("#09090B"))
    p.setPen(QPen(QColor("#2E2E36"), 1.5))
    p.drawEllipse(QRectF(1.0, 1.0, size - 2.0, size - 2.0))
    ic_sz = max(16, int(size * 0.50))
    ic_pm = make_ui_icon("user", "#FFFFFF", ic_sz).pixmap(ic_sz, ic_sz)
    off = (size - ic_sz) / 2.0
    p.drawPixmap(QPointF(off, off), ic_pm)
    p.end()
    return pm


def make_collage_2x2_pixmap(
    image_paths: List[str],
    size: int = 152,
    radius: float = 12.0,
    c1: str = "#6366F1",
    c2: str = "#8B5CF6",
) -> QPixmap:
    """Делит квадрат на 4 квадрата (2×2) и заполняет их первыми 4 обложками чарта."""
    loaded: List[QPixmap] = []
    for path in image_paths[:4]:
        if path and Path(path).is_file():
            pm = QPixmap(path)
            if not pm.isNull():
                loaded.append(pm)
    if not loaded:
        return make_gradient_tile(c1, c2, size=size, radius=radius, icon_kind="music")

    out = QPixmap(size * 2, size * 2)
    out.setDevicePixelRatio(2.0)
    out.fill(Qt.GlobalColor.transparent)

    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

    clip = QPainterPath()
    clip.addRoundedRect(QRectF(0, 0, size, size), radius, radius)
    p.setClipPath(clip)

    half = size / 2.0
    cells = [
        QRectF(0.0, 0.0, half, half),
        QRectF(half, 0.0, half, half),
        QRectF(0.0, half, half, half),
        QRectF(half, half, half, half),
    ]
    for i, rect in enumerate(cells):
        src = loaded[i % len(loaded)]
        # Центральный кроп в квадрат
        sw, sh = src.width(), src.height()
        side = min(sw, sh)
        sx = (sw - side) / 2.0
        sy = (sh - side) / 2.0
        p.drawPixmap(rect, src, QRectF(sx, sy, side, side))

    # Едва заметные разделители между 4 квадратами
    p.setPen(QPen(QColor(0, 0, 0, 70), 1.0))
    p.drawLine(QPointF(half, 0), QPointF(half, size))
    p.drawLine(QPointF(0, half), QPointF(size, half))
    p.end()
    return out


class HomeCoversFetchWorker(QThread):
    """Фоновая подгрузка первых 4 обложек для каждого чарта (2×2) и реальных фото популярных исполнителей."""

    chart_covers_ready = pyqtSignal(str, list)   # (chart_id, list[str] of local file paths)
    artist_photo_ready = pyqtSignal(str, str)    # (artist_name, local file path)

    CHART_QUERIES = {
        "ru_chart": ("ru_yandex", "русские хиты 2025"),
        "en_chart": ("deezer_chart", "top hits 2025"),
        "en_songs": ("deezer_search", "english pop hits 2025"),
        "phonk": ("deezer_search", "phonk drift"),
        "electro": ("deezer_search", "electronic dance club"),
    }

    def __init__(self, cache_dir: Path, artists: List[str], parent: Optional[QWidget] = None, cloud: Optional[CloudClient] = None):
        super().__init__(parent)
        self._cache_dir = cache_dir
        self._artists = list(artists)
        self._cloud = cloud

    def _download_image(self, url: str, target: Path) -> str:
        if target.is_file() and target.stat().st_size > 800:
            return str(target)
        if not url:
            return ""
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
            with urllib.request.urlopen(req, timeout=7) as resp:
                data = resp.read()
            if data and len(data) > 500:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                return str(target)
        except Exception:
            pass
        return ""

    def _fetch_ru_top4_urls(self) -> List[str]:
        urls: List[str] = []
        try:
            req = urllib.request.Request(
                "https://music.yandex.ru/handlers/main.jsx?what=chart&lang=ru",
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
                    "Referer": "https://music.yandex.ru/chart",
                    "X-Requested-With": "XMLHttpRequest",
                },
            )
            with urllib.request.urlopen(req, timeout=7) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            for pos in (data.get("chartPositions") or [])[:12]:
                tr = pos.get("track") or pos
                cu = str(tr.get("coverUri") or "")
                if cu:
                    u = f"https://{cu.replace('%%', '300x300')}"
                    if u not in urls:
                        urls.append(u)
                    if len(urls) >= 4:
                        return urls
        except Exception:
            pass
        try:
            req = urllib.request.Request(
                "https://rss.applemarketingtools.com/api/v2/ru/music/most-played/10/songs.json",
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
            )
            with urllib.request.urlopen(req, timeout=7) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            for e in (data.get("feed") or {}).get("results") or []:
                u = re.sub(r"\d+x\d+bb", "300x300bb", str(e.get("artworkUrl100") or ""))
                if u and u not in urls:
                    urls.append(u)
                if len(urls) >= 4:
                    return urls
        except Exception:
            pass
        return urls

    def _fetch_deezer_top4_urls(self, mode: str, query: str) -> List[str]:
        urls: List[str] = []
        try:
            if mode == "deezer_chart":
                api = "https://api.deezer.com/chart/0/tracks?limit=12"
            else:
                api = f"https://api.deezer.com/search?{urllib.parse.urlencode({'q': query, 'limit': 12})}"
            req = urllib.request.Request(api, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
            with urllib.request.urlopen(req, timeout=7) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            for item in data.get("data") or []:
                alb = item.get("album") or {}
                u = str(alb.get("cover_medium") or alb.get("cover_big") or alb.get("cover") or "")
                if u and u not in urls:
                    urls.append(u)
                if len(urls) >= 4:
                    return urls
        except Exception:
            pass
        return urls

    def _fetch_artist_photo_url(self, artist_name: str) -> str:
        # 0. Сначала пробуем быстрый серверный кэш VPS
        try:
            vps_url = CloudClient().get_artist_photo(artist_name, timeout=3.5)
            if vps_url:
                return vps_url
        except Exception:
            pass
        # 1. Deezer Artist API — реальные фото артистов
        try:
            qs = urllib.parse.urlencode({"q": artist_name, "limit": 1})
            req = urllib.request.Request(
                f"https://api.deezer.com/search/artist?{qs}",
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
            )
            with urllib.request.urlopen(req, timeout=7) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            items = data.get("data") or []
            if items:
                pic = str(items[0].get("picture_big") or items[0].get("picture_medium") or items[0].get("picture") or "")
                if pic:
                    return pic
        except Exception:
            pass
        # 2. Фоллбэк: обложка самого популярного трека артиста в iTunes
        try:
            qs = urllib.parse.urlencode({"term": artist_name, "media": "music", "entity": "song", "limit": 1})
            req = urllib.request.Request(
                f"https://itunes.apple.com/search?{qs}",
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
            )
            with urllib.request.urlopen(req, timeout=7) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            items = data.get("results") or []
            if items:
                art = str(items[0].get("artworkUrl100") or "")
                if art:
                    return re.sub(r"\d+x\d+bb", "400x400bb", art)
        except Exception:
            pass
        return ""

    def run(self) -> None:
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        # 0. Первые 4 обложки для «Моя Волна · Для тебя» (персональные рекомендации или фоллбэк на Топ РФ)
        if not self.isInterruptionRequested():
            fy_urls: List[str] = []
            try:
                if self._cloud and self._cloud.is_logged_in:
                    rec_tracks, _ = self._cloud.get_recommendations(timeout=6.0)
                    for tr in rec_tracks[:16]:
                        u = str(tr.get("thumbnail") or "")
                        if u and u not in fy_urls:
                            fy_urls.append(u)
                        if len(fy_urls) >= 4:
                            break
            except Exception:
                pass
            if len(fy_urls) < 4:
                try:
                    for tr in CloudClient().get_chart("ru_chart", timeout=3.5)[:12]:
                        u = str(tr.get("thumbnail") or "")
                        if u and u not in fy_urls:
                            fy_urls.append(u)
                        if len(fy_urls) >= 4:
                            break
                except Exception:
                    pass
            if len(fy_urls) < 4:
                for u in self._fetch_ru_top4_urls():
                    if u not in fy_urls:
                        fy_urls.append(u)
                    if len(fy_urls) >= 4:
                        break
            fy_paths: List[str] = []
            for idx, u in enumerate(fy_urls[:4]):
                if self.isInterruptionRequested():
                    return
                target = self._cache_dir / f"chart_for_you_{idx}.jpg"
                # Для персональной волны обновляем обложку при старте, чтобы отражала свежие рекомендации
                try:
                    if target.is_file() and self._cloud and self._cloud.is_logged_in:
                        target.unlink(missing_ok=True)
                except OSError:
                    pass
                p = self._download_image(u, target)
                if p:
                    fy_paths.append(p)
            if fy_paths and not self.isInterruptionRequested():
                self.chart_covers_ready.emit("for_you", fy_paths)

        # 1. Обложки чартов (по 4 обложки на каждый кубик)
        for chart_id, (mode, query) in self.CHART_QUERIES.items():
            if self.isInterruptionRequested():
                return
            cached = [
                str(self._cache_dir / f"chart_{chart_id}_{i}.jpg")
                for i in range(4)
                if (self._cache_dir / f"chart_{chart_id}_{i}.jpg").is_file()
            ]
            if len(cached) == 4:
                self.chart_covers_ready.emit(chart_id, cached)
                continue
            urls: List[str] = []
            try:
                vps_tracks = CloudClient().get_chart(chart_id, timeout=3.5)
                for tr in vps_tracks[:12]:
                    u = str(tr.get("thumbnail") or "")
                    if u and u not in urls:
                        urls.append(u)
                    if len(urls) >= 4:
                        break
            except Exception:
                pass
            if len(urls) < 4:
                direct = self._fetch_ru_top4_urls() if mode == "ru_yandex" else self._fetch_deezer_top4_urls(mode, query)
                for u in direct:
                    if u not in urls:
                        urls.append(u)
                    if len(urls) >= 4:
                        break
            if len(urls) < 4:
                extra = self._fetch_deezer_top4_urls("deezer_search", query)
                for u in extra:
                    if u not in urls:
                        urls.append(u)
                    if len(urls) >= 4:
                        break
            paths: List[str] = []
            for idx, u in enumerate(urls[:4]):
                if self.isInterruptionRequested():
                    return
                p = self._download_image(u, self._cache_dir / f"chart_{chart_id}_{idx}.jpg")
                if p:
                    paths.append(p)
            if paths and not self.isInterruptionRequested():
                self.chart_covers_ready.emit(chart_id, paths)

        # 2. Реальные фото популярных исполнителей
        for artist_name in self._artists:
            if self.isInterruptionRequested():
                return
            h = hashlib.md5(artist_name.lower().encode("utf-8")).hexdigest()[:10]
            target = self._cache_dir / f"artist_{h}.jpg"
            if target.is_file() and target.stat().st_size > 800:
                self.artist_photo_ready.emit(artist_name, str(target))
                continue
            url = self._fetch_artist_photo_url(artist_name)
            p = self._download_image(url, target)
            if p and not self.isInterruptionRequested():
                self.artist_photo_ready.emit(artist_name, p)


class BigCubeCard(QFrame):
    """Большой квадратный кубик чарта или исполнителя в стиле Spotify."""

    clicked = pyqtSignal()

    def __init__(
        self,
        title: str,
        subtitle: str,
        c1: str,
        c2: str,
        glyph: str = "",
        cover_path: str = "",
        is_artist: bool = False,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setObjectName("CubeCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(176, 228)
        self._c1 = c1
        self._c2 = c2
        self._is_artist = is_artist

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        self._art_lbl = QLabel()
        self._art_lbl.setFixedSize(152, 152)
        self._art_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if cover_path and Path(cover_path).is_file():
            pm = load_rounded_tile(cover_path, size=152, radius=12.0, c1=c1, c2=c2, circle=is_artist)
        else:
            initials = glyph or "".join(w[0] for w in title.split()[:2]).upper()
            pm = make_gradient_tile(c1, c2, size=152, radius=12.0, glyph=initials, circle=is_artist)
        self._art_lbl.setPixmap(pm)
        layout.addWidget(self._art_lbl, 0, Qt.AlignmentFlag.AlignHCenter)

        t_lbl = QLabel(title)
        t_lbl.setObjectName("CubeTitle")
        t_lbl.setText(t_lbl.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, 152))
        layout.addWidget(t_lbl)

        s_lbl = QLabel(subtitle)
        s_lbl.setObjectName("CubeSub")
        s_lbl.setText(s_lbl.fontMetrics().elidedText(subtitle, Qt.TextElideMode.ElideRight, 152))
        layout.addWidget(s_lbl)

    def set_pixmap(self, pm: QPixmap) -> None:
        self._art_lbl.setPixmap(pm)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class HomeDiscoverPage(QScrollArea):
    """Новый главный экран: большие кубики Чартов (коллаж 2×2 из 4 обложек) и Популярные исполнители (реальные фото)."""

    chart_selected = pyqtSignal(dict)   # chart meta dict (with optional 'collage_paths')
    artist_selected = pyqtSignal(dict)  # artist meta dict (with optional 'photo_path')

    def __init__(self, cache_dir: Optional[Path] = None, parent: Optional[QWidget] = None, cloud: Optional[CloudClient] = None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self._cache_dir = cache_dir or (Path(__file__).with_name("sounds") / "covers" / "home_cache")
        self._cloud = cloud
        self._chart_cards: Dict[str, BigCubeCard] = {}
        self._artist_cards: Dict[str, BigCubeCard] = {}
        self._chart_cover_paths: Dict[str, List[str]] = {}
        self._artist_photo_paths: Dict[str, str] = {}
        self._covers_worker: Optional[HomeCoversFetchWorker] = None

        canvas = QWidget()
        canvas.setObjectName("GridCanvas")
        self._root = QVBoxLayout(canvas)
        self._root.setContentsMargins(26, 22, 26, 28)
        self._root.setSpacing(22)
        self._root.setAlignment(Qt.AlignmentFlag.AlignTop)

        self._greet_lbl = QLabel("Главное · Чарты и подборки")
        self._greet_lbl.setObjectName("PageHeading")
        self._root.addWidget(self._greet_lbl)

        # Динамический баннер объявлений из админ-панели (скрыт, если нет активных объявлений)
        self._banner_card = QFrame()
        self._banner_card.setObjectName("WaveHero")
        self._banner_card.setVisible(False)
        bl = QHBoxLayout(self._banner_card)
        bl.setContentsMargins(16, 12, 16, 12)
        bl.setSpacing(12)
        b_col = QVBoxLayout()
        b_col.setSpacing(2)
        self._banner_title = QLabel("")
        self._banner_title.setObjectName("LibRowTitle")
        self._banner_body = QLabel("")
        self._banner_body.setObjectName("MutedLabel")
        self._banner_body.setWordWrap(True)
        b_col.addWidget(self._banner_title)
        b_col.addWidget(self._banner_body)
        bl.addLayout(b_col, 1)
        b_close = QPushButton("✕")
        b_close.setFixedSize(28, 28)
        b_close.clicked.connect(lambda: self._banner_card.setVisible(False))
        bl.addWidget(b_close)
        self._root.addWidget(self._banner_card)

        sec1 = QLabel("Топ чартов и подборки")
        sec1.setObjectName("SectionHeading")
        self._root.addWidget(sec1)

        self._charts_grid = QGridLayout()
        self._charts_grid.setSpacing(14)
        self._charts_grid.setAlignment(Qt.AlignmentFlag.AlignLeft)
        for idx, meta in enumerate(HOME_CHART_CUBES):
            card = BigCubeCard(
                title=meta["title"],
                subtitle=meta["subtitle"],
                c1=meta["c1"],
                c2=meta["c2"],
                glyph=meta["glyph"],
                is_artist=False,
            )
            card.clicked.connect(lambda m=meta: self._emit_chart(m))
            self._chart_cards[meta["id"]] = card
            r, c = divmod(idx, 4)
            self._charts_grid.addWidget(card, r, c)
        self._root.addLayout(self._charts_grid)

        sec2 = QLabel("Популярные исполнители")
        sec2.setObjectName("SectionHeading")
        self._root.addWidget(sec2)

        self._artists_grid = QGridLayout()
        self._artists_grid.setSpacing(14)
        self._artists_grid.setAlignment(Qt.AlignmentFlag.AlignLeft)
        for idx, art in enumerate(POPULAR_ARTISTS):
            card = BigCubeCard(
                title=art["name"],
                subtitle=art["tag"],
                c1=art["c1"],
                c2=art["c2"],
                is_artist=True,
            )
            card.clicked.connect(lambda a=art: self._emit_artist(a))
            self._artist_cards[art["name"]] = card
            r, c = divmod(idx, 4)
            self._artists_grid.addWidget(card, r, c)
        self._root.addLayout(self._artists_grid)

        self._root.addStretch()
        self.setWidget(canvas)

        # Запускаем фоновую загрузку 4 обложек для чартов и реальных фото артистов
        self._start_covers_fetch()

    def _start_covers_fetch(self) -> None:
        self._covers_worker = HomeCoversFetchWorker(
            self._cache_dir, [a["name"] for a in POPULAR_ARTISTS], self, cloud=self._cloud
        )
        self._covers_worker.chart_covers_ready.connect(self._on_chart_covers_ready)
        self._covers_worker.artist_photo_ready.connect(self._on_artist_photo_ready)
        self._covers_worker.start()

    def _on_chart_covers_ready(self, chart_id: str, paths: List[str]) -> None:
        self._chart_cover_paths[chart_id] = paths
        card = self._chart_cards.get(chart_id)
        if card is not None:
            pm = make_collage_2x2_pixmap(paths, size=152, radius=12.0, c1=card._c1, c2=card._c2)
            card.set_pixmap(pm)

    def _on_artist_photo_ready(self, artist_name: str, photo_path: str) -> None:
        self._artist_photo_paths[artist_name] = photo_path
        card = self._artist_cards.get(artist_name)
        if card is not None:
            pm = load_rounded_tile(photo_path, size=152, radius=76.0, c1=card._c1, c2=card._c2, circle=True)
            card.set_pixmap(pm)

    def _emit_chart(self, meta: dict) -> None:
        payload = dict(meta)
        payload["collage_paths"] = self._chart_cover_paths.get(meta["id"], [])
        self.chart_selected.emit(payload)

    def _emit_artist(self, art: dict) -> None:
        payload = dict(art)
        payload["photo_path"] = self._artist_photo_paths.get(art["name"], "")
        self.artist_selected.emit(payload)

    def set_banner(self, title: str, body: str) -> None:
        self._banner_title.setText(f"📢  {title}")
        self._banner_body.setText(body)
        self._banner_card.setVisible(True)

    def set_dynamic_artists(self, artists: List[dict]) -> None:
        """Обновляет список популярных исполнителей на главном экране с VPS (без пересборки .exe)."""
        if not artists:
            return
        while self._artists_grid.count():
            it = self._artists_grid.takeAt(0)
            if it.widget():
                it.widget().setParent(None)
        self._artist_cards.clear()
        for idx, art in enumerate(artists):
            name = str(art.get("name") or "")
            if not name:
                continue
            card = BigCubeCard(
                title=name,
                subtitle=str(art.get("tag") or "Исполнитель"),
                c1=str(art.get("c1") or "#6366F1"),
                c2=str(art.get("c2") or "#1E1B4B"),
                is_artist=True,
            )
            if name in self._artist_photo_paths:
                pm = load_rounded_tile(self._artist_photo_paths[name], size=152, radius=76.0, c1=card._c1, c2=card._c2, circle=True)
                card.set_pixmap(pm)
            card.clicked.connect(lambda a=art: self._emit_artist(a))
            self._artist_cards[name] = card
            r, c = divmod(idx, 4)
            self._artists_grid.addWidget(card, r, c)
        w = max(self.viewport().width() - 52, 360)
        self._reflow(self._artists_grid, max(2, min(6, w // 190)))

    def shutdown(self) -> None:
        if self._covers_worker and self._covers_worker.isRunning():
            self._covers_worker.requestInterruption()
            self._covers_worker.terminate()
            self._covers_worker.wait(200)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        w = max(self.viewport().width() - 52, 360)
        cols = max(2, min(6, w // 190))
        self._reflow(self._charts_grid, cols)
        self._reflow(self._artists_grid, cols)

    @staticmethod
    def _reflow(grid: QGridLayout, cols: int) -> None:
        widgets = []
        while grid.count():
            it = grid.takeAt(0)
            if it.widget():
                widgets.append(it.widget())
        for idx, w in enumerate(widgets):
            r, c = divmod(idx, cols)
            grid.addWidget(w, r, c)


# =============================================================================
# Выдвижная правая панель аккаунта (~1/4 ширины окна)
# =============================================================================

class AuthGatePage(QWidget):
    """Отдельная полноэкранная страница регистрации / входа — открывается чисто одна на всё окно, без песен."""

    authenticated = pyqtSignal(dict)
    skip_requested = pyqtSignal()

    def __init__(self, cloud: CloudClient, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("GridCanvas")
        self._cloud = cloud
        self._mode = "register"

        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 24, 24, 24)
        outer.setAlignment(Qt.AlignmentFlag.AlignCenter)

        card = QFrame()
        card.setObjectName("ProfileHero")
        card.setFixedWidth(420)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(32, 30, 32, 28)
        cl.setSpacing(12)

        icon_lbl = QLabel()
        icon_lbl.setFixedSize(64, 64)
        icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_lbl.setPixmap(make_user_avatar_tile("", 64))
        cl.addWidget(icon_lbl, 0, Qt.AlignmentFlag.AlignHCenter)

        self._title_lbl = QLabel("Создайте аккаунт")
        self._title_lbl.setObjectName("PageHeading")
        self._title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cl.addWidget(self._title_lbl)

        sub = QLabel("Для онлайн-музыки, чартов, профиля и синхронизации плейлистов")
        sub.setObjectName("MutedLabel")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub.setWordWrap(True)
        cl.addWidget(sub)

        cl.addSpacing(4)

        tabs = QHBoxLayout()
        tabs.setSpacing(8)
        self._btn_reg_tab = QPushButton("Регистрация")
        self._btn_reg_tab.setCheckable(True)
        self._btn_reg_tab.setFixedHeight(34)
        self._btn_reg_tab.clicked.connect(lambda: self.set_mode("register"))
        self._btn_login_tab = QPushButton("Вход")
        self._btn_login_tab.setCheckable(True)
        self._btn_login_tab.setFixedHeight(34)
        self._btn_login_tab.clicked.connect(lambda: self.set_mode("login"))
        tabs.addWidget(self._btn_reg_tab, 1)
        tabs.addWidget(self._btn_login_tab, 1)
        cl.addLayout(tabs)

        self._user_edit = QLineEdit()
        self._user_edit.setPlaceholderText("Логин / Никнейм (латиница, цифры, _ )")
        self._user_edit.setFixedHeight(40)
        cl.addWidget(self._user_edit)

        self._email_box = QWidget()
        em_l = QHBoxLayout(self._email_box)
        em_l.setContentsMargins(0, 0, 0, 0)
        em_l.setSpacing(8)
        self._email_edit = QLineEdit()
        self._email_edit.setPlaceholderText("Почта (Email, для подтверждения)")
        self._email_edit.setFixedHeight(40)
        em_l.addWidget(self._email_edit, 1)
        self._send_code_btn = QPushButton("Код")
        self._send_code_btn.setFixedSize(92, 40)
        self._send_code_btn.setToolTip("Отправить 6-значный код подтверждения на почту")
        self._send_code_btn.clicked.connect(self._send_code)
        em_l.addWidget(self._send_code_btn)
        cl.addWidget(self._email_box)

        self._code_edit = QLineEdit()
        self._code_edit.setPlaceholderText("Код из письма (6 цифр)")
        self._code_edit.setMaxLength(6)
        self._code_edit.setFixedHeight(40)
        cl.addWidget(self._code_edit)

        self._pass_edit = QLineEdit()
        self._pass_edit.setPlaceholderText("Пароль (от 4 символов)")
        self._pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._pass_edit.setFixedHeight(40)
        self._pass_edit.returnPressed.connect(self._submit)
        cl.addWidget(self._pass_edit)

        self._err_lbl = QLabel("")
        self._err_lbl.setStyleSheet("color: #F43F5E; font-size: 12px;")
        self._err_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._err_lbl.setWordWrap(True)
        cl.addWidget(self._err_lbl)

        self._submit_btn = QPushButton("Создать аккаунт")
        self._submit_btn.setObjectName("PrimaryBtn")
        self._submit_btn.setFixedHeight(42)
        self._submit_btn.clicked.connect(self._submit)
        cl.addWidget(self._submit_btn)

        skip_btn = QPushButton("Продолжить без аккаунта (только Локалка)")
        skip_btn.setObjectName("GhostIconBtn")
        skip_btn.setFixedHeight(32)
        skip_btn.clicked.connect(self.skip_requested.emit)
        cl.addWidget(skip_btn)

        outer.addWidget(card, 0, Qt.AlignmentFlag.AlignCenter)
        self.set_mode("register")

    def set_mode(self, mode: str) -> None:
        self._mode = mode
        is_reg = (mode == "register")
        self._btn_reg_tab.setChecked(is_reg)
        self._btn_login_tab.setChecked(not is_reg)
        self._title_lbl.setText("Создайте аккаунт" if is_reg else "Вход в аккаунт")
        self._submit_btn.setText("Создать аккаунт" if is_reg else "Войти")
        self._user_edit.setPlaceholderText(
            "Логин / Никнейм (латиница, цифры, _ )" if is_reg else "Логин или Email"
        )
        self._email_box.setVisible(is_reg)
        self._code_edit.setVisible(is_reg)
        self._err_lbl.setText("")

    def prepare(self, mode: str = "register", default_nickname: str = "") -> None:
        self.set_mode(mode)
        self._pass_edit.clear()
        self._code_edit.clear()
        self._user_edit.setFocus()

    def _send_code(self) -> None:
        email = self._email_edit.text().strip()
        if not email or "@" not in email or "." not in email:
            self._err_lbl.setStyleSheet("color: #F43F5E; font-size: 12px;")
            self._err_lbl.setText("Введите корректный Email")
            return
        self._send_code_btn.setEnabled(False)
        self._err_lbl.setStyleSheet("color: #A1A1AA; font-size: 12px;")
        self._err_lbl.setText("Отправляем код на почту...")
        ok, res = self._cloud.send_email_code(email, purpose="register")
        self._send_code_btn.setEnabled(True)
        if ok:
            self._err_lbl.setStyleSheet("color: #10B981; font-size: 12px;")
            self._err_lbl.setText("Код отправлен! Проверьте почту (и папку Спам).")
            self._code_edit.setFocus()
        else:
            self._err_lbl.setStyleSheet("color: #F43F5E; font-size: 12px;")
            self._err_lbl.setText(str(res))

    def _submit(self) -> None:
        u = self._user_edit.text().strip()
        p = self._pass_edit.text()
        if not u or not p:
            self._err_lbl.setStyleSheet("color: #F43F5E; font-size: 12px;")
            self._err_lbl.setText("Введите логин и пароль")
            return
        email = self._email_edit.text().strip() if self._mode == "register" else ""
        code = self._code_edit.text().strip() if self._mode == "register" else ""
        if self._mode == "register":
            if not email or "@" not in email or "." not in email:
                self._err_lbl.setStyleSheet("color: #F43F5E; font-size: 12px;")
                self._err_lbl.setText("Укажите почту (Email) и нажмите «Код»")
                return
            if not code:
                self._err_lbl.setStyleSheet("color: #F43F5E; font-size: 12px;")
                self._err_lbl.setText("Нажмите «Код» и введите 6-значный код из письма")
                return
        self._submit_btn.setEnabled(False)
        self._err_lbl.setStyleSheet("color: #A1A1AA; font-size: 12px;")
        self._err_lbl.setText("Подключение к серверу...")
        if self._mode == "register":
            ok, res = self._cloud.register(u, p, u, email=email, code=code)
        else:
            ok, res = self._cloud.login(u, p)
        self._submit_btn.setEnabled(True)
        if ok and isinstance(res, dict):
            self._err_lbl.setText("")
            self.authenticated.emit(res)
        else:
            self._err_lbl.setStyleSheet("color: #F43F5E; font-size: 12px;")
            self._err_lbl.setText(str(res))


class UpdateCheckWorker(QThread):
    """Фоновая проверка актуальной версии на VPS при запуске приложения."""

    update_required = pyqtSignal(dict)  # meta dict from /api/version
    offline_detected = pyqtSignal()     # нет интернета / сервер недоступен

    def __init__(self, cloud: CloudClient, current_version: str = APP_VERSION, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._cloud = cloud
        self._current = current_version

    def run(self) -> None:
        ok, meta = self._cloud.check_version(timeout=5.0)
        if not ok:
            self.offline_detected.emit()
            return
        if isinstance(meta, dict):
            srv_ver = str(meta.get("version") or "").strip()
            if srv_ver and srv_ver != self._current:
                self.update_required.emit(meta)


class UpdateDownloadWorker(QThread):
    """Скачивает новый .exe с VPS с отображением прогресса."""

    progress = pyqtSignal(int, int)     # (downloaded_bytes, total_bytes)
    finished_ok = pyqtSignal(str)       # path to downloaded .exe
    failed = pyqtSignal(str)

    def __init__(self, cloud: CloudClient, dest_path: str, expected_sha256: str = "", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._cloud = cloud
        self._dest_path = dest_path
        self._expected_sha256 = (expected_sha256 or "").strip().lower()

    def run(self) -> None:
        ok, res = self._cloud.download_latest_exe(
            self._dest_path,
            progress_cb=lambda d, t: self.progress.emit(d, t),
            timeout=180.0,
        )
        if not ok:
            self.failed.emit(res)
            return
        if self._expected_sha256:
            h = hashlib.sha256()
            with open(self._dest_path, "rb") as f:
                while True:
                    chunk = f.read(65536)
                    if not chunk:
                        break
                    h.update(chunk)
            if h.hexdigest().lower() != self._expected_sha256:
                self.failed.emit("Ошибка проверки контрольной суммы SHA-256")
                return
        self.finished_ok.emit(self._dest_path)


class UpdateFullScreenPage(QWidget):
    """Полноэкранный чёрный экран автоматического обновления внутри основного окна (без плеера и музыки).
    Скачивание и установка запускаются автоматически без спроса пользователя."""

    update_ready = pyqtSignal(str)       # path to downloaded .exe
    offline_fallback = pyqtSignal()      # если пропал интернет — открыть Локалку
    exit_requested = pyqtSignal()

    def __init__(self, cloud: CloudClient, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._cloud = cloud
        self._meta: dict = {}
        self._new_ver: str = ""
        self._dl_worker: Optional[UpdateDownloadWorker] = None
        self.setStyleSheet("background-color: #09090B;")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(32, 32, 32, 32)
        outer.setAlignment(Qt.AlignmentFlag.AlignCenter)

        box = QWidget()
        box.setFixedWidth(480)
        box.setStyleSheet("background: transparent;")
        bl = QVBoxLayout(box)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(14)
        bl.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._icon_lbl = QLabel()
        self._icon_lbl.setFixedSize(64, 64)
        self._icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._icon_lbl.setPixmap(make_gradient_tile("#18181B", "#09090B", size=64, radius=16.0, icon_kind="music"))
        bl.addWidget(self._icon_lbl, 0, Qt.AlignmentFlag.AlignHCenter)

        tag = QLabel("АВТОМАТИЧЕСКОЕ ОБНОВЛЕНИЕ")
        tag.setObjectName("ProfileTag")
        tag.setAlignment(Qt.AlignmentFlag.AlignCenter)
        bl.addWidget(tag)

        self._title_lbl = QLabel("Обновление")
        self._title_lbl.setStyleSheet("font-size: 28px; font-weight: 900; color: #F4F4F5; background: transparent;")
        self._title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        bl.addWidget(self._title_lbl)

        self._ver_lbl = QLabel("")
        self._ver_lbl.setStyleSheet("font-size: 13px; color: #9CA3AF; background: transparent;")
        self._ver_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        bl.addWidget(self._ver_lbl)

        self._chg_box = QFrame()
        self._chg_box.setStyleSheet(
            "QFrame { background-color: #12131A; border: 1px solid #242736; border-radius: 12px; }"
        )
        cbl = QVBoxLayout(self._chg_box)
        cbl.setContentsMargins(16, 14, 16, 14)
        self._chg_lbl = QLabel("")
        self._chg_lbl.setStyleSheet("font-size: 13.5px; color: #E4E4E7; background: transparent;")
        self._chg_lbl.setWordWrap(True)
        self._chg_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cbl.addWidget(self._chg_lbl)
        bl.addWidget(self._chg_box)

        self._bar = QProgressBar()
        self._bar.setFixedHeight(8)
        self._bar.setRange(0, 0)
        self._bar.setTextVisible(False)
        self._bar.setStyleSheet(
            "QProgressBar { background-color: #1B1E2B; border: none; border-radius: 4px; }"
            "QProgressBar::chunk { background-color: #38BDF8; border-radius: 4px; }"
        )
        bl.addWidget(self._bar)

        self._status_lbl = QLabel("Подготовка к скачиванию...")
        self._status_lbl.setStyleSheet("font-size: 13px; color: #9CA3AF; background: transparent;")
        self._status_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._status_lbl.setWordWrap(True)
        bl.addWidget(self._status_lbl)

        # Кнопки повтора / офлайна (показываются только если произошла ошибка сети)
        self._err_btns = QWidget()
        self._err_btns.setStyleSheet("background: transparent;")
        eb = QHBoxLayout(self._err_btns)
        eb.setContentsMargins(0, 6, 0, 0)
        eb.setSpacing(10)
        eb.setAlignment(Qt.AlignmentFlag.AlignCenter)

        retry_btn = QPushButton("Повторить загрузку")
        retry_btn.setObjectName("PrimaryBtn")
        retry_btn.setFixedHeight(38)
        retry_btn.clicked.connect(self._start_download)
        eb.addWidget(retry_btn)

        offline_btn = QPushButton("Открыть Локалку (офлайн)")
        offline_btn.setFixedHeight(38)
        offline_btn.clicked.connect(self.offline_fallback.emit)
        eb.addWidget(offline_btn)

        self._err_btns.setVisible(False)
        bl.addWidget(self._err_btns)

        outer.addWidget(box, 0, Qt.AlignmentFlag.AlignCenter)

    def start_auto_update(self, meta: dict, current_version: str = APP_VERSION) -> None:
        self._meta = meta
        self._new_ver = str(meta.get("version") or "new")
        self._title_lbl.setText(f"Обновление #{self._new_ver}")
        self._ver_lbl.setText(f"Текущая версия: {current_version}  →  Новая версия: {self._new_ver}")
        self._chg_lbl.setText(str(meta.get("changelog") or f"Устанавливаем свежую версию #{self._new_ver}..."))
        self._err_btns.setVisible(False)
        self._start_download()

    def _start_download(self) -> None:
        import sys as _sys
        import tempfile as _tf

        self._err_btns.setVisible(False)
        self._bar.setRange(0, 0)
        self._status_lbl.setText(f"Скачиваем обновление #{self._new_ver}...")

        # Всегда скачиваем во временную папку %TEMP% под единым именем, чтобы рядом с Sunclo.exe не оставалось дубликатов
        dest = str(Path(_tf.gettempdir()) / "Sunclo_update.exe")

        if self._dl_worker and self._dl_worker.isRunning():
            self._dl_worker.requestInterruption()
            self._dl_worker.terminate()
        self._dl_worker = UpdateDownloadWorker(
            self._cloud, dest, expected_sha256=str(self._meta.get("sha256") or ""), parent=self
        )
        self._dl_worker.progress.connect(self._on_progress)
        self._dl_worker.finished_ok.connect(self._on_downloaded)
        self._dl_worker.failed.connect(self._on_failed)
        self._dl_worker.start()

    def _on_progress(self, done: int, total: int) -> None:
        if total > 0:
            self._bar.setRange(0, 100)
            pct = int(min(100, (done * 100) // total))
            self._bar.setValue(pct)
            self._status_lbl.setText(f"Загрузка: {done / (1024 * 1024):.1f} / {total / (1024 * 1024):.1f} МБ ({pct}%)")
        else:
            self._status_lbl.setText(f"Загрузка: {done / (1024 * 1024):.1f} МБ...")

    def _on_failed(self, err: str) -> None:
        self._bar.setRange(0, 100)
        self._bar.setValue(0)
        self._status_lbl.setText(f"Не удалось скачать обновление: {err}")
        self._err_btns.setVisible(True)

    def _on_downloaded(self, path: str) -> None:
        self._bar.setRange(0, 100)
        self._bar.setValue(100)
        self._status_lbl.setText("Обновление скачано! Устанавливаем и перезапускаем...")
        self.update_ready.emit(path)


class UpdateDialog(QDialog):
    """Отдельное обязательное окно «Обновление #<версия>» — скачивает и устанавливает новую версию .exe с VPS."""

    def __init__(self, cloud: CloudClient, meta: dict, current_version: str = APP_VERSION, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._cloud = cloud
        self._meta = meta
        self._new_ver = str(meta.get("version") or "new")
        self._dl_worker: Optional[UpdateDownloadWorker] = None
        self._downloaded_path: str = ""

        self.setWindowTitle(f"Обновление #{self._new_ver}")
        self.setModal(True)
        self.setFixedSize(440, 300)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 22)
        root.setSpacing(12)

        tag = QLabel("ОБЯЗАТЕЛЬНОЕ ОБНОВЛЕНИЕ")
        tag.setObjectName("ProfileTag")
        root.addWidget(tag)

        title = QLabel(f"Обновление #{self._new_ver}")
        title.setObjectName("PageHeading")
        root.addWidget(title)

        ver_info = QLabel(f"Ваша версия: {current_version}  →  Новая версия: {self._new_ver}")
        ver_info.setObjectName("MutedLabel")
        root.addWidget(ver_info)

        changelog_box = QFrame()
        changelog_box.setObjectName("StatMiniCard")
        cbl = QVBoxLayout(changelog_box)
        cbl.setContentsMargins(12, 10, 12, 10)
        chg_text = str(meta.get("changelog") or "Вышла новая версия приложения. Обновитесь, чтобы продолжить работу.")
        chg_lbl = QLabel(chg_text)
        chg_lbl.setWordWrap(True)
        cbl.addWidget(chg_lbl)
        root.addWidget(changelog_box, 1)

        self._status_lbl = QLabel("Для продолжения работы необходимо установить последнее обновление.")
        self._status_lbl.setObjectName("MutedLabel")
        self._status_lbl.setWordWrap(True)
        root.addWidget(self._status_lbl)

        self._bar = QProgressBar()
        self._bar.setFixedHeight(8)
        self._bar.setRange(0, 100)
        self._bar.setValue(0)
        self._bar.setTextVisible(False)
        self._bar.setVisible(False)
        root.addWidget(self._bar)

        btns = QHBoxLayout()
        btns.setSpacing(10)
        self._dl_btn = QPushButton("Скачать и установить")
        self._dl_btn.setObjectName("PrimaryBtn")
        self._dl_btn.setFixedHeight(40)
        self._dl_btn.clicked.connect(self._start_download)
        btns.addWidget(self._dl_btn, 1)

        exit_btn = QPushButton("Выход")
        exit_btn.setObjectName("DangerBtn")
        exit_btn.setFixedHeight(40)
        exit_btn.clicked.connect(self.reject)
        btns.addWidget(exit_btn)
        root.addLayout(btns)

    def _start_download(self) -> None:
        import sys as _sys
        import tempfile as _tf

        self._dl_btn.setEnabled(False)
        self._bar.setVisible(True)
        self._bar.setRange(0, 0)
        self._status_lbl.setText(f"Скачиваем обновление #{self._new_ver} с сервера...")

        # Всегда скачиваем во временную папку %TEMP% под единым именем, чтобы рядом с Sunclo.exe не оставалось дубликатов
        dest = str(Path(_tf.gettempdir()) / "Sunclo_update.exe")

        self._dl_worker = UpdateDownloadWorker(
            self._cloud, dest, expected_sha256=str(self._meta.get("sha256") or ""), parent=self
        )
        self._dl_worker.progress.connect(self._on_progress)
        self._dl_worker.finished_ok.connect(self._on_downloaded)
        self._dl_worker.failed.connect(self._on_failed)
        self._dl_worker.start()

    def _on_progress(self, done: int, total: int) -> None:
        if total > 0:
            self._bar.setRange(0, 100)
            pct = int(min(100, (done * 100) // total))
            self._bar.setValue(pct)
            self._status_lbl.setText(f"Загрузка: {done / (1024 * 1024):.1f} / {total / (1024 * 1024):.1f} МБ ({pct}%)")
        else:
            self._status_lbl.setText(f"Загрузка: {done / (1024 * 1024):.1f} МБ...")

    def _on_failed(self, err: str) -> None:
        self._dl_btn.setEnabled(True)
        self._bar.setVisible(False)
        self._status_lbl.setText(f"Ошибка загрузки: {err}")

    def _on_downloaded(self, path: str) -> None:
        self._downloaded_path = path
        self._bar.setRange(0, 100)
        self._bar.setValue(100)
        self._status_lbl.setText("Обновление скачано! Перезапускаем приложение...")
        self.accept()

    def downloaded_path(self) -> str:
        return self._downloaded_path


class CloudAuthDialog(QDialog):
    """Окно входа / регистрации аккаунта в облаке Sunclo (VPS SQLite)."""

    def __init__(
        self,
        cloud: CloudClient,
        default_nickname: str = "",
        initial_mode: str = "register",
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._cloud = cloud
        self._mode = initial_mode  # register | login
        self._result_data: Optional[dict] = None
        self.setWindowTitle("Аккаунт Sunclo Cloud")
        self.setFixedSize(390, 345)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 20)
        root.setSpacing(12)

        hdr = QLabel("Создайте аккаунт или войдите")
        hdr.setObjectName("PageHeading")
        root.addWidget(hdr)

        sub = QLabel("Аккаунт нужен для онлайн-прослушивания, статистики и синхронизации.")
        sub.setObjectName("MutedLabel")
        sub.setWordWrap(True)
        root.addWidget(sub)

        tabs = QHBoxLayout()
        tabs.setSpacing(8)
        self._btn_reg_tab = QPushButton("Регистрация")
        self._btn_reg_tab.setCheckable(True)
        self._btn_reg_tab.setFixedHeight(32)
        self._btn_reg_tab.clicked.connect(lambda: self._set_mode("register"))
        self._btn_login_tab = QPushButton("Вход")
        self._btn_login_tab.setCheckable(True)
        self._btn_login_tab.setFixedHeight(32)
        self._btn_login_tab.clicked.connect(lambda: self._set_mode("login"))
        tabs.addWidget(self._btn_reg_tab, 1)
        tabs.addWidget(self._btn_login_tab, 1)
        root.addLayout(tabs)

        self._user_edit = QLineEdit()
        self._user_edit.setPlaceholderText("Логин (латиница, цифры, _ )")
        self._user_edit.setFixedHeight(36)
        root.addWidget(self._user_edit)

        self._nick_edit = QLineEdit()
        self._nick_edit.setPlaceholderText("Никнейм в профиле (необязательно)")
        self._nick_edit.setText(default_nickname if default_nickname != "Пользователь" else "")
        self._nick_edit.setFixedHeight(36)
        root.addWidget(self._nick_edit)

        self._pass_edit = QLineEdit()
        self._pass_edit.setPlaceholderText("Пароль (от 4 символов)")
        self._pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._pass_edit.setFixedHeight(36)
        self._pass_edit.returnPressed.connect(self._submit)
        root.addWidget(self._pass_edit)

        self._err_lbl = QLabel("")
        self._err_lbl.setStyleSheet("color: #F43F5E; font-size: 12px;")
        self._err_lbl.setWordWrap(True)
        root.addWidget(self._err_lbl)

        root.addStretch()

        self._submit_btn = QPushButton("Создать аккаунт")
        self._submit_btn.setObjectName("PrimaryBtn")
        self._submit_btn.setFixedHeight(38)
        self._submit_btn.clicked.connect(self._submit)
        root.addWidget(self._submit_btn)

        self._set_mode(initial_mode)

    def _set_mode(self, mode: str) -> None:
        self._mode = mode
        self._btn_login_tab.setChecked(mode == "login")
        self._btn_reg_tab.setChecked(mode == "register")
        self._nick_edit.setVisible(mode == "register")
        self._submit_btn.setText("Войти" if mode == "login" else "Создать аккаунт")
        self._err_lbl.setText("")

    def _submit(self) -> None:
        u = self._user_edit.text().strip()
        p = self._pass_edit.text()
        if not u or not p:
            self._err_lbl.setText("Введите логин и пароль")
            return
        self._submit_btn.setEnabled(False)
        self._err_lbl.setText("Подключение к серверу...")
        if self._mode == "register":
            ok, res = self._cloud.register(u, p, self._nick_edit.text().strip() or u)
        else:
            ok, res = self._cloud.login(u, p)
        self._submit_btn.setEnabled(True)
        if ok and isinstance(res, dict):
            self._result_data = res
            self.accept()
        else:
            self._err_lbl.setText(str(res))

    def result_data(self) -> Optional[dict]:
        return self._result_data


class AccountDrawer(QFrame):
    """Правая панель аккаунта: выезжает справа налево на ~1/4 ширины окна.
    Содержит: Профиль, Настройки, Облачный аккаунт, Статистика минут (день/неделя/месяц/год),
    любимый трек с иконкой и любимый исполнитель с иконкой."""

    profile_clicked = pyqtSignal()
    settings_clicked = pyqtSignal()
    auth_clicked = pyqtSignal()
    sync_clicked = pyqtSignal()
    logout_clicked = pyqtSignal()

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("AccountDrawer")
        self._is_open = False
        self._logged_in = False
        self._username = ""
        self.hide()

        self._anim = QPropertyAnimation(self, b"geometry", self)
        self._anim.setDuration(230)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.finished.connect(self._on_anim_done)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        # Верх: чёрно-белый аватар + ник + крестик
        top = QHBoxLayout()
        top.setSpacing(10)
        self._avatar_lbl = QLabel()
        self._avatar_lbl.setFixedSize(44, 44)
        self._avatar_lbl.setPixmap(make_user_avatar_tile("", 44))
        top.addWidget(self._avatar_lbl)

        name_col = QVBoxLayout()
        name_col.setSpacing(1)
        self._nick_lbl = QLabel("Гость")
        self._nick_lbl.setObjectName("DrawerNick")
        self._sub_lbl = QLabel("Не выполнен вход")
        self._sub_lbl.setObjectName("MutedLabel")
        name_col.addWidget(self._nick_lbl)
        name_col.addWidget(self._sub_lbl)
        top.addLayout(name_col, 1)

        close_btn = QPushButton()
        close_btn.setObjectName("GhostIconBtn")
        close_btn.setFixedSize(28, 28)
        close_btn.setIcon(make_ui_icon("close", "#A1A1AA", 14))
        close_btn.clicked.connect(self.close_drawer)
        top.addWidget(close_btn)
        layout.addLayout(top)

        # Гостевой блок (виден, пока нет аккаунта)
        self._guest_box = QFrame()
        self._guest_box.setObjectName("StatMiniCard")
        gb_l = QVBoxLayout(self._guest_box)
        gb_l.setContentsMargins(14, 14, 14, 14)
        gb_l.setSpacing(10)
        g_title = QLabel("Войдите в аккаунт")
        g_title.setObjectName("LibRowTitle")
        gb_l.addWidget(g_title)
        g_desc = QLabel(
            "Без аккаунта доступно только локальное воспроизведение. "
            "Зарегистрируйтесь или войдите, чтобы слушать музыку онлайн, "
            "открыть профиль, настройки и вести статистику."
        )
        g_desc.setObjectName("MutedLabel")
        g_desc.setWordWrap(True)
        gb_l.addWidget(g_desc)
        self._auth_btn = QPushButton("Войти / Регистрация")
        self._auth_btn.setObjectName("PrimaryBtn")
        self._auth_btn.setFixedHeight(38)
        self._auth_btn.clicked.connect(self._on_auth_clicked)
        gb_l.addWidget(self._auth_btn)
        layout.addWidget(self._guest_box)

        # Контейнер авторизованного пользователя (Профиль, Настройки, Синхр., Статистика, Любимый трек/исполнитель)
        self._authed_container = QWidget()
        al = QVBoxLayout(self._authed_container)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(10)

        self._prof_btn = QPushButton("  Профиль")
        self._prof_btn.setObjectName("DrawerNavBtn")
        self._prof_btn.setIcon(make_ui_icon("user", "#FFFFFF", 16))
        self._prof_btn.setFixedHeight(38)
        self._prof_btn.clicked.connect(self._open_profile)
        al.addWidget(self._prof_btn)

        self._set_btn = QPushButton("  Настройки")
        self._set_btn.setObjectName("DrawerNavBtn")
        self._set_btn.setIcon(make_ui_icon("local", "#A1A1AA", 16))
        self._set_btn.setFixedHeight(38)
        self._set_btn.clicked.connect(self._open_settings)
        al.addWidget(self._set_btn)

        self._cloud_bar = QWidget()
        cb_l = QHBoxLayout(self._cloud_bar)
        cb_l.setContentsMargins(0, 0, 0, 0)
        cb_l.setSpacing(6)
        self._sync_btn = QPushButton("☁ Синхр.")
        self._sync_btn.setFixedHeight(32)
        self._sync_btn.clicked.connect(self.sync_clicked.emit)
        cb_l.addWidget(self._sync_btn, 1)
        self._logout_btn = QPushButton("Выйти")
        self._logout_btn.setObjectName("DangerBtn")
        self._logout_btn.setFixedHeight(32)
        self._logout_btn.clicked.connect(self.logout_clicked.emit)
        cb_l.addWidget(self._logout_btn)
        al.addWidget(self._cloud_bar)

        div = QFrame()
        div.setObjectName("VDivider")
        div.setFixedHeight(1)
        al.addWidget(div)

        # Статистика
        st_hdr = QLabel("СТАТИСТИКА ПРОСЛУШИВАНИЯ")
        st_hdr.setObjectName("NavSection")
        al.addWidget(st_hdr)

        stats_grid = QGridLayout()
        stats_grid.setSpacing(8)
        self._stat_labels: Dict[str, QLabel] = {}
        periods = [
            ("day", "За день"),
            ("week", "За неделю"),
            ("month", "За месяц"),
            ("year", "За год"),
        ]
        for idx, (key, caption) in enumerate(periods):
            box = QFrame()
            box.setObjectName("StatMiniCard")
            bl = QVBoxLayout(box)
            bl.setContentsMargins(10, 8, 10, 8)
            bl.setSpacing(2)
            val = QLabel("0 мин")
            val.setObjectName("StatVal")
            cap = QLabel(caption)
            cap.setObjectName("MutedLabel")
            bl.addWidget(val)
            bl.addWidget(cap)
            r, c = divmod(idx, 2)
            stats_grid.addWidget(box, r, c)
            self._stat_labels[key] = val
        al.addLayout(stats_grid)

        # Любимый трек
        ft_hdr = QLabel("ЛЮБИМЫЙ ТРЕК")
        ft_hdr.setObjectName("NavSection")
        al.addWidget(ft_hdr)

        ft_card = QFrame()
        ft_card.setObjectName("StatMiniCard")
        ftl = QHBoxLayout(ft_card)
        ftl.setContentsMargins(8, 8, 8, 8)
        ftl.setSpacing(10)
        self._fav_track_icon = QLabel()
        self._fav_track_icon.setFixedSize(40, 40)
        ftl.addWidget(self._fav_track_icon)
        ft_txt = QVBoxLayout()
        ft_txt.setSpacing(1)
        self._fav_track_title = QLabel("Пока нет данных")
        self._fav_track_title.setObjectName("LibRowTitle")
        self._fav_track_sub = QLabel("Послушайте пару треков")
        self._fav_track_sub.setObjectName("MutedLabel")
        ft_txt.addWidget(self._fav_track_title)
        ft_txt.addWidget(self._fav_track_sub)
        ftl.addLayout(ft_txt, 1)
        al.addWidget(ft_card)

        # Любимый исполнитель
        fa_hdr = QLabel("ЛЮБИМЫЙ ИСПОЛНИТЕЛЬ")
        fa_hdr.setObjectName("NavSection")
        al.addWidget(fa_hdr)

        fa_card = QFrame()
        fa_card.setObjectName("StatMiniCard")
        fal = QHBoxLayout(fa_card)
        fal.setContentsMargins(8, 8, 8, 8)
        fal.setSpacing(10)
        self._fav_art_icon = QLabel()
        self._fav_art_icon.setFixedSize(40, 40)
        fal.addWidget(self._fav_art_icon)
        fa_txt = QVBoxLayout()
        fa_txt.setSpacing(1)
        self._fav_art_title = QLabel("Пока нет данных")
        self._fav_art_title.setObjectName("LibRowTitle")
        self._fav_art_sub = QLabel("Топ по времени прослушивания")
        self._fav_art_sub.setObjectName("MutedLabel")
        fa_txt.addWidget(self._fav_art_title)
        fa_txt.addWidget(self._fav_art_sub)
        fal.addLayout(fa_txt, 1)
        al.addWidget(fa_card)

        self._authed_container.setVisible(False)
        layout.addWidget(self._authed_container)
        layout.addStretch()

    def set_settings_icon(self, icon: QIcon) -> None:
        self._set_btn.setIcon(icon)

    def _open_profile(self) -> None:
        self.close_drawer()
        self.profile_clicked.emit()

    def _open_settings(self) -> None:
        self.close_drawer()
        self.settings_clicked.emit()

    def _on_auth_clicked(self) -> None:
        self.close_drawer()
        self.auth_clicked.emit()

    def set_cloud_user(self, username: str) -> None:
        self._username = (username or "").strip()
        self._logged_in = bool(self._username)
        self._guest_box.setVisible(not self._logged_in)
        self._authed_container.setVisible(self._logged_in)
        if self._logged_in:
            self._sub_lbl.setText(f"☁ @{self._username}")
        else:
            self._nick_lbl.setText("Гость")
            self._sub_lbl.setText("Не выполнен вход")
            self._avatar_lbl.setPixmap(make_user_avatar_tile("", 44))

    def refresh(self, store: ProfileStatsStore) -> None:
        if not self._logged_in:
            self._nick_lbl.setText("Гость")
            self._sub_lbl.setText("Не выполнен вход")
            self._avatar_lbl.setPixmap(make_user_avatar_tile("", 44))
            return
        self._nick_lbl.setText(store.nickname)
        self._sub_lbl.setText(f"☁ @{self._username}")
        self._avatar_lbl.setPixmap(make_user_avatar_tile(store.avatar_path, 44))

        self._stat_labels["day"].setText(f"{store.minutes_for_period(1)} мин")
        self._stat_labels["week"].setText(f"{store.minutes_for_period(7)} мин")
        self._stat_labels["month"].setText(f"{store.minutes_for_period(30)} мин")
        self._stat_labels["year"].setText(f"{store.minutes_for_period(365)} мин")

        ft = store.favorite_track()
        if ft:
            self._fav_track_title.setText(
                self._fav_track_title.fontMetrics().elidedText(str(ft.get("title", "")), Qt.TextElideMode.ElideRight, 165)
            )
            self._fav_track_sub.setText(
                self._fav_track_sub.fontMetrics().elidedText(
                    str(ft.get("artist") or f"{ft.get('count', 1)} просл."), Qt.TextElideMode.ElideRight, 165
                )
            )
            self._fav_track_icon.setPixmap(
                load_rounded_tile(str(ft.get("cover_path") or ""), size=40, radius=8.0, c1="#6366F1", c2="#8B5CF6", icon_kind="music")
            )
        else:
            self._fav_track_title.setText("Пока нет данных")
            self._fav_track_sub.setText("Послушайте треки")
            self._fav_track_icon.setPixmap(make_gradient_tile("#27272A", "#18181B", size=40, radius=8.0, icon_kind="music"))

        fa = store.favorite_artist()
        if fa:
            name = str(fa.get("name", ""))
            self._fav_art_title.setText(self._fav_art_title.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, 165))
            mins = int(round(float(fa.get("seconds", 0.0)) / 60.0))
            self._fav_art_sub.setText(f"{mins} мин · {fa.get('count', 1)} треков")
            self._fav_art_icon.setPixmap(
                load_rounded_tile(str(fa.get("cover_path") or ""), size=40, radius=20.0, c1="#EC4899", c2="#8B5CF6", icon_kind="user", circle=True)
            )
        else:
            self._fav_art_title.setText("Пока нет данных")
            self._fav_art_sub.setText("Топ по прослушиваниям")
            self._fav_art_icon.setPixmap(make_gradient_tile("#27272A", "#18181B", size=40, radius=20.0, icon_kind="user", circle=True))

    def _target_width(self) -> int:
        pw = self.parentWidget().width() if self.parentWidget() else 1040
        return max(270, min(360, int(pw * 0.27)))

    def _top_bottom(self) -> Tuple[int, int]:
        ph = self.parentWidget().height() if self.parentWidget() else 700
        top = 56
        bottom = max(top + 200, ph - 84)
        return top, bottom - top

    def toggle(self, store: ProfileStatsStore) -> None:
        if self._is_open:
            self.close_drawer()
        else:
            self.open_drawer(store)

    def open_drawer(self, store: ProfileStatsStore) -> None:
        self.refresh(store)
        self._is_open = True
        pw = self.parentWidget().width() if self.parentWidget() else 1040
        dw = self._target_width()
        top, h = self._top_bottom()
        self.setGeometry(pw, top, dw, h)
        self.show()
        self.raise_()
        self._anim.stop()
        self._anim.setStartValue(QRect(pw, top, dw, h))
        self._anim.setEndValue(QRect(pw - dw, top, dw, h))
        self._anim.start()

    def close_drawer(self) -> None:
        if not self._is_open:
            return
        self._is_open = False
        pw = self.parentWidget().width() if self.parentWidget() else 1040
        dw = self._target_width()
        top, h = self._top_bottom()
        self._anim.stop()
        self._anim.setStartValue(self.geometry())
        self._anim.setEndValue(QRect(pw, top, dw, h))
        self._anim.start()

    def _on_anim_done(self) -> None:
        if not self._is_open:
            self.hide()

    def reposition(self) -> None:
        if not self._is_open:
            return
        pw = self.parentWidget().width() if self.parentWidget() else 1040
        dw = self._target_width()
        top, h = self._top_bottom()
        self.setGeometry(pw - dw, top, dw, h)
        self.raise_()


class _TrackLyricsWorker(QThread):
    loaded = pyqtSignal(int, str, str)  # req_id, lyrics_text, source_note

    def __init__(self, cloud: CloudClient, req_id: int, title: str, artist: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._cloud = cloud
        self._req_id = req_id
        self._title = title
        self._artist = artist

    def run(self) -> None:
        try:
            res = self._cloud.get_lyrics(self._title, self._artist, timeout=9.0)
            plain = str(res.get("plain") or "").strip()
            synced = str(res.get("synced") or "").strip()
            if not plain and synced:
                import re as _re
                lines = []
                for ln in synced.splitlines():
                    cleaned = _re.sub(r"\[\d+:\d+(?:\.\d+)?\]\s*", "", ln).strip()
                    if cleaned:
                        lines.append(cleaned)
                plain = "\n".join(lines)
            if plain:
                self.loaded.emit(self._req_id, plain, "ok")
            else:
                self.loaded.emit(self._req_id, "", "empty")
        except Exception:
            self.loaded.emit(self._req_id, "", "error")


class TrackInfoDrawer(QFrame):
    """Выдвижная правая страница песни (шире AccountDrawer):
    плавно выезжает справа налево, показывает большую обложку, информацию о треке и текст песни под ней."""

    karaoke_clicked = pyqtSignal()

    def __init__(self, cloud: CloudClient, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("AccountDrawer")
        self._cloud = cloud
        self._is_open = False
        self._req_id = 0
        self._current_key = ""
        self._lyrics_cache: Dict[str, str] = {}
        self._worker: Optional[_TrackLyricsWorker] = None
        self.hide()

        self._anim = QPropertyAnimation(self, b"geometry", self)
        self._anim.setDuration(250)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.finished.connect(self._on_anim_done)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Верхняя шапка с заголовком и крестиком
        hdr = QFrame()
        hdr.setStyleSheet("background: transparent; border-bottom: 1px solid rgba(255,255,255,0.06);")
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(20, 14, 16, 14)
        hl.setSpacing(10)

        tag = QLabel("СЕЙЧАС ИГРАЕТ")
        tag.setObjectName("NavSection")
        hl.addWidget(tag, 1)

        karaoke_btn = QPushButton("Караоке")
        karaoke_btn.setObjectName("DrawerNavBtn")
        karaoke_btn.setFixedHeight(30)
        karaoke_btn.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,0.06); color: #E4E4E7; border: 1px solid rgba(255,255,255,0.09); "
            "border-radius: 8px; padding: 0 12px; font-size: 12px; font-weight: 600; } "
            "QPushButton:hover { background: rgba(255,255,255,0.12); color: #FFFFFF; }"
        )
        karaoke_btn.clicked.connect(self._on_karaoke)
        hl.addWidget(karaoke_btn)

        close_btn = QPushButton()
        close_btn.setObjectName("GhostIconBtn")
        close_btn.setFixedSize(30, 30)
        close_btn.setIcon(make_ui_icon("close", "#A1A1AA", 14))
        close_btn.clicked.connect(self.close_drawer)
        hl.addWidget(close_btn)
        outer.addWidget(hdr)

        # Прокручиваемая область: большая обложка + инфо + текст песни
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setStyleSheet("background: transparent; border: none;")

        body = QWidget()
        body.setStyleSheet("background: transparent;")
        bl = QVBoxLayout(body)
        bl.setContentsMargins(24, 22, 24, 28)
        bl.setSpacing(14)

        self._cover_lbl = QLabel()
        self._cover_lbl.setFixedSize(248, 248)
        self._cover_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._cover_lbl.setPixmap(make_gradient_tile("#18181B", "#09090B", size=248, radius=18.0, icon_kind="music"))
        bl.addWidget(self._cover_lbl, 0, Qt.AlignmentFlag.AlignHCenter)

        self._title_lbl = QLabel("Ничего не играет")
        self._title_lbl.setWordWrap(True)
        self._title_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._title_lbl.setStyleSheet("font-size: 20px; font-weight: 800; color: #FFFFFF; margin-top: 4px;")
        bl.addWidget(self._title_lbl)

        self._artist_lbl = QLabel("Выберите трек")
        self._artist_lbl.setWordWrap(True)
        self._artist_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._artist_lbl.setStyleSheet("font-size: 14px; font-weight: 500; color: #A1A1AA;")
        bl.addWidget(self._artist_lbl)

        self._meta_lbl = QLabel("")
        self._meta_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._meta_lbl.setStyleSheet("font-size: 12px; color: #71717A;")
        bl.addWidget(self._meta_lbl)

        div = QFrame()
        div.setObjectName("VDivider")
        div.setFixedHeight(1)
        bl.addWidget(div)

        lyr_hdr = QLabel("ТЕКСТ ПЕСНИ")
        lyr_hdr.setObjectName("NavSection")
        bl.addWidget(lyr_hdr)

        self._lyrics_lbl = QLabel("Нажмите на обложку или название играющего трека, чтобы увидеть текст.")
        self._lyrics_lbl.setWordWrap(True)
        self._lyrics_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._lyrics_lbl.setStyleSheet(
            "font-size: 14.5px; line-height: 1.65; color: #E4E4E7; background: rgba(255,255,255,0.025); "
            "border: 1px solid rgba(255,255,255,0.06); border-radius: 14px; padding: 16px;"
        )
        bl.addWidget(self._lyrics_lbl)
        bl.addStretch(1)

        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

    @property
    def is_open(self) -> bool:
        return self._is_open

    def _on_karaoke(self) -> None:
        self.close_drawer()
        self.karaoke_clicked.emit()

    @staticmethod
    def _clean_title(title: str, artist: str) -> str:
        t = (title or "").strip()
        a = (artist or "").strip()
        if a and t.lower().startswith(a.lower()):
            rest = t[len(a):].lstrip(" -—–:")
            if rest:
                return rest
        return t or "Без названия"

    def set_track(self, title: str, artist: str, cover_path: str = "", duration: float = 0.0, source_hint: str = "") -> None:
        clean_title = self._clean_title(title, artist)
        artist_txt = (artist or "").strip() or "Неизвестный исполнитель"
        self._title_lbl.setText(clean_title)
        self._artist_lbl.setText(artist_txt)

        meta_parts: List[str] = []
        if duration and duration > 0:
            m, s = divmod(int(duration), 60)
            meta_parts.append(f"{m}:{s:02d}")
        if source_hint:
            meta_parts.append(source_hint)
        self._meta_lbl.setText(" · ".join(meta_parts))
        self._meta_lbl.setVisible(bool(meta_parts))

        if cover_path and Path(cover_path).exists():
            self._cover_lbl.setPixmap(
                load_rounded_tile(cover_path, size=248, radius=18.0, c1="#27272A", c2="#09090B", icon_kind="music")
            )
        else:
            self._cover_lbl.setPixmap(make_gradient_tile("#27272A", "#09090B", size=248, radius=18.0, icon_kind="music"))

        key = f"{clean_title.lower()}||{artist_txt.lower()}"
        if key == self._current_key and key in self._lyrics_cache:
            return
        self._current_key = key

        if key in self._lyrics_cache:
            cached = self._lyrics_cache[key]
            self._lyrics_lbl.setText(cached if cached else "Текст для этого трека пока не найден.")
            return

        self._lyrics_lbl.setText("Ищем текст песни...")
        self._req_id += 1
        req_id = self._req_id
        w = _TrackLyricsWorker(self._cloud, req_id, clean_title, "" if artist_txt == "Неизвестный исполнитель" else artist_txt, parent=self)
        w.loaded.connect(self._on_lyrics_loaded)
        self._worker = w
        w.start()

    def _on_lyrics_loaded(self, req_id: int, text: str, status: str) -> None:
        if req_id != self._req_id:
            return
        if text:
            self._lyrics_cache[self._current_key] = text
            self._lyrics_lbl.setText(text)
        else:
            self._lyrics_cache[self._current_key] = ""
            self._lyrics_lbl.setText("Текст для этого трека пока не найден.")

    def _target_width(self) -> int:
        pw = self.parentWidget().width() if self.parentWidget() else 1120
        return max(420, min(540, int(pw * 0.42)))

    def _top_bottom(self) -> Tuple[int, int]:
        ph = self.parentWidget().height() if self.parentWidget() else 720
        top = 56
        bottom = max(top + 240, ph - 104)
        return top, bottom - top

    def open_drawer(self) -> None:
        self._is_open = True
        pw = self.parentWidget().width() if self.parentWidget() else 1120
        dw = self._target_width()
        top, h = self._top_bottom()
        self.setGeometry(pw, top, dw, h)
        self.show()
        self.raise_()
        self._anim.stop()
        self._anim.setStartValue(QRect(pw, top, dw, h))
        self._anim.setEndValue(QRect(pw - dw, top, dw, h))
        self._anim.start()

    def close_drawer(self) -> None:
        if not self._is_open:
            return
        self._is_open = False
        pw = self.parentWidget().width() if self.parentWidget() else 1120
        dw = self._target_width()
        top, h = self._top_bottom()
        self._anim.stop()
        self._anim.setStartValue(self.geometry())
        self._anim.setEndValue(QRect(pw, top, dw, h))
        self._anim.start()

    def toggle_open(self) -> None:
        if self._is_open:
            self.close_drawer()
        else:
            self.open_drawer()

    def _on_anim_done(self) -> None:
        if not self._is_open:
            self.hide()

    def reposition(self) -> None:
        if not self._is_open:
            return
        pw = self.parentWidget().width() if self.parentWidget() else 1120
        dw = self._target_width()
        top, h = self._top_bottom()
        self.setGeometry(pw - dw, top, dw, h)
        self.raise_()


# =============================================================================
# Полноэкранная страница «Профиль»
# =============================================================================

class ProfileImagesWorker(QThread):
    """Фоновая загрузка реальных фото исполнителей и обложек треков для страницы Профиля."""

    artist_ready = pyqtSignal(str, str)  # (artist_name, local_path)
    track_ready = pyqtSignal(int, str)   # (track_idx, local_path)

    def __init__(
        self,
        cache_dir: Path,
        artists: List[Tuple[str, str]],           # [(name, fallback_url)]
        tracks: List[Tuple[int, str, str, str]],  # [(idx, title, artist, cover_url)]
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._cache_dir = cache_dir
        self._artists = list(artists)
        self._tracks = list(tracks)

    def _download(self, url: str, target: Path) -> str:
        if target.is_file() and target.stat().st_size > 500:
            return str(target)
        if not url:
            return ""
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
            with urllib.request.urlopen(req, timeout=7) as resp:
                data = resp.read()
            if data and len(data) > 400:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                return str(target)
        except Exception:
            pass
        return ""

    def _lookup_track_cover_url(self, title: str, artist: str) -> str:
        q = f"{artist} {title}".strip()
        if not q:
            return ""
        try:
            qs = urllib.parse.urlencode({"q": q, "limit": 3})
            req = urllib.request.Request(f"https://api.deezer.com/search?{qs}", headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=6) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            for it in data.get("data") or []:
                alb = it.get("album") or {}
                u = str(alb.get("cover_medium") or alb.get("cover_big") or alb.get("cover") or "")
                if u:
                    return u
        except Exception:
            pass
        try:
            qs = urllib.parse.urlencode({"term": q, "media": "music", "entity": "song", "limit": 1})
            req = urllib.request.Request(f"https://itunes.apple.com/search?{qs}", headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=6) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            items = data.get("results") or []
            if items:
                return re.sub(r"\d+x\d+bb", "300x300bb", str(items[0].get("artworkUrl100") or ""))
        except Exception:
            pass
        return ""

    def run(self) -> None:
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        cloud = CloudClient()

        for name, fb_url in self._artists:
            if self.isInterruptionRequested():
                return
            h = hashlib.md5(name.lower().encode("utf-8")).hexdigest()[:10]
            target = self._cache_dir / f"prof_art_{h}.jpg"
            if target.is_file() and target.stat().st_size > 500:
                self.artist_ready.emit(name, str(target))
                continue
            url = ""
            try:
                url = cloud.get_artist_photo(name, timeout=4.0)
            except Exception:
                url = ""
            if not url:
                url = fb_url
            if not url:
                try:
                    qs = urllib.parse.urlencode({"q": name, "limit": 5})
                    req = urllib.request.Request(f"https://api.deezer.com/search/artist?{qs}", headers={"User-Agent": "Mozilla/5.0"})
                    with urllib.request.urlopen(req, timeout=6) as resp:
                        data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                    items = data.get("data") or []
                    chosen = next((it for it in items if str(it.get("name") or "").strip().lower() == name.lower()), items[0] if items else None)
                    if chosen:
                        url = str(chosen.get("picture_big") or chosen.get("picture_medium") or chosen.get("picture") or "")
                except Exception:
                    pass
            p = self._download(url, target)
            if p and not self.isInterruptionRequested():
                self.artist_ready.emit(name, p)

        for idx, title, artist, cover_url in self._tracks:
            if self.isInterruptionRequested():
                return
            h = hashlib.md5(f"{artist.lower()}|{title.lower()}".encode("utf-8")).hexdigest()[:10]
            target = self._cache_dir / f"prof_trk_{h}.jpg"
            if target.is_file() and target.stat().st_size > 500:
                self.track_ready.emit(idx, str(target))
                continue
            url = cover_url or self._lookup_track_cover_url(title, artist)
            p = self._download(url, target)
            if p and not self.isInterruptionRequested():
                self.track_ready.emit(idx, p)


class ProfilePage(QScrollArea):
    """Полноэкранный профиль: Аватар, ПРОФИЛЬ, никнейм, кол-во плейлистов, подписки,
    Топ исполнителей этого месяца (до 7 в ряд гориз.), Топ треков (до 5 верт.), Открытые плейлисты."""

    edit_nickname_requested = pyqtSignal()
    edit_avatar_requested = pyqtSignal()
    playlist_clicked = pyqtSignal(str)
    artist_clicked = pyqtSignal(str)
    track_clicked = pyqtSignal(dict)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)

        canvas = QWidget()
        canvas.setObjectName("GridCanvas")
        self._root = QVBoxLayout(canvas)
        self._root.setContentsMargins(28, 22, 28, 30)
        self._root.setSpacing(22)
        self._root.setAlignment(Qt.AlignmentFlag.AlignTop)

        # --- HERO ШАПКА ПРОФИЛЯ ---
        hero = QFrame()
        hero.setObjectName("ProfileHero")
        hl = QHBoxLayout(hero)
        hl.setContentsMargins(24, 22, 24, 22)
        hl.setSpacing(22)

        self._avatar_btn = QPushButton()
        self._avatar_btn.setFixedSize(132, 132)
        self._avatar_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._avatar_btn.setStyleSheet("background: transparent; border: none;")
        self._avatar_btn.setToolTip("Нажмите, чтобы сменить фото профиля")
        self._avatar_btn.clicked.connect(self.edit_avatar_requested.emit)
        hl.addWidget(self._avatar_btn)

        info_col = QVBoxLayout()
        info_col.setSpacing(6)
        tag = QLabel("ПРОФИЛЬ")
        tag.setObjectName("ProfileTag")
        info_col.addWidget(tag)

        nick_row = QHBoxLayout()
        nick_row.setSpacing(10)
        self._nick_lbl = QLabel("Пользователь")
        self._nick_lbl.setObjectName("ProfileName")
        nick_row.addWidget(self._nick_lbl)

        edit_nick_btn = QPushButton("Изменить")
        edit_nick_btn.setFixedHeight(28)
        edit_nick_btn.clicked.connect(self.edit_nickname_requested.emit)
        nick_row.addWidget(edit_nick_btn)
        nick_row.addStretch()
        info_col.addLayout(nick_row)

        self._meta_lbl = QLabel("0 открытых плейлистов · 0 подписок на исполнителей")
        self._meta_lbl.setObjectName("HeroSub")
        info_col.addWidget(self._meta_lbl)

        self._subs_row_lbl = QLabel("")
        self._subs_row_lbl.setObjectName("MutedLabel")
        self._subs_row_lbl.setWordWrap(True)
        info_col.addWidget(self._subs_row_lbl)

        hl.addLayout(info_col, 1)
        self._root.addWidget(hero)

        # --- ТОП ИСПОЛНИТЕЛЕЙ ЭТОГО МЕСЯЦА (до 7 в ряд горизонтально) ---
        a_hdr = QVBoxLayout()
        a_hdr.setSpacing(2)
        t1 = QLabel("Топ исполнителей этого месяца")
        t1.setObjectName("SectionHeading")
        s1 = QLabel("Видны только тебе")
        s1.setObjectName("MutedLabel")
        a_hdr.addWidget(t1)
        a_hdr.addWidget(s1)
        self._root.addLayout(a_hdr)

        a_scroll = QScrollArea()
        a_scroll.setWidgetResizable(True)
        a_scroll.setFrameShape(QFrame.Shape.NoFrame)
        a_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        a_scroll.setFixedHeight(178)
        a_inner = QWidget()
        a_inner.setObjectName("GridCanvas")
        self._top_artists_row = QHBoxLayout(a_inner)
        self._top_artists_row.setContentsMargins(0, 2, 0, 2)
        self._top_artists_row.setSpacing(12)
        self._top_artists_row.setAlignment(Qt.AlignmentFlag.AlignLeft)
        a_scroll.setWidget(a_inner)
        self._root.addWidget(a_scroll)

        # --- ТОП ТРЕКОВ ЭТОГО МЕСЯЦА (до 5 вертикально) ---
        tr_hdr = QVBoxLayout()
        tr_hdr.setSpacing(2)
        t2 = QLabel("Топ треков этого месяца")
        t2.setObjectName("SectionHeading")
        s2 = QLabel("Видны только тебе")
        s2.setObjectName("MutedLabel")
        tr_hdr.addWidget(t2)
        tr_hdr.addWidget(s2)
        self._root.addLayout(tr_hdr)

        self._top_tracks_col = QVBoxLayout()
        self._top_tracks_col.setSpacing(6)
        self._root.addLayout(self._top_tracks_col)

        # --- ОТКРЫТЫЕ ПЛЕЙЛИСТЫ ---
        p_hdr = QLabel("Открытые плейлисты")
        p_hdr.setObjectName("SectionHeading")
        self._root.addWidget(p_hdr)

        p_scroll = QScrollArea()
        p_scroll.setWidgetResizable(True)
        p_scroll.setFrameShape(QFrame.Shape.NoFrame)
        p_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        p_scroll.setFixedHeight(242)
        p_inner = QWidget()
        p_inner.setObjectName("GridCanvas")
        self._playlists_row = QHBoxLayout(p_inner)
        self._playlists_row.setContentsMargins(0, 2, 0, 2)
        self._playlists_row.setSpacing(14)
        self._playlists_row.setAlignment(Qt.AlignmentFlag.AlignLeft)
        p_scroll.setWidget(p_inner)
        self._root.addWidget(p_scroll)

        self._root.addStretch()
        self.setWidget(canvas)

    @staticmethod
    def _clear_layout(lay) -> None:
        while lay.count():
            it = lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)

    def refresh(
        self,
        store: ProfileStatsStore,
        playlists: List[Tuple[str, int, str]],
    ) -> None:
        av = make_user_avatar_tile(store.avatar_path, size=132)
        self._avatar_btn.setIcon(QIcon(av))
        self._avatar_btn.setIconSize(QSize(132, 132))
        self._nick_lbl.setText(store.nickname)
        self._meta_lbl.setText(
            f"Открытых плейлистов: {len(playlists)}  ·  Подписок на исполнителей: {len(store.subscribed_artists)}"
        )
        if store.subscribed_artists:
            self._subs_row_lbl.setText("Подписки: " + ", ".join(store.subscribed_artists[:12]))
        else:
            self._subs_row_lbl.setText("Откройте любого исполнителя на Главной, чтобы подписаться")

        self._artist_pic_labels: Dict[str, Tuple[QLabel, str, str]] = {}
        self._track_cov_labels: Dict[int, QLabel] = {}
        self._img_worker: Optional[ProfileImagesWorker] = None
        if getattr(sys, "frozen", False):
            if sys.platform == "win32":
                self._profile_cache_dir = Path(os.environ.get("APPDATA", str(Path.home()))) / "Sunclo" / "profile_cache"
            else:
                self._profile_cache_dir = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))) / "Sunclo" / "profile_cache"
        else:
            self._profile_cache_dir = Path(__file__).with_name("sounds") / "covers" / "profile_cache"

        # 1. Топ исполнителей этого месяца (до 7 в ряд горизонтально)
        self._clear_layout(self._top_artists_row)
        top_artists = store.top_artists_this_month(limit=7)
        artist_jobs: List[Tuple[str, str]] = []
        if not top_artists:
            empty_a = QLabel("Послушайте треки в этом месяце — здесь появятся ваши топ-7 исполнителей.")
            empty_a.setObjectName("MutedLabel")
            self._top_artists_row.addWidget(empty_a)
        else:
            colors = [
                ("#6366F1", "#8B5CF6"), ("#EC4899", "#F43F5E"), ("#10B981", "#0EA5E9"),
                ("#F59E0B", "#EA580C"), ("#8B5CF6", "#3B82F6"), ("#14B8A6", "#6366F1"), ("#EF4444", "#DB2777"),
            ]
            for idx, art in enumerate(top_artists):
                c1, c2 = colors[idx % len(colors)]
                name = str(art.get("name", "Исполнитель"))
                card = QFrame()
                card.setObjectName("ProfileArtistCard")
                card.setFixedSize(128, 166)
                card.setCursor(Qt.CursorShape.PointingHandCursor)
                cl = QVBoxLayout(card)
                cl.setContentsMargins(10, 10, 10, 10)
                cl.setSpacing(6)
                pic = QLabel()
                pic.setFixedSize(96, 96)
                pic.setAlignment(Qt.AlignmentFlag.AlignCenter)
                h = hashlib.md5(name.lower().encode("utf-8")).hexdigest()[:10]
                cached_art = self._profile_cache_dir / f"prof_art_{h}.jpg"
                init_path = str(cached_art) if cached_art.is_file() else str(art.get("cover_path") or "")
                pm = load_rounded_tile(init_path, size=96, radius=48.0, c1=c1, c2=c2, icon_kind="user", circle=True)
                pic.setPixmap(pm)
                self._artist_pic_labels[name] = (pic, c1, c2)
                if not cached_art.is_file():
                    artist_jobs.append((name, str(art.get("cover_url") or "")))
                cl.addWidget(pic, 0, Qt.AlignmentFlag.AlignHCenter)
                nl = QLabel(name)
                nl.setObjectName("LibRowTitle")
                nl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                nl.setText(nl.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, 108))
                cl.addWidget(nl)
                sl = QLabel("Исполнитель")
                sl.setObjectName("MutedLabel")
                sl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                cl.addWidget(sl)
                card.mousePressEvent = lambda _e, n=name: self.artist_clicked.emit(n)
                self._top_artists_row.addWidget(card)

        # 2. Топ треков этого месяца (до 5 вертикально)
        self._clear_layout(self._top_tracks_col)
        top_tracks = store.top_tracks_this_month(limit=5)
        track_jobs: List[Tuple[int, str, str, str]] = []
        if not top_tracks:
            empty_t = QLabel("Здесь появится ваш топ-5 треков этого месяца.")
            empty_t.setObjectName("MutedLabel")
            self._top_tracks_col.addWidget(empty_t)
        else:
            for idx, tr in enumerate(top_tracks, 1):
                row = QFrame()
                row.setObjectName("ProfileTrackRow")
                row.setFixedHeight(58)
                row.setCursor(Qt.CursorShape.PointingHandCursor)
                rl = QHBoxLayout(row)
                rl.setContentsMargins(12, 6, 14, 6)
                rl.setSpacing(12)

                num = QLabel(str(idx))
                num.setObjectName("MutedLabel")
                num.setFixedWidth(20)
                num.setAlignment(Qt.AlignmentFlag.AlignCenter)
                rl.addWidget(num)

                t_title = str(tr.get("title", "Трек"))
                t_artist = str(tr.get("artist") or "")
                th = hashlib.md5(f"{t_artist.lower()}|{t_title.lower()}".encode("utf-8")).hexdigest()[:10]
                cached_trk = self._profile_cache_dir / f"prof_trk_{th}.jpg"
                raw_cp = str(tr.get("cover_path") or "")
                init_cov = str(cached_trk) if cached_trk.is_file() else (raw_cp if (raw_cp and Path(raw_cp).is_file()) else "")

                cov = QLabel()
                cov.setFixedSize(42, 42)
                cov.setPixmap(
                    load_rounded_tile(init_cov, size=42, radius=6.0, c1="#6366F1", c2="#1E1B4B", icon_kind="music")
                )
                self._track_cov_labels[idx] = cov
                if not init_cov:
                    track_jobs.append((idx, t_title, t_artist, str(tr.get("cover_url") or "")))
                rl.addWidget(cov)

                tcol = QVBoxLayout()
                tcol.setSpacing(1)
                tl = QLabel(t_title)
                tl.setObjectName("LibRowTitle")
                al = QLabel(t_artist or "Неизвестный исполнитель")
                al.setObjectName("MutedLabel")
                tcol.addWidget(tl)
                tcol.addWidget(al)
                rl.addLayout(tcol, 1)

                cnt = int(tr.get("count", 1))
                mins = int(round(float(tr.get("seconds", 0.0)) / 60.0))
                stat = QLabel(f"{cnt} просл." + (f" · {mins} мин" if mins > 0 else ""))
                stat.setObjectName("MutedLabel")
                rl.addWidget(stat)

                row.mousePressEvent = lambda _e, data=tr: self.track_clicked.emit(data)
                self._top_tracks_col.addWidget(row)

        if artist_jobs or track_jobs:
            prev_w = getattr(self, "_img_worker", None)
            if prev_w and prev_w.isRunning():
                prev_w.requestInterruption()
                prev_w.terminate()
                prev_w.wait(150)
            self._img_worker = ProfileImagesWorker(self._profile_cache_dir, artist_jobs, track_jobs, self)
            self._img_worker.artist_ready.connect(self._on_profile_artist_img)
            self._img_worker.track_ready.connect(self._on_profile_track_img)
            self._img_worker.start()

        # 3. Открытые плейлисты
        self._clear_layout(self._playlists_row)
        pl_colors = [("#8B5CF6", "#3B82F6"), ("#F59E0B", "#EF4444"), ("#EC4899", "#8B5CF6"), ("#10B981", "#0EA5E9")]
        for idx, (pl_name, count, cover) in enumerate(playlists):
            c1, c2 = pl_colors[idx % len(pl_colors)]
            card = BigCubeCard(
                title=pl_name,
                subtitle=f"Автор: {store.nickname} · {count} треков",
                c1=c1,
                c2=c2,
                cover_path=cover,
                is_artist=False,
            )
            card.clicked.connect(lambda name=pl_name: self.playlist_clicked.emit(name))
            self._playlists_row.addWidget(card)

    def _on_profile_artist_img(self, name: str, path: str) -> None:
        item = self._artist_pic_labels.get(name)
        if item and path and Path(path).is_file():
            pic, c1, c2 = item
            try:
                pic.setPixmap(load_rounded_tile(path, size=96, radius=48.0, c1=c1, c2=c2, icon_kind="user", circle=True))
            except RuntimeError:
                pass

    def _on_profile_track_img(self, idx: int, path: str) -> None:
        cov = self._track_cov_labels.get(idx)
        if cov and path and Path(path).is_file():
            try:
                cov.setPixmap(load_rounded_tile(path, size=42, radius=6.0, c1="#6366F1", c2="#1E1B4B", icon_kind="music"))
            except RuntimeError:
                pass


class CreatePlaylistPage(QWidget):
    """Встроенная страница создания нового плейлиста + импорт по ссылке (Spotify, YouTube, Яндекс Музыка, VK)."""

    created = pyqtSignal(str)
    import_requested = pyqtSignal(str, str, bool)  # (playlist_name_override, url_or_text, download_immediately)
    cancelled = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 22, 28, 28)
        root.setSpacing(16)

        # Кнопка назад
        top = QHBoxLayout()
        back_btn = QPushButton("  Назад")
        back_btn.setIcon(make_ui_icon("back", "#E4E4E7", 15))
        back_btn.setFixedHeight(32)
        back_btn.clicked.connect(self.cancelled.emit)
        top.addWidget(back_btn)
        top.addStretch()
        root.addLayout(top)

        # Карточка 1: Создать пустой плейлист
        card = QFrame()
        card.setObjectName("ProfileHero")
        card.setMaximumWidth(720)
        cl = QHBoxLayout(card)
        cl.setContentsMargins(24, 22, 24, 22)
        cl.setSpacing(22)

        self._preview = QLabel()
        self._preview.setFixedSize(136, 136)
        self._preview.setPixmap(make_gradient_tile("#27272A", "#18181B", size=136, radius=14.0, icon_kind="music"))
        cl.addWidget(self._preview, 0, Qt.AlignmentFlag.AlignTop)

        form = QVBoxLayout()
        form.setSpacing(10)

        tag = QLabel("НОВЫЙ ПЛЕЙЛИСТ")
        tag.setObjectName("ProfileTag")
        form.addWidget(tag)

        title = QLabel("Создать плейлист")
        title.setObjectName("PageHeading")
        form.addWidget(title)

        self._name_edit = QLineEdit()
        self._name_edit.setPlaceholderText("Например: Для катки, Ночной чилл, Топ-2026...")
        self._name_edit.setFixedHeight(38)
        self._name_edit.returnPressed.connect(self._submit)
        form.addWidget(self._name_edit)

        self._err_lbl = QLabel("")
        self._err_lbl.setStyleSheet("color: #F43F5E; font-size: 12px;")
        form.addWidget(self._err_lbl)

        btns = QHBoxLayout()
        btns.setSpacing(10)
        create_btn = QPushButton("Создать плейлист")
        create_btn.setObjectName("PrimaryBtn")
        create_btn.setFixedHeight(36)
        create_btn.setMinimumWidth(155)
        create_btn.clicked.connect(self._submit)
        btns.addWidget(create_btn)

        cancel_btn = QPushButton("Отмена")
        cancel_btn.setFixedHeight(36)
        cancel_btn.clicked.connect(self.cancelled.emit)
        btns.addWidget(cancel_btn)
        btns.addStretch()
        form.addLayout(btns)

        cl.addLayout(form, 1)
        root.addWidget(card)

        # Карточка 2: Импорт плейлиста по ссылке (Spotify, YouTube, Яндекс Музыка, VK)
        imp_card = QFrame()
        imp_card.setObjectName("ProfileHero")
        imp_card.setMaximumWidth(720)
        il = QVBoxLayout(imp_card)
        il.setContentsMargins(24, 20, 24, 20)
        il.setSpacing(10)

        imp_tag = QLabel("ИМПОРТ ПО ССЫЛКЕ")
        imp_tag.setObjectName("ProfileTag")
        il.addWidget(imp_tag)

        imp_title = QLabel("Импортировать из Spotify, YouTube, Яндекс Музыки или VK")
        imp_title.setObjectName("LibRowTitle")
        il.addWidget(imp_title)

        imp_hint = QLabel(
            "Вставьте ссылку на открытый плейлист (или несколько треков «Исполнитель - Название» через запятую/перенос). "
            "Треки автоматически найдутся и добавятся в новый плейлист."
        )
        imp_hint.setObjectName("MutedLabel")
        imp_hint.setWordWrap(True)
        il.addWidget(imp_hint)

        imp_row = QHBoxLayout()
        imp_row.setSpacing(10)
        self._import_edit = QLineEdit()
        self._import_edit.setPlaceholderText("https://open.spotify.com/playlist/... или YouTube / Яндекс / VK")
        self._import_edit.setFixedHeight(38)
        self._import_edit.returnPressed.connect(self._submit_import)
        imp_row.addWidget(self._import_edit, 1)

        self._import_btn = QPushButton("Импортировать")
        self._import_btn.setObjectName("PrimaryBtn")
        self._import_btn.setFixedHeight(38)
        self._import_btn.setMinimumWidth(140)
        self._import_btn.clicked.connect(self._submit_import)
        imp_row.addWidget(self._import_btn)
        il.addLayout(imp_row)

        self._dl_now_chk = QCheckBox("Сразу скачивать песни на ПК (если выключить — треки добавятся сразу и будут играть через интернет)")
        self._dl_now_chk.setChecked(True)
        il.addWidget(self._dl_now_chk)

        self._imp_status = QLabel("")
        self._imp_status.setObjectName("MutedLabel")
        self._imp_status.setWordWrap(True)
        il.addWidget(self._imp_status)

        self._imp_bar = QProgressBar()
        self._imp_bar.setFixedHeight(6)
        self._imp_bar.setTextVisible(False)
        self._imp_bar.setVisible(False)
        il.addWidget(self._imp_bar)

        root.addWidget(imp_card)
        root.addStretch()

    def reset_and_focus(self, suggested_number: int = 1) -> None:
        self._err_lbl.setText("")
        self._imp_status.setText("")
        self._imp_bar.setVisible(False)
        self._import_btn.setEnabled(True)
        self._import_edit.clear()
        self._name_edit.setText(f"Мой плейлист #{suggested_number}")
        self._name_edit.setFocus()
        self._name_edit.selectAll()

    def set_import_progress(self, status_text: str, current: int = 0, total: int = 0, busy: bool = True) -> None:
        self._import_btn.setEnabled(not busy)
        self._imp_status.setText(status_text)
        self._imp_bar.setVisible(busy)
        if total > 0:
            self._imp_bar.setRange(0, total)
            self._imp_bar.setValue(min(total, current))
        else:
            self._imp_bar.setRange(0, 0)

    def show_error(self, msg: str) -> None:
        self._err_lbl.setText(msg)

    def _submit(self) -> None:
        name = self._name_edit.text().strip()
        if not name:
            self._err_lbl.setText("Введите название плейлиста")
            return
        self.created.emit(name)

    def _submit_import(self) -> None:
        raw = self._import_edit.text().strip()
        if not raw:
            self._imp_status.setText("Вставьте ссылку на плейлист или список треков")
            return
        self.import_requested.emit(self._name_edit.text().strip(), raw, self._dl_now_chk.isChecked())


# =============================================================================
# Страница «История прослушивания»
# =============================================================================

class HistoryPage(QScrollArea):
    """История прослушивания с возможностью сразу включить трек."""

    track_clicked = pyqtSignal(dict)
    clear_requested = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)

        canvas = QWidget()
        canvas.setObjectName("GridCanvas")
        self._root = QVBoxLayout(canvas)
        self._root.setContentsMargins(26, 20, 26, 26)
        self._root.setSpacing(14)
        self._root.setAlignment(Qt.AlignmentFlag.AlignTop)

        hdr = QHBoxLayout()
        title = QLabel("История прослушивания")
        title.setObjectName("PageHeading")
        hdr.addWidget(title)
        hdr.addStretch()
        clr = QPushButton("Очистить")
        clr.setFixedHeight(32)
        clr.clicked.connect(self.clear_requested.emit)
        hdr.addWidget(clr)
        self._root.addLayout(hdr)

        self._list_col = QVBoxLayout()
        self._list_col.setSpacing(6)
        self._root.addLayout(self._list_col)
        self._root.addStretch()
        self.setWidget(canvas)

    def refresh(self, history: List[dict]) -> None:
        while self._list_col.count():
            it = self._list_col.takeAt(0)
            if it.widget():
                it.widget().setParent(None)

        if not history:
            lbl = QLabel("История пока пуста — включите любую песню.")
            lbl.setObjectName("MutedLabel")
            self._list_col.addWidget(lbl)
            return

        for entry in history[:80]:
            row = QFrame()
            row.setObjectName("ProfileTrackRow")
            row.setFixedHeight(56)
            row.setCursor(Qt.CursorShape.PointingHandCursor)
            rl = QHBoxLayout(row)
            rl.setContentsMargins(12, 6, 14, 6)
            rl.setSpacing(12)

            cov = QLabel()
            cov.setFixedSize(40, 40)
            cov.setPixmap(
                load_rounded_tile(str(entry.get("cover_path") or ""), size=40, radius=6.0, c1="#6366F1", c2="#1E1B4B", icon_kind="music")
            )
            rl.addWidget(cov)

            tc = QVBoxLayout()
            tc.setSpacing(1)
            tl = QLabel(str(entry.get("title", "Трек")))
            tl.setObjectName("LibRowTitle")
            al = QLabel(str(entry.get("artist") or "Трек"))
            al.setObjectName("MutedLabel")
            tc.addWidget(tl)
            tc.addWidget(al)
            rl.addLayout(tc, 1)

            ts = float(entry.get("ts", 0.0))
            tstr = datetime.fromtimestamp(ts).strftime("%d.%m %H:%M") if ts else ""
            t_lbl = QLabel(tstr)
            t_lbl.setObjectName("MutedLabel")
            rl.addWidget(t_lbl)

            row.mousePressEvent = lambda _e, d=entry: self.track_clicked.emit(d)
            self._list_col.addWidget(row)


# =============================================================================
# Страница «Друзья и общие плейлисты» + «Общий плейлист»
# =============================================================================

class FriendsPage(QScrollArea):
    """Управление друзьями, заявками и общими плейлистами."""

    open_shared_playlist = pyqtSignal(str)     # pid
    shared_playlists_changed = pyqtSignal()    # обновить сайдбар

    def __init__(self, cloud: CloudClient, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._cloud = cloud
        self._friends: List[dict] = []
        self._shared_playlists: List[dict] = []
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)

        canvas = QWidget()
        canvas.setObjectName("GridCanvas")
        self._root = QVBoxLayout(canvas)
        self._root.setContentsMargins(26, 22, 26, 28)
        self._root.setSpacing(18)
        self._root.setAlignment(Qt.AlignmentFlag.AlignTop)

        hdr = QHBoxLayout()
        title = QLabel("Друзья и общие плейлисты")
        title.setObjectName("PageHeading")
        hdr.addWidget(title)
        hdr.addStretch()
        ref_btn = QPushButton("Обновить")
        ref_btn.setFixedHeight(34)
        ref_btn.clicked.connect(self.refresh_data)
        hdr.addWidget(ref_btn)
        self._root.addLayout(hdr)

        # Добавить друга по логину/почте
        add_card = QFrame()
        add_card.setObjectName("PanelCard")
        al = QHBoxLayout(add_card)
        al.setContentsMargins(16, 12, 16, 12)
        al.setSpacing(10)
        self._add_edit = QLineEdit()
        self._add_edit.setPlaceholderText("Введите логин или Email друга...")
        self._add_edit.setFixedHeight(36)
        self._add_edit.returnPressed.connect(self._send_request)
        al.addWidget(self._add_edit, 1)
        self._add_btn = QPushButton("  Добавить в друзья")
        self._add_btn.setObjectName("PrimaryBtn")
        self._add_btn.setIcon(make_ui_icon("users", "#FFFFFF", 15))
        self._add_btn.setFixedHeight(36)
        self._add_btn.clicked.connect(self._send_request)
        al.addWidget(self._add_btn)
        self._root.addWidget(add_card)

        self._msg_lbl = QLabel("")
        self._msg_lbl.setObjectName("MutedLabel")
        self._root.addWidget(self._msg_lbl)

        # Входящие заявки
        self._inc_hdr = QLabel("Входящие заявки в друзья")
        self._inc_hdr.setObjectName("SectionHeading")
        self._inc_hdr.setVisible(False)
        self._root.addWidget(self._inc_hdr)
        self._inc_box = QVBoxLayout()
        self._inc_box.setSpacing(6)
        self._root.addLayout(self._inc_box)

        # Список друзей
        fr_hdr = QLabel("Мои друзья")
        fr_hdr.setObjectName("SectionHeading")
        self._root.addWidget(fr_hdr)
        self._friends_box = QVBoxLayout()
        self._friends_box.setSpacing(6)
        self._root.addLayout(self._friends_box)

        # Общие плейлисты
        sp_hdr = QHBoxLayout()
        sp_lbl = QLabel("Общие плейлисты")
        sp_lbl.setObjectName("SectionHeading")
        sp_hdr.addWidget(sp_lbl)
        sp_hdr.addStretch()
        self._new_sp_btn = QPushButton("  + Создать общий плейлист")
        self._new_sp_btn.setObjectName("PrimaryBtn")
        self._new_sp_btn.setFixedHeight(34)
        self._new_sp_btn.clicked.connect(self._open_create_shared_dialog)
        sp_hdr.addWidget(self._new_sp_btn)
        self._root.addLayout(sp_hdr)

        self._sp_box = QVBoxLayout()
        self._sp_box.setSpacing(8)
        self._root.addLayout(self._sp_box)

        self._root.addStretch()
        self.setWidget(canvas)

    @staticmethod
    def _clear(box: QVBoxLayout) -> None:
        while box.count():
            it = box.takeAt(0)
            if it.widget():
                it.widget().setParent(None)

    def refresh_data(self) -> None:
        if not self._cloud.is_logged_in:
            self._msg_lbl.setText("Войдите в аккаунт, чтобы добавлять друзей и создавать общие плейлисты.")
            return
        self._msg_lbl.setText("")
        ok_f, res_f = self._cloud.get_friends()
        ok_p, res_p = self._cloud.get_shared_playlists()
        incoming = (res_f.get("incoming") or []) if (ok_f and isinstance(res_f, dict)) else []
        outgoing = (res_f.get("outgoing") or []) if (ok_f and isinstance(res_f, dict)) else []
        self._friends = (res_f.get("friends") or []) if (ok_f and isinstance(res_f, dict)) else []
        self._shared_playlists = (res_p.get("playlists") or []) if (ok_p and isinstance(res_p, dict)) else []

        # Входящие
        self._clear(self._inc_box)
        self._inc_hdr.setVisible(bool(incoming))
        for req in incoming:
            row = QFrame()
            row.setObjectName("ProfileTrackRow")
            row.setFixedHeight(54)
            rl = QHBoxLayout(row)
            rl.setContentsMargins(14, 6, 14, 6)
            rl.setSpacing(10)
            lbl = QLabel(f"{req.get('nickname') or req.get('username')}  (@{req.get('username')})")
            lbl.setObjectName("LibRowTitle")
            rl.addWidget(lbl, 1)
            acc = QPushButton("Принять")
            acc.setObjectName("PrimaryBtn")
            acc.setFixedHeight(30)
            acc.clicked.connect(lambda _=False, rid=int(req["id"]): self._respond(rid, True))
            dec = QPushButton("Отклонить")
            dec.setFixedHeight(30)
            dec.clicked.connect(lambda _=False, rid=int(req["id"]): self._respond(rid, False))
            rl.addWidget(acc)
            rl.addWidget(dec)
            self._inc_box.addWidget(row)

        # Друзья
        self._clear(self._friends_box)
        if not self._friends and not outgoing:
            em = QLabel("Пока нет друзей — введите логин друга выше и отправьте заявку.")
            em.setObjectName("MutedLabel")
            self._friends_box.addWidget(em)
        for fr in self._friends:
            row = QFrame()
            row.setObjectName("ProfileTrackRow")
            row.setFixedHeight(52)
            rl = QHBoxLayout(row)
            rl.setContentsMargins(14, 6, 14, 6)
            rl.setSpacing(10)
            av = QLabel()
            av.setFixedSize(34, 34)
            av.setPixmap(make_user_avatar_tile("", 34))
            rl.addWidget(av)
            lbl = QLabel(f"{fr.get('nickname') or fr.get('username')}  (@{fr.get('username')})")
            lbl.setObjectName("LibRowTitle")
            rl.addWidget(lbl, 1)
            rm = QPushButton("Удалить")
            rm.setFixedHeight(28)
            rm.clicked.connect(lambda _=False, fid=int(fr["id"]): self._remove_friend(fid))
            rl.addWidget(rm)
            self._friends_box.addWidget(row)
        for out in outgoing:
            row = QFrame()
            row.setObjectName("ProfileTrackRow")
            row.setFixedHeight(46)
            rl = QHBoxLayout(row)
            rl.setContentsMargins(14, 6, 14, 6)
            lbl = QLabel(f"⏳ Ожидает подтверждения: {out.get('nickname') or out.get('username')} (@{out.get('username')})")
            lbl.setObjectName("MutedLabel")
            rl.addWidget(lbl)
            self._friends_box.addWidget(row)

        # Общие плейлисты
        self._clear(self._sp_box)
        if not self._shared_playlists:
            em2 = QLabel("Нет общих плейлистов — создайте новый или нажмите «Поделиться с другом» в любом своём плейлисте.")
            em2.setObjectName("MutedLabel")
            self._sp_box.addWidget(em2)
        for sp in self._shared_playlists:
            row = QFrame()
            row.setObjectName("ProfileTrackRow")
            row.setFixedHeight(62)
            row.setCursor(Qt.CursorShape.PointingHandCursor)
            rl = QHBoxLayout(row)
            rl.setContentsMargins(14, 8, 14, 8)
            rl.setSpacing(12)
            cov = QLabel()
            cov.setFixedSize(44, 44)
            cov.setPixmap(make_gradient_tile("#0EA5E9", "#8B5CF6", size=44, radius=8.0, icon_kind="users"))
            rl.addWidget(cov)
            tc = QVBoxLayout()
            tc.setSpacing(2)
            tl = QLabel(str(sp.get("name") or "Общий плейлист"))
            tl.setObjectName("LibRowTitle")
            members_str = ", ".join(m.get("nickname") or m.get("username") for m in (sp.get("members") or [])[:5])
            sl = QLabel(f"{sp.get('track_count', 0)} треков · Участники: {members_str}")
            sl.setObjectName("MutedLabel")
            tc.addWidget(tl)
            tc.addWidget(sl)
            rl.addLayout(tc, 1)
            open_btn = QPushButton("Открыть")
            open_btn.setObjectName("AccentOutlineBtn")
            open_btn.setFixedHeight(30)
            open_btn.clicked.connect(lambda _=False, pid=str(sp["id"]): self.open_shared_playlist.emit(pid))
            rl.addWidget(open_btn)
            row.mousePressEvent = lambda _e, pid=str(sp["id"]): self.open_shared_playlist.emit(pid)
            self._sp_box.addWidget(row)

        self.shared_playlists_changed.emit()

    def _send_request(self) -> None:
        u = self._add_edit.text().strip()
        if not u:
            return
        ok, res = self._cloud.send_friend_request(u)
        if ok:
            self._add_edit.clear()
            msg = res.get("message", "Заявка отправлена") if isinstance(res, dict) else "Заявка отправлена"
            self._msg_lbl.setStyleSheet("color: #10B981; font-size: 12px;")
            self._msg_lbl.setText(msg)
            self.refresh_data()
        else:
            self._msg_lbl.setStyleSheet("color: #F43F5E; font-size: 12px;")
            self._msg_lbl.setText(str(res))

    def _respond(self, requester_id: int, accept: bool) -> None:
        self._cloud.respond_friend_request(requester_id, accept=accept)
        self.refresh_data()

    def _remove_friend(self, friend_id: int) -> None:
        self._cloud.remove_friend(friend_id)
        self.refresh_data()

    def _open_create_shared_dialog(self) -> None:
        from PyQt6.QtWidgets import QCheckBox, QDialog
        dlg = QDialog(self)
        dlg.setWindowTitle("Создать общий плейлист")
        dlg.setMinimumWidth(380)
        vl = QVBoxLayout(dlg)
        vl.setSpacing(10)
        vl.addWidget(QLabel("Название общего плейлиста:"))
        name_ed = QLineEdit()
        name_ed.setPlaceholderText("Например: Катка с друзьями")
        name_ed.setFixedHeight(36)
        vl.addWidget(name_ed)
        vl.addWidget(QLabel("Выберите друзей для доступа:"))
        checks: List[Tuple[int, QCheckBox]] = []
        if not self._friends:
            vl.addWidget(QLabel("Сначала добавьте друзей (можно добавить их и позже)."))
        for fr in self._friends:
            cb = QCheckBox(f"{fr.get('nickname') or fr.get('username')} (@{fr.get('username')})")
            vl.addWidget(cb)
            checks.append((int(fr["id"]), cb))
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel_b = QPushButton("Отмена")
        cancel_b.clicked.connect(dlg.reject)
        ok_b = QPushButton("Создать")
        ok_b.setObjectName("PrimaryBtn")
        ok_b.clicked.connect(dlg.accept)
        btn_row.addWidget(cancel_b)
        btn_row.addWidget(ok_b)
        vl.addLayout(btn_row)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            nm = name_ed.text().strip()
            if not nm:
                return
            fids = [fid for fid, cb in checks if cb.isChecked()]
            ok, res = self._cloud.create_shared_playlist(nm, friend_ids=fids)
            if ok and isinstance(res, dict):
                self.refresh_data()
                self.open_shared_playlist.emit(str(res.get("id") or ""))


class SharedPlaylistPage(QWidget):
    """Страница общего плейлиста с друзьями: совместное прослушивание, добавление и удаление песен."""

    back_requested = pyqtSignal()
    play_track_requested = pyqtSignal(str, int, dict)  # (playlist_id, idx, track_dict)
    playlist_deleted = pyqtSignal()

    def __init__(self, cloud: CloudClient, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._cloud = cloud
        self._playlist_id: str = ""
        self._tracks: List[dict] = []
        self._members: List[dict] = []
        self._is_owner: bool = False
        self._playing_idx: Optional[int] = None

        from PyQt6.QtCore import QTimer
        self._auto_timer = QTimer(self)
        self._auto_timer.setInterval(10000)
        self._auto_timer.timeout.connect(self._silent_refresh)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 16, 24, 14)
        layout.setSpacing(12)

        nav = QHBoxLayout()
        back_btn = QPushButton("  К друзьям")
        back_btn.setIcon(make_ui_icon("back", "#E4E4E7", 15))
        back_btn.setFixedHeight(32)
        back_btn.clicked.connect(self.back_requested.emit)
        nav.addWidget(back_btn)
        nav.addStretch()
        layout.addLayout(nav)

        hero = QFrame()
        hero.setObjectName("WaveHero")
        hero.setFixedHeight(128)
        hl = QHBoxLayout(hero)
        hl.setContentsMargins(20, 14, 20, 14)
        hl.setSpacing(16)

        cov = QLabel()
        cov.setFixedSize(92, 92)
        cov.setPixmap(make_gradient_tile("#0EA5E9", "#8B5CF6", size=92, radius=12.0, icon_kind="users"))
        hl.addWidget(cov)

        info = QVBoxLayout()
        info.setSpacing(4)
        tag = QLabel("ОБЩИЙ ПЛЕЙЛИСТ С ДРУЗЬЯМИ")
        tag.setObjectName("ProfileTag")
        info.addWidget(tag)
        self._title_lbl = QLabel("Общий плейлист")
        self._title_lbl.setObjectName("HeroTitle")
        info.addWidget(self._title_lbl)
        self._members_lbl = QLabel("Участники: ...")
        self._members_lbl.setObjectName("HeroSub")
        info.addWidget(self._members_lbl)
        hl.addLayout(info, 1)

        acts = QVBoxLayout()
        acts.setSpacing(8)
        row1 = QHBoxLayout()
        row1.setSpacing(8)
        self._play_btn = QPushButton("  Слушать")
        self._play_btn.setObjectName("PrimaryBtn")
        self._play_btn.setFixedHeight(36)
        self._play_btn.clicked.connect(self._play_first)
        row1.addWidget(self._play_btn)

        self._invite_btn = QPushButton("  + Друга")
        self._invite_btn.setObjectName("AccentOutlineBtn")
        self._invite_btn.setIcon(make_ui_icon("users", "#38BDF8", 14))
        self._invite_btn.setFixedHeight(36)
        self._invite_btn.clicked.connect(self._invite_friend_dialog)
        row1.addWidget(self._invite_btn)
        acts.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(8)
        row2.addStretch()
        ref_btn = QPushButton("Обновить")
        ref_btn.setFixedHeight(32)
        ref_btn.clicked.connect(self.reload)
        row2.addWidget(ref_btn)
        self._del_btn = QPushButton("Удалить")
        self._del_btn.setFixedHeight(32)
        self._del_btn.clicked.connect(self._delete_playlist)
        row2.addWidget(self._del_btn)
        acts.addLayout(row2)
        hl.addLayout(acts)
        layout.addWidget(hero)

        hint = QLabel("Чтобы добавить песню: нажмите «+» в нижней панели плеера и выберите этот общий плейлист.")
        hint.setObjectName("MutedLabel")
        layout.addWidget(hint)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        inner.setObjectName("GridCanvas")
        self._tracks_box = QVBoxLayout(inner)
        self._tracks_box.setContentsMargins(0, 4, 0, 12)
        self._tracks_box.setSpacing(6)
        self._tracks_box.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll.setWidget(inner)
        layout.addWidget(scroll, 1)

    @property
    def playlist_id(self) -> str:
        return self._playlist_id

    @property
    def tracks(self) -> List[dict]:
        return self._tracks

    def open_playlist(self, pid: str) -> None:
        self._playlist_id = pid
        self._playing_idx = None
        self.reload()
        self._auto_timer.start()

    def stop_polling(self) -> None:
        self._auto_timer.stop()

    def _silent_refresh(self) -> None:
        if self.isVisible() and self._playlist_id:
            self.reload()

    def reload(self) -> None:
        if not self._playlist_id or not self._cloud.is_logged_in:
            return
        ok, res = self._cloud.get_shared_playlist(self._playlist_id)
        if not ok or not isinstance(res, dict):
            return
        self._title_lbl.setText(str(res.get("name") or "Общий плейлист"))
        self._members = list(res.get("members") or [])
        self._tracks = list(res.get("tracks") or [])
        self._is_owner = bool(res.get("is_owner"))
        self._del_btn.setVisible(self._is_owner)
        mnames = ", ".join(m.get("nickname") or m.get("username") for m in self._members)
        self._members_lbl.setText(f"Участники ({len(self._members)}): {mnames} · Треков: {len(self._tracks)}")
        self._render_tracks()

    def _render_tracks(self) -> None:
        while self._tracks_box.count():
            it = self._tracks_box.takeAt(0)
            if it.widget():
                it.widget().setParent(None)
        if not self._tracks:
            em = QLabel("В этом общем плейлисте пока нет песен. Включите любой трек и нажмите «+» внизу, чтобы добавить!")
            em.setObjectName("MutedLabel")
            self._tracks_box.addWidget(em)
            return
        for idx, tr in enumerate(self._tracks):
            row = QFrame()
            row.setObjectName("ProfileTrackRow")
            row.setFixedHeight(58)
            rl = QHBoxLayout(row)
            rl.setContentsMargins(12, 6, 12, 6)
            rl.setSpacing(10)

            num = QLabel(f"{idx + 1:02d}")
            num.setObjectName("MutedLabel")
            num.setFixedWidth(26)
            num.setAlignment(Qt.AlignmentFlag.AlignCenter)
            rl.addWidget(num)

            tc = QVBoxLayout()
            tc.setSpacing(1)
            tl = QLabel(str(tr.get("title") or "Трек"))
            tl.setObjectName("LibRowTitle")
            added_by = str(tr.get("added_by") or "")
            al = QLabel(f"{tr.get('artist') or 'Исполнитель'}" + (f"  ·  добавил {added_by}" if added_by else ""))
            al.setObjectName("MutedLabel")
            tc.addWidget(tl)
            tc.addWidget(al)
            rl.addLayout(tc, 1)

            play_b = QPushButton("▶")
            play_b.setObjectName("AccentOutlineBtn")
            play_b.setFixedSize(34, 34)
            play_b.setToolTip("Слушать")
            play_b.clicked.connect(lambda _=False, i=idx, t=tr: self._emit_play(i, t))
            rl.addWidget(play_b)

            del_b = QPushButton("✕")
            del_b.setFixedSize(30, 30)
            del_b.setToolTip("Удалить трек из общего плейлиста")
            del_b.clicked.connect(lambda _=False, tid=str(tr["id"]): self._remove_track(tid))
            rl.addWidget(del_b)

            self._tracks_box.addWidget(row)

    def _emit_play(self, idx: int, tr: dict) -> None:
        self._playing_idx = idx
        self.play_track_requested.emit(self._playlist_id, idx, tr)

    def _play_first(self) -> None:
        if self._tracks:
            self._emit_play(0, self._tracks[0])

    def play_adjacent(self, step: int = 1) -> bool:
        if not self._tracks:
            return False
        cur = 0 if self._playing_idx is None else self._playing_idx
        nxt = (cur + step) % len(self._tracks)
        self._emit_play(nxt, self._tracks[nxt])
        return True

    def _remove_track(self, track_id: str) -> None:
        ok, _ = self._cloud.delete_shared_playlist_track(self._playlist_id, track_id)
        if ok:
            self.reload()

    def _invite_friend_dialog(self) -> None:
        from PyQt6.QtWidgets import QCheckBox, QDialog
        ok, res = self._cloud.get_friends()
        friends = (res.get("friends") or []) if (ok and isinstance(res, dict)) else []
        existing_ids = {int(m["id"]) for m in self._members}
        avail = [f for f in friends if int(f["id"]) not in existing_ids]
        dlg = QDialog(self)
        dlg.setWindowTitle("Добавить друга в общий плейлист")
        dlg.setMinimumWidth(340)
        vl = QVBoxLayout(dlg)
        vl.setSpacing(10)
        checks: List[Tuple[int, QCheckBox]] = []
        if not avail:
            vl.addWidget(QLabel("Все ваши друзья уже в этом плейлисте (или список друзей пуст)."))
        else:
            vl.addWidget(QLabel("Выберите друзей:"))
            for fr in avail:
                cb = QCheckBox(f"{fr.get('nickname') or fr.get('username')} (@{fr.get('username')})")
                vl.addWidget(cb)
                checks.append((int(fr["id"]), cb))
        br = QHBoxLayout()
        br.addStretch()
        cb_no = QPushButton("Закрыть")
        cb_no.clicked.connect(dlg.reject)
        br.addWidget(cb_no)
        if avail:
            cb_ok = QPushButton("Добавить")
            cb_ok.setObjectName("PrimaryBtn")
            cb_ok.clicked.connect(dlg.accept)
            br.addWidget(cb_ok)
        vl.addLayout(br)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            for fid, cb in checks:
                if cb.isChecked():
                    self._cloud.add_shared_playlist_member(self._playlist_id, fid)
            self.reload()

    def _delete_playlist(self) -> None:
        ok, _ = self._cloud.delete_shared_playlist(self._playlist_id)
        if ok:
            self.stop_polling()
            self.playlist_deleted.emit()
