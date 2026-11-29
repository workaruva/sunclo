"""
Звуковая панель (Soundboard) с графическим интерфейсом на PyQt6 + pygame.

Возможности:
- Готовые и кастомные темы оформления (отдельная вкладка «Темы» с конструктором цветов)
- Вкладка «Волна / Топ» — загрузка популярных песен из интернета с обложками, прослушиванием и добавлением на панель
- Автоподбор оригинальных обложек по названию песни и автору (iTunes + Deezer + SoundCloud + ID3)
- Встроенное скачивание песен (SoundCloud, MyInstants, YouTube) с предпрослушиванием и обложками
- Избранные, всплывающий плеер с перемоткой, Мини-режим и Игровой HUD-режим с вертикальной анимацией бара
- Глобальные горячие клавиши Windows (включение, выключение конкретной песни, «Стоп все»)
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import json
import math
import os
import random
import re
import shutil
import struct
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import uuid
from collections import OrderedDict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import pygame
from PyQt6.QtCore import (
    QAbstractNativeEventFilter,
    QEasingCurve,
    QEvent,
    QMimeData,
    QObject,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    QThread,
    QTimer,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QDrag,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QFontMetrics,
    QIcon,
    QKeyEvent,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QStyle,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from cloud_client import APP_VERSION, CloudClient
from stats_store import ProfileStatsStore
from spotify_ui import (
    AccountDrawer,
    AuthGatePage,
    CloudAuthDialog,
    CreatePlaylistPage,
    FriendsPage,
    HistoryPage,
    HomeDiscoverPage,
    LibrarySidebar,
    ProfilePage,
    SharedPlaylistPage,
    SpotifyBottomBar,
    TrackInfoDrawer,
    UpdateCheckWorker,
    UpdateDialog,
    UpdateFullScreenPage,
    load_rounded_tile,
    make_collage_2x2_pixmap,
    make_gradient_tile,
    make_ui_icon,
)

# ---------------------------------------------------------------------------
# Константы и система тем
# ---------------------------------------------------------------------------

APP_TITLE = "Sunclo"
if getattr(sys, "frozen", False):
    if sys.platform == "win32":
        APP_DATA_DIR = Path(os.environ.get("APPDATA") or Path.home()) / "Sunclo"
    else:
        APP_DATA_DIR = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share")) / "Sunclo"
    APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
else:
    APP_DATA_DIR = Path(__file__).parent
CONFIG_PATH = APP_DATA_DIR / "soundboard_config.json"
DOWNLOADS_DIR = APP_DATA_DIR / "sounds"
COVERS_DIR = DOWNLOADS_DIR / "covers"
OFFLINE_CACHE_DIR = APP_DATA_DIR / "offline_cache"
SESSION_CACHE_DIR = Path(tempfile.gettempdir()) / "soundboard_session_cache"
SUPPORTED_EXTS = {".mp3", ".wav"}


def get_offline_cache_bytes() -> int:
    if not OFFLINE_CACHE_DIR.is_dir():
        return 0
    total = 0
    for f in OFFLINE_CACHE_DIR.glob("*"):
        if f.is_file():
            try:
                total += f.stat().st_size
            except OSError:
                pass
    return total


def enforce_offline_cache_limit(limit_mb: int) -> int:
    """Удаляет самые старые файлы из офлайн-кэша, если превышен лимит (limit_mb <= 0 — без лимита)."""
    if limit_mb <= 0 or not OFFLINE_CACHE_DIR.is_dir():
        return 0
    limit_bytes = limit_mb * 1024 * 1024
    files = [f for f in OFFLINE_CACHE_DIR.glob("*") if f.is_file()]
    total = sum(f.stat().st_size for f in files)
    removed = 0
    if total <= limit_bytes:
        return 0
    files.sort(key=lambda f: f.stat().st_mtime)
    for f in files:
        sz = f.stat().st_size
        try:
            f.unlink()
            total -= sz
            removed += 1
        except OSError:
            pass
        if total <= limit_bytes:
            break
    return removed


def clear_offline_cache() -> int:
    if not OFFLINE_CACHE_DIR.is_dir():
        return 0
    removed = 0
    for f in OFFLINE_CACHE_DIR.glob("*"):
        if f.is_file():
            try:
                f.unlink()
                removed += 1
            except OSError:
                pass
    return removed

# Кэш треков текущей сессии: cache_key -> путь к файлу в SESSION_CACHE_DIR
_SESSION_TRACK_CACHE: Dict[str, str] = {}
_SESSION_CACHE_LOCK = threading.Lock()


def clear_session_cache() -> None:
    """Очищает временный кэш песен при каждом запуске приложения."""
    with _SESSION_CACHE_LOCK:
        _SESSION_TRACK_CACHE.clear()
    for folder in (SESSION_CACHE_DIR, Path(tempfile.gettempdir()) / "soundboard_previews"):
        if folder.exists():
            shutil.rmtree(folder, ignore_errors=True)
    SESSION_CACHE_DIR.mkdir(parents=True, exist_ok=True)


def _track_cache_key(url: str, title: str = "", artist: str = "") -> str:
    if title or artist:
        return f"meta:{artist.strip().lower()}|{title.strip().lower()}"
    return f"url:{url.strip()}"


def get_cached_track(url: str, title: str = "", artist: str = "") -> Optional[str]:
    key = _track_cache_key(url, title, artist)
    with _SESSION_CACHE_LOCK:
        fp = _SESSION_TRACK_CACHE.get(key)
    if fp and Path(fp).is_file():
        return fp
    return None


def put_cached_track(file_path: str, url: str, title: str = "", artist: str = "") -> None:
    key = _track_cache_key(url, title, artist)
    with _SESSION_CACHE_LOCK:
        _SESSION_TRACK_CACHE[key] = file_path

SAMPLE_RATE = 44100
CHANNELS = 2
SAMPLE_WIDTH = 2
BYTES_PER_FRAME = CHANNELS * SAMPLE_WIDTH
BYTES_PER_SEC = SAMPLE_RATE * BYTES_PER_FRAME

PAD_COLORS = [
    "#6366F1",  # Индиго
    "#10B981",  # Изумрудный
    "#F59E0B",  # Янтарный
    "#F43F5E",  # Коралловый
    "#A855F7",  # Фиолетовый
    "#06B6D4",  # Бирюзовый
    "#EC4899",  # Маджента
    "#F97316",  # Оранжевый
]

WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000


@dataclass
class ThemeConfig:
    id: str
    name: str
    bg: str
    surface: str
    card: str
    accent: str
    text: str
    muted: str = "#8A8F9E"
    border: str = "#262A38"
    is_light: bool = False


PRESET_THEMES: List[ThemeConfig] = [
    ThemeConfig(
        "studio_dark", "Студийная тёмная",
        bg="#0D0E12", surface="#13151C", card="#191C26", accent="#6366F1",
        text="#F4F4F5", muted="#8A8F9E", border="#262A38", is_light=False,
    ),
    ThemeConfig(
        "cyberpunk", "Киберпанк Неон",
        bg="#0A0612", surface="#130B22", card="#1C1133", accent="#EC4899",
        text="#FDF2F8", muted="#A78BFA", border="#351E59", is_light=False,
    ),
    ThemeConfig(
        "emerald", "Изумрудная ночь",
        bg="#07110E", surface="#0D1C17", card="#132821", accent="#10B981",
        text="#ECFDF5", muted="#6EE7B7", border="#1E3F34", is_light=False,
    ),
    ThemeConfig(
        "crimson", "Кровавый закат",
        bg="#12090B", surface="#1C0E12", card="#271419", accent="#F43F5E",
        text="#FFF1F2", muted="#FDA4AF", border="#47202B", is_light=False,
    ),
    ThemeConfig(
        "ocean", "Глубокий океан",
        bg="#071019", surface="#0C1B2A", card="#12273B", accent="#06B6D4",
        text="#ECFEFF", muted="#7DD3FC", border="#1D3D59", is_light=False,
    ),
    ThemeConfig(
        "light_minimal", "Светлая минимал",
        bg="#F1F5F9", surface="#FFFFFF", card="#FFFFFF", accent="#4F46E5",
        text="#0F172A", muted="#64748B", border="#CBD5E1", is_light=True,
    ),
]

ACTIVE_THEME: ThemeConfig = PRESET_THEMES[0]


def _mix_hex(hex1: str, hex2: str, ratio: float) -> str:
    c1, c2 = QColor(hex1), QColor(hex2)
    r = int(c1.red() + (c2.red() - c1.red()) * ratio)
    g = int(c1.green() + (c2.green() - c1.green()) * ratio)
    b = int(c1.blue() + (c2.blue() - c1.blue()) * ratio)
    return QColor(r, g, b).name()


def _is_light_hex(hex_color: str) -> bool:
    c = QColor(hex_color)
    lum = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
    return lum > 155


def build_stylesheet(t: ThemeConfig) -> str:
    accent_hover = _mix_hex(t.accent, "#000000" if not t.is_light else "#111827", 0.16)
    accent_soft = _mix_hex(t.surface, t.accent, 0.20)
    subbar = _mix_hex(t.bg, t.surface, 0.55)
    input_bg = _mix_hex(t.bg, t.surface, 0.35) if not t.is_light else "#F8FAFC"
    btn_bg = _mix_hex(t.card, t.text, 0.05) if not t.is_light else "#F1F5F9"
    btn_hover = _mix_hex(t.card, t.text, 0.11) if not t.is_light else "#E2E8F0"
    danger_bg = "#2A161C" if not t.is_light else "#FFE4E6"
    danger_border = "#5C2230" if not t.is_light else "#FDA4AF"
    danger_text = "#FDA4AF" if not t.is_light else "#BE123C"
    stop_inline_bg = "#201318" if not t.is_light else "#FFF1F2"
    sidebar_bg = _mix_hex(t.bg, t.surface, 0.72)
    hero_end = _mix_hex(t.surface, t.accent, 0.34 if not t.is_light else 0.16)
    hero_start = _mix_hex(t.card, t.accent, 0.14 if not t.is_light else 0.06)

    return f"""
QMainWindow, QDialog {{
    background-color: {t.bg};
    color: {t.text};
    font-family: "Segoe UI", "Inter", Arial, sans-serif;
    font-size: 13px;
}}
QWidget {{
    color: {t.text};
}}
QFrame#Sidebar {{
    background-color: {sidebar_bg};
    border-right: 1px solid {t.border};
}}
QLabel#BrandTitle {{
    font-size: 17px;
    font-weight: 800;
    letter-spacing: -0.4px;
    color: {t.text};
}}
QLabel#BrandSub {{
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 1.4px;
    color: {t.accent};
}}
QLabel#NavSection {{
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 1.1px;
    color: {t.muted};
    padding-left: 8px;
    padding-top: 6px;
}}
QPushButton#NavBtn {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 10px;
    padding: 8px 12px;
    text-align: left;
    font-size: 13px;
    font-weight: 600;
    color: {t.muted};
}}
QPushButton#NavBtn:hover {{
    background-color: {btn_bg};
    color: {t.text};
}}
QPushButton#NavBtn:checked {{
    background-color: {accent_soft};
    border: 1px solid {t.accent};
    color: {t.text};
}}
QFrame#ContentTopBar {{
    background-color: {t.bg};
    border-bottom: 1px solid {t.border};
}}
QLabel#PageHeading {{
    font-size: 18px;
    font-weight: 700;
    letter-spacing: -0.3px;
    color: {t.text};
}}
QFrame#WaveHero {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {hero_start}, stop:1 {hero_end});
    border: 1px solid {t.border};
    border-radius: 18px;
}}
QLabel#HeroTitle {{
    font-size: 22px;
    font-weight: 800;
    letter-spacing: -0.5px;
    color: {t.text};
    background: transparent;
}}
QLabel#HeroSub {{
    font-size: 12.5px;
    color: {t.muted};
    background: transparent;
}}
QLabel#TrackRank {{
    font-size: 12px;
    font-weight: 700;
    color: {t.muted};
}}
QPushButton#SubtleAddBtn {{
    background-color: {btn_bg};
    border: 1px solid {t.border};
    border-radius: 9px;
    padding: 0px 10px;
    font-size: 12px;
    font-weight: 600;
    color: {t.text};
}}
QPushButton#SubtleAddBtn:hover {{
    background-color: {t.accent};
    border-color: {t.accent};
    color: #FFFFFF;
}}
QFrame#HeaderBar {{
    background-color: {t.surface};
    border-bottom: 1px solid {t.border};
}}
QFrame#SubBar {{
    background-color: {subbar};
    border-bottom: 1px solid {t.border};
}}
QFrame#FooterDock {{
    background-color: {t.surface};
    border-top: 1px solid {t.border};
}}
QFrame#NowPlayingWrap {{
    background-color: {t.bg};
}}
QFrame#NowPlayingCard {{
    background-color: {t.card};
    border: 1px solid {t.border};
    border-radius: 14px;
}}
QFrame#MiniPlayerRoot {{
    background-color: {t.surface};
}}
QLabel#NPTitle, QLabel#MiniTitle, QLabel#SectionTitle {{
    font-size: 14px;
    font-weight: 700;
    color: {t.text};
}}
QLabel#NPStatus {{
    font-size: 11px;
    font-weight: 600;
    color: {t.accent};
}}
QLabel#TimeLabel, QLabel#MutedLabel {{
    font-size: 12px;
    color: {t.muted};
}}
QLabel#ResultTitle {{
    font-size: 13px;
    font-weight: 600;
    color: {t.text};
}}
QFrame#TabPill {{
    background-color: {input_bg};
    border: 1px solid {t.border};
    border-radius: 10px;
}}
QPushButton#TabBtn {{
    background-color: transparent;
    border: none;
    border-radius: 7px;
    padding: 4px 12px;
    color: {t.muted};
    font-size: 12px;
    font-weight: 600;
}}
QPushButton#TabBtn:hover {{
    color: {t.text};
}}
QPushButton#TabBtn:checked {{
    background-color: {t.accent};
    color: #FFFFFF;
}}
QWidget#GridCanvas, QScrollArea {{
    background-color: {t.bg};
}}
QLabel#AppTitle {{
    font-size: 16px;
    font-weight: 700;
    letter-spacing: -0.3px;
    color: {t.text};
}}
QLabel#PercentLabel {{
    color: {t.text};
    font-size: 12px;
    font-weight: 600;
}}
QLabel#ToastLabel {{
    color: {t.accent};
    font-size: 12px;
    font-weight: 600;
}}
QFrame#VDivider {{
    background-color: {t.border};
}}
QFrame#EmptyCard, QFrame#PanelCard {{
    background-color: {t.card};
    border: 1px solid {t.border};
    border-radius: 16px;
    padding: 18px;
}}
QLabel#EmptyTitle {{
    font-size: 16px;
    font-weight: 600;
    color: {t.text};
}}
QPushButton {{
    background-color: {btn_bg};
    border: 1px solid {t.border};
    border-radius: 9px;
    padding: 6px 13px;
    font-weight: 600;
    color: {t.text};
}}
QPushButton:hover {{
    background-color: {btn_hover};
    border-color: {t.accent};
}}
QPushButton:disabled {{
    color: {t.muted};
}}
QPushButton#PrimaryBtn {{
    background-color: {t.accent};
    border: 1px solid {t.accent};
    color: #FFFFFF;
}}
QPushButton#PrimaryBtn:hover {{
    background-color: {accent_hover};
}}
QPushButton#NPPlayBtn {{
    background-color: {t.accent};
    border: 1px solid {t.accent};
    border-radius: 16px;
    padding: 0px;
}}
QPushButton#MiniPlayBtn {{
    background-color: {t.accent};
    border: 1.5px solid {t.accent};
    border-radius: 21px;
    padding: 0px;
}}
QPushButton#MiniCtrlBtn {{
    background-color: {btn_bg};
    border: 1px solid {t.border};
    border-radius: 17px;
    padding: 0px;
}}
QPushButton#MiniCtrlBtn:hover {{
    background-color: {btn_hover};
    border-color: {t.accent};
}}
QPushButton#GhostPinBtn {{
    background-color: transparent;
    border: 1px solid {t.border};
    border-radius: 7px;
    padding: 2px 8px;
    font-size: 11px;
    color: {t.muted};
}}
QPushButton#GhostPinBtn:checked {{
    background-color: {accent_soft};
    border-color: {t.accent};
    color: {t.text};
}}
QPushButton#RowActionBtn {{
    background-color: {btn_bg};
    border: 1px solid {t.border};
    border-radius: 9px;
    padding: 0px;
}}
QPushButton#RowActionBtn:hover {{
    background-color: {btn_hover};
    border-color: {t.accent};
}}
QPushButton#AccentOutlineBtn {{
    background-color: {accent_soft};
    border: 1px solid {t.accent};
    color: {t.text};
}}
QPushButton#AccentOutlineBtn:hover {{
    background-color: {t.accent};
    color: #FFFFFF;
}}
QPushButton#ChipBtn {{
    background-color: {btn_bg};
    border: 1px solid {t.border};
    border-radius: 15px;
    padding: 5px 14px;
    font-size: 12px;
    color: {t.muted};
}}
QPushButton#ChipBtn:checked {{
    background-color: {t.accent};
    border-color: {t.accent};
    color: #FFFFFF;
}}
QPushButton#DangerBtn {{
    background-color: {danger_bg};
    border: 1px solid {danger_border};
    color: {danger_text};
}}
QPushButton#DangerBtn:hover {{
    background-color: #E11D48;
    border-color: #F43F5E;
    color: #FFFFFF;
}}
QPushButton#GhostIconBtn {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 0px;
}}
QPushButton#GhostIconBtn:hover {{
    background-color: {btn_hover};
    border-color: {t.border};
}}
QPushButton#CardDotsBtn {{
    background-color: rgba(13, 14, 18, 0.65);
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 7px;
    padding: 0px;
}}
QPushButton#CardDotsBtn:hover {{
    background-color: {t.accent};
}}
QLineEdit {{
    background-color: {input_bg};
    border: 1px solid {t.border};
    border-radius: 9px;
    padding: 6px 11px;
    color: {t.text};
    selection-background-color: {t.accent};
}}
QLineEdit:focus {{
    border-color: {t.accent};
}}
QLineEdit#SearchInput {{
    background-color: {input_bg};
    border: 1px solid {t.border};
    border-radius: 17px;
    padding: 5px 12px;
    font-size: 12.5px;
}}
QLineEdit#SearchInput:focus {{
    border-color: {t.accent};
}}
QListWidget#ResultsList {{
    background-color: {surface_or_bg(t)};
    border: 1px solid {t.border};
    border-radius: 12px;
    padding: 6px;
    outline: none;
}}
QListWidget#ResultsList::item {{
    background-color: {t.card};
    border: 1px solid {t.border};
    border-radius: 10px;
    margin: 2px 0px;
}}
QListWidget#ResultsList::item:hover {{
    border-color: {t.accent};
}}
QProgressBar {{
    background-color: {btn_bg};
    border: none;
    border-radius: 4px;
}}
QProgressBar::chunk {{
    background-color: {t.accent};
    border-radius: 4px;
}}
QCheckBox {{
    spacing: 8px;
    color: {t.text};
}}
QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid {t.border};
    background-color: {input_bg};
}}
QCheckBox::indicator:checked {{
    background-color: {t.accent};
    border-color: {t.accent};
}}
QComboBox {{
    background-color: {btn_bg};
    border: 1px solid {t.border};
    border-radius: 8px;
    padding: 5px 10px;
    color: {t.text};
    font-size: 12px;
}}
QComboBox:hover {{
    border-color: {t.accent};
}}
QComboBox::drop-down {{
    border: none;
    width: 22px;
}}
QComboBox QAbstractItemView {{
    background-color: {t.surface};
    border: 1px solid {t.border};
    border-radius: 8px;
    padding: 4px;
    selection-background-color: {t.accent};
    selection-color: #FFFFFF;
    outline: none;
}}
QSlider::groove:horizontal {{
    height: 5px;
    background: {t.border};
    border-radius: 2.5px;
}}
QSlider::sub-page:horizontal {{
    background: {t.accent};
    border-radius: 2.5px;
}}
QSlider::handle:horizontal {{
    background: #FFFFFF;
    border: 2px solid {t.accent};
    width: 10px;
    height: 10px;
    margin: -5px 0;
    border-radius: 7px;
}}
QLabel#HotkeyPreview {{
    background-color: {input_bg};
    border: 1.5px solid {t.accent};
    border-radius: 10px;
    font-size: 16px;
    font-weight: 700;
    color: {t.accent};
}}
QLabel#HotkeyInline {{
    background-color: {input_bg};
    border: 1px solid {t.border};
    border-radius: 8px;
    padding: 6px 10px;
    color: {t.accent};
    font-weight: 600;
}}
QLabel#HotkeyInlineStop {{
    background-color: {stop_inline_bg};
    border: 1px solid {danger_border};
    border-radius: 8px;
    padding: 6px 10px;
    color: {danger_text};
    font-weight: 600;
}}
QMenu {{
    background-color: {t.surface};
    border: 1px solid {t.border};
    border-radius: 10px;
    padding: 5px;
}}
QMenu::item {{
    padding: 7px 20px;
    border-radius: 6px;
    color: {t.text};
}}
QMenu::item:selected {{
    background-color: {t.accent};
    color: #FFFFFF;
}}
QMenu::separator {{
    height: 1px;
    background: {t.border};
    margin: 4px 8px;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 4px 2px 4px 0px;
}}
QScrollBar::handle:vertical {{
    background: {t.border};
    border-radius: 4px;
    min-height: 30px;
}}
QScrollBar::handle:vertical:hover {{
    background: {t.accent};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: none;
}}

/* === Новый Spotify-интерфейс === */
QFrame#TopHeaderBar {{
    background-color: {t.bg};
    border-bottom: 1px solid {t.border};
}}
QLineEdit#HeaderSearch {{
    background-color: {t.surface};
    border: 1px solid {t.border};
    border-radius: 17px;
    padding: 0 10px 0 2px;
    color: {t.text};
    font-size: 13px;
}}
QLineEdit#HeaderSearch:focus {{
    border-color: {t.accent};
    background-color: {t.card};
}}
QPushButton#WinCtrlBtn {{
    background-color: {t.surface};
    border: 1px solid {t.border};
    border-radius: 15px;
    padding: 0px;
}}
QPushButton#WinCtrlBtn:hover {{
    background-color: {t.card};
    border-color: {t.accent};
}}
QPushButton#WinCloseBtn {{
    background-color: {t.surface};
    border: 1px solid {t.border};
    border-radius: 15px;
    padding: 0px;
}}
QPushButton#WinCloseBtn:hover {{
    background-color: #E11D48;
    border-color: #E11D48;
}}
QPushButton#HeaderCircleBtn {{
    background-color: {t.surface};
    border: 1px solid {t.border};
    border-radius: 17px;
    padding: 0px;
}}
QPushButton#HeaderCircleBtn:hover {{
    background-color: {t.card};
    border-color: {t.accent};
}}
QPushButton#HeaderCircleBtn:checked {{
    background-color: {accent_soft};
    border-color: {t.accent};
}}
QPushButton#HeaderLogoBtn {{
    background-color: {t.surface};
    border: 1px solid {t.border};
    border-radius: 17px;
    padding: 0px;
}}
QPushButton#HeaderLogoBtn:hover {{
    background-color: {t.card};
    border-color: {t.accent};
}}
QSplitter::handle {{
    background-color: {t.border};
    width: 3px;
}}
QSplitter::handle:hover {{
    background-color: {t.accent};
}}
QWidget#LibScrollCanvas {{
    background: transparent;
}}
QLabel#LibHeaderTitle {{
    font-size: 14px;
    font-weight: 800;
    color: {t.text};
}}
QPushButton#LibCreateBtn {{
    background-color: {t.card};
    border: 1px solid {t.border};
    border-radius: 15px;
    padding: 0 12px;
    font-size: 12px;
    font-weight: 700;
    color: {t.text};
}}
QPushButton#LibCreateBtn:hover {{
    border-color: {t.accent};
    background-color: {accent_soft};
}}
QFrame#LibRow {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 10px;
}}
QFrame#LibRow:hover {{
    background-color: {t.card};
}}
QFrame#LibRow[active="true"] {{
    background-color: {accent_soft};
    border: 1px solid {t.accent};
}}
QFrame#LibRow[dropHover="true"] {{
    background-color: {accent_soft};
    border: 2px dashed {t.accent};
}}
QLabel#LibRowTitle {{
    font-size: 13px;
    font-weight: 700;
    color: {t.text};
}}
QLabel#LibRowSub {{
    font-size: 11px;
    color: {t.muted};
}}
QFrame#SpotifyBottomBar {{
    background-color: {t.surface};
    border-top: 1px solid {t.border};
}}
QSlider#TopEdgeSeekSlider::groove:horizontal {{
    height: 3px;
    background: {t.border};
    margin: 0px;
}}
QSlider#TopEdgeSeekSlider::sub-page:horizontal {{
    background: {t.accent};
    height: 3px;
}}
QSlider#TopEdgeSeekSlider::handle:horizontal {{
    background: #FFFFFF;
    border: 2px solid {t.accent};
    width: 10px;
    height: 10px;
    margin: -4px 0;
    border-radius: 6px;
}}
QPushButton#WhitePlayCircleBtn {{
    background-color: #FFFFFF;
    border: none;
    border-radius: 21px;
    padding: 0px;
}}
QPushButton#WhitePlayCircleBtn:hover {{
    background-color: #E4E4E7;
}}
QFrame#VolumePill {{
    background-color: {t.card};
    border: 1px solid {t.border};
    border-radius: 16px;
}}
QPushButton#AccountAvatarBtn {{
    background-color: #09090B;
    border: 1.5px solid #2E2E36;
    border-radius: 17px;
    padding: 0px;
}}
QPushButton#AccountAvatarBtn:hover {{
    border-color: #FFFFFF;
}}
QLabel#SectionHeading {{
    font-size: 18px;
    font-weight: 800;
    color: {t.text};
}}
QFrame#CubeCard {{
    background-color: {t.surface};
    border: 1px solid {t.border};
    border-radius: 14px;
}}
QFrame#CubeCard:hover {{
    background-color: {t.card};
    border-color: {t.accent};
}}
QLabel#CubeTitle {{
    font-size: 14px;
    font-weight: 700;
    color: {t.text};
}}
QLabel#CubeSub {{
    font-size: 11px;
    color: {t.muted};
}}
QFrame#AccountDrawer {{
    background-color: {t.surface};
    border-left: 1px solid {t.border};
}}
QLabel#DrawerNick {{
    font-size: 15px;
    font-weight: 800;
    color: {t.text};
}}
QPushButton#DrawerNavBtn {{
    background-color: {t.card};
    border: 1px solid {t.border};
    border-radius: 10px;
    text-align: left;
    padding: 0 14px;
    font-size: 13px;
    font-weight: 600;
    color: {t.text};
}}
QPushButton#DrawerNavBtn:hover {{
    border-color: {t.accent};
    background-color: {accent_soft};
}}
QFrame#StatMiniCard {{
    background-color: {t.card};
    border: 1px solid {t.border};
    border-radius: 10px;
}}
QLabel#StatVal {{
    font-size: 16px;
    font-weight: 800;
    color: {t.accent};
}}
QFrame#ProfileHero {{
    background-color: {t.surface};
    border: 1px solid {t.border};
    border-radius: 16px;
}}
QLabel#ProfileTag {{
    font-size: 11px;
    font-weight: 800;
    letter-spacing: 1.5px;
    color: {t.accent};
}}
QLabel#ProfileName {{
    font-size: 32px;
    font-weight: 900;
    color: {t.text};
}}
QFrame#ProfileArtistCard {{
    background-color: {t.surface};
    border: 1px solid {t.border};
    border-radius: 14px;
}}
QFrame#ProfileArtistCard:hover {{
    background-color: {t.card};
    border-color: {t.accent};
}}
QFrame#ProfileTrackRow {{
    background-color: {t.surface};
    border: 1px solid {t.border};
    border-radius: 10px;
}}
QFrame#ProfileTrackRow:hover {{
    background-color: {t.card};
    border-color: {t.accent};
}}
"""


def surface_or_bg(t: ThemeConfig) -> str:
    return t.surface if t.is_light else _mix_hex(t.bg, t.surface, 0.5)


# ---------------------------------------------------------------------------
# Векторные иконки и утилиты обложек
# ---------------------------------------------------------------------------


def _star_polygon(cx: float, cy: float, r_outer: float, r_inner: float) -> QPolygonF:
    pts = []
    for i in range(10):
        angle = math.radians(-90 + i * 36)
        r = r_outer if i % 2 == 0 else r_inner
        pts.append(QPointF(cx + r * math.cos(angle), cy + r * math.sin(angle)))
    return QPolygonF(pts)


def make_icon(kind: str, color: str = "#E4E4E7", size: int = 18) -> QIcon:
    pm = QPixmap(size * 2, size * 2)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)

    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    c = QColor(color)
    pen = QPen(c, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)

    if kind == "plus":
        m = size / 2
        d = size * 0.28
        p.drawLine(QPointF(m - d, m), QPointF(m + d, m))
        p.drawLine(QPointF(m, m - d), QPointF(m, m + d))
    elif kind == "play":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawPolygon(QPolygonF([
            QPointF(size * 0.30, size * 0.20),
            QPointF(size * 0.80, size * 0.50),
            QPointF(size * 0.30, size * 0.80),
        ]))
    elif kind == "pause":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        bw = size * 0.19
        bh = size * 0.58
        y = (size - bh) / 2
        p.drawRoundedRect(QRectF(size * 0.24, y, bw, bh), 1.8, 1.8)
        p.drawRoundedRect(QRectF(size * 0.57, y, bw, bh), 1.8, 1.8)
    elif kind == "stop":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        pad = size * 0.27
        p.drawRoundedRect(QRectF(pad, pad, size - 2 * pad, size - 2 * pad), 2.5, 2.5)
    elif kind == "prev":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawRoundedRect(QRectF(size * 0.18, size * 0.24, size * 0.12, size * 0.52), 1.2, 1.2)
        p.drawPolygon(QPolygonF([
            QPointF(size * 0.80, size * 0.22),
            QPointF(size * 0.34, size * 0.50),
            QPointF(size * 0.80, size * 0.78),
        ]))
    elif kind == "next":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawRoundedRect(QRectF(size * 0.70, size * 0.24, size * 0.12, size * 0.52), 1.2, 1.2)
        p.drawPolygon(QPolygonF([
            QPointF(size * 0.20, size * 0.22),
            QPointF(size * 0.66, size * 0.50),
            QPointF(size * 0.20, size * 0.78),
        ]))
    elif kind == "rewind":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawPolygon(QPolygonF([
            QPointF(size * 0.50, size * 0.24),
            QPointF(size * 0.14, size * 0.50),
            QPointF(size * 0.50, size * 0.76),
        ]))
        p.drawPolygon(QPolygonF([
            QPointF(size * 0.86, size * 0.24),
            QPointF(size * 0.50, size * 0.50),
            QPointF(size * 0.86, size * 0.76),
        ]))
    elif kind == "forward":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawPolygon(QPolygonF([
            QPointF(size * 0.14, size * 0.24),
            QPointF(size * 0.50, size * 0.50),
            QPointF(size * 0.14, size * 0.76),
        ]))
        p.drawPolygon(QPolygonF([
            QPointF(size * 0.50, size * 0.24),
            QPointF(size * 0.86, size * 0.50),
            QPointF(size * 0.50, size * 0.76),
        ]))
    elif kind == "mini":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(c, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawRoundedRect(QRectF(size * 0.14, size * 0.18, size * 0.72, size * 0.64), 2.5, 2.5)
        p.setBrush(c)
        p.drawRoundedRect(QRectF(size * 0.48, size * 0.48, size * 0.30, size * 0.24), 1.5, 1.5)
    elif kind == "expand":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(c, 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawLine(QPointF(size * 0.22, size * 0.78), QPointF(size * 0.78, size * 0.22))
        p.drawLine(QPointF(size * 0.50, size * 0.22), QPointF(size * 0.78, size * 0.22))
        p.drawLine(QPointF(size * 0.78, size * 0.22), QPointF(size * 0.78, size * 0.50))
        p.drawLine(QPointF(size * 0.22, size * 0.50), QPointF(size * 0.22, size * 0.78))
        p.drawLine(QPointF(size * 0.22, size * 0.78), QPointF(size * 0.50, size * 0.78))
    elif kind == "pin":
        p.setPen(QPen(c, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawLine(QPointF(size * 0.32, size * 0.24), QPointF(size * 0.68, size * 0.24))
        p.drawLine(QPointF(size * 0.38, size * 0.24), QPointF(size * 0.34, size * 0.54))
        p.drawLine(QPointF(size * 0.62, size * 0.24), QPointF(size * 0.66, size * 0.54))
        p.drawLine(QPointF(size * 0.24, size * 0.54), QPointF(size * 0.76, size * 0.54))
        p.drawLine(QPointF(size * 0.50, size * 0.54), QPointF(size * 0.50, size * 0.84))
    elif kind == "gamepad":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(c, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawRoundedRect(QRectF(size * 0.12, size * 0.28, size * 0.76, size * 0.44), 5.0, 5.0)
        p.drawLine(QPointF(size * 0.25, size * 0.50), QPointF(size * 0.39, size * 0.50))
        p.drawLine(QPointF(size * 0.32, size * 0.43), QPointF(size * 0.32, size * 0.57))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawEllipse(QPointF(size * 0.64, size * 0.46), 1.4, 1.4)
        p.drawEllipse(QPointF(size * 0.73, size * 0.54), 1.4, 1.4)
    elif kind == "palette":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(c, 1.6))
        p.drawEllipse(QRectF(size * 0.14, size * 0.16, size * 0.72, size * 0.68))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        for cx, cy in ((0.36, 0.38), (0.58, 0.34), (0.66, 0.54), (0.42, 0.62)):
            p.drawEllipse(QPointF(size * cx, size * cy), 1.5, 1.5)
    elif kind == "radio":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(c, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(QRectF(size * 0.12, size * 0.18, size * 0.76, size * 0.64), 40 * 16, 100 * 16)
        p.drawArc(QRectF(size * 0.25, size * 0.30, size * 0.50, size * 0.42), 40 * 16, 100 * 16)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawEllipse(QPointF(size * 0.50, size * 0.60), 2.4, 2.4)
    elif kind == "download":
        m = size / 2
        p.drawLine(QPointF(m, size * 0.18), QPointF(m, size * 0.64))
        p.drawLine(QPointF(m - size * 0.20, size * 0.46), QPointF(m, size * 0.66))
        p.drawLine(QPointF(m + size * 0.20, size * 0.46), QPointF(m, size * 0.66))
        p.drawLine(QPointF(size * 0.20, size * 0.80), QPointF(size * 0.80, size * 0.80))
    elif kind == "star_filled":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawPolygon(_star_polygon(size / 2, size / 2, size * 0.42, size * 0.19))
    elif kind == "star_outline":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(c, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPolygon(_star_polygon(size / 2, size / 2, size * 0.40, size * 0.18))
    elif kind == "volume_on":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawPolygon(QPolygonF([
            QPointF(size * 0.16, size * 0.38),
            QPointF(size * 0.34, size * 0.38),
            QPointF(size * 0.54, size * 0.20),
            QPointF(size * 0.54, size * 0.80),
            QPointF(size * 0.34, size * 0.62),
            QPointF(size * 0.16, size * 0.62),
        ]))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(c, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(QRectF(size * 0.48, size * 0.30, size * 0.26, size * 0.40), -50 * 16, 100 * 16)
        p.drawArc(QRectF(size * 0.54, size * 0.18, size * 0.34, size * 0.64), -50 * 16, 100 * 16)
    elif kind == "volume_off":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawPolygon(QPolygonF([
            QPointF(size * 0.16, size * 0.38),
            QPointF(size * 0.34, size * 0.38),
            QPointF(size * 0.54, size * 0.20),
            QPointF(size * 0.54, size * 0.80),
            QPointF(size * 0.34, size * 0.62),
            QPointF(size * 0.16, size * 0.62),
        ]))
        p.setPen(QPen(QColor("#F43F5E"), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(size * 0.64, size * 0.34), QPointF(size * 0.88, size * 0.66))
        p.drawLine(QPointF(size * 0.88, size * 0.34), QPointF(size * 0.64, size * 0.66))
    elif kind == "search":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QRectF(size * 0.18, size * 0.18, size * 0.48, size * 0.48))
        p.drawLine(QPointF(size * 0.60, size * 0.60), QPointF(size * 0.84, size * 0.84))
    elif kind == "dots":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        r = 1.6
        cy = size / 2
        for cx in (size * 0.28, size * 0.50, size * 0.72):
            p.drawEllipse(QPointF(cx, cy), r, r)
    elif kind == "shuffle":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(c, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawLine(QPointF(size * 0.16, size * 0.30), QPointF(size * 0.36, size * 0.30))
        p.drawLine(QPointF(size * 0.36, size * 0.30), QPointF(size * 0.64, size * 0.70))
        p.drawLine(QPointF(size * 0.64, size * 0.70), QPointF(size * 0.84, size * 0.70))
        p.drawLine(QPointF(size * 0.16, size * 0.70), QPointF(size * 0.36, size * 0.70))
        p.drawLine(QPointF(size * 0.36, size * 0.70), QPointF(size * 0.64, size * 0.30))
        p.drawLine(QPointF(size * 0.64, size * 0.30), QPointF(size * 0.84, size * 0.30))
        # Стрелочки справа
        p.drawLine(QPointF(size * 0.75, size * 0.21), QPointF(size * 0.84, size * 0.30))
        p.drawLine(QPointF(size * 0.75, size * 0.39), QPointF(size * 0.84, size * 0.30))
        p.drawLine(QPointF(size * 0.75, size * 0.61), QPointF(size * 0.84, size * 0.70))
        p.drawLine(QPointF(size * 0.75, size * 0.79), QPointF(size * 0.84, size * 0.70))
    elif kind == "repeat":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(c, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawArc(QRectF(size * 0.18, size * 0.20, size * 0.64, size * 0.60), 25 * 16, 145 * 16)
        p.drawArc(QRectF(size * 0.18, size * 0.20, size * 0.64, size * 0.60), 205 * 16, 145 * 16)
        p.drawLine(QPointF(size * 0.70, size * 0.22), QPointF(size * 0.82, size * 0.34))
        p.drawLine(QPointF(size * 0.82, size * 0.22), QPointF(size * 0.82, size * 0.34))
        p.drawLine(QPointF(size * 0.30, size * 0.78), QPointF(size * 0.18, size * 0.66))
        p.drawLine(QPointF(size * 0.18, size * 0.78), QPointF(size * 0.18, size * 0.66))
    elif kind == "keyboard":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(c, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawRoundedRect(QRectF(size * 0.10, size * 0.24, size * 0.80, size * 0.52), 3.0, 3.0)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        for row_y in (0.37, 0.51):
            for col_x in (0.22, 0.37, 0.52, 0.67):
                p.drawRoundedRect(QRectF(size * col_x, size * row_y, size * 0.10, size * 0.08), 1.0, 1.0)
        p.drawRoundedRect(QRectF(size * 0.30, size * 0.63, size * 0.40, size * 0.06), 1.0, 1.0)
    elif kind == "gear":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(c, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        cx, cy = size / 2.0, size / 2.0
        p.drawEllipse(QPointF(cx, cy), size * 0.16, size * 0.16)
        p.drawEllipse(QPointF(cx, cy), size * 0.31, size * 0.31)
        for i in range(8):
            ang = math.radians(i * 45)
            p.drawLine(
                QPointF(cx + size * 0.31 * math.cos(ang), cy + size * 0.31 * math.sin(ang)),
                QPointF(cx + size * 0.43 * math.cos(ang), cy + size * 0.43 * math.sin(ang)),
            )
    elif kind == "mic":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(c, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawRoundedRect(QRectF(size * 0.36, size * 0.14, size * 0.28, size * 0.42), size * 0.14, size * 0.14)
        p.drawArc(QRectF(size * 0.24, size * 0.28, size * 0.52, size * 0.42), 180 * 16, 180 * 16)
        p.drawLine(QPointF(size * 0.50, size * 0.70), QPointF(size * 0.50, size * 0.86))
        p.drawLine(QPointF(size * 0.34, size * 0.86), QPointF(size * 0.66, size * 0.86))
    elif kind == "locate":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(c, 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        m = size / 2.0
        p.drawLine(QPointF(m, size * 0.18), QPointF(m, size * 0.78))
        p.drawLine(QPointF(m - size * 0.22, size * 0.56), QPointF(m, size * 0.78))
        p.drawLine(QPointF(m + size * 0.22, size * 0.56), QPointF(m, size * 0.78))
    elif kind == "folder":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(c, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        path = QPainterPath()
        path.moveTo(size * 0.14, size * 0.28)
        path.lineTo(size * 0.40, size * 0.28)
        path.lineTo(size * 0.48, size * 0.37)
        path.lineTo(size * 0.86, size * 0.37)
        path.lineTo(size * 0.86, size * 0.78)
        path.lineTo(size * 0.14, size * 0.78)
        path.closeSubpath()
        p.drawPath(path)
    elif kind == "wave":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        bars = [0.32, 0.72, 0.50, 0.85, 0.38]
        bw = size * 0.11
        gap = size * 0.08
        total = len(bars) * bw + (len(bars) - 1) * gap
        x0 = (size - total) / 2
        for i, h_frac in enumerate(bars):
            h = size * h_frac
            y = (size - h) / 2
            p.drawRoundedRect(QRectF(x0 + i * (bw + gap), y, bw, h), bw / 2, bw / 2)

    p.end()
    return QIcon(pm)


def make_rounded_pixmap(src: QPixmap, size: int, radius: float) -> QPixmap:
    out = QPixmap(size * 2, size * 2)
    out.setDevicePixelRatio(2.0)
    out.fill(Qt.GlobalColor.transparent)
    if src.isNull():
        return out

    scaled = src.scaled(
        size * 2,
        size * 2,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    sx = (scaled.width() - size * 2) // 2
    sy = (scaled.height() - size * 2) // 2
    cropped = scaled.copy(sx, sy, size * 2, size * 2)
    cropped.setDevicePixelRatio(2.0)

    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, size, size), radius, radius)
    p.setClipPath(path)
    p.drawPixmap(0, 0, cropped)
    p.end()
    return out


def make_placeholder_cover(color_hex: str, size: int = 52, radius: float = 10.0) -> QPixmap:
    out = QPixmap(size * 2, size * 2)
    out.setDevicePixelRatio(2.0)
    out.fill(Qt.GlobalColor.transparent)

    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    c = QColor(color_hex)
    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0.0, QColor(c.red(), c.green(), c.blue(), 135))
    grad.setColorAt(1.0, QColor(20, 23, 34, 240))
    p.setBrush(QBrush(grad))
    p.setPen(QPen(QColor(c.red(), c.green(), c.blue(), 170), 1.0))
    p.drawRoundedRect(QRectF(0.5, 0.5, size - 1, size - 1), radius, radius)

    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(255, 255, 255, 210))
    bars = [0.24, 0.50, 0.36, 0.58, 0.28]
    bw = size * 0.075
    gap = size * 0.055
    total = len(bars) * bw + (len(bars) - 1) * gap
    x0 = (size - total) / 2
    for i, frac in enumerate(bars):
        bh = size * frac
        p.drawRoundedRect(QRectF(x0 + i * (bw + gap), (size - bh) / 2, bw, bh), bw / 2, bw / 2)
    p.end()
    return out


_COVER_CACHE: "OrderedDict[Tuple[str, int, int], QPixmap]" = OrderedDict()
_COVER_CACHE_MAX = 150


def load_cover_pixmap(cover_path: str, size: int, radius: float, fallback_color: str) -> QPixmap:
    key = (cover_path, size, int(radius * 10))
    if cover_path and key in _COVER_CACHE:
        _COVER_CACHE.move_to_end(key)
        return _COVER_CACHE[key]
    if cover_path and Path(cover_path).is_file():
        raw = QPixmap(cover_path)
        if not raw.isNull():
            pm = make_rounded_pixmap(raw, size, radius)
            _COVER_CACHE[key] = pm
            while len(_COVER_CACHE) > _COVER_CACHE_MAX:
                _COVER_CACHE.popitem(last=False)
            return pm
    return make_placeholder_cover(fallback_color, size, radius)


def make_blurred_ambient(cover_path: str, fallback_color: str) -> QPixmap:
    """Создаёт мягкий размытый фон из обложки (в стиле Apple Music / Яндекс Музыки)."""
    if cover_path and Path(cover_path).is_file():
        try:
            from PIL import Image, ImageFilter  # type: ignore
            import io

            img = Image.open(cover_path).convert("RGB").resize((220, 220), Image.Resampling.BILINEAR)
            img = img.filter(ImageFilter.GaussianBlur(radius=22))
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=82)
            pm = QPixmap()
            if pm.loadFromData(buf.getvalue()):
                return pm
        except Exception:
            raw = QPixmap(cover_path)
            if not raw.isNull():
                return raw.scaled(36, 36, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)

    # Фоллбек — мягкий градиент акцентного цвета
    pm = QPixmap(220, 220)
    pm.fill(QColor(ACTIVE_THEME.bg))
    p = QPainter(pm)
    c = QColor(fallback_color)
    g = QLinearGradient(0, 0, 220, 220)
    g.setColorAt(0.0, QColor(c.red(), c.green(), c.blue(), 140))
    g.setColorAt(1.0, QColor(ACTIVE_THEME.bg))
    p.fillRect(0, 0, 220, 220, QBrush(g))
    p.end()
    return pm


def format_time(seconds: float) -> str:
    if seconds < 0 or math.isnan(seconds):
        seconds = 0.0
    total = int(seconds)
    m, s = divmod(total, 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def _sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(". ")
    return cleaned[:90] or f"track_{uuid.uuid4().hex[:6]}"


def _clean_track_query(text: str) -> str:
    q = Path(text).stem if text.lower().endswith((".mp3", ".wav")) else text
    q = re.sub(r"_[0-9a-f]{6,}$", "", q, flags=re.IGNORECASE)
    q = re.sub(r"\[[^\]]*\]|\([^)]*\)", " ", q)
    q = re.sub(
        r"\b(official\s+video|official\s+audio|lyrics?|hd|hq|4k|audio|visualizer|mv|prod\.?\s*\w*)\b",
        " ",
        q,
        flags=re.IGNORECASE,
    )
    q = re.sub(r"[_|]+", " ", q)
    q = re.sub(r"\s+", " ", q).strip(" -–—")
    return q[:90]


def split_artist_title(title: str, artist: str = "") -> Tuple[str, str]:
    """Извлекает (artist, song_title) из полей или строки вида 'Автор - Название'."""
    a = _clean_track_query(artist) if artist else ""
    t = _clean_track_query(title)
    if not a:
        for sep in (" - ", " — ", " – "):
            if sep in t:
                parts = t.split(sep, 1)
                a, t = parts[0].strip(), parts[1].strip()
                break
    return a, t


def find_cover_art_by_title(title: str, artist: str = "") -> str:
    """Ищет обложку по названию песни И автору (iTunes Search API -> Deezer Search API)."""
    a, t = split_artist_title(title, artist)
    combined = f"{a} {t}".strip() if a else t
    if len(combined) < 2:
        return ""

    # 1. iTunes Search API (учитывает и автора, и название, обложки 600x600)
    try:
        qs = urllib.parse.urlencode({"term": combined, "media": "music", "entity": "song", "limit": 5})
        req = urllib.request.Request(
            f"https://itunes.apple.com/search?{qs}",
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        results = data.get("results") or []
        if results:
            best = results[0]
            a_low, t_low = a.lower(), t.lower()
            best_score = -1
            for item in results:
                score = 0
                ia = str(item.get("artistName") or "").lower()
                it = str(item.get("trackName") or "").lower()
                if a_low and (a_low in ia or ia in a_low):
                    score += 3
                if t_low and (t_low in it or it in t_low):
                    score += 3
                if score > best_score:
                    best_score = score
                    best = item
            art = str(best.get("artworkUrl100") or best.get("artworkUrl60") or "")
            if art:
                return re.sub(r"\d+x\d+bb", "600x600bb", art)
    except Exception:
        pass

    # 2. Deezer API (сначала точный поиск artist + track, затем общий)
    queries = []
    if a and t:
        queries.append(f'artist:"{a}" track:"{t}"')
    queries.append(combined)

    for q_str in queries:
        try:
            qs = urllib.parse.urlencode({"q": q_str, "limit": 1})
            req = urllib.request.Request(
                f"https://api.deezer.com/search?{qs}",
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            items = data.get("data") or []
            if items:
                album = items[0].get("album") or {}
                art = str(album.get("cover_big") or album.get("cover_medium") or album.get("cover") or "")
                if art:
                    return art
        except Exception:
            continue

    return ""


def find_instant_preview_url(title: str, artist: str = "") -> str:
    """Быстро находит прямой URL 30-сек превью (Deezer / iTunes) для мгновенного прослушивания в поиске."""
    a, t = split_artist_title(title, artist)
    combined = f"{a} {t}".strip() if a else t
    if len(combined) < 2:
        return ""
    try:
        qs = urllib.parse.urlencode({"q": combined, "limit": 1})
        req = urllib.request.Request(
            f"https://api.deezer.com/search?{qs}",
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
        )
        with urllib.request.urlopen(req, timeout=4) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        items = data.get("data") or []
        if items and items[0].get("preview"):
            return str(items[0]["preview"])
    except Exception:
        pass
    try:
        qs = urllib.parse.urlencode({"term": combined, "media": "music", "entity": "song", "limit": 1})
        req = urllib.request.Request(
            f"https://itunes.apple.com/search?{qs}",
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
        )
        with urllib.request.urlopen(req, timeout=4) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        items = data.get("results") or []
        if items and items[0].get("previewUrl"):
            return str(items[0]["previewUrl"])
    except Exception:
        pass
    return ""


def download_cover_to_file(cover_url: str, uid: str) -> str:
    if not cover_url or not cover_url.startswith("http"):
        return ""
    try:
        req = urllib.request.Request(
            cover_url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
        )
        with urllib.request.urlopen(req, timeout=6) as resp:
            data = resp.read()
        if not data:
            return ""
        COVERS_DIR.mkdir(parents=True, exist_ok=True)
        dst = COVERS_DIR / f"cover_{uid}.jpg"
        dst.write_bytes(data)
        return str(dst.resolve())
    except Exception:
        return ""


def resolve_soundcloud_oembed_thumb(track_url: str) -> str:
    if not track_url or "soundcloud.com" not in track_url.lower():
        return ""
    try:
        q = urllib.parse.urlencode({"format": "json", "url": track_url})
        req = urllib.request.Request(
            f"https://soundcloud.com/oembed?{q}",
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        thumb = str(data.get("thumbnail_url") or "")
        if thumb:
            thumb = re.sub(r"-(large|t200x200|t300x300)\.", "-t500x500.", thumb)
        return thumb
    except Exception:
        return ""


def extract_embedded_cover(audio_path: str) -> str:
    path = Path(audio_path)
    if not path.is_file() or path.suffix.lower() != ".mp3":
        return ""
    try:
        import av  # type: ignore

        container = av.open(str(path))
        img_bytes = b""
        for stream in container.streams.video:
            for packet in container.demux(stream):
                data = bytes(packet)
                if data:
                    img_bytes = data
                    break
            if img_bytes:
                break
        container.close()
        if not img_bytes:
            return ""
        COVERS_DIR.mkdir(parents=True, exist_ok=True)
        key = uuid.uuid5(uuid.NAMESPACE_URL, str(path.resolve())).hex[:12]
        dst = COVERS_DIR / f"local_{key}.jpg"
        dst.write_bytes(img_bytes)
        return str(dst.resolve())
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# Модели данных
# ---------------------------------------------------------------------------


@dataclass
class SoundPadConfig:
    id: str
    name: str
    file_path: str
    artist: str = ""
    hotkey: str = ""
    stop_hotkey: str = ""
    volume: float = 1.0
    color: str = PAD_COLORS[0]
    favorite: bool = False
    cover_path: str = ""
    cover_url: str = ""
    playlists: List[str] = field(default_factory=list)


@dataclass
class PlaybackState:
    pad_id: str
    file_path: str
    pad_volume: float
    channel: pygame.mixer.Channel
    duration: float
    offset_sec: float
    started_at: float
    paused: bool = False
    paused_pos: float = 0.0

    def current_position(self) -> float:
        if self.paused:
            return min(self.duration, max(0.0, self.paused_pos))
        elapsed = self.offset_sec + (time.monotonic() - self.started_at)
        return min(self.duration, max(0.0, elapsed))


# ---------------------------------------------------------------------------
# Discord Rich Presence (активность в Discord через локальный IPC-канал)
# ---------------------------------------------------------------------------

TELEGRAM_CHANNEL_URL = "https://t.me/sunclo_music"


DEFAULT_DISCORD_CLIENT_ID = "1576169443392888882"


class DiscordRPCManager:
    """Отправляет активность «Слушает» в Discord (название, автор, обложка, бар времени, кнопка «Послушать»)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._enabled: bool = False
        self._client_id: str = ""
        self._pipe = None
        self._connected: bool = False
        self._status_text: str = "Отключено"
        self._last_payload_key: Optional[tuple] = None

    @property
    def status_text(self) -> str:
        with self._lock:
            return self._status_text

    def configure(self, enabled: bool, client_id: str) -> None:
        with self._lock:
            changed = (self._enabled != enabled) or (self._client_id != client_id.strip())
            self._enabled = enabled
            self._client_id = client_id.strip()
            if changed:
                self._disconnect_locked()
                self._last_payload_key = None
                if not self._enabled:
                    self._status_text = "Отключено"
                elif not self._client_id:
                    self._status_text = "Укажите Discord App ID (discord.com/developers)"
                else:
                    self._status_text = "Ожидание подключения к Discord..."

    def _disconnect_locked(self) -> None:
        if self._pipe is not None:
            try:
                self._pipe.close()
            except Exception:
                pass
            self._pipe = None
        self._connected = False

    def _send_packet_locked(self, opcode: int, payload: dict) -> None:
        data = json.dumps(payload).encode("utf-8")
        header = struct.pack("<II", opcode, len(data))
        self._pipe.write(header + data)
        self._pipe.flush()

    def _read_packet_locked(self) -> Optional[dict]:
        hdr = self._pipe.read(8)
        if not hdr or len(hdr) < 8:
            return None
        _op, length = struct.unpack("<II", hdr)
        body = self._pipe.read(length)
        return json.loads(body.decode("utf-8", errors="ignore")) if body else None

    def _ensure_connected_locked(self) -> bool:
        if self._connected and self._pipe is not None:
            return True
        if not self._enabled or not self._client_id or sys.platform != "win32":
            return False
        for i in range(10):
            pipe_path = rf"\\.\pipe\discord-ipc-{i}"
            try:
                pipe = open(pipe_path, "r+b", buffering=0)
                self._pipe = pipe
                self._send_packet_locked(0, {"v": 1, "client_id": self._client_id})
                resp = self._read_packet_locked()
                if resp and resp.get("evt") != "ERROR":
                    self._connected = True
                    self._status_text = "Подключено к Discord"
                    return True
                self._disconnect_locked()
            except OSError:
                continue
            except Exception:
                self._disconnect_locked()
        self._status_text = "Discord не запущен или неверный App ID"
        return False

    def update_activity(
        self,
        title: str,
        artist: str,
        pos_sec: float,
        dur_sec: float,
        is_playing: bool,
        cover_url: str = "",
    ) -> None:
        with self._lock:
            if not self._enabled or not self._client_id:
                return
            # Не спамим IPC на каждом кадре: обновляем только при смене трека / паузе / перемотке
            now = time.time()
            start_ms = int((now - pos_sec) * 1000) if is_playing else 0
            end_ms = int((now + max(0.0, dur_sec - pos_sec)) * 1000) if (is_playing and dur_sec > 0) else 0
            key = (title, artist, is_playing, round(start_ms / 2500), round(end_ms / 2500), cover_url)
            if key == self._last_payload_key:
                return
            self._last_payload_key = key

        threading.Thread(
            target=self._push_activity_bg,
            args=(title, artist, start_ms, end_ms, is_playing, cover_url),
            daemon=True,
        ).start()

    def _push_activity_bg(
        self, title: str, artist: str, start_ms: int, end_ms: int, is_playing: bool, cover_url: str
    ) -> None:
        with self._lock:
            if not self._ensure_connected_locked():
                return
            # На первой строке пишем ТОЛЬКО название трека (убираем дублирующее «Исполнитель — »)
            clean_title = (title or "Sunclo").strip()
            clean_artist = (artist or "").strip()
            if clean_artist:
                for sep in (" — ", " - ", " – "):
                    prefix = f"{clean_artist}{sep}"
                    if clean_title.lower().startswith(prefix.lower()):
                        clean_title = clean_title[len(prefix):].strip()
                        break
            activity: dict = {
                "type": 2,  # Listening (показывает музыкальный бар времени в Discord!)
                "details": (clean_title or "Sunclo")[:128],
                "state": (clean_artist or "Sunclo")[:128],
                "assets": {
                    "large_image": cover_url if (cover_url and cover_url.startswith("http")) else "music",
                    "large_text": "Sunclo",
                },
                "buttons": [
                    {"label": "Послушать в Sunclo", "url": "https://t.me/sunclo_music"},
                ],
            }
            if is_playing and start_ms > 0 and end_ms > start_ms:
                activity["timestamps"] = {"start": start_ms, "end": end_ms}

            payload = {
                "cmd": "SET_ACTIVITY",
                "args": {"pid": os.getpid(), "activity": activity},
                "nonce": uuid.uuid4().hex,
            }
            try:
                self._send_packet_locked(1, payload)
                self._read_packet_locked()
            except Exception:
                self._disconnect_locked()
                self._status_text = "Соединение с Discord потеряно"

    def clear_activity(self) -> None:
        with self._lock:
            if not self._connected or self._pipe is None:
                self._last_payload_key = None
                return
            self._last_payload_key = None
        threading.Thread(target=self._clear_bg, daemon=True).start()

    def _clear_bg(self) -> None:
        with self._lock:
            if not self._connected or self._pipe is None:
                return
            try:
                self._send_packet_locked(
                    1,
                    {"cmd": "SET_ACTIVITY", "args": {"pid": os.getpid(), "activity": None}, "nonce": uuid.uuid4().hex},
                )
                self._read_packet_locked()
            except Exception:
                self._disconnect_locked()

    def shutdown(self) -> None:
        with self._lock:
            self._disconnect_locked()


# ---------------------------------------------------------------------------
# Преобразование клавиш <-> Win32 Virtual-Key и GlobalHotkeyManager
# ---------------------------------------------------------------------------

_SPECIAL_VK_MAP: Dict[str, int] = {
    "Space": 0x20, "Tab": 0x09, "Enter": 0x0D, "Backspace": 0x08,
    "Insert": 0x2D, "Delete": 0x2E, "Home": 0x24, "End": 0x23,
    "PageUp": 0x21, "PageDown": 0x22, "Up": 0x26, "Down": 0x28,
    "Left": 0x25, "Right": 0x27,
    "Num+0": 0x60, "Num+1": 0x61, "Num+2": 0x62, "Num+3": 0x63, "Num+4": 0x64,
    "Num+5": 0x65, "Num+6": 0x66, "Num+7": 0x67, "Num+8": 0x68, "Num+9": 0x69,
    "Num+*": 0x6A, "Num++": 0x6B, "Num+-": 0x6D, "Num+.": 0x6E, "Num+/": 0x6F,
    "`": 0xC0, "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD, "\\": 0xDC,
    ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF,
}
for _i in range(1, 13):
    _SPECIAL_VK_MAP[f"F{_i}"] = 0x6F + _i

_QT_KEY_TO_NAME: Dict[int, str] = {
    Qt.Key.Key_Space: "Space", Qt.Key.Key_Tab: "Tab", Qt.Key.Key_Return: "Enter",
    Qt.Key.Key_Enter: "Enter", Qt.Key.Key_Backspace: "Backspace",
    Qt.Key.Key_Insert: "Insert", Qt.Key.Key_Delete: "Delete", Qt.Key.Key_Home: "Home",
    Qt.Key.Key_End: "End", Qt.Key.Key_PageUp: "PageUp", Qt.Key.Key_PageDown: "PageDown",
    Qt.Key.Key_Up: "Up", Qt.Key.Key_Down: "Down", Qt.Key.Key_Left: "Left",
    Qt.Key.Key_Right: "Right", Qt.Key.Key_QuoteLeft: "`", Qt.Key.Key_Minus: "-",
    Qt.Key.Key_Equal: "=", Qt.Key.Key_BracketLeft: "[", Qt.Key.Key_BracketRight: "]",
    Qt.Key.Key_Backslash: "\\", Qt.Key.Key_Semicolon: ";", Qt.Key.Key_Apostrophe: "'",
    Qt.Key.Key_Comma: ",", Qt.Key.Key_Period: ".", Qt.Key.Key_Slash: "/",
}
for _i in range(1, 13):
    _QT_KEY_TO_NAME[getattr(Qt.Key, f"Key_F{_i}")] = f"F{_i}"

_MODIFIER_KEYS = {
    Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt, Qt.Key.Key_Meta, Qt.Key.Key_AltGr,
}


def qt_key_event_to_hotkey(event: QKeyEvent) -> Optional[str]:
    key = event.key()
    if key in _MODIFIER_KEYS or key == Qt.Key.Key_Escape:
        return None
    mods = event.modifiers()
    parts: List[str] = []
    if mods & Qt.KeyboardModifier.ControlModifier:
        parts.append("Ctrl")
    if mods & Qt.KeyboardModifier.AltModifier:
        parts.append("Alt")
    if mods & Qt.KeyboardModifier.ShiftModifier:
        parts.append("Shift")

    is_keypad = bool(mods & Qt.KeyboardModifier.KeypadModifier)
    key_name: Optional[str] = None
    if is_keypad:
        if Qt.Key.Key_0 <= key <= Qt.Key.Key_9:
            key_name = f"Num+{key - Qt.Key.Key_0}"
        elif key == Qt.Key.Key_Asterisk:
            key_name = "Num+*"
        elif key == Qt.Key.Key_Plus:
            key_name = "Num++"
        elif key == Qt.Key.Key_Minus:
            key_name = "Num+-"
        elif key == Qt.Key.Key_Period:
            key_name = "Num+."
        elif key == Qt.Key.Key_Slash:
            key_name = "Num+/"
    if key_name is None:
        if Qt.Key.Key_A <= key <= Qt.Key.Key_Z:
            key_name = chr(key)
        elif Qt.Key.Key_0 <= key <= Qt.Key.Key_9:
            key_name = chr(key)
        elif key in _QT_KEY_TO_NAME:
            key_name = _QT_KEY_TO_NAME[key]
    if not key_name:
        return None
    parts.append(key_name)
    return "+".join(parts)


def parse_hotkey_win32(hotkey: str) -> Optional[Tuple[int, int]]:
    if not hotkey:
        return None
    remaining = hotkey.strip()
    modifiers = MOD_NOREPEAT
    while True:
        if remaining.startswith("Ctrl+"):
            modifiers |= MOD_CONTROL
            remaining = remaining[5:]
        elif remaining.startswith("Alt+"):
            modifiers |= MOD_ALT
            remaining = remaining[4:]
        elif remaining.startswith("Shift+"):
            modifiers |= MOD_SHIFT
            remaining = remaining[6:]
        elif remaining.startswith("Win+"):
            modifiers |= MOD_WIN
            remaining = remaining[4:]
        else:
            break
    key = remaining
    if not key:
        return None
    if key in _SPECIAL_VK_MAP:
        vk = _SPECIAL_VK_MAP[key]
    elif len(key) == 1 and "A" <= key.upper() <= "Z":
        vk = ord(key.upper())
    elif len(key) == 1 and "0" <= key <= "9":
        vk = ord(key)
    else:
        return None
    return modifiers, vk


class _WinHotkeyEventFilter(QAbstractNativeEventFilter):
    def __init__(self, callback):
        super().__init__()
        self._callback = callback

    def nativeEventFilter(self, event_type, message):
        if sys.platform == "win32" and event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY:
                self._callback(int(msg.wParam))
                return True, 0
        return False, 0


class GlobalHotkeyManager(QObject):
    hotkey_triggered = pyqtSignal(str)

    def __init__(self, app: QApplication):
        super().__init__()
        self._app = app
        self._next_id = 1
        self._id_to_action: Dict[int, str] = {}
        self._action_to_id: Dict[str, int] = {}
        self._enabled = sys.platform == "win32"
        if self._enabled:
            self._user32 = ctypes.WinDLL("user32", use_last_error=True)
            self._user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
            self._user32.RegisterHotKey.restype = wintypes.BOOL
            self._user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
            self._user32.UnregisterHotKey.restype = wintypes.BOOL
        else:
            self._user32 = None
        self._filter = _WinHotkeyEventFilter(self._on_wm_hotkey)
        if self._enabled:
            self._app.installNativeEventFilter(self._filter)

    @property
    def is_supported(self) -> bool:
        return self._enabled

    def _on_wm_hotkey(self, hotkey_id: int) -> None:
        action_id = self._id_to_action.get(hotkey_id)
        if action_id:
            self.hotkey_triggered.emit(action_id)

    def register(self, action_id: str, hotkey: str) -> Tuple[bool, str]:
        self.unregister(action_id)
        if not hotkey:
            return True, ""
        if not self._enabled or self._user32 is None:
            return False, "Глобальные горячие клавиши поддерживаются только в Windows."
        parsed = parse_hotkey_win32(hotkey)
        if parsed is None:
            return False, f"Не удалось распознать комбинацию: {hotkey}"
        modifiers, vk = parsed
        hk_id = self._next_id
        self._next_id += 1
        ok = bool(self._user32.RegisterHotKey(None, hk_id, modifiers, vk))
        if not ok:
            return False, f"Комбинация «{hotkey}» уже занята системой или другим приложением."
        self._id_to_action[hk_id] = action_id
        self._action_to_id[action_id] = hk_id
        return True, ""

    def unregister(self, action_id: str) -> None:
        hk_id = self._action_to_id.pop(action_id, None)
        if hk_id is not None:
            self._id_to_action.pop(hk_id, None)
            if self._enabled and self._user32 is not None:
                self._user32.UnregisterHotKey(None, hk_id)

    def unregister_all(self) -> None:
        for action_id in list(self._action_to_id.keys()):
            self.unregister(action_id)
        if self._enabled:
            self._app.removeNativeEventFilter(self._filter)


# ---------------------------------------------------------------------------
# Аудиодвижок (pygame.mixer + перемотка + пауза + предпросмотр)
# ---------------------------------------------------------------------------


class SecondaryAudioOutput:
    """Второй одновременный выход звука через PyAudio (например, CABLE Input / VB-Cable для Discord и игр)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pa = None
        self._stream = None
        self._device_index: Optional[int] = None
        self._device_name: Optional[str] = None
        self._master_volume: float = 0.85
        self._muted: bool = False
        # Список активных голосов: [pad_id, np.ndarray(int16), cursor_samples, pad_volume]
        self._voices: List[list] = []

    @staticmethod
    def list_devices() -> List[Tuple[int, str]]:
        """Возвращает [(device_index, name)] — устройства с VB-Cable / Virtual сверху."""
        try:
            import pyaudio  # type: ignore

            pa = pyaudio.PyAudio()
            seen = set()
            virtuals: List[Tuple[int, str]] = []
            others: List[Tuple[int, str]] = []
            for i in range(pa.get_device_count()):
                info = pa.get_device_info_by_index(i)
                if info.get("maxOutputChannels", 0) < 2:
                    continue
                name = str(info.get("name") or "").strip()
                if not name or name in seen:
                    continue
                seen.add(name)
                low = name.lower()
                if any(k in low for k in ("cable", "virtual", "vb-audio", "voicemeeter")):
                    virtuals.append((i, name))
                else:
                    others.append((i, name))
            pa.terminate()
            return virtuals + others
        except Exception:
            return []

    def set_device(self, device_index: Optional[int], device_name: Optional[str] = None) -> None:
        self.close()
        if device_index is None:
            return
        import numpy as np  # type: ignore
        import pyaudio  # type: ignore

        pa = pyaudio.PyAudio()

        def callback(_in_data, frame_count, _time_info, _status):
            needed = frame_count * CHANNELS
            with self._lock:
                if not self._voices or self._muted or self._master_volume <= 0.001:
                    # Продвигаем курсоры даже в mute, чтобы оставаться в синхроне
                    alive = []
                    for v in self._voices:
                        v[2] += needed
                        if v[2] < len(v[1]):
                            alive.append(v)
                    self._voices = alive
                    return (b"\x00" * (needed * SAMPLE_WIDTH), pyaudio.paContinue)

                mix = np.zeros(needed, dtype=np.float32)
                alive = []
                for v in self._voices:
                    arr = v[1]
                    pos = v[2]
                    rem = len(arr) - pos
                    if rem <= 0:
                        continue
                    take = min(needed, rem)
                    gain = self._master_volume * v[3]
                    mix[:take] += arr[pos : pos + take].astype(np.float32) * gain
                    v[2] = pos + take
                    if v[2] < len(arr):
                        alive.append(v)
                self._voices = alive
                np.clip(mix, -32768.0, 32767.0, out=mix)
                return (mix.astype(np.int16).tobytes(), pyaudio.paContinue)

        try:
            stream = pa.open(
                format=pyaudio.paInt16,
                channels=CHANNELS,
                rate=SAMPLE_RATE,
                output=True,
                output_device_index=device_index,
                frames_per_buffer=1024,
                stream_callback=callback,
            )
            stream.start_stream()
            self._pa = pa
            self._stream = stream
            self._device_index = device_index
            self._device_name = device_name
        except Exception:
            pa.terminate()
            raise

    @property
    def is_active(self) -> bool:
        return self._stream is not None

    def set_master_volume(self, vol: float) -> None:
        with self._lock:
            self._master_volume = max(0.0, min(1.0, vol))

    def set_muted(self, muted: bool) -> None:
        with self._lock:
            self._muted = muted

    def update_pad_volume(self, pad_id: str, pad_vol: float) -> None:
        with self._lock:
            for v in self._voices:
                if v[0] == pad_id:
                    v[3] = max(0.0, min(1.0, pad_vol))

    def play_pcm(self, pad_id: str, raw_pcm: bytes, start_byte: int, pad_vol: float, replace_pad: bool = False) -> None:
        if not self._stream:
            return
        import numpy as np  # type: ignore

        arr = np.frombuffer(raw_pcm, dtype=np.int16)
        start_sample = start_byte // SAMPLE_WIDTH
        if start_sample >= len(arr):
            return
        with self._lock:
            if replace_pad:
                self._voices = [v for v in self._voices if v[0] != pad_id]
            self._voices.append([pad_id, arr, start_sample, max(0.0, min(1.0, pad_vol))])

    def stop_pad(self, pad_id: str) -> None:
        with self._lock:
            self._voices = [v for v in self._voices if v[0] != pad_id]

    def stop_all(self) -> None:
        with self._lock:
            self._voices.clear()

    def close(self) -> None:
        with self._lock:
            self._voices.clear()
        if self._stream is not None:
            try:
                self._stream.stop_stream()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        if self._pa is not None:
            try:
                self._pa.terminate()
            except Exception:
                pass
            self._pa = None
        self._device_index = None
        self._device_name = None


class AudioEngine:
    _RAW_CACHE_MAX = 2  # Ограничение RAM-кэша (LRU): не более 2 декодированных треков одновременно (~75 МБ макс.)

    def __init__(self) -> None:
        self._device_name: Optional[str] = None
        self._master_volume: float = 0.85
        self._muted: bool = False
        self._raw_cache: "OrderedDict[Tuple[str, float], bytes]" = OrderedDict()
        self._active_channels: Dict[str, List[Tuple[pygame.mixer.Channel, float]]] = {}
        self._current: Optional[PlaybackState] = None
        self._naturally_finished_pad_id: Optional[str] = None
        self._preview_channel: Optional[pygame.mixer.Channel] = None
        self._secondary = SecondaryAudioOutput()
        self._init_mixer(None)

    def _init_mixer(self, device_name: Optional[str]) -> None:
        if pygame.mixer.get_init():
            pygame.mixer.quit()
        kwargs = {"frequency": SAMPLE_RATE, "size": -16, "channels": CHANNELS, "buffer": 512}
        if device_name:
            kwargs["devicename"] = device_name
        pygame.mixer.init(**kwargs)
        pygame.mixer.set_num_channels(32)
        self._device_name = device_name
        self._raw_cache.clear()
        self._active_channels.clear()
        self._current = None
        self._preview_channel = None

    @staticmethod
    def list_output_devices() -> List[str]:
        try:
            from pygame._sdl2 import audio as sdl2_audio  # type: ignore

            if not pygame.get_init():
                pygame.init()
            return list(sdl2_audio.get_audio_device_names(False))
        except Exception:
            return []

    def set_output_device(self, device_name: Optional[str]) -> None:
        if device_name == self._device_name:
            return
        self._init_mixer(device_name)

    @property
    def master_volume(self) -> float:
        return self._master_volume

    @property
    def muted(self) -> bool:
        return self._muted

    @staticmethod
    def list_secondary_devices() -> List[Tuple[int, str]]:
        return SecondaryAudioOutput.list_devices()

    def set_secondary_device(self, device_index: Optional[int], device_name: Optional[str] = None) -> None:
        self._secondary.set_device(device_index, device_name)
        self._secondary.set_master_volume(self._master_volume)
        self._secondary.set_muted(self._muted)

    def set_master_volume(self, volume: float) -> None:
        self._master_volume = max(0.0, min(1.0, volume))
        self._secondary.set_master_volume(self._master_volume)
        self._apply_live_volumes()

    def set_muted(self, muted: bool) -> None:
        self._muted = muted
        self._secondary.set_muted(self._muted)
        self._apply_live_volumes()

    def update_pad_volume(self, pad_id: str, pad_volume: float) -> None:
        pad_volume = max(0.0, min(1.0, pad_volume))
        self._secondary.update_pad_volume(pad_id, pad_volume)
        if self._current and self._current.pad_id == pad_id:
            self._current.pad_volume = pad_volume
        entries = self._active_channels.get(pad_id)
        if not entries:
            return
        updated = []
        eff = 0.0 if self._muted else self._master_volume * pad_volume
        for ch, _ in entries:
            if ch.get_busy():
                ch.set_volume(eff)
                updated.append((ch, pad_volume))
        if updated:
            self._active_channels[pad_id] = updated
        else:
            self._active_channels.pop(pad_id, None)

    def _apply_live_volumes(self) -> None:
        for pad_id in list(self._active_channels.keys()):
            alive = []
            for ch, pad_vol in self._active_channels[pad_id]:
                if ch.get_busy():
                    eff = 0.0 if self._muted else self._master_volume * pad_vol
                    ch.set_volume(eff)
                    alive.append((ch, pad_vol))
            if alive:
                self._active_channels[pad_id] = alive
            else:
                self._active_channels.pop(pad_id, None)
        if self._preview_channel and self._preview_channel.get_busy():
            self._preview_channel.set_volume(0.0 if self._muted else self._master_volume)

    def _load_raw_pcm(self, file_path: str) -> bytes:
        path = Path(file_path)
        if not path.is_file():
            raise FileNotFoundError(f"Файл не найден: {file_path}")
        key = (str(path.resolve()), path.stat().st_mtime)
        if key in self._raw_cache:
            self._raw_cache.move_to_end(key)
            return self._raw_cache[key]
        try:
            sound = pygame.mixer.Sound(str(path))
            raw = sound.get_raw()
        except pygame.error as primary_err:
            raw = self._decode_pcm_with_pyav(str(path), primary_err)
        rem = len(raw) % BYTES_PER_FRAME
        if rem:
            raw = raw[:-rem]
        self._raw_cache[key] = raw
        while len(self._raw_cache) > self._RAW_CACHE_MAX:
            self._raw_cache.popitem(last=False)
        return raw

    @staticmethod
    def _decode_pcm_with_pyav(file_path: str, original_error: Exception) -> bytes:
        try:
            import av  # type: ignore

            container = av.open(file_path)
            resampler = av.AudioResampler(format="s16", layout="stereo", rate=SAMPLE_RATE)
            chunks = []
            for frame in container.decode(audio=0):
                for resampled in resampler.resample(frame):
                    chunks.append(resampled.to_ndarray().tobytes())
            container.close()
            if not chunks:
                raise original_error
            return b"".join(chunks)
        except Exception:
            raise original_error

    def _play_pcm_from(
        self, pad_id: str, file_path: str, pad_volume: float, start_sec: float, replace_pad_channel: bool = False
    ) -> PlaybackState:
        raw = self._load_raw_pcm(file_path)
        duration = len(raw) / BYTES_PER_SEC if raw else 0.0
        start_sec = max(0.0, min(start_sec, max(0.0, duration - 0.05)))
        byte_offset = int(start_sec * SAMPLE_RATE) * BYTES_PER_FRAME
        sound = pygame.mixer.Sound(buffer=memoryview(raw)[byte_offset:])

        if replace_pad_channel:
            for ch, _ in self._active_channels.pop(pad_id, []):
                ch.stop()

        channel = pygame.mixer.find_channel(True)
        eff = 0.0 if self._muted else self._master_volume * max(0.0, min(1.0, pad_volume))
        channel.set_volume(eff)
        channel.play(sound)
        self._secondary.play_pcm(pad_id, raw, byte_offset, pad_volume, replace_pad=replace_pad_channel)

        self._active_channels.setdefault(pad_id, []).append((channel, pad_volume))
        state = PlaybackState(
            pad_id=pad_id,
            file_path=file_path,
            pad_volume=pad_volume,
            channel=channel,
            duration=duration,
            offset_sec=start_sec,
            started_at=time.monotonic(),
            paused=False,
            paused_pos=start_sec,
        )
        self._current = state
        return state

    def play(
        self, pad_id: str, file_path: str, pad_volume: float = 1.0, overlap: bool = True, start_sec: float = 0.0
    ) -> PlaybackState:
        if not overlap:
            self.stop_all()
        return self._play_pcm_from(
            pad_id=pad_id,
            file_path=file_path,
            pad_volume=pad_volume,
            start_sec=start_sec,
            replace_pad_channel=not overlap,
        )

    def pause_current(self) -> None:
        st = self._current
        if not st or st.paused:
            return
        st.paused_pos = st.current_position()
        st.paused = True
        st.channel.stop()
        self._secondary.stop_pad(st.pad_id)

    def resume_current(self) -> None:
        st = self._current
        if not st or not st.paused:
            return
        pos = 0.0 if st.paused_pos >= st.duration - 0.05 else st.paused_pos
        self._play_pcm_from(st.pad_id, st.file_path, st.pad_volume, pos, replace_pad_channel=True)

    def toggle_pause_current(self) -> bool:
        st = self._current
        if not st:
            return False
        if st.paused or not st.channel.get_busy():
            if not st.paused:
                st.paused_pos = 0.0
                st.paused = True
            self.resume_current()
            return True
        self.pause_current()
        return False

    def seek_current(self, target_sec: float) -> None:
        st = self._current
        if not st or st.duration <= 0:
            return
        clamped = max(0.0, min(target_sec, max(0.0, st.duration - 0.05)))
        if st.paused:
            st.paused_pos = clamped
            st.offset_sec = clamped
            return
        self._play_pcm_from(st.pad_id, st.file_path, st.pad_volume, clamped, replace_pad_channel=True)

    def skip_current(self, delta_sec: float) -> None:
        if self._current:
            self.seek_current(self._current.current_position() + delta_sec)

    def get_current_playback(self) -> Optional[Tuple[str, float, float, bool, bool]]:
        st = self._current
        if not st:
            return None
        if st.paused:
            return (st.pad_id, st.paused_pos, st.duration, False, True)
        if st.channel.get_busy():
            return (st.pad_id, st.current_position(), st.duration, True, False)
        # Трек естественно доиграл до конца
        self._naturally_finished_pad_id = st.pad_id
        self._current = None
        return None

    def consume_naturally_finished(self) -> Optional[str]:
        pid = self._naturally_finished_pad_id
        self._naturally_finished_pad_id = None
        return pid

    def stop_pad(self, pad_id: str) -> None:
        for ch, _ in self._active_channels.pop(pad_id, []):
            ch.stop()
        self._secondary.stop_pad(pad_id)
        if self._current and self._current.pad_id == pad_id:
            self._current = None
        if self._naturally_finished_pad_id == pad_id:
            self._naturally_finished_pad_id = None

    def stop_all(self) -> None:
        pygame.mixer.stop()
        self._secondary.stop_all()
        self._active_channels.clear()
        self._current = None
        self._naturally_finished_pad_id = None
        self._preview_channel = None

    def play_preview(self, file_path: str) -> None:
        self.stop_preview()
        raw = self._load_raw_pcm(file_path)
        sound = pygame.mixer.Sound(buffer=raw)
        ch = pygame.mixer.find_channel(True)
        ch.set_volume(0.0 if self._muted else self._master_volume)
        ch.play(sound)
        self._preview_channel = ch

    def stop_preview(self) -> None:
        if self._preview_channel:
            self._preview_channel.stop()
            self._preview_channel = None

    def is_preview_playing(self) -> bool:
        return bool(self._preview_channel and self._preview_channel.get_busy())

    def get_playing_pad_ids(self) -> Set[str]:
        playing: Set[str] = set()
        for pad_id in list(self._active_channels.keys()):
            alive = [(ch, vol) for ch, vol in self._active_channels[pad_id] if ch.get_busy()]
            if alive:
                self._active_channels[pad_id] = alive
                playing.add(pad_id)
            else:
                self._active_channels.pop(pad_id, None)
        return playing

    def shutdown(self) -> None:
        self.stop_all()
        self._secondary.close()
        if pygame.mixer.get_init():
            pygame.mixer.quit()


# ---------------------------------------------------------------------------
# Фоновые потоки: Волна/Топ, поиск, обложки, предпрослушивание, скачивание
# ---------------------------------------------------------------------------


def _format_duration_opt(seconds: Optional[float]) -> str:
    if not seconds or seconds <= 0:
        return "--:--"
    return format_time(float(seconds))


class WaveFetchWorker(QThread):
    """Загружает до 100 топ-песен («Волну») и подгружает новые порции при приближении к концу."""

    tracks_ready = pyqtSignal(list, bool)  # (tracks, is_append)
    subtitle_ready = pyqtSignal(str)
    failed = pyqtSignal(str)

    GENRE_QUERIES = {
        "ru_chart": ("", "русские хиты 2025"),
        "en_chart": ("https://api.deezer.com/chart/0/tracks?limit=100", "top hits 2025"),
        "chart": ("https://api.deezer.com/chart/0/tracks?limit=100", "top hits 2025"),
        "cis": ("", "русский рэп поп хиты снг"),
        "en_songs": ("", "english pop hits 2025"),
        "pop": ("", "top pop hits 2025"),
        "rap": ("", "russian rap hip hop"),
        "electro": ("", "electronic dance club"),
        "phonk": ("", "phonk drift"),
        "rock": ("", "rock hits"),
    }

    EXTRA_WAVE_QUERIES = {
        "ru_chart": ["новые русские хиты", "топ музыка россия", "русский поп рэп", "популярные треки 2025", "хиты тик ток россия"],
        "en_chart": ["global hits 2025", "billboard hot 100", "viral english hits", "trending global music"],
        "chart": ["global hits 2025", "viral hits", "billboard top", "trending music"],
        "cis": ["новинки снг", "русский хип хоп 2025", "поп хиты россия", "кальян рэп хиты"],
        "en_songs": ["english pop 2025", "r&b hits", "indie pop english", "top english songs"],
        "pop": ["pop music 2025", "dance pop", "synth pop hits", "new pop"],
        "rap": ["hip hop 2025", "trap hits", "русский рэп новинки", "rap bangers"],
        "electro": ["house music", "edm hits", "techno dance", "club remix"],
        "phonk": ["brazilian phonk", "aggressive phonk", "drift phonk", "memphis phonk"],
        "rock": ["alternative rock", "indie rock", "hard rock hits", "modern rock"],
    }

    def __init__(self, category: str = "ru_chart", offset: int = 0, append_mode: bool = False, cloud: Optional[CloudClient] = None):
        super().__init__()
        self._category = category
        self._offset = offset
        self._append_mode = append_mode
        self._cloud = cloud

    def run(self) -> None:
        try:
            tracks: list = []
            if self._category == "for_you":
                if self._cloud and self._cloud.is_logged_in:
                    try:
                        tracks, sub = self._cloud.get_recommendations(timeout=15.0)
                        if sub and not self.isInterruptionRequested():
                            self.subtitle_ready.emit(sub)
                    except Exception:
                        tracks = []
                else:
                    if not self.isInterruptionRequested():
                        self.subtitle_ready.emit("Войдите в аккаунт для персональных рекомендаций · Показываем Топ России")
                if not tracks:
                    try:
                        tracks = CloudClient().get_chart("ru_chart", timeout=6.0)
                    except Exception:
                        tracks = []
            elif not self._append_mode:
                try:
                    tracks = CloudClient().get_chart(self._category, timeout=4.5)
                except Exception:
                    tracks = []
            if tracks:
                if self._category.startswith("artist:"):
                    artist_name = self._category[7:].strip()
                    tracks = [t for t in tracks if self._artist_participates(artist_name, t.get("artist", ""), t.get("title", ""))]
            elif self._category.startswith("artist:"):
                artist_name = self._category[7:].strip()
                tracks = self._fetch_deezer_query(f'artist:"{artist_name}"', limit=80, index=self._offset if self._append_mode else 0)
                tracks = [t for t in tracks if self._artist_participates(artist_name, t.get("artist", ""), t.get("title", ""))]
                if not tracks:
                    raw_fb = self._fetch_itunes_fallback(limit=60, custom_term=artist_name)
                    tracks = [t for t in raw_fb if self._artist_participates(artist_name, t.get("artist", ""), t.get("title", ""))]
            elif self._append_mode:
                tracks = self._fetch_more_batch()
            elif self._category == "ru_chart":
                tracks = self._fetch_russia_chart()
                if len(tracks) < 100:
                    extra = self._fetch_deezer_query("русские хиты 2025", limit=100)
                    tracks = self._merge_unique(tracks, extra, cap=100)
            else:
                tracks = self._fetch_deezer(limit=100, index=0)
                if not tracks:
                    tracks = self._fetch_itunes_fallback(limit=100)
            if not self.isInterruptionRequested():
                self.tracks_ready.emit(tracks, self._append_mode)
        except Exception as exc:
            if not self.isInterruptionRequested():
                self.failed.emit(str(exc))

    @staticmethod
    def _artist_participates(wanted: str, track_artist: str, track_title: str = "") -> bool:
        """Строгая проверка участия артиста в треке (madk1d != madkid, убирает чужие песни)."""
        w = re.sub(r"\s+", " ", (wanted or "").strip().lower())
        if not w:
            return True
        ta = re.sub(r"\s+", " ", (track_artist or "").strip().lower())
        tt = re.sub(r"\s+", " ", (track_title or "").strip().lower())
        if ta == w:
            return True
        if "&" in w:
            w_parts = [p.strip() for p in re.split(r"\s*&\s*", w) if p.strip()]
            ta_parts = [
                p.strip()
                for p in re.split(r"\s*(?:,|&|;|/|\bfeat\.?|\bft\.?|\bfeaturing|\bwith|\bx|\b×|\bи)\s*", ta)
                if p.strip()
            ]
            if w_parts and all(wp in ta_parts for wp in w_parts):
                return True
        ta_parts = [
            p.strip()
            for p in re.split(r"\s*(?:,|&|;|/|\bfeat\.?|\bft\.?|\bfeaturing|\bwith|\bx|\b×|\bprod\.?)\s*", ta)
            if p.strip()
        ]
        if w in ta_parts:
            return True
        esc = re.escape(w)
        if re.search(rf"(?:feat\.?|ft\.?|featuring|with|x|×)\s+[^)\]]*(?<![a-zа-яё0-9]){esc}(?![a-zа-яё0-9])", tt):
            return True
        return False

    @staticmethod
    def _merge_unique(base: list, extra: list, cap: int = 120) -> list:
        seen = {(t["artist"].lower(), t["title"].lower()) for t in base}
        out = list(base)
        for t in extra:
            k = (t["artist"].lower(), t["title"].lower())
            if k not in seen:
                seen.add(k)
                out.append(t)
                if len(out) >= cap:
                    break
        return out

    def _fetch_more_batch(self) -> list:
        """Подгружает следующую порцию треков (50-100 шт.) для бесконечной Волны."""
        extras = self.EXTRA_WAVE_QUERIES.get(self._category, self.EXTRA_WAVE_QUERIES["chart"])
        batch_idx = (self._offset // 50) % len(extras)
        q = extras[batch_idx]
        tracks = self._fetch_deezer_query(q, limit=60, index=(self._offset % 100))
        if not tracks:
            tracks = self._fetch_itunes_fallback(limit=50, custom_term=q)
        return tracks

    def _fetch_russia_chart(self) -> list:
        """Реальный актуальный Топ-100 чарт России: Яндекс Музыка -> Apple Music RU Most Played."""
        # 1. Яндекс Музыка (Топ-100 чарт РФ)
        try:
            req = urllib.request.Request(
                "https://music.yandex.ru/handlers/main.jsx?what=chart&lang=ru",
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
                    "Accept": "application/json, text/javascript, */*; q=0.01",
                    "Referer": "https://music.yandex.ru/chart",
                    "X-Requested-With": "XMLHttpRequest",
                },
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            chart_positions = (data.get("chartPositions") or [])[:100]
            results = []
            for pos in chart_positions:
                tr = pos.get("track") or pos
                title = str(tr.get("title") or "").strip()
                if not title:
                    continue
                artists = [str(a.get("name") or "").strip() for a in (tr.get("artists") or []) if a.get("name")]
                artist = ", ".join(artists)
                cover_uri = str(tr.get("coverUri") or "")
                cover = f"https://{cover_uri.replace('%%', '400x400')}" if cover_uri else ""
                dur_ms = tr.get("durationMs") or 0
                results.append({
                    "title": title,
                    "artist": artist,
                    "duration": _format_duration_opt(dur_ms / 1000.0 if dur_ms else 0),
                    "thumbnail": cover,
                    "preview_url": "",
                    "search_query": f"{artist} - {title}" if artist else title,
                })
            if results:
                return results
        except Exception:
            pass

        # 2. Резерв: Apple Music Most Played Russia (до 100 песен)
        try:
            req = urllib.request.Request(
                "https://rss.applemarketingtools.com/api/v2/ru/music/most-played/100/songs.json",
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            entries = (data.get("feed") or {}).get("results") or []
            results = []
            for e in entries:
                title = str(e.get("name") or "").strip()
                artist = str(e.get("artistName") or "").strip()
                cover = str(e.get("artworkUrl100") or "")
                if cover:
                    cover = re.sub(r"\d+x\d+bb", "600x600bb", cover)
                if not title:
                    continue
                results.append({
                    "title": title,
                    "artist": artist,
                    "duration": "Чарт РФ",
                    "thumbnail": cover,
                    "preview_url": "",
                    "search_query": f"{artist} - {title}" if artist else title,
                })
            if results:
                return results
        except Exception:
            pass

        return []

    def _fetch_deezer_query(self, query: str, limit: int = 100, index: int = 0) -> list:
        try:
            url = f"https://api.deezer.com/search?{urllib.parse.urlencode({'q': query, 'limit': limit, 'index': index})}"
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            return self._parse_deezer_items(data.get("data") or [])
        except Exception:
            return []

    def _fetch_deezer(self, limit: int = 100, index: int = 0) -> list:
        chart_url, query = self.GENRE_QUERIES.get(self._category, self.GENRE_QUERIES["chart"])
        if chart_url and index == 0:
            url = chart_url
        else:
            url = f"https://api.deezer.com/search?{urllib.parse.urlencode({'q': query, 'limit': limit, 'index': index})}"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        return self._parse_deezer_items(data.get("data") or [])

    @staticmethod
    def _parse_deezer_items(items: list) -> list:
        results = []
        for item in items:
            title = str(item.get("title") or "").strip()
            artist = str((item.get("artist") or {}).get("name") or "").strip()
            album = item.get("album") or {}
            cover = str(album.get("cover_big") or album.get("cover_medium") or album.get("cover") or "")
            preview = str(item.get("preview") or "")
            dur = item.get("duration") or 0
            if not title:
                continue
            results.append({
                "title": title,
                "artist": artist,
                "duration": _format_duration_opt(dur),
                "thumbnail": cover,
                "preview_url": preview,
                "search_query": f"{artist} - {title}" if artist else title,
            })
        return results

    def _fetch_itunes_fallback(self, limit: int = 100, custom_term: str = "") -> list:
        term_map = {
            "ru_chart": "russian hits",
            "chart": "top hits",
            "pop": "pop hits",
            "rap": "hip hop",
            "electro": "electronic dance",
            "phonk": "phonk",
            "rock": "rock hits",
        }
        term = custom_term or term_map.get(self._category, "top hits")
        qs = urllib.parse.urlencode({"term": term, "media": "music", "entity": "song", "limit": limit})
        req = urllib.request.Request(
            f"https://itunes.apple.com/search?{qs}",
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        results = []
        for item in data.get("results") or []:
            title = str(item.get("trackName") or "").strip()
            artist = str(item.get("artistName") or "").strip()
            art = str(item.get("artworkUrl100") or "")
            if art:
                art = re.sub(r"\d+x\d+bb", "600x600bb", art)
            preview = str(item.get("previewUrl") or "")
            ms = item.get("trackTimeMillis") or 0
            if not title:
                continue
            results.append({
                "title": title,
                "artist": artist,
                "duration": _format_duration_opt(ms / 1000.0 if ms else 0),
                "thumbnail": art,
                "preview_url": preview,
                "search_query": f"{artist} - {title}" if artist else title,
            })
        return results


class CoverAutoFetchWorker(QThread):
    """В фоне находит обложки по названию песни И автору."""

    cover_ready = pyqtSignal(str, str)  # (pad_id, cover_path)

    def __init__(self, items: List[Tuple[str, str, str]]):
        super().__init__()
        self._items = items  # (pad_id, title, artist)

    def run(self) -> None:
        for pad_id, title, artist in self._items:
            if self.isInterruptionRequested():
                return
            art_url = find_cover_art_by_title(title, artist)
            if not art_url:
                continue
            saved = download_cover_to_file(art_url, pad_id[:10])
            if saved and not self.isInterruptionRequested():
                self.cover_ready.emit(pad_id, saved)


class SearchTracksWorker(QThread):
    """Единый автопоиск: ищет на SoundCloud, при нехватке результатов автоматически добирает с YouTube и MyInstants."""

    results_ready = pyqtSignal(list)
    failed = pyqtSignal(str)

    def __init__(self, query: str):
        super().__init__()
        self._query = query

    def run(self) -> None:
        try:
            results: List[dict] = []
            seen_titles: Set[str] = set()

            def _add_unique(batch: list) -> None:
                for item in batch:
                    k = f"{item.get('artist', '').lower()}|{item.get('title', '').lower()}"
                    if k not in seen_titles:
                        seen_titles.add(k)
                        results.append(item)

            # 1. SoundCloud (быстро, основная база треков)
            try:
                _add_unique(self._search_ytdlp(f"scsearch8:{self._query}", is_youtube=False))
            except Exception:
                pass

            # 2. Если нашлось мало (< 5) — автоматически доискиваем на YouTube
            if len(results) < 5 and not self.isInterruptionRequested():
                try:
                    _add_unique(self._search_ytdlp(f"ytsearch6:{self._query}", is_youtube=True))
                except Exception:
                    pass

            # 3. Если всё ещё мало (< 4) — проверяем MyInstants (мемы/звуки)
            if len(results) < 4 and not self.isInterruptionRequested():
                try:
                    _add_unique(self._search_myinstants())
                except Exception:
                    pass

            if not self.isInterruptionRequested():
                self.results_ready.emit(results)
        except Exception as exc:
            if not self.isInterruptionRequested():
                self.failed.emit(str(exc))

    def _search_ytdlp(self, search_expr: str, is_youtube: bool) -> list:
        import yt_dlp  # type: ignore

        ydl_opts = {
            "quiet": True, "no_warnings": True, "extract_flat": "in_playlist",
            "skip_download": True, "noplaylist": True, "ignoreerrors": True,
            "socket_timeout": 8, "retries": 1, "extractor_retries": 1, "source_address": "0.0.0.0",
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(search_expr, download=False)
        entries = info.get("entries") or [] if isinstance(info, dict) else []
        results = []
        for e in entries:
            if not e:
                continue
            url = e.get("webpage_url") or e.get("url")
            if is_youtube and url and not str(url).startswith("http"):
                url = f"https://www.youtube.com/watch?v={url}"
            if not url or not str(url).startswith("http"):
                continue
            thumb = e.get("thumbnail") or ""
            if not thumb and isinstance(e.get("thumbnails"), list) and e["thumbnails"]:
                thumb = e["thumbnails"][-1].get("url") or ""
            if is_youtube and not thumb and e.get("id"):
                thumb = f"https://i.ytimg.com/vi/{e['id']}/hqdefault.jpg"
            artist = str(e.get("channel") or e.get("uploader") or "")
            results.append({
                "title": e.get("title") or "Без названия",
                "channel": artist or ("SoundCloud" if not is_youtube else "YouTube"),
                "artist": artist,
                "duration": _format_duration_opt(e.get("duration")),
                "url": str(url),
                "thumbnail": str(thumb),
                "direct": False,
            })
        return results

    def _search_myinstants(self) -> list:
        import html as html_lib

        q = urllib.parse.urlencode({"name": self._query})
        req = urllib.request.Request(
            f"https://www.myinstants.com/en/search/?{q}",
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            body = resp.read().decode("utf-8", errors="ignore")
        pattern = re.compile(
            r"play\('(/media/sounds/[^']+\.mp3)'[^)]*\)[^>]*>.*?"
            r'class="instant-link[^"]*"[^>]*>([^<]+)</a>',
            re.DOTALL,
        )
        results = []
        seen = set()
        for mp3_rel, raw_title in pattern.findall(body):
            url = f"https://www.myinstants.com{mp3_rel}"
            if url in seen:
                continue
            seen.add(url)
            results.append({
                "title": html_lib.unescape(raw_title).strip() or Path(mp3_rel).stem,
                "channel": "MyInstants",
                "artist": "",
                "duration": "SFX",
                "url": url,
                "thumbnail": "",
                "direct": True,
            })
            if len(results) >= 12:
                break
        return results


class ThumbnailLoaderWorker(QThread):
    loaded = pyqtSignal(int, bytes, str)

    def __init__(self, jobs: List[Tuple[int, str, str, str, str]]):
        super().__init__()
        self._jobs = jobs  # (index, thumb_url, track_url, title, artist)

    def run(self) -> None:
        for idx, thumb_url, track_url, title, artist in self._jobs:
            if self.isInterruptionRequested():
                return
            url = thumb_url
            if not url and track_url:
                if "soundcloud.com" in track_url.lower():
                    url = resolve_soundcloud_oembed_thumb(track_url)
                elif "youtube.com/watch" in track_url.lower() or "youtu.be/" in track_url.lower():
                    m = re.search(r"(?:v=|youtu\.be/)([A-Za-z0-9_-]{11})", track_url)
                    if m:
                        url = f"https://i.ytimg.com/vi/{m.group(1)}/hqdefault.jpg"
            if not url and title:
                url = find_cover_art_by_title(title, artist)
            if not url or not url.startswith("http"):
                continue
            try:
                req = urllib.request.Request(
                    url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
                )
                with urllib.request.urlopen(req, timeout=6) as resp:
                    data = resp.read()
                if data and not self.isInterruptionRequested():
                    self.loaded.emit(idx, data, url)
            except Exception:
                continue


def _download_best_full_audio(query_or_url: str, target_dir: Path, prefix: str, uid: str) -> Optional[str]:
    """Ищет и скачивает ПОЛНУЮ песню (>= 50 сек): сначала мгновенно через наш VPS (без VPN), затем локально через yt-dlp."""
    target_dir.mkdir(parents=True, exist_ok=True)
    clean_q = query_or_url
    for pfx in ("scsearch1:", "scsearch5:", "ytsearch1:"):
        if clean_q.startswith(pfx):
            clean_q = clean_q[len(pfx):].strip()
            break

    # 0. Сначала пробуем скачать полную песню с нашего VPS (https://music.satanicvpn.xyz) — работает без VPN и с кэшем!
    try:
        vps_dest = str(target_dir / f"{prefix}_{uid}.mp3")
        vps_res = CloudClient().download_full_audio(vps_dest, query=clean_q, timeout=40.0)
        if vps_res and Path(vps_res).is_file():
            return vps_res
    except Exception:
        pass

    import yt_dlp  # type: ignore

    is_direct_url = clean_q.startswith("http://") or clean_q.startswith("https://")
    candidates: List[str] = [clean_q] if is_direct_url else []

    if not candidates:
        flat_opts = {
            "quiet": True,
            "no_warnings": True,
            "extract_flat": "in_playlist",
            "skip_download": True,
            "noplaylist": True,
            "ignoreerrors": True,
            "socket_timeout": 8,
            "retries": 1,
            "source_address": "0.0.0.0",
        }
        # Собираем до 4 полных кандидатов (>= 50 сек): сначала SoundCloud, затем YouTube
        for search_expr, is_yt in ((f"scsearch8:{clean_q}", False), (f"ytsearch3:{clean_q} audio", True)):
            try:
                with yt_dlp.YoutubeDL(flat_opts) as ydl:
                    info = ydl.extract_info(search_expr, download=False)
                entries = (info.get("entries") or []) if isinstance(info, dict) else []
                for e in entries:
                    if not e:
                        continue
                    dur = e.get("duration") or 0
                    if dur and (dur < 50 or dur > 720):
                        continue
                    u = e.get("webpage_url") or e.get("url")
                    if is_yt and u and not str(u).startswith("http"):
                        u = f"https://www.youtube.com/watch?v={u}"
                    if u and str(u).startswith("http") and str(u) not in candidates:
                        candidates.append(str(u))
                        if len(candidates) >= 5:
                            break
            except Exception:
                continue
            if len(candidates) >= 5:
                break

    if not candidates:
        return None

    def _file_duration_sec(fp: Path) -> float:
        try:
            import av  # type: ignore

            c = av.open(str(fp))
            d = (c.duration / 1_000_000.0) if c.duration else 0.0
            c.close()
            return d
        except Exception:
            return 0.0

    best_fallback: Optional[str] = None
    for idx_c, url in enumerate(candidates):
        sub_uid = f"{uid}_{idx_c}"
        outtmpl = str(target_dir / f"{prefix}_{sub_uid}.%(ext)s")
        dl_opts = {
            "format": "bestaudio/best",
            "outtmpl": outtmpl,
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "socket_timeout": 10,
            "retries": 1,
            "source_address": "0.0.0.0",
        }
        try:
            with yt_dlp.YoutubeDL(dl_opts) as ydl:
                info = ydl.extract_info(url, download=True)
                if isinstance(info, dict) and "entries" in info and info["entries"]:
                    info = info["entries"][0]
                if not info:
                    continue
                prepared = Path(ydl.prepare_filename(info))
            if not prepared.is_file():
                matches = list(target_dir.glob(f"{prefix}_{sub_uid}.*"))
                prepared = matches[0] if matches else None
            if not prepared or not prepared.is_file():
                continue

            actual_dur = _file_duration_sec(prepared)
            if actual_dur >= 45.0 or is_direct_url:
                return str(prepared)

            # Если SoundCloud Go+ всё равно отдал 30-секундный обрывок — пробуем следующий кандидат!
            if best_fallback is None:
                best_fallback = str(prepared)
            else:
                prepared.unlink(missing_ok=True)
        except Exception:
            continue

    return best_fallback


class PreviewTrackWorker(QThread):
    """Загружает аудио для прослушивания: полное (prefer_full=True для Волны) или быстрое превью."""

    ready = pyqtSignal(int, str)
    failed = pyqtSignal(int, str)

    def __init__(
        self,
        row_idx: int,
        url: str,
        direct: bool = False,
        title: str = "",
        artist: str = "",
        prefer_full: bool = False,
        fallback_preview_url: str = "",
    ):
        super().__init__()
        self._row_idx = row_idx
        self._url = url
        self._direct = direct
        self._title = title
        self._artist = artist
        self._prefer_full = prefer_full
        self._fallback_preview_url = fallback_preview_url

    def _download_direct_file(self, url: str, tmp_dir: Path, uid: str) -> str:
        clean_url = url.lower().split("?")[0]
        if clean_url.endswith(".wav"):
            ext = ".wav"
        elif clean_url.endswith(".m4a") or clean_url.endswith(".aac"):
            ext = ".m4a"
        else:
            ext = ".mp3"
        dst = tmp_dir / f"prev_{uid}{ext}"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            dst.write_bytes(resp.read())
        return str(dst)

    def _download_full_ytdlp(self, search_or_url: str, tmp_dir: Path, uid: str) -> Optional[str]:
        return _download_best_full_audio(search_or_url, tmp_dir, "full", uid)

    def run(self) -> None:
        try:
            # 0. Мгновенная проверка сессионного кэша (0 мс)
            cached = get_cached_track(self._url, self._title, self._artist)
            if cached and not self.isInterruptionRequested():
                self.ready.emit(self._row_idx, cached)
                return

            SESSION_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            tmp_dir = SESSION_CACHE_DIR
            uid = uuid.uuid4().hex[:8]

            # Режим ПОЛНОЙ песни (для «Волны» и онлайн-поиска)
            if self._prefer_full:
                try:
                    full_path = self._download_full_ytdlp(self._url, tmp_dir, uid)
                    if full_path and not self.isInterruptionRequested():
                        put_cached_track(full_path, self._url, self._title, self._artist)
                        self.ready.emit(self._row_idx, full_path)
                        return
                except Exception:
                    pass
                fb = self._fallback_preview_url or (find_instant_preview_url(self._title, self._artist) if self._title else "")
                if fb and not self.isInterruptionRequested():
                    dst = self._download_direct_file(fb, tmp_dir, uid)
                    put_cached_track(dst, self._url, self._title, self._artist)
                    if not self.isInterruptionRequested():
                        self.ready.emit(self._row_idx, dst)
                    return
                raise RuntimeError("Не удалось загрузить трек.")

            # 1. Прямая ссылка на аудио (MyInstants и т.п.)
            if self._direct or self._url.lower().split("?")[0].endswith((".mp3", ".wav", ".m4a", ".aac")):
                dst = self._download_direct_file(self._url, tmp_dir, uid)
                put_cached_track(dst, self._url, self._title, self._artist)
                if not self.isInterruptionRequested():
                    self.ready.emit(self._row_idx, dst)
                return

            # 2. Быстрое превью
            if self._title:
                instant_url = find_instant_preview_url(self._title, self._artist)
                if instant_url and not self.isInterruptionRequested():
                    try:
                        dst = self._download_direct_file(instant_url, tmp_dir, uid)
                        put_cached_track(dst, self._url, self._title, self._artist)
                        if not self.isInterruptionRequested():
                            self.ready.emit(self._row_idx, dst)
                        return
                    except Exception:
                        pass

            # 3. Резерв через yt-dlp
            full_path = self._download_full_ytdlp(self._url, tmp_dir, uid)
            if not full_path:
                raise RuntimeError("Не удалось подготовить предпрослушивание.")
            put_cached_track(full_path, self._url, self._title, self._artist)
            if not self.isInterruptionRequested():
                self.ready.emit(self._row_idx, full_path)
        except Exception as exc:
            if not self.isInterruptionRequested():
                self.failed.emit(self._row_idx, str(exc))


class WavePrefetchQueueWorker(QThread):
    """Пока играет песня, в фоне заранее скачивает следующие треки в кэш сессии для мгновенного запуска."""

    track_cached = pyqtSignal(int, str)  # (idx, file_path)

    def __init__(self, jobs: List[Tuple[int, str, str, str, str]]):
        super().__init__()
        self._jobs = jobs  # (idx, search_url, title, artist, fallback_preview_url)

    def run(self) -> None:
        SESSION_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        for idx, search_url, title, artist, fb_url in self._jobs:
            if self.isInterruptionRequested():
                return
            existing = get_cached_track(search_url, title, artist)
            if existing:
                self.track_cached.emit(idx, existing)
                continue
            uid = uuid.uuid4().hex[:8]
            fp: Optional[str] = None
            try:
                fp = _download_best_full_audio(search_url, SESSION_CACHE_DIR, "cache", uid)
            except Exception:
                fp = None

            if not fp and fb_url and not self.isInterruptionRequested():
                try:
                    ext = ".m4a" if fb_url.lower().split("?")[0].endswith(".m4a") else ".mp3"
                    dst = SESSION_CACHE_DIR / f"cache_{uid}{ext}"
                    req = urllib.request.Request(fb_url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
                    with urllib.request.urlopen(req, timeout=8) as resp:
                        dst.write_bytes(resp.read())
                    fp = str(dst)
                except Exception:
                    fp = None

            if fp and not self.isInterruptionRequested():
                put_cached_track(fp, search_url, title, artist)
                self.track_cached.emit(idx, fp)


class PlaylistImportWorker(QThread):
    """Импортирует плейлист по ссылке (Spotify, YouTube, Яндекс Музыка, VK) или из списка строк."""

    progress = pyqtSignal(str, int, int)                      # (status_text, cur, total)
    playlist_ready = pyqtSignal(str)                          # (playlist_name)
    track_imported = pyqtSignal(str, str, str, str, str)      # (pl_name, title, artist, file_path, cover_path)
    finished_all = pyqtSignal(str, int)                       # (pl_name, imported_count)
    failed = pyqtSignal(str)

    def __init__(self, cloud: CloudClient, name_override: str, raw_input: str, limit_mb: int = 2048, download_immediately: bool = True):
        super().__init__()
        self._cloud = cloud
        self._name_override = name_override.strip()
        self._raw = raw_input.strip()
        self._limit_mb = limit_mb
        self._download_immediately = download_immediately

    def _parse_manual_lines(self, text: str) -> List[dict]:
        tracks: List[dict] = []
        for chunk in re.split(r"[\r\n;]+", text):
            line = chunk.strip()
            if not line:
                continue
            if " - " in line:
                artist, title = line.split(" - ", 1)
            elif " — " in line:
                artist, title = line.split(" — ", 1)
            else:
                artist, title = "", line
            artist, title = artist.strip(), title.strip()
            if title:
                tracks.append({"title": title, "artist": artist, "thumbnail": "", "search_query": f"{artist} - {title}" if artist else title})
        return tracks

    def run(self) -> None:
        try:
            self.progress.emit("Разбираем ссылку плейлиста...", 0, 0)
            if self._raw.startswith(("http://", "https://")):
                ok, res = self._cloud.import_playlist(self._raw, timeout=35.0)
                if not ok or not isinstance(res, dict):
                    self.failed.emit(str(res))
                    return
                pl_name = self._name_override or str(res.get("name") or "Импорт плейлиста").strip()
                tracks = res.get("tracks") or []
            else:
                pl_name = self._name_override or "Импорт плейлиста"
                tracks = self._parse_manual_lines(self._raw)

            if not tracks:
                self.failed.emit("Не удалось найти треки для импорта")
                return

            self.playlist_ready.emit(pl_name)
            total = len(tracks)
            imported = 0
            DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
            for idx, tr in enumerate(tracks, 1):
                if self.isInterruptionRequested():
                    break
                title = str(tr.get("title") or "Трек").strip()
                artist = str(tr.get("artist") or "").strip()
                q = str(tr.get("search_query") or f"{artist} - {title}").strip(" -")
                self.progress.emit(f"Загрузка трека {idx}/{total}: {artist} — {title}" if artist else f"Загрузка {idx}/{total}: {title}", idx - 1, total)

                uid = uuid.uuid4().hex[:6]
                if self._download_immediately:
                    fp = _download_best_full_audio(q, DOWNLOADS_DIR, f"imp_{_sanitize_filename(title)[:24]}", uid)
                    if not fp or not Path(fp).is_file():
                        continue
                    final_fp = str(Path(fp).resolve())
                else:
                    # Быстрый онлайн-режим: трек добавляется мгновенно и загружается при воспроизведении через VPS
                    final_fp = f"online:{q}"
                cov_url = str(tr.get("thumbnail") or "") or find_cover_art_by_title(title, artist)
                cov_path = download_cover_to_file(cov_url, uid) if cov_url else ""
                self.track_imported.emit(pl_name, title, artist, final_fp, cov_path)
                imported += 1
                self.progress.emit(f"Добавлено {imported}/{total}: {title}", idx, total)

            self.finished_all.emit(pl_name, imported)
        except Exception as exc:
            self.failed.emit(str(exc))


class DownloadTrackWorker(QThread):
    progress = pyqtSignal(int, str)
    finished_ok = pyqtSignal(str, str, str, str)  # (title, artist, file_path, cover_path)
    failed = pyqtSignal(str)

    def __init__(
        self,
        url: str,
        target_dir: Path,
        title_hint: str = "",
        artist_hint: str = "",
        direct: bool = False,
        thumb_url: str = "",
        thumb_bytes: bytes = b"",
    ):
        super().__init__()
        self._url = url
        self._target_dir = target_dir
        self._title_hint = title_hint
        self._artist_hint = artist_hint
        self._direct = direct
        self._thumb_url = thumb_url
        self._thumb_bytes = thumb_bytes

    def _save_cover(self, uid: str, thumb_url: str = "", title: str = "", artist: str = "") -> str:
        COVERS_DIR.mkdir(parents=True, exist_ok=True)
        data = self._thumb_bytes
        url = thumb_url or self._thumb_url
        if not data and not url and title:
            url = find_cover_art_by_title(title, artist)
        if not data and url and url.startswith("http"):
            try:
                req = urllib.request.Request(
                    url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
                )
                with urllib.request.urlopen(req, timeout=6) as resp:
                    data = resp.read()
            except Exception:
                data = b""
        if not data:
            return ""
        dst = COVERS_DIR / f"cover_{uid}.jpg"
        try:
            dst.write_bytes(data)
            return str(dst.resolve())
        except OSError:
            return ""

    def run(self) -> None:
        try:
            self._target_dir.mkdir(parents=True, exist_ok=True)
            is_direct_audio = self._direct or self._url.lower().split("?")[0].endswith((".mp3", ".wav"))
            if is_direct_audio:
                self._download_direct()
            else:
                self._download_ytdlp()
        except Exception as exc:
            if not self.isInterruptionRequested():
                self.failed.emit(str(exc))

    def _download_direct(self) -> None:
        self.progress.emit(20, "Скачивание аудиофайла...")
        req = urllib.request.Request(
            self._url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
        )
        ext = ".wav" if self._url.lower().split("?")[0].endswith(".wav") else ".mp3"
        uid = uuid.uuid4().hex[:6]
        title = self._title_hint or Path(self._url.split("?")[0]).stem or "Звук"
        dst = self._target_dir / f"{_sanitize_filename(title)}_{uid}{ext}"
        with urllib.request.urlopen(req, timeout=12) as resp:
            dst.write_bytes(resp.read())
        cover_path = self._save_cover(uid, title=title, artist=self._artist_hint)
        self.progress.emit(100, "Готово!")
        if not self.isInterruptionRequested():
            self.finished_ok.emit(title, self._artist_hint, str(dst.resolve()), cover_path)

    def _download_ytdlp(self) -> None:
        import yt_dlp  # type: ignore

        ffmpeg_path = shutil.which("ffmpeg")
        uid = uuid.uuid4().hex[:6]

        def hook(d: dict) -> None:
            status = d.get("status")
            if status == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                done = d.get("downloaded_bytes") or 0
                pct = int(done * 82 / total) if total else 35
                self.progress.emit(max(5, min(82, pct)), "Скачивание аудио...")
            elif status == "finished":
                self.progress.emit(88, "Конвертация в MP3...")

        outtmpl = str(self._target_dir / f"%(title).70s_{uid}.%(ext)s")
        ydl_opts: dict = {
            "format": "bestaudio/best", "outtmpl": outtmpl, "noplaylist": True,
            "quiet": True, "no_warnings": True, "socket_timeout": 12,
            "retries": 2, "fragment_retries": 2, "extractor_retries": 1,
            "source_address": "0.0.0.0", "progress_hooks": [hook],
        }
        if ffmpeg_path:
            ydl_opts["ffmpeg_location"] = str(Path(ffmpeg_path).parent)
            ydl_opts["postprocessors"] = [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}]

        self.progress.emit(5, "Получение информации о треке...")
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(self._url, download=True)
            if isinstance(info, dict) and "entries" in info and info["entries"]:
                info = info["entries"][0]
            title = (info.get("title") if isinstance(info, dict) else None) or self._title_hint or "Новый трек"
            artist = self._artist_hint or (str(info.get("uploader") or info.get("channel") or "") if isinstance(info, dict) else "")
            info_thumb = ""
            if isinstance(info, dict):
                info_thumb = str(info.get("thumbnail") or "")
                if not info_thumb and isinstance(info.get("thumbnails"), list):
                    for t in reversed(info["thumbnails"]):
                        if isinstance(t, dict) and t.get("url"):
                            info_thumb = str(t["url"])
                            break
            if not info_thumb and "soundcloud.com" in self._url.lower():
                info_thumb = resolve_soundcloud_oembed_thumb(self._url)
            if info_thumb and ("soundcloud.com" in info_thumb.lower() or "sndcdn.com" in info_thumb.lower()):
                info_thumb = re.sub(r"-(large|t200x200|t300x300)\.", "-t500x500.", info_thumb)
            prepared = Path(ydl.prepare_filename(info))

        mp3_candidate = prepared.with_suffix(".mp3")
        if mp3_candidate.is_file():
            final_path = mp3_candidate
        elif prepared.is_file():
            final_path = self._convert_to_wav_pyav(prepared)
            try:
                prepared.unlink(missing_ok=True)
            except OSError:
                pass
        else:
            matches = list(self._target_dir.glob(f"*_{uid}.mp3")) or list(self._target_dir.glob(f"*_{uid}.*"))
            if not matches:
                raise RuntimeError("Скачанный файл не найден на диске.")
            final_path = matches[0]
            if final_path.suffix.lower() not in SUPPORTED_EXTS:
                converted = self._convert_to_wav_pyav(final_path)
                try:
                    final_path.unlink(missing_ok=True)
                except OSError:
                    pass
                final_path = converted

        self.progress.emit(95, "Сохранение обложки...")
        cover_path = self._save_cover(uid, info_thumb, title=title, artist=artist)
        self.progress.emit(100, "Готово!")
        if not self.isInterruptionRequested():
            self.finished_ok.emit(title, artist, str(final_path.resolve()), cover_path)

    @staticmethod
    def _convert_to_wav_pyav(src: Path) -> Path:
        import av  # type: ignore
        import wave

        dst = src.with_suffix(".wav")
        container = av.open(str(src))
        resampler = av.AudioResampler(format="s16", layout="stereo", rate=SAMPLE_RATE)
        with wave.open(str(dst), "wb") as wf:
            wf.setnchannels(CHANNELS)
            wf.setsampwidth(SAMPLE_WIDTH)
            wf.setframerate(SAMPLE_RATE)
            for frame in container.decode(audio=0):
                for resampled in resampler.resample(frame):
                    wf.writeframes(resampled.to_ndarray().tobytes())
        container.close()
        return dst


# ---------------------------------------------------------------------------
# Кастомные UI-компоненты
# ---------------------------------------------------------------------------


class ClickJumpSlider(QSlider):
    """Слайдер перемотки с переходом по клику и живой волновой анимацией прогресса (как в игровом HUD)."""

    def __init__(self, orientation=Qt.Orientation.Horizontal, parent: Optional[QWidget] = None):
        super().__init__(orientation, parent)
        self._anim_playing: bool = False
        self._anim_phase: float = 0.0
        self.setFixedHeight(20)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_anim(self, playing: bool, phase: float) -> None:
        if self._anim_playing != playing or (playing and self._anim_phase != phase):
            self._anim_playing = playing
            self._anim_phase = phase
            self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            margin = 7
            span = max(1, self.width() - margin * 2)
            ratio = max(0.0, min(1.0, (event.position().x() - margin) / span))
            val = int(round(self.minimum() + ratio * (self.maximum() - self.minimum())))
            self.setValue(val)
            self.sliderMoved.emit(val)
        super().mousePressEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = float(self.width())
        h = float(self.height())
        cy = h / 2.0
        margin = 7.0
        track_w = max(1.0, w - margin * 2.0)
        rng = max(1, self.maximum() - self.minimum())
        ratio = max(0.0, min(1.0, (self.value() - self.minimum()) / float(rng)))
        fill_w = track_w * ratio
        knob_x = margin + fill_w

        # Фон дорожки
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(ACTIVE_THEME.border))
        p.drawRoundedRect(QRectF(margin, cy - 2.0, track_w, 4.0), 2.0, 2.0)

        accent = QColor(ACTIVE_THEME.accent)
        # Заполненная часть: при воспроизведении рисуем живую волну (как в игровом режиме HUD!)
        if fill_w > 1.5:
            if self._anim_playing:
                grad = QLinearGradient(margin, cy, knob_x, cy)
                grad.setColorAt(0.0, accent)
                grad.setColorAt(0.6, accent.lighter(125))
                grad.setColorAt(1.0, QColor("#FFFFFF"))
                wave_path = QPainterPath()
                steps = max(8, int(fill_w / 3.0))
                for i in range(steps + 1):
                    t = i / float(steps)
                    x = margin + fill_w * t
                    # Мягкое затухание амплитуды у краёв
                    env = math.sin(t * math.pi)
                    amp = 2.6 * env
                    y = cy + math.sin(x * 0.14 - self._anim_phase * 2.1) * amp
                    if i == 0:
                        wave_path.moveTo(x, y)
                    else:
                        wave_path.lineTo(x, y)
                # Мягкое свечение под волной
                glow = QColor(accent.red(), accent.green(), accent.blue(), 85)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(glow, 6.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawPath(wave_path)
                # Основная линия волны
                p.setPen(QPen(QBrush(grad), 3.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawPath(wave_path)
            else:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(accent)
                p.drawRoundedRect(QRectF(margin, cy - 2.0, fill_w, 4.0), 2.0, 2.0)

        # Круглый бегунок
        r = 6.0 if self._anim_playing else 5.2
        if self._anim_playing:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 75))
            p.drawEllipse(QPointF(knob_x, cy), r + 3.0, r + 3.0)
        p.setBrush(QColor("#FFFFFF"))
        p.setPen(QPen(accent, 1.8))
        p.drawEllipse(QPointF(knob_x, cy), r, r)
        p.end()


class ToggleSwitch(QWidget):
    toggled = pyqtSignal(bool)

    def __init__(self, checked: bool = True, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._checked = checked
        self.setFixedSize(38, 22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, checked: bool) -> None:
        if self._checked != checked:
            self._checked = checked
            self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._checked = not self._checked
            self.update()
            self.toggled.emit(self._checked)
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = QRectF(1, 1, self.width() - 2, self.height() - 2)
        accent = QColor(ACTIVE_THEME.accent)
        bg = accent if self._checked else QColor(ACTIVE_THEME.border)
        p.setPen(QPen(accent.lighter(120) if self._checked else QColor(ACTIVE_THEME.border), 1))
        p.setBrush(bg)
        p.drawRoundedRect(track, 10, 10)
        knob_d = 16
        kx = self.width() - knob_d - 3 if self._checked else 3
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QRectF(kx, 3, knob_d, knob_d))
        p.end()


class TrackResultRow(QWidget):
    preview_clicked = pyqtSignal(int)
    download_clicked = pyqtSignal(int)

    def __init__(
        self,
        index: int,
        data: dict,
        dl_label: str = " Скачать",
        show_rank: bool = False,
        subtle_add: bool = False,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._index = index
        self._is_playing = False
        self._is_loading = False
        self._color = PAD_COLORS[index % len(PAD_COLORS)]
        self.setFixedHeight(68)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(12)

        if show_rank:
            self._rank_lbl = QLabel(f"{index + 1:02d}")
            self._rank_lbl.setObjectName("TrackRank")
            self._rank_lbl.setFixedWidth(32)
            self._rank_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(self._rank_lbl)
        else:
            self._rank_lbl = None

        self._cover_lbl = QLabel()
        self._cover_lbl.setFixedSize(48, 48)
        self._cover_lbl.setPixmap(make_placeholder_cover(self._color, 48, 10))
        layout.addWidget(self._cover_lbl)

        text_col = QVBoxLayout()
        text_col.setSpacing(2)
        text_col.setContentsMargins(0, 2, 0, 2)

        title = QLabel(data.get("title", "Без названия"))
        title.setObjectName("ResultTitle")
        title.setToolTip(data.get("title", ""))
        text_col.addWidget(title)

        sub_text = str(data.get("artist") or data.get("channel") or "")
        sub = QLabel(sub_text)
        sub.setObjectName("MutedLabel")
        text_col.addWidget(sub)
        layout.addLayout(text_col, 1)

        dur = str(data.get("duration") or "")
        if dur:
            dur_lbl = QLabel(dur)
            dur_lbl.setObjectName("TimeLabel")
            dur_lbl.setFixedWidth(48)
            dur_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            layout.addWidget(dur_lbl)

        self._preview_btn = QPushButton()
        self._preview_btn.setFixedSize(36, 36)
        self._preview_btn.setObjectName("RowActionBtn")
        self._preview_btn.setToolTip("Слушать")
        self._preview_btn.setIcon(make_icon("play", ACTIVE_THEME.text, 15))
        self._preview_btn.setIconSize(QSize(15, 15))
        self._preview_btn.clicked.connect(lambda: self.preview_clicked.emit(self._index))
        layout.addWidget(self._preview_btn)

        self._dl_btn = QPushButton(dl_label)
        self._dl_btn.setFixedHeight(34)
        self._dl_btn.setObjectName("SubtleAddBtn" if subtle_add else "PrimaryBtn")
        self._dl_btn.setIcon(make_icon("plus" if subtle_add else "download", ACTIVE_THEME.text if subtle_add else "#FFFFFF", 14))
        self._dl_btn.setIconSize(QSize(14, 14))
        self._dl_btn.setToolTip("Сохранить на мою панель")
        self._dl_btn.clicked.connect(lambda: self.download_clicked.emit(self._index))
        layout.addWidget(self._dl_btn)

    def set_thumbnail_bytes(self, img_bytes: bytes) -> None:
        raw = QPixmap()
        if raw.loadFromData(img_bytes):
            self._cover_lbl.setPixmap(make_rounded_pixmap(raw, 48, 10))

    def set_preview_state(self, state: str) -> None:
        self._is_playing = (state == "playing")
        self._is_loading = (state == "loading")
        if self._is_playing:
            self._preview_btn.setIcon(make_icon("pause", "#FFFFFF", 14))
            self._preview_btn.setToolTip("Остановить")
            self._preview_btn.setStyleSheet(
                f"background-color: {ACTIVE_THEME.accent}; border: none; border-radius: 18px;"
            )
            if self._rank_lbl:
                self._rank_lbl.setText("▶")
                self._rank_lbl.setStyleSheet(f"color: {ACTIVE_THEME.accent}; font-weight: 800;")
        elif self._is_loading:
            self._preview_btn.setIcon(make_icon("wave", ACTIVE_THEME.accent, 15))
            self._preview_btn.setToolTip("Загрузка...")
            self._preview_btn.setStyleSheet(
                f"background-color: transparent; border: 1.5px solid {ACTIVE_THEME.accent}; border-radius: 18px;"
            )
        else:
            self._preview_btn.setIcon(make_icon("play", ACTIVE_THEME.text, 15))
            self._preview_btn.setToolTip("Слушать")
            self._preview_btn.setStyleSheet("border-radius: 18px;")
            if self._rank_lbl:
                self._rank_lbl.setText(f"{self._index + 1:02d}")
                self._rank_lbl.setStyleSheet("")
        self.update()

    def set_busy(self, busy: bool) -> None:
        self._dl_btn.setEnabled(not busy)

    def paintEvent(self, event) -> None:
        if self._is_playing or self._is_loading:
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            accent = QColor(ACTIVE_THEME.accent)
            r = QRectF(1.5, 1.5, self.width() - 3.0, self.height() - 3.0)
            p.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 42 if self._is_playing else 22))
            p.setPen(QPen(accent, 2.0 if self._is_playing else 1.2))
            p.drawRoundedRect(r, 10.0, 10.0)
            p.end()
        super().paintEvent(event)


# ---------------------------------------------------------------------------
# Страница «Волна / Топ песен»
# ---------------------------------------------------------------------------


class WavePage(QWidget):
    """Переработанная страница чарта / подборки / исполнителя в стиле Spotify."""

    add_track_to_board = pyqtSignal(str, str, str, str)   # (title, artist, file_path, cover_path)
    wave_play_requested = pyqtSignal(int, dict, str, bytes)  # (idx, track_dict, file_path, thumb_bytes)
    wave_stop_requested = pyqtSignal()
    back_requested = pyqtSignal()
    subscribe_toggled = pyqtSignal(str)

    CATEGORIES = [
        ("ru_chart", "Топ России"),
        ("en_chart", "Англ. топ"),
        ("cis", "СНГ"),
        ("en_songs", "Англоязычные"),
        ("phonk", "Фонк"),
        ("electro", "Электроника"),
    ]

    def __init__(self, audio: AudioEngine, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._audio = audio
        self._category = "ru_chart"
        self._current_artist_name = ""
        self._tracks: List[dict] = []
        self._rows: Dict[int, TrackResultRow] = {}
        self._thumb_bytes: Dict[int, bytes] = {}
        self._preview_cache: Dict[int, str] = {}
        self._playing_idx: Optional[int] = None
        self._last_wave_idx: Optional[int] = None
        self._wave_autoplay = False

        self._fetch_worker: Optional[WaveFetchWorker] = None
        self._thumb_worker: Optional[ThumbnailLoaderWorker] = None
        self._preview_worker: Optional[PreviewTrackWorker] = None
        self._prefetch_worker: Optional[WavePrefetchQueueWorker] = None
        self._dl_worker: Optional[DownloadTrackWorker] = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 16, 24, 14)
        layout.setSpacing(12)

        # Верхняя строка: кнопка «← Главная»
        nav_row = QHBoxLayout()
        nav_row.setSpacing(8)
        self._back_btn = QPushButton("  К чартам")
        self._back_btn.setIcon(make_ui_icon("back", "#E4E4E7", 15))
        self._back_btn.setFixedHeight(32)
        self._back_btn.clicked.connect(self.back_requested.emit)
        nav_row.addWidget(self._back_btn)
        nav_row.addStretch()
        layout.addLayout(nav_row)

        # Hero-баннер подборки / чарта / исполнителя в стиле Spotify
        hero = QFrame()
        hero.setObjectName("WaveHero")
        hero.setFixedHeight(136)
        hl = QHBoxLayout(hero)
        hl.setContentsMargins(20, 16, 20, 16)
        hl.setSpacing(18)

        self._hero_cover = QLabel()
        self._hero_cover.setFixedSize(98, 98)
        self._hero_cover.setPixmap(make_gradient_tile("#EF4444", "#3B82F6", size=98, radius=12.0, glyph="RU TOP"))
        hl.addWidget(self._hero_cover)

        hero_left = QVBoxLayout()
        hero_left.setSpacing(4)
        self._hero_tag = QLabel("ЧАРТ · ПОДБОРКА")
        self._hero_tag.setObjectName("ProfileTag")
        hero_left.addWidget(self._hero_tag)

        self._hero_title = QLabel("Топ чартов России")
        self._hero_title.setObjectName("HeroTitle")
        hero_left.addWidget(self._hero_title)

        self._status_lbl = QLabel("Главные хиты прямо сейчас")
        self._status_lbl.setObjectName("HeroSub")
        hero_left.addWidget(self._status_lbl)
        hl.addLayout(hero_left, 1)

        actions_col = QVBoxLayout()
        actions_col.setSpacing(8)
        actions_col.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        top_acts = QHBoxLayout()
        top_acts.setSpacing(8)
        self._wave_btn = QPushButton("  Слушать")
        self._wave_btn.setObjectName("PrimaryBtn")
        self._wave_btn.setIcon(make_icon("play", "#FFFFFF", 15))
        self._wave_btn.setFixedHeight(38)
        self._wave_btn.setMinimumWidth(134)
        self._wave_btn.clicked.connect(self._toggle_wave_autoplay)
        top_acts.addWidget(self._wave_btn)

        self._sub_btn = QPushButton("Подписаться")
        self._sub_btn.setFixedHeight(38)
        self._sub_btn.setVisible(False)
        self._sub_btn.clicked.connect(lambda: self.subscribe_toggled.emit(self._current_artist_name))
        top_acts.addWidget(self._sub_btn)
        actions_col.addLayout(top_acts)

        bot_acts = QHBoxLayout()
        bot_acts.setSpacing(8)
        bot_acts.addStretch()
        self._locate_btn = QPushButton()
        self._locate_btn.setIcon(make_icon("locate", ACTIVE_THEME.accent, 16))
        self._locate_btn.setIconSize(QSize(16, 16))
        self._locate_btn.setFixedSize(34, 34)
        self._locate_btn.setToolTip("Пролистать к играющей песне")
        self._locate_btn.clicked.connect(self.scroll_to_playing)
        bot_acts.addWidget(self._locate_btn)

        refresh_btn = QPushButton("Обновить")
        refresh_btn.setFixedHeight(34)
        refresh_btn.clicked.connect(self.load_current_category)
        bot_acts.addWidget(refresh_btn)
        actions_col.addLayout(bot_acts)

        hl.addLayout(actions_col)
        layout.addWidget(hero)

        self._progress = QProgressBar()
        self._progress.setFixedHeight(6)
        self._progress.setTextVisible(False)
        self._progress.setVisible(False)
        layout.addWidget(self._progress)

        self._list = QListWidget()
        self._list.setObjectName("ResultsList")
        self._list.setSpacing(4)
        self._list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self._list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self._list.verticalScrollBar().setSingleStep(18)
        self._list.verticalScrollBar().valueChanged.connect(self._on_scroll_changed)
        layout.addWidget(self._list, 1)

        self._loaded_once = False
        self._loading_more = False
        self._cloud: Optional[CloudClient] = None
        self._custom_subtitle: str = ""

    def set_cloud(self, cloud: Optional[CloudClient]) -> None:
        self._cloud = cloud

    def _on_subtitle_ready(self, text: str) -> None:
        self._custom_subtitle = text
        if text:
            self._status_lbl.setText(text)

    def open_collection(
        self,
        category_id: str,
        title: str,
        subtitle: str,
        c1: str = "#6366F1",
        c2: str = "#8B5CF6",
        glyph: str = "",
        is_artist: bool = False,
        subscribed: bool = False,
        collage_paths: Optional[List[str]] = None,
        photo_path: str = "",
    ) -> None:
        self._category = category_id
        self._custom_subtitle = ""
        self._current_artist_name = title if is_artist else ""
        if category_id == "for_you":
            self._hero_tag.setText("ПЕРСОНАЛЬНАЯ ВОЛНА")
        else:
            self._hero_tag.setText("ИСПОЛНИТЕЛЬ" if is_artist else "ЧАРТ · ПОДБОРКА")
        self._hero_title.setText(title)
        self._status_lbl.setText(subtitle)
        if is_artist and photo_path and Path(photo_path).is_file():
            self._hero_cover.setPixmap(load_rounded_tile(photo_path, size=98, radius=49.0, c1=c1, c2=c2, circle=True))
        elif not is_artist and collage_paths:
            self._hero_cover.setPixmap(make_collage_2x2_pixmap(collage_paths, size=98, radius=12.0, c1=c1, c2=c2))
        else:
            initials = glyph or "".join(w[0] for w in title.split()[:2]).upper()
            self._hero_cover.setPixmap(make_gradient_tile(c1, c2, size=98, radius=12.0, glyph=initials, circle=is_artist))
        self._sub_btn.setVisible(is_artist)
        self.set_subscribed_state(subscribed)
        self._loaded_once = True
        self.load_current_category()

    def set_subscribed_state(self, subscribed: bool) -> None:
        self._sub_btn.setText("✓ Вы подписаны" if subscribed else "+ Подписаться")
        self._sub_btn.setObjectName("AccentOutlineBtn" if subscribed else "")
        self._sub_btn.style().unpolish(self._sub_btn)
        self._sub_btn.style().polish(self._sub_btn)

    def play_next_wave_track(self, shuffle: bool = False, step: int = 1) -> bool:
        if not self._tracks:
            return False
        cur = self._playing_idx if self._playing_idx is not None else self._last_wave_idx
        if shuffle and len(self._tracks) > 1:
            choices = [i for i in range(len(self._tracks)) if i != cur]
            nxt = random.choice(choices)
        else:
            base = -1 if cur is None else cur
            nxt = (base + step) % len(self._tracks)
        self._on_play_clicked(nxt, force_play=True)
        return True

    def scroll_to_playing(self) -> None:
        idx = self._playing_idx if self._playing_idx is not None else self._last_wave_idx
        if idx is not None and 0 <= idx < self._list.count():
            item = self._list.item(idx)
            if item:
                self._list.scrollToItem(item, QAbstractItemView.ScrollHint.PositionAtCenter)

    def clear_playing_indicator(self) -> None:
        if self._playing_idx is not None and self._playing_idx in self._rows:
            self._rows[self._playing_idx].set_preview_state("idle")
        self._playing_idx = None

    def _prefetch_upcoming_tracks(self, start_idx: int, count: int = 4) -> None:
        """Пока играет текущая песня, заранее скачивает в кэш следующие несколько треков."""
        if not self._tracks:
            return
        jobs: List[Tuple[int, str, str, str, str]] = []
        n = len(self._tracks)
        for offset in range(1, min(count + 1, n)):
            idx = (start_idx + offset) % n
            if idx in self._preview_cache and Path(self._preview_cache[idx]).is_file():
                continue
            t = self._tracks[idx]
            jobs.append((
                idx,
                f"scsearch1:{t['search_query']}",
                t["title"],
                t["artist"],
                str(t.get("preview_url") or ""),
            ))
        if not jobs:
            return
        if self._prefetch_worker and self._prefetch_worker.isRunning():
            self._prefetch_worker.requestInterruption()
            self._prefetch_worker.terminate()
        self._prefetch_worker = WavePrefetchQueueWorker(jobs)
        self._prefetch_worker.track_cached.connect(lambda idx, fp: self._preview_cache.__setitem__(idx, fp))
        self._prefetch_worker.start()

    def ensure_loaded(self) -> None:
        if not self._loaded_once:
            self._loaded_once = True
            self.load_current_category()

    def _select_category(self, cat_id: str) -> None:
        self._category = cat_id
        self.load_current_category()

    def _on_scroll_changed(self, value: int) -> None:
        sb = self._list.verticalScrollBar()
        if sb.maximum() > 0 and value >= sb.maximum() * 0.85:
            self._load_more_tracks()

    def _load_more_tracks(self) -> None:
        if self._category == "for_you":
            return
        if self._loading_more or not self._tracks or (self._fetch_worker and self._fetch_worker.isRunning()):
            return
        self._loading_more = True
        self._status_lbl.setText(f"Треков в волне: {len(self._tracks)} · Подгружаем ещё...")
        self._fetch_worker = WaveFetchWorker(self._category, offset=len(self._tracks), append_mode=True, cloud=self._cloud)
        self._fetch_worker.tracks_ready.connect(self._on_tracks_ready)
        self._fetch_worker.failed.connect(self._on_load_more_err)
        self._fetch_worker.start()

    def _on_load_more_err(self, _err: str) -> None:
        self._loading_more = False

    def load_current_category(self) -> None:
        self._stop_wave_preview()
        self._loading_more = False
        self._custom_subtitle = ""
        if self._fetch_worker and self._fetch_worker.isRunning():
            self._fetch_worker.requestInterruption()
            self._fetch_worker.terminate()
        if self._thumb_worker and self._thumb_worker.isRunning():
            self._thumb_worker.requestInterruption()

        self._list.clear()
        self._rows.clear()
        self._tracks.clear()
        self._thumb_bytes.clear()
        self._preview_cache.clear()
        self._progress.setVisible(True)
        self._progress.setRange(0, 0)
        self._status_lbl.setText(
            "Подбираем «Мою Волну» под ваш вкус..." if self._category == "for_you" else "Загрузка Топ-100 песен..."
        )

        self._fetch_worker = WaveFetchWorker(self._category, offset=0, append_mode=False, cloud=self._cloud)
        self._fetch_worker.tracks_ready.connect(self._on_tracks_ready)
        self._fetch_worker.subtitle_ready.connect(self._on_subtitle_ready)
        self._fetch_worker.failed.connect(self._on_error)
        self._fetch_worker.start()

    def _on_tracks_ready(self, tracks: list, is_append: bool = False) -> None:
        self._progress.setVisible(False)
        self._progress.setRange(0, 100)
        self._loading_more = False

        if not is_append:
            self._tracks = []
            self._list.clear()
            self._rows.clear()

        existing_keys = {(t["artist"].lower(), t["title"].lower()) for t in self._tracks}
        new_items = []
        for t in tracks:
            k = (t["artist"].lower(), t["title"].lower())
            if k not in existing_keys:
                existing_keys.add(k)
                new_items.append(t)

        start_idx = len(self._tracks)
        self._tracks.extend(new_items)

        thumb_jobs: List[Tuple[int, str, str, str, str]] = []
        for offset, t in enumerate(new_items):
            idx = start_idx + offset
            row = TrackResultRow(idx, t, dl_label=" На панель", show_rank=True, subtle_add=True)
            row.preview_clicked.connect(self._on_play_clicked)
            row.download_clicked.connect(self._on_add_clicked)

            item = QListWidgetItem(self._list)
            item.setSizeHint(QSize(0, 70))
            self._list.addItem(item)
            self._list.setItemWidget(item, row)
            self._rows[idx] = row
            thumb_jobs.append((idx, str(t.get("thumbnail") or ""), "", str(t.get("title") or ""), str(t.get("artist") or "")))

        if thumb_jobs:
            if self._thumb_worker and self._thumb_worker.isRunning():
                self._thumb_worker.requestInterruption()
                self._thumb_worker.terminate()
                self._thumb_worker.wait(200)
            self._thumb_worker = ThumbnailLoaderWorker(thumb_jobs)
            self._thumb_worker.loaded.connect(self._on_thumb_loaded)
            self._thumb_worker.start()

        if self._category == "for_you" and self._custom_subtitle:
            self._status_lbl.setText(f"{self._custom_subtitle} · {len(self._tracks)} треков")
        else:
            self._status_lbl.setText(f"В волне {len(self._tracks)} треков · Обновляется автоматически у конца списка")
        if not is_append and self._tracks:
            self._prefetch_upcoming_tracks(-1, count=3)

    def _on_thumb_loaded(self, idx: int, data: bytes, resolved_url: str) -> None:
        self._thumb_bytes[idx] = data
        if idx < len(self._tracks) and resolved_url:
            self._tracks[idx]["thumbnail"] = resolved_url
        if idx in self._rows:
            self._rows[idx].set_thumbnail_bytes(data)

    def _toggle_wave_autoplay(self) -> None:
        if self._wave_autoplay:
            self._wave_autoplay = False
            self._wave_btn.setText("  Слушать")
            self._stop_wave_preview()
            return
        gate = getattr(self, "can_stream_online", None)
        if callable(gate) and not gate():
            return
        if not self._tracks:
            self.load_current_category()
            return
        self._wave_autoplay = True
        self._wave_btn.setText("  Остановить")
        idx = random.randrange(len(self._tracks))
        self._on_play_clicked(idx)

    def _stop_wave_preview(self) -> None:
        self.clear_playing_indicator()
        self.wave_stop_requested.emit()

    def _on_play_clicked(self, idx: int, force_play: bool = False) -> None:
        if idx < 0 or idx >= len(self._tracks):
            return
        if not force_play and self._playing_idx == idx:
            self._wave_autoplay = False
            self._wave_btn.setText("  Слушать")
            self._stop_wave_preview()
            self._status_lbl.setText("Воспроизведение остановлено.")
            return
        gate = getattr(self, "can_stream_online", None)
        if callable(gate) and not gate():
            return

        self.clear_playing_indicator()
        if self._preview_worker and self._preview_worker.isRunning():
            self._preview_worker.requestInterruption()
            self._preview_worker.terminate()

        self._playing_idx = idx
        self._last_wave_idx = idx
        if idx in self._preview_cache and Path(self._preview_cache[idx]).is_file():
            self._play_file(idx, self._preview_cache[idx])
            return

        t = self._tracks[idx]
        if idx in self._rows:
            self._rows[idx].set_preview_state("loading")
        self._status_lbl.setText(f"Загрузка песни: {t['artist']} — {t['title']}...")

        self._preview_worker = PreviewTrackWorker(
            idx,
            f"scsearch1:{t['search_query']}",
            direct=False,
            title=t["title"],
            artist=t["artist"],
            prefer_full=True,
            fallback_preview_url=str(t.get("preview_url") or ""),
        )
        self._preview_worker.ready.connect(self._play_file)
        self._preview_worker.failed.connect(self._on_preview_err)
        self._preview_worker.start()

    def _play_file(self, idx: int, file_path: str) -> None:
        self._preview_cache[idx] = file_path
        if self._playing_idx != idx or idx >= len(self._tracks):
            return
        t = self._tracks[idx]
        if idx in self._rows:
            self._rows[idx].set_preview_state("playing")
        self._status_lbl.setText(f"Волна: {t['artist']} — {t['title']}")
        self.wave_play_requested.emit(idx, t, file_path, self._thumb_bytes.get(idx, b""))
        self._prefetch_upcoming_tracks(idx, count=4)
        # Если дошли ближе к концу волны (осталось <= 10 треков) — автоматически догружаем ещё!
        if idx >= len(self._tracks) - 10:
            self._load_more_tracks()

    def _on_preview_err(self, idx: int, err: str) -> None:
        if idx in self._rows:
            self._rows[idx].set_preview_state("idle")
        if self._playing_idx == idx:
            self._playing_idx = None
        self._status_lbl.setText(f"Трек недоступен, пробую следующий...")
        if self._wave_autoplay and len(self._tracks) > 1:
            self.play_next_wave_track(shuffle=False, step=1)

    def _on_add_clicked(self, idx: int) -> None:
        if idx < 0 or idx >= len(self._tracks):
            return
        if self._dl_worker and self._dl_worker.isRunning():
            return
        t = self._tracks[idx]
        for r in self._rows.values():
            r.set_busy(True)
        self._progress.setVisible(True)
        self._progress.setRange(0, 100)
        self._progress.setValue(10)
        self._status_lbl.setText(f"Скачивание песни: {t['artist']} — {t['title']}...")

        search_url = f"scsearch1:{t['search_query']}"
        self._dl_worker = DownloadTrackWorker(
            url=search_url,
            target_dir=DOWNLOADS_DIR,
            title_hint=t["title"],
            artist_hint=t["artist"],
            direct=False,
            thumb_url=str(t.get("thumbnail") or ""),
            thumb_bytes=self._thumb_bytes.get(idx, b""),
        )
        self._dl_worker.progress.connect(lambda pct, msg: (self._progress.setValue(pct), self._status_lbl.setText(msg)))
        self._dl_worker.finished_ok.connect(self._on_dl_done)
        self._dl_worker.failed.connect(lambda err, tr=t, i=idx: self._fallback_download_preview(err, tr, i))
        self._dl_worker.start()

    def _fallback_download_preview(self, err: str, track: dict, idx: int) -> None:
        prev = str(track.get("preview_url") or "")
        if prev:
            self._dl_worker = DownloadTrackWorker(
                url=prev,
                target_dir=DOWNLOADS_DIR,
                title_hint=track["title"],
                artist_hint=track["artist"],
                direct=True,
                thumb_url=str(track.get("thumbnail") or ""),
                thumb_bytes=self._thumb_bytes.get(idx, b""),
            )
            self._dl_worker.finished_ok.connect(self._on_dl_done)
            self._dl_worker.failed.connect(self._on_error)
            self._dl_worker.start()
        else:
            self._on_error(err)

    def _on_dl_done(self, title: str, artist: str, file_path: str, cover_path: str) -> None:
        self._progress.setVisible(False)
        for r in self._rows.values():
            r.set_busy(False)
        self._status_lbl.setText(f"Добавлено на панель: {artist} — {title}" if artist else f"Добавлено: {title}")
        self.add_track_to_board.emit(title, artist, file_path, cover_path)

    def _on_error(self, err: str) -> None:
        self._progress.setVisible(False)
        self._progress.setRange(0, 100)
        for r in self._rows.values():
            r.set_busy(False)
        self._status_lbl.setText(f"Ошибка: {err[:95]}")

    def shutdown(self) -> None:
        self.clear_playing_indicator()
        for w in (self._fetch_worker, self._thumb_worker, self._preview_worker, self._prefetch_worker, self._dl_worker):
            if w and w.isRunning():
                w.requestInterruption()
                w.terminate()
                w.wait(300)


# ---------------------------------------------------------------------------
# Караоке (синхронизированные тексты песен через LRCLIB API)
# ---------------------------------------------------------------------------


def parse_lrc(lrc_text: str) -> List[Tuple[float, str]]:
    """Разбирает LRC-текст вида '[01:23.45] Строка текста' в отсортированный список (сек, строка)."""
    lines: List[Tuple[float, str]] = []
    ts_re = re.compile(r"\[(\d{1,2}):(\d{2})(?:\.(\d{1,3}))?\]")
    for raw_line in lrc_text.splitlines():
        matches = list(ts_re.finditer(raw_line))
        if not matches:
            continue
        text = ts_re.sub("", raw_line).strip()
        if not text:
            continue
        for m in matches:
            mins = int(m.group(1))
            secs = int(m.group(2))
            frac_s = m.group(3) or "0"
            frac = int(frac_s) / (10 ** len(frac_s))
            lines.append((mins * 60.0 + secs + frac, text))
    lines.sort(key=lambda x: x[0])
    return lines


class LyricsFetchWorker(QThread):
    """Загружает синхронизированный текст песни (караоке) с lrclib.net."""

    loaded = pyqtSignal(str, list, str)  # (track_key, [(sec, line)], plain_text)
    failed = pyqtSignal(str, str)

    def __init__(self, track_key: str, title: str, artist: str = ""):
        super().__init__()
        self._key = track_key
        self._title = title
        self._artist = artist

    def run(self) -> None:
        try:
            a, t = split_artist_title(self._title, self._artist)
            query = f"{a} {t}".strip() if a else t
            if len(query) < 2:
                self.failed.emit(self._key, "Слишком короткое название песни.")
                return

            qs = urllib.parse.urlencode({"q": query})
            req = urllib.request.Request(
                f"https://lrclib.net/api/search?{qs}",
                headers={"User-Agent": "SoundboardApp/1.0 (https://github.com/soundboard)"},
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                items = json.loads(resp.read().decode("utf-8", errors="ignore"))

            if not isinstance(items, list) or not items:
                self.failed.emit(self._key, f"Текст для «{query}» не найден.")
                return

            # Предпочитаем запись с синхронизированным текстом (syncedLyrics)
            best = None
            for it in items:
                if it.get("syncedLyrics"):
                    best = it
                    break
            if best is None:
                best = items[0]

            synced = parse_lrc(str(best.get("syncedLyrics") or ""))
            plain = str(best.get("plainLyrics") or "").strip()
            if not synced and not plain:
                self.failed.emit(self._key, f"Для «{query}» нет текста.")
                return
            if not self.isInterruptionRequested():
                self.loaded.emit(self._key, synced, plain)
        except Exception as exc:
            if not self.isInterruptionRequested():
                self.failed.emit(self._key, str(exc))


class KaraokePage(QWidget):
    """Полноэкранная вкладка Караоке: живой размытый фон из обложки, подсветка текущей строки, клик = перемотка."""

    seek_requested = pyqtSignal(float)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._current_key = ""
        self._synced: List[Tuple[float, str]] = []
        self._active_idx = -1
        self._worker: Optional[LyricsFetchWorker] = None
        self._cache: Dict[str, Tuple[List[Tuple[float, str]], str]] = {}
        self._ambient_pm: QPixmap = make_blurred_ambient("", ACTIVE_THEME.accent)
        self._ambient_phase: float = 0.0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 14)
        layout.setSpacing(14)

        # Шапка караоке: обложка + название + ручной поиск текста
        top = QFrame()
        top.setStyleSheet(
            "QFrame { background-color: rgba(15, 17, 24, 145); border: 1px solid rgba(255,255,255,0.10); border-radius: 16px; }"
        )
        top.setFixedHeight(92)
        tl = QHBoxLayout(top)
        tl.setContentsMargins(18, 12, 18, 12)
        tl.setSpacing(14)

        self._cover_lbl = QLabel()
        self._cover_lbl.setFixedSize(62, 62)
        self._cover_lbl.setStyleSheet("background: transparent; border: none;")
        self._cover_lbl.setPixmap(make_placeholder_cover(ACTIVE_THEME.accent, 62, 12))
        tl.addWidget(self._cover_lbl)

        info = QVBoxLayout()
        info.setSpacing(2)
        self._title_lbl = QLabel("Караоке")
        self._title_lbl.setObjectName("HeroTitle")
        self._title_lbl.setStyleSheet("color: #FFFFFF; background: transparent; border: none;")
        info.addWidget(self._title_lbl)
        self._status_lbl = QLabel("Включите любую песню — текст подгрузится автоматически")
        self._status_lbl.setObjectName("HeroSub")
        self._status_lbl.setStyleSheet("color: rgba(255,255,255,0.75); background: transparent; border: none;")
        info.addWidget(self._status_lbl)
        tl.addLayout(info, 1)

        self._manual_edit = QLineEdit()
        self._manual_edit.setObjectName("SearchInput")
        self._manual_edit.setPlaceholderText("Автор - Песня...")
        self._manual_edit.setFixedHeight(34)
        self._manual_edit.setMinimumWidth(175)
        self._manual_edit.setMaximumWidth(230)
        self._manual_edit.returnPressed.connect(self._manual_search)
        tl.addWidget(self._manual_edit)

        find_btn = QPushButton("Найти текст")
        find_btn.setFixedHeight(34)
        find_btn.clicked.connect(self._manual_search)
        tl.addWidget(find_btn)
        layout.addWidget(top)

        # Прозрачный список строк караоке поверх живого размытого фона
        self._list = QListWidget()
        self._list.setStyleSheet(
            "QListWidget { background: transparent; border: none; outline: none; }"
            "QListWidget::item { background: transparent; border: none; padding: 4px 12px; }"
            "QListWidget::item:hover { background: rgba(255, 255, 255, 0.06); border-radius: 10px; }"
        )
        self._list.setSpacing(6)
        self._list.setWordWrap(True)
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list.itemClicked.connect(self._on_line_clicked)
        layout.addWidget(self._list, 1)

    def set_anim_phase(self, phase: float) -> None:
        self._ambient_phase = phase
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        w, h = self.width(), self.height()

        # Живой размытый фон из обложки (медленное плавное дыхание и дрейф, как в Apple Music)
        if not self._ambient_pm.isNull():
            scale = 1.18 + 0.05 * math.sin(self._ambient_phase * 0.14)
            dx = math.sin(self._ambient_phase * 0.11) * (w * 0.04)
            dy = math.cos(self._ambient_phase * 0.09) * (h * 0.04)
            dw, dh = w * scale, h * scale
            target = QRectF((w - dw) / 2.0 + dx, (h - dh) / 2.0 + dy, dw, dh)
            p.drawPixmap(target, self._ambient_pm, QRectF(self._ambient_pm.rect()))

        # Мягкая тёмная вуаль для идеальной читаемости текста караоке
        scrim = QLinearGradient(0, 0, 0, h)
        scrim.setColorAt(0.0, QColor(10, 12, 18, 135))
        scrim.setColorAt(0.5, QColor(10, 12, 18, 165))
        scrim.setColorAt(1.0, QColor(10, 12, 18, 215))
        p.fillRect(0, 0, w, h, QBrush(scrim))
        p.end()

    def set_track(self, pad: Optional[SoundPadConfig]) -> None:
        if not pad:
            return
        key = f"{pad.artist}|{pad.name}|{pad.cover_path}"
        if key == self._current_key:
            return
        self._current_key = key
        self._title_lbl.setText(pad.name)
        self._cover_lbl.setPixmap(load_cover_pixmap(pad.cover_path, 62, 12.0, pad.color))
        self._ambient_pm = make_blurred_ambient(pad.cover_path, pad.color)
        self.update()
        self._load_lyrics(f"{pad.artist}|{pad.name}", pad.name, pad.artist)

    def _manual_search(self) -> None:
        q = self._manual_edit.text().strip()
        if not q:
            return
        key = f"manual|{q}"
        self._current_key = key
        self._load_lyrics(key, q, "")

    def _load_lyrics(self, key: str, title: str, artist: str) -> None:
        self._synced = []
        self._active_idx = -1
        self._list.clear()

        if key in self._cache:
            synced, plain = self._cache[key]
            self._populate(synced, plain)
            return

        if self._worker and self._worker.isRunning():
            self._worker.requestInterruption()
            self._worker.terminate()

        self._status_lbl.setText(f"Поиск текста для «{title}»...")
        self._worker = LyricsFetchWorker(key, title, artist)
        self._worker.loaded.connect(self._on_loaded)
        self._worker.failed.connect(self._on_failed)
        self._worker.start()

    def _on_loaded(self, key: str, synced: list, plain: str) -> None:
        self._cache[key] = (synced, plain)
        if not self._current_key.startswith(key):
            return
        self._populate(synced, plain)

    def _on_failed(self, key: str, err: str) -> None:
        if not self._current_key.startswith(key):
            return
        self._status_lbl.setText(err)
        self._list.clear()
        item = QListWidgetItem("Текст песни не найден.\nПопробуйте ввести «Автор - Название» в поле справа сверху.")
        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        item.setForeground(QColor(255, 255, 255, 170))
        self._list.addItem(item)

    def _populate(self, synced: List[Tuple[float, str]], plain: str) -> None:
        self._list.clear()
        self._synced = synced
        self._active_idx = -1

        if synced:
            self._status_lbl.setText("Синхронизированное караоке · клик по любой строке перематывает песню")
            base_font = QFont("Segoe UI", 14, QFont.Weight.Medium)
            for ts, text in synced:
                item = QListWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, ts)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                item.setFont(base_font)
                item.setForeground(QColor(255, 255, 255, 130))
                item.setSizeHint(QSize(0, 44))
                self._list.addItem(item)
        else:
            self._status_lbl.setText("Обычный текст песни (без таймингов)")
            plain_font = QFont("Segoe UI", 13)
            for line in plain.splitlines():
                item = QListWidgetItem(line or " ")
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                item.setFont(plain_font)
                item.setForeground(QColor(255, 255, 255, 225))
                self._list.addItem(item)

    def get_lyric_window(self, pos_sec: float) -> Tuple[str, str, float, float]:
        """Возвращает (текущая_строка, следующая_строка, прошло_сек, длительность_строки) с опережением 0.35с для удобного чтения."""
        if not self._synced:
            return "", "", 0.0, 0.0

        lookahead = pos_sec + 0.35
        idx = -1
        for i, (ts, _txt) in enumerate(self._synced):
            if lookahead >= ts:
                idx = i
            else:
                break

        # До первой строки: показываем её заранее за 2.5 сек как «следующую»
        if idx == -1:
            first_ts, first_txt = self._synced[0]
            if first_ts - lookahead <= 2.5:
                return "", first_txt, 0.0, 2.5
            return "", "", 0.0, 0.0

        cur_ts, cur_txt = self._synced[idx]
        elapsed = max(0.0, lookahead - cur_ts)
        if idx + 1 < len(self._synced):
            next_ts, next_txt = self._synced[idx + 1]
            dur = max(0.5, next_ts - cur_ts)
            # Если длинный проигрыш (>7 сек) — скрываем старую строку до 2с перед следующей
            if dur > 7.5 and elapsed > 5.5 and (next_ts - lookahead) > 2.2:
                return "", "", 0.0, 0.0
            if dur > 7.5 and elapsed > 5.5:
                return "", next_txt, 0.0, 2.2
            return cur_txt, next_txt, elapsed, dur
        else:
            # Последняя строка песни
            if elapsed > 6.5:
                return "", "", 0.0, 0.0
            return cur_txt, "", elapsed, 6.0

    def update_position(self, pos_sec: float) -> None:
        if not self._synced:
            return
        new_idx = -1
        for i, (ts, _text) in enumerate(self._synced):
            if pos_sec + 0.15 >= ts:
                new_idx = i
            else:
                break
        if new_idx == self._active_idx:
            return

        # Сбрасываем стиль прошлой активной строки
        if 0 <= self._active_idx < self._list.count():
            old_it = self._list.item(self._active_idx)
            old_it.setFont(QFont("Segoe UI", 14, QFont.Weight.Medium))
            old_it.setForeground(QColor(255, 255, 255, 130))
            old_it.setSizeHint(QSize(0, 44))

        self._active_idx = new_idx
        if 0 <= new_idx < self._list.count():
            cur_it = self._list.item(new_idx)
            cur_it.setFont(QFont("Segoe UI", 21, QFont.Weight.Bold))
            cur_it.setForeground(QColor("#FFFFFF"))
            cur_it.setSizeHint(QSize(0, 60))
            self._list.scrollToItem(cur_it, QAbstractItemView.ScrollHint.PositionAtCenter)

    def _on_line_clicked(self, item: QListWidgetItem) -> None:
        ts = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(ts, (int, float)):
            self.seek_requested.emit(float(ts))

    def shutdown(self) -> None:
        if self._worker and self._worker.isRunning():
            self._worker.requestInterruption()
            self._worker.terminate()


# ---------------------------------------------------------------------------
# Встроенная страница «Поиск онлайн» (внутри главного окна, без всплывающего окна)
# ---------------------------------------------------------------------------


class OnlineSearchPage(QWidget):
    """Поиск песен и звуков прямо внутри главного окна с прослушиванием и сохранением на панель."""

    play_requested = pyqtSignal(int, dict, str, bytes)         # (idx, track_dict, file_path, thumb_bytes)
    stop_requested = pyqtSignal()
    track_downloaded = pyqtSignal(str, str, str, str, bool)    # (title, artist, file_path, cover_path, fav)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._search_worker: Optional[SearchTracksWorker] = None
        self._thumb_worker: Optional[ThumbnailLoaderWorker] = None
        self._preview_worker: Optional[PreviewTrackWorker] = None
        self._dl_worker: Optional[DownloadTrackWorker] = None

        self._results: List[dict] = []
        self._row_widgets: Dict[int, TrackResultRow] = {}
        self._thumb_bytes: Dict[int, bytes] = {}
        self._preview_cache: Dict[int, str] = {}
        self._playing_idx: Optional[int] = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 14)
        layout.setSpacing(12)

        # Заголовок + форма поиска
        head = QHBoxLayout()
        title = QLabel("Поиск онлайн")
        title.setObjectName("PageHeading")
        head.addWidget(title)
        head.addStretch()

        self._locate_btn = QPushButton()
        self._locate_btn.setIcon(make_icon("locate", ACTIVE_THEME.accent, 16))
        self._locate_btn.setFixedSize(34, 34)
        self._locate_btn.setToolTip("Пролистать к играющей песне")
        self._locate_btn.clicked.connect(self.scroll_to_playing)
        head.addWidget(self._locate_btn)

        self._fav_chk = QCheckBox("Сохранять в избранное")
        head.addWidget(self._fav_chk)
        layout.addLayout(head)

        top_row = QHBoxLayout()
        top_row.setSpacing(8)

        self._query_edit = QLineEdit()
        self._query_edit.setPlaceholderText("Введите название песни, автора или вставьте ссылку https://...")
        self._query_edit.setFixedHeight(38)
        self._query_edit.returnPressed.connect(self._on_submit)
        top_row.addWidget(self._query_edit, 1)

        self._go_btn = QPushButton("Найти")
        self._go_btn.setObjectName("PrimaryBtn")
        self._go_btn.setFixedHeight(38)
        self._go_btn.clicked.connect(self._on_submit)
        top_row.addWidget(self._go_btn)

        self._cancel_btn = QPushButton("Отмена")
        self._cancel_btn.setFixedHeight(38)
        self._cancel_btn.setVisible(False)
        self._cancel_btn.clicked.connect(self._cancel_active)
        top_row.addWidget(self._cancel_btn)
        layout.addLayout(top_row)

        self._status_lbl = QLabel("Найдите любую песню и нажмите ▶ чтобы слушать онлайн, или «+ На панель» чтобы сохранить.")
        self._status_lbl.setObjectName("MutedLabel")
        layout.addWidget(self._status_lbl)

        self._progress = QProgressBar()
        self._progress.setFixedHeight(6)
        self._progress.setTextVisible(False)
        self._progress.setVisible(False)
        layout.addWidget(self._progress)

        self._list = QListWidget()
        self._list.setObjectName("ResultsList")
        self._list.setSpacing(4)
        self._list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self._list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self._list.verticalScrollBar().setSingleStep(18)
        layout.addWidget(self._list, 1)

    def focus_input(self) -> None:
        self._query_edit.setFocus()
        self._query_edit.selectAll()

    def search_for(self, query: str) -> None:
        self._query_edit.setText(query)
        self._on_submit()

    def scroll_to_playing(self) -> None:
        if self._playing_idx is not None and 0 <= self._playing_idx < self._list.count():
            item = self._list.item(self._playing_idx)
            if item:
                self._list.scrollToItem(item, QAbstractItemView.ScrollHint.PositionAtCenter)

    def clear_playing_indicator(self) -> None:
        if self._playing_idx is not None and self._playing_idx in self._row_widgets:
            self._row_widgets[self._playing_idx].set_preview_state("idle")
        self._playing_idx = None

    def _is_busy(self) -> bool:
        return (self._search_worker is not None and self._search_worker.isRunning()) or (
            self._dl_worker is not None and self._dl_worker.isRunning()
        )

    def _set_busy(self, busy: bool) -> None:
        self._go_btn.setEnabled(not busy)
        self._query_edit.setEnabled(not busy)
        self._cancel_btn.setVisible(busy)
        for row in self._row_widgets.values():
            row.set_busy(busy)

    def _cancel_active(self) -> None:
        for w in (self._search_worker, self._thumb_worker, self._preview_worker, self._dl_worker):
            if w and w.isRunning():
                w.requestInterruption()
                w.terminate()
        self.clear_playing_indicator()
        self.stop_requested.emit()
        self._progress.setVisible(False)
        self._progress.setRange(0, 100)
        self._status_lbl.setText("Операция отменена.")
        self._set_busy(False)

    def _on_submit(self) -> None:
        text = self._query_edit.text().strip()
        if not text or self._is_busy():
            return
        if text.startswith("http://") or text.startswith("https://"):
            self._start_download(text)
            return

        self.clear_playing_indicator()
        if self._thumb_worker and self._thumb_worker.isRunning():
            self._thumb_worker.requestInterruption()

        self._set_busy(True)
        self._list.clear()
        self._results.clear()
        self._row_widgets.clear()
        self._thumb_bytes.clear()
        self._preview_cache.clear()
        self._progress.setVisible(True)
        self._progress.setRange(0, 0)
        self._status_lbl.setText(f"Поиск: «{text}»...")

        self._search_worker = SearchTracksWorker(text)
        self._search_worker.results_ready.connect(self._on_search_done)
        self._search_worker.failed.connect(self._on_error)
        self._search_worker.start()

    def _on_search_done(self, results: list) -> None:
        self._progress.setVisible(False)
        self._progress.setRange(0, 100)
        self._results = results
        self._list.clear()
        self._row_widgets.clear()

        thumb_jobs: List[Tuple[int, str, str, str, str]] = []
        for idx, r in enumerate(results):
            row = TrackResultRow(idx, r, dl_label=" На панель", subtle_add=True)
            row.preview_clicked.connect(self._on_play_clicked)
            row.download_clicked.connect(self._on_row_download)
            item = QListWidgetItem(self._list)
            item.setSizeHint(QSize(0, 70))
            self._list.addItem(item)
            self._list.setItemWidget(item, row)
            self._row_widgets[idx] = row
            thumb_jobs.append((idx, str(r.get("thumbnail") or ""), str(r.get("url") or ""), str(r.get("title") or ""), str(r.get("artist") or "")))

        if thumb_jobs:
            if self._thumb_worker and self._thumb_worker.isRunning():
                self._thumb_worker.requestInterruption()
                self._thumb_worker.terminate()
                self._thumb_worker.wait(200)
            self._thumb_worker = ThumbnailLoaderWorker(thumb_jobs)
            self._thumb_worker.loaded.connect(self._on_thumb_loaded)
            self._thumb_worker.start()

        self._status_lbl.setText(
            f"Найдено: {len(results)}. Нажмите ▶ чтобы слушать онлайн, или «+ На панель»."
            if results else "Ничего не найдено. Попробуйте другой запрос или источник."
        )
        self._set_busy(False)

    def _on_thumb_loaded(self, idx: int, data: bytes, resolved_url: str) -> None:
        self._thumb_bytes[idx] = data
        if idx < len(self._results) and resolved_url:
            self._results[idx]["thumbnail"] = resolved_url
        if idx in self._row_widgets:
            self._row_widgets[idx].set_thumbnail_bytes(data)

    def _on_play_clicked(self, idx: int) -> None:
        if idx < 0 or idx >= len(self._results):
            return
        if self._playing_idx == idx:
            self.clear_playing_indicator()
            self.stop_requested.emit()
            self._status_lbl.setText("Воспроизведение остановлено.")
            return
        gate = getattr(self, "can_stream_online", None)
        if callable(gate) and not gate():
            return
        self.clear_playing_indicator()
        if self._preview_worker and self._preview_worker.isRunning():
            self._preview_worker.requestInterruption()
            self._preview_worker.terminate()

        self._playing_idx = idx
        if idx in self._preview_cache and Path(self._preview_cache[idx]).is_file():
            self._emit_play(idx, self._preview_cache[idx])
            return
        if idx in self._row_widgets:
            self._row_widgets[idx].set_preview_state("loading")
        r = self._results[idx]
        self._status_lbl.setText(f"Загрузка трека: {r['title']}...")
        self._preview_worker = PreviewTrackWorker(
            idx,
            str(r["url"]),
            direct=bool(r.get("direct", False)),
            title=str(r.get("title", "")),
            artist=str(r.get("artist", "")),
            prefer_full=not bool(r.get("direct", False)),
        )
        self._preview_worker.ready.connect(self._emit_play)
        self._preview_worker.failed.connect(self._on_play_failed)
        self._preview_worker.start()

    def _emit_play(self, idx: int, file_path: str) -> None:
        self._preview_cache[idx] = file_path
        if self._playing_idx != idx or idx >= len(self._results):
            return
        if idx in self._row_widgets:
            self._row_widgets[idx].set_preview_state("playing")
        r = self._results[idx]
        self._status_lbl.setText(f"Играет онлайн: {r['title']}")
        self.play_requested.emit(idx, r, file_path, self._thumb_bytes.get(idx, b""))

    def _on_play_failed(self, idx: int, err: str) -> None:
        if idx in self._row_widgets:
            self._row_widgets[idx].set_preview_state("idle")
        if self._playing_idx == idx:
            self._playing_idx = None
        self._status_lbl.setText(f"Не удалось воспроизвести: {err[:90]}")

    def _on_row_download(self, idx: int) -> None:
        if self._is_busy() or idx < 0 or idx >= len(self._results):
            return
        r = self._results[idx]
        self._start_download(
            url=str(r["url"]),
            title_hint=str(r.get("title", "")),
            artist_hint=str(r.get("artist", "")),
            direct=bool(r.get("direct", False)),
            thumb_url=str(r.get("thumbnail", "")),
            thumb_bytes=self._thumb_bytes.get(idx, b""),
        )

    def _start_download(
        self, url: str, title_hint: str = "", artist_hint: str = "", direct: bool = False, thumb_url: str = "", thumb_bytes: bytes = b""
    ) -> None:
        self._set_busy(True)
        self._progress.setVisible(True)
        self._progress.setRange(0, 100)
        self._progress.setValue(5)
        self._status_lbl.setText("Сохранение на панель...")

        self._dl_worker = DownloadTrackWorker(
            url, DOWNLOADS_DIR, title_hint=title_hint, artist_hint=artist_hint,
            direct=direct, thumb_url=thumb_url, thumb_bytes=thumb_bytes,
        )
        self._dl_worker.progress.connect(lambda p, m: (self._progress.setValue(p), self._status_lbl.setText(m)))
        self._dl_worker.finished_ok.connect(self._on_dl_done)
        self._dl_worker.failed.connect(self._on_error)
        self._dl_worker.start()

    def _on_dl_done(self, title: str, artist: str, file_path: str, cover_path: str) -> None:
        self._progress.setValue(100)
        self._progress.setVisible(False)
        self._status_lbl.setText(f"Добавлено на панель: {title}")
        self._set_busy(False)
        self.track_downloaded.emit(title, artist, file_path, cover_path, self._fav_chk.isChecked())

    def _on_error(self, err: str) -> None:
        self._progress.setVisible(False)
        self._progress.setRange(0, 100)
        self._status_lbl.setText(f"Ошибка: {err[:100]}")
        self._set_busy(False)

    def shutdown(self) -> None:
        self.clear_playing_indicator()
        for w in (self._search_worker, self._thumb_worker, self._preview_worker, self._dl_worker):
            if w and w.isRunning():
                w.requestInterruption()
                w.terminate()


# ---------------------------------------------------------------------------
# Страница «Темы» (Готовые темы + Конструктор кастомной темы)
# ---------------------------------------------------------------------------


class ThemePresetCard(QFrame):
    clicked = pyqtSignal(str)

    def __init__(self, theme: ThemeConfig, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.theme = theme
        self._active = False
        self.setFixedHeight(104)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        # Полоска превью цветов темы
        swatches = QHBoxLayout()
        swatches.setSpacing(6)
        for hx in (theme.bg, theme.surface, theme.card, theme.accent, theme.text):
            box = QFrame()
            box.setFixedSize(26, 26)
            box.setStyleSheet(f"background-color: {hx}; border: 1px solid rgba(128,128,128,0.45); border-radius: 7px;")
            swatches.addWidget(box)
        swatches.addStretch()
        layout.addLayout(swatches)

        row = QHBoxLayout()
        lbl = QLabel(theme.name)
        lbl.setStyleSheet(f"color: {theme.text}; font-weight: 700; font-size: 13px; background: transparent; border: none;")
        row.addWidget(lbl)
        row.addStretch()
        self._badge = QLabel("Активна")
        self._badge.setStyleSheet(
            f"background-color: {theme.accent}; color: #FFFFFF; font-size: 10px; font-weight: 700; "
            f"border-radius: 6px; padding: 2px 7px; border: none;"
        )
        self._badge.setVisible(False)
        row.addWidget(self._badge)
        layout.addLayout(row)
        self._refresh_style()

    def set_active(self, active: bool) -> None:
        self._active = active
        self._badge.setVisible(active)
        self._refresh_style()

    def _refresh_style(self) -> None:
        border = f"2px solid {self.theme.accent}" if self._active else f"1px solid {self.theme.border}"
        self.setStyleSheet(
            f"ThemePresetCard {{ background-color: {self.theme.surface}; border: {border}; border-radius: 13px; }}"
        )

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.theme.id)
            event.accept()


class ThemesPage(QScrollArea):
    """Отдельная страничка для выбора готовых тем и создания собственной кастом-темы."""

    theme_selected = pyqtSignal(object)  # ThemeConfig

    def __init__(self, initial_custom: ThemeConfig, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self._custom = ThemeConfig(**asdict(initial_custom))
        self._preset_cards: Dict[str, ThemePresetCard] = {}

        body = QWidget()
        body.setObjectName("GridCanvas")
        layout = QVBoxLayout(body)
        layout.setContentsMargins(24, 20, 24, 24)
        layout.setSpacing(18)

        # Секция 1: Готовые темы
        t1 = QLabel("Готовые темы")
        t1.setObjectName("SectionTitle")
        layout.addWidget(t1)

        grid = QGridLayout()
        grid.setSpacing(12)
        for idx, theme in enumerate(PRESET_THEMES):
            card = ThemePresetCard(theme)
            card.clicked.connect(self._on_preset_clicked)
            self._preset_cards[theme.id] = card
            r, c = divmod(idx, 3)
            grid.addWidget(card, r, c)
        layout.addLayout(grid)

        # Секция 2: Конструктор кастомной темы
        t2 = QLabel("Своя кастомная тема")
        t2.setObjectName("SectionTitle")
        layout.addWidget(t2)

        custom_card = QFrame()
        custom_card.setObjectName("PanelCard")
        c_layout = QVBoxLayout(custom_card)
        c_layout.setSpacing(14)

        sub = QLabel("Настройте любые цвета интерфейса и нажмите «Применить свою тему» — настройки сохраняются автоматически.")
        sub.setObjectName("MutedLabel")
        sub.setWordWrap(True)
        c_layout.addWidget(sub)

        pickers_row = QHBoxLayout()
        pickers_row.setSpacing(14)
        self._color_btns: Dict[str, QPushButton] = {}
        fields = [
            ("bg", "Фон окна"),
            ("surface", "Панели"),
            ("card", "Карточки"),
            ("accent", "Акцент"),
            ("text", "Текст"),
        ]
        for field_key, label in fields:
            col = QVBoxLayout()
            col.setSpacing(6)
            lbl = QLabel(label)
            lbl.setObjectName("MutedLabel")
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            btn = QPushButton()
            btn.setFixedSize(76, 36)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, k=field_key: self._pick_color(k))
            self._color_btns[field_key] = btn
            col.addWidget(lbl)
            col.addWidget(btn, alignment=Qt.AlignmentFlag.AlignCenter)
            pickers_row.addLayout(col)
        pickers_row.addStretch()
        c_layout.addLayout(pickers_row)

        actions = QHBoxLayout()
        actions.setSpacing(10)
        apply_btn = QPushButton("Применить свою тему")
        apply_btn.setObjectName("PrimaryBtn")
        apply_btn.setFixedHeight(36)
        apply_btn.clicked.connect(self._apply_custom)
        actions.addWidget(apply_btn)

        reset_btn = QPushButton("Сбросить на Студийную")
        reset_btn.setFixedHeight(36)
        reset_btn.clicked.connect(lambda: self._on_preset_clicked("studio_dark"))
        actions.addWidget(reset_btn)
        actions.addStretch()
        c_layout.addLayout(actions)

        layout.addWidget(custom_card)
        layout.addStretch()
        self.setWidget(body)
        self._refresh_custom_buttons()

    def set_active_theme(self, theme: ThemeConfig) -> None:
        for tid, card in self._preset_cards.items():
            card.set_active(tid == theme.id)
        if theme.id == "custom":
            self._custom = ThemeConfig(**asdict(theme))
            self._refresh_custom_buttons()

    def _on_preset_clicked(self, theme_id: str) -> None:
        for t in PRESET_THEMES:
            if t.id == theme_id:
                self.theme_selected.emit(t)
                return

    def _pick_color(self, key: str) -> None:
        cur = QColor(getattr(self._custom, key))
        chosen = QColorDialog.getColor(cur, self, "Выберите цвет")
        if chosen.isValid():
            setattr(self._custom, key, chosen.name())
            self._refresh_custom_buttons()

    def _refresh_custom_buttons(self) -> None:
        for key, btn in self._color_btns.items():
            hx = getattr(self._custom, key)
            txt = "#0F172A" if _is_light_hex(hx) else "#FFFFFF"
            btn.setText(hx.upper())
            btn.setStyleSheet(
                f"background-color: {hx}; color: {txt}; font-size: 10px; font-weight: 700; "
                f"border: 1.5px solid rgba(128,128,128,0.5); border-radius: 8px; padding: 0px;"
            )

    def _apply_custom(self) -> None:
        is_light = _is_light_hex(self._custom.bg)
        border = _mix_hex(self._custom.card, "#000000" if is_light else "#FFFFFF", 0.16)
        muted = _mix_hex(self._custom.text, self._custom.bg, 0.45)
        custom = ThemeConfig(
            id="custom",
            name="Кастомная",
            bg=self._custom.bg,
            surface=self._custom.surface,
            card=self._custom.card,
            accent=self._custom.accent,
            text=self._custom.text,
            muted=muted,
            border=border,
            is_light=is_light,
        )
        self.theme_selected.emit(custom)


class SettingsPage(QWidget):
    """Единая страница настроек (кнопка ⚙): «Темы», «Глобальные бинды» и «Аудио»."""

    theme_selected = pyqtSignal(object)         # ThemeConfig
    player_binds_saved = pyqtSignal(dict)       # Dict[action_id, hotkey]

    def __init__(self, initial_custom: ThemeConfig, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._binds: Dict[str, str] = {aid: "" for aid, _ in PLAYER_HOTKEY_ACTIONS}
        self._bind_labels: Dict[str, QLabel] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 16, 24, 16)
        layout.setSpacing(14)

        # Верхняя строка: заголовок + переключатель разделов (Темы / Бинды / Аудио)
        top = QHBoxLayout()
        top.setSpacing(12)
        title = QLabel("Настройки")
        title.setObjectName("PageHeading")
        top.addWidget(title)

        seg = QFrame()
        seg.setObjectName("TabPill")
        seg.setFixedHeight(34)
        seg_l = QHBoxLayout(seg)
        seg_l.setContentsMargins(3, 3, 3, 3)
        seg_l.setSpacing(2)

        self._btn_themes = QPushButton(" Темы")
        self._btn_themes.setIcon(make_icon("palette", "#C084FC", 13))
        self._btn_themes.setObjectName("TabBtn")
        self._btn_themes.setCheckable(True)
        self._btn_themes.setChecked(True)
        self._btn_themes.setFixedHeight(28)
        self._btn_themes.clicked.connect(lambda: self._switch_section(0))

        self._btn_binds = QPushButton(" Глобальные бинды")
        self._btn_binds.setIcon(make_icon("keyboard", "#38BDF8", 13))
        self._btn_binds.setObjectName("TabBtn")
        self._btn_binds.setCheckable(True)
        self._btn_binds.setFixedHeight(28)
        self._btn_binds.clicked.connect(lambda: self._switch_section(1))

        self._btn_audio = QPushButton(" Аудио и HUD")
        self._btn_audio.setIcon(make_icon("volume_on", "#10B981", 13))
        self._btn_audio.setObjectName("TabBtn")
        self._btn_audio.setCheckable(True)
        self._btn_audio.setFixedHeight(28)
        self._btn_audio.clicked.connect(lambda: self._switch_section(2))

        seg_l.addWidget(self._btn_themes)
        seg_l.addWidget(self._btn_binds)
        seg_l.addWidget(self._btn_audio)
        top.addWidget(seg)
        top.addStretch()
        layout.addLayout(top)

        self._stack = QStackedWidget()

        # Раздел 0: Темы
        self.themes_page = ThemesPage(initial_custom)
        self.themes_page.theme_selected.connect(self.theme_selected)
        self._stack.addWidget(self.themes_page)

        # Раздел 1: Глобальные бинды плеера
        binds_scroll = QScrollArea()
        binds_scroll.setWidgetResizable(True)
        binds_scroll.setFrameShape(QFrame.Shape.NoFrame)
        binds_body = QWidget()
        binds_body.setObjectName("GridCanvas")
        bl = QVBoxLayout(binds_body)
        bl.setContentsMargins(4, 6, 4, 16)
        bl.setSpacing(14)

        card = QFrame()
        card.setObjectName("PanelCard")
        cl = QVBoxLayout(card)
        cl.setSpacing(10)

        hint = QLabel("Горячие клавиши управления плеером — работают глобально поверх игр и любых приложений:")
        hint.setObjectName("MutedLabel")
        hint.setWordWrap(True)
        cl.addWidget(hint)

        for action_id, label_text in PLAYER_HOTKEY_ACTIONS:
            row = QHBoxLayout()
            row.setSpacing(10)
            lbl = QLabel(label_text)
            lbl.setMinimumWidth(220)
            row.addWidget(lbl)

            hk_lbl = QLabel("Не назначен")
            hk_lbl.setObjectName("HotkeyInline")
            hk_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._bind_labels[action_id] = hk_lbl
            row.addWidget(hk_lbl, 1)

            rec = QPushButton("Записать")
            rec.clicked.connect(lambda _c=False, aid=action_id, t=label_text: self._record_bind(aid, t))
            clr = QPushButton("×")
            clr.setFixedWidth(32)
            clr.setToolTip("Сбросить")
            clr.clicked.connect(lambda _c=False, aid=action_id: self._clear_bind(aid))
            row.addWidget(rec)
            row.addWidget(clr)
            cl.addLayout(row)

        save_row = QHBoxLayout()
        save_btn = QPushButton("Применить бинды")
        save_btn.setObjectName("PrimaryBtn")
        save_btn.setFixedHeight(36)
        save_btn.clicked.connect(lambda: self.player_binds_saved.emit(dict(self._binds)))
        save_row.addWidget(save_btn)
        save_row.addStretch()
        cl.addSpacing(6)
        cl.addLayout(save_row)

        bl.addWidget(card)
        bl.addStretch()
        binds_scroll.setWidget(binds_body)
        self._stack.addWidget(binds_scroll)

        # Раздел 2: Аудио (Вывод, 2-й вывод VB-Cable, Наложение)
        audio_scroll = QScrollArea()
        audio_scroll.setWidgetResizable(True)
        audio_scroll.setFrameShape(QFrame.Shape.NoFrame)
        audio_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        audio_body = QWidget()
        audio_body.setObjectName("GridCanvas")
        al = QVBoxLayout(audio_body)
        al.setContentsMargins(4, 6, 4, 16)
        al.setSpacing(14)

        audio_card = QFrame()
        audio_card.setObjectName("PanelCard")
        acl = QVBoxLayout(audio_card)
        acl.setSpacing(14)

        a_hint = QLabel("Настройки устройств вывода звука (включая одновременный вывод в виртуальный микрофон VB-Cable):")
        a_hint.setObjectName("MutedLabel")
        a_hint.setWordWrap(True)
        acl.addWidget(a_hint)

        r1 = QHBoxLayout()
        r1.setSpacing(12)
        l1 = QLabel("Основной вывод (наушники):")
        l1.setMinimumWidth(210)
        self.device_combo = QComboBox()
        self.device_combo.setFixedHeight(34)
        self.device_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        r1.addWidget(l1)
        r1.addWidget(self.device_combo, 1)
        acl.addLayout(r1)

        r2 = QHBoxLayout()
        r2.setSpacing(12)
        l2 = QLabel("2-й вывод (VB-Cable / Discord):")
        l2.setMinimumWidth(210)
        self.sec_device_combo = QComboBox()
        self.sec_device_combo.setFixedHeight(34)
        self.sec_device_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.sec_device_combo.setToolTip("Выберите CABLE Input здесь, а CABLE Output как микрофон в Discord/игре")
        r2.addWidget(l2)
        r2.addWidget(self.sec_device_combo, 1)
        acl.addLayout(r2)

        r3 = QHBoxLayout()
        r3.setSpacing(12)
        l3 = QLabel("Наложение звуков (несколько сразу):")
        l3.setMinimumWidth(240)
        self.overlap_switch = ToggleSwitch(True)
        r3.addWidget(l3)
        r3.addWidget(self.overlap_switch)
        r3.addStretch()
        acl.addLayout(r3)

        r4 = QHBoxLayout()
        r4.setSpacing(12)
        l4 = QLabel("Текст песни в игровом режиме (HUD):")
        l4.setMinimumWidth(240)
        self.overlay_lyrics_switch = ToggleSwitch(False)
        r4.addWidget(l4)
        r4.addWidget(self.overlay_lyrics_switch)
        r4.addStretch()
        acl.addLayout(r4)

        al.addWidget(audio_card)

        # Карточка Discord Rich Presence (активность в Discord)
        rpc_card = QFrame()
        rpc_card.setObjectName("PanelCard")
        rcl = QVBoxLayout(rpc_card)
        rcl.setSpacing(12)

        rpc_title = QLabel("Активность в Discord (Rich Presence)")
        rpc_title.setObjectName("SectionTitle")
        rcl.addWidget(rpc_title)

        rpc_hint = QLabel(
            "Показывает в профиле Discord название песни, исполнителя, обложку и бар времени.\n"
            "Работает автоматически через единую активность Sunclo, когда открыт Discord."
        )
        rpc_hint.setObjectName("MutedLabel")
        rpc_hint.setWordWrap(True)
        rcl.addWidget(rpc_hint)

        r_en = QHBoxLayout()
        r_en.setSpacing(12)
        l_en = QLabel("Включить активность Discord:")
        l_en.setMinimumWidth(240)
        self.discord_switch = ToggleSwitch(True)
        r_en.addWidget(l_en)
        r_en.addWidget(self.discord_switch)
        r_en.addStretch()
        rcl.addLayout(r_en)

        self.discord_id_edit = QLineEdit(DEFAULT_DISCORD_CLIENT_ID)
        self.discord_id_edit.setVisible(False)
        self.discord_apply_btn = QPushButton("Сохранить")
        self.discord_apply_btn.setVisible(False)

        self.discord_status_lbl = QLabel("Статус: Ожидание подключения к Discord...")
        self.discord_status_lbl.setObjectName("MutedLabel")
        rcl.addWidget(self.discord_status_lbl)

        al.addWidget(rpc_card)

        # Карточка Офлайн-режима и лимита кэша на диске
        off_card = QFrame()
        off_card.setObjectName("PanelCard")
        ocl = QVBoxLayout(off_card)
        ocl.setSpacing(12)

        off_title = QLabel("Офлайн-режим и кэш на диске")
        off_title.setObjectName("SectionTitle")
        ocl.addWidget(off_title)

        off_hint = QLabel(
            "Сохранённые кнопкой «Сохранить на ПК» плейлисты лежат в постоянном офлайн-кэше и работают без интернета."
        )
        off_hint.setObjectName("MutedLabel")
        off_hint.setWordWrap(True)
        ocl.addWidget(off_hint)

        r_lim = QHBoxLayout()
        r_lim.setSpacing(12)
        l_lim = QLabel("Лимит места на диске:")
        l_lim.setMinimumWidth(210)
        self.offline_limit_combo = QComboBox()
        self.offline_limit_combo.setFixedHeight(34)
        for label, mb in (
            ("500 МБ", 500),
            ("1 ГБ", 1024),
            ("2 ГБ (рекомендуется)", 2048),
            ("5 ГБ", 5120),
            ("10 ГБ", 10240),
            ("Без лимита", 0),
        ):
            self.offline_limit_combo.addItem(label, mb)
        self.offline_limit_combo.setCurrentIndex(2)
        r_lim.addWidget(l_lim)
        r_lim.addWidget(self.offline_limit_combo, 1)
        ocl.addLayout(r_lim)

        r_usg = QHBoxLayout()
        r_usg.setSpacing(12)
        self.offline_usage_lbl = QLabel("Занято в офлайн-кэше: 0.0 МБ")
        self.offline_usage_lbl.setObjectName("MutedLabel")
        r_usg.addWidget(self.offline_usage_lbl, 1)

        self.offline_clear_btn = QPushButton("Очистить офлайн-кэш")
        self.offline_clear_btn.setObjectName("DangerBtn")
        self.offline_clear_btn.setFixedHeight(34)
        r_usg.addWidget(self.offline_clear_btn)
        ocl.addLayout(r_usg)

        al.addWidget(off_card)
        al.addStretch()
        audio_scroll.setWidget(audio_body)
        self._stack.addWidget(audio_scroll)

        layout.addWidget(self._stack, 1)

    def _switch_section(self, idx: int) -> None:
        self._btn_themes.setChecked(idx == 0)
        self._btn_binds.setChecked(idx == 1)
        self._btn_audio.setChecked(idx == 2)
        self._stack.setCurrentIndex(idx)

    def sync_binds(self, binds: Dict[str, str]) -> None:
        for aid, _ in PLAYER_HOTKEY_ACTIONS:
            hk = binds.get(aid, "")
            self._binds[aid] = hk
            if aid in self._bind_labels:
                self._bind_labels[aid].setText(hk or "Не назначен")

    def _record_bind(self, action_id: str, title: str) -> None:
        dlg = HotkeyDialog(self._binds.get(action_id, ""), f"Бинд: {title}", self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            hk = dlg.selected_hotkey()
            self._binds[action_id] = hk
            self._bind_labels[action_id].setText(hk or "Не назначен")

    def _clear_bind(self, action_id: str) -> None:
        self._binds[action_id] = ""
        self._bind_labels[action_id].setText("Не назначен")


# ---------------------------------------------------------------------------
# Диалог ручного поиска обложки по автору и названию
# ---------------------------------------------------------------------------


class CoverSearchDialog(QDialog):
    """Позволяет указать автора и название песни для точного подбора обложки."""

    def __init__(self, title: str, artist: str = "", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("Автоподбор обложки")
        self.setFixedSize(410, 260)
        self._cover_path = ""
        self._worker: Optional[CoverAutoFetchWorker] = None

        a, t = split_artist_title(title, artist)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)

        row = QHBoxLayout()
        row.setSpacing(14)

        self._preview = QLabel()
        self._preview.setFixedSize(76, 76)
        self._preview.setPixmap(make_placeholder_cover(ACTIVE_THEME.accent, 76, 12))
        row.addWidget(self._preview)

        fields = QVBoxLayout()
        fields.setSpacing(6)
        self._artist_edit = QLineEdit(a)
        self._artist_edit.setPlaceholderText("Автор (например, M83 или Miyagi)")
        self._title_edit = QLineEdit(t)
        self._title_edit.setPlaceholderText("Название песни")
        fields.addWidget(QLabel("Автор:"))
        fields.addWidget(self._artist_edit)
        fields.addWidget(QLabel("Название песни:"))
        fields.addWidget(self._title_edit)
        row.addLayout(fields, 1)
        layout.addLayout(row)

        self._status = QLabel("Укажите автора и название и нажмите «Найти обложку».")
        self._status.setObjectName("MutedLabel")
        layout.addWidget(self._status)

        btns = QHBoxLayout()
        self._find_btn = QPushButton("Найти обложку")
        self._find_btn.setObjectName("AccentOutlineBtn")
        self._find_btn.clicked.connect(self._do_search)
        btns.addWidget(self._find_btn)
        btns.addStretch()

        self._ok_btn = QPushButton("Применить")
        self._ok_btn.setObjectName("PrimaryBtn")
        self._ok_btn.setEnabled(False)
        self._ok_btn.clicked.connect(self.accept)
        btns.addWidget(self._ok_btn)

        cancel = QPushButton("Отмена")
        cancel.clicked.connect(self.reject)
        btns.addWidget(cancel)
        layout.addLayout(btns)

    def _do_search(self) -> None:
        title = self._title_edit.text().strip()
        artist = self._artist_edit.text().strip()
        if not title and not artist:
            return
        self._find_btn.setEnabled(False)
        self._status.setText("Поиск обложки (iTunes / Deezer)...")
        self._worker = CoverAutoFetchWorker([(uuid.uuid4().hex, title, artist)])
        self._worker.cover_ready.connect(self._on_found)
        self._worker.finished.connect(self._on_finished)
        self._worker.start()

    def _on_found(self, _pid: str, cover_path: str) -> None:
        self._cover_path = cover_path
        self._preview.setPixmap(load_cover_pixmap(cover_path, 76, 12.0, ACTIVE_THEME.accent))
        self._ok_btn.setEnabled(True)
        self._status.setText("Обложка найдена! Нажмите «Применить».")

    def _on_finished(self) -> None:
        self._find_btn.setEnabled(True)
        if not self._cover_path:
            self._status.setText("Обложка не найдена. Попробуйте уточнить автора или название.")

    def result_data(self) -> Tuple[str, str, str]:
        return self._cover_path, self._artist_edit.text().strip(), self._title_edit.text().strip()


# ---------------------------------------------------------------------------
# Окно скачивания песен
# ---------------------------------------------------------------------------


class DownloadDialog(QDialog):
    track_downloaded = pyqtSignal(str, str, str, str, bool)  # (title, artist, file_path, cover_path, add_to_favs)

    def __init__(self, audio: AudioEngine, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("Скачать песню или звук")
        self.setMinimumSize(640, 500)
        self._audio = audio
        self._search_worker: Optional[SearchTracksWorker] = None
        self._thumb_worker: Optional[ThumbnailLoaderWorker] = None
        self._preview_worker: Optional[PreviewTrackWorker] = None
        self._dl_worker: Optional[DownloadTrackWorker] = None

        self._results: List[dict] = []
        self._row_widgets: Dict[int, TrackResultRow] = {}
        self._thumb_bytes: Dict[int, bytes] = {}
        self._preview_cache: Dict[int, str] = {}
        self._playing_preview_idx: Optional[int] = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        hint = QLabel("Выберите источник, введите «Автор - Название» или ссылку — можно послушать перед скачиванием:")
        hint.setObjectName("MutedLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        top_row = QHBoxLayout()
        top_row.setSpacing(8)

        self._source_combo = QComboBox()
        self._source_combo.setFixedHeight(38)
        self._source_combo.setMinimumWidth(155)
        self._source_combo.addItem("SoundCloud", "soundcloud")
        self._source_combo.addItem("MyInstants (звуки)", "myinstants")
        self._source_combo.addItem("YouTube", "youtube")
        top_row.addWidget(self._source_combo)

        self._query_edit = QLineEdit()
        self._query_edit.setPlaceholderText("Автор - Название песни или ссылка https://...")
        self._query_edit.setFixedHeight(38)
        self._query_edit.returnPressed.connect(self._on_submit)
        top_row.addWidget(self._query_edit, 1)

        self._go_btn = QPushButton("Найти")
        self._go_btn.setObjectName("PrimaryBtn")
        self._go_btn.setFixedHeight(38)
        self._go_btn.clicked.connect(self._on_submit)
        top_row.addWidget(self._go_btn)
        layout.addLayout(top_row)

        self._list = QListWidget()
        self._list.setObjectName("ResultsList")
        self._list.setSpacing(4)
        self._list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self._list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self._list.verticalScrollBar().setSingleStep(18)
        layout.addWidget(self._list, 1)

        status_row = QHBoxLayout()
        self._status_lbl = QLabel("Нажмите ▶ чтобы послушать трек, или «Скачать», чтобы добавить на панель.")
        self._status_lbl.setObjectName("MutedLabel")
        status_row.addWidget(self._status_lbl, 1)

        self._cancel_btn = QPushButton("Отмена")
        self._cancel_btn.setFixedHeight(26)
        self._cancel_btn.setVisible(False)
        self._cancel_btn.clicked.connect(self._cancel_active)
        status_row.addWidget(self._cancel_btn)
        layout.addLayout(status_row)

        self._progress = QProgressBar()
        self._progress.setFixedHeight(8)
        self._progress.setTextVisible(False)
        self._progress.setRange(0, 100)
        self._progress.setVisible(False)
        layout.addWidget(self._progress)

        bottom_row = QHBoxLayout()
        self._fav_chk = QCheckBox("Сразу добавить в избранное")
        bottom_row.addWidget(self._fav_chk)
        bottom_row.addStretch()

        close_btn = QPushButton("Закрыть")
        close_btn.setFixedHeight(34)
        close_btn.clicked.connect(self.close)
        bottom_row.addWidget(close_btn)
        layout.addLayout(bottom_row)

        self._prev_timer = QTimer(self)
        self._prev_timer.setInterval(200)
        self._prev_timer.timeout.connect(self._check_preview_finished)
        self._prev_timer.start()

    def _is_busy(self) -> bool:
        return (self._search_worker is not None and self._search_worker.isRunning()) or (
            self._dl_worker is not None and self._dl_worker.isRunning()
        )

    def _set_busy(self, busy: bool) -> None:
        self._go_btn.setEnabled(not busy)
        self._query_edit.setEnabled(not busy)
        self._cancel_btn.setVisible(busy)
        for row in self._row_widgets.values():
            row.set_busy(busy)

    def _stop_preview_ui(self) -> None:
        self._audio.stop_preview()
        if self._playing_preview_idx is not None and self._playing_preview_idx in self._row_widgets:
            self._row_widgets[self._playing_preview_idx].set_preview_state("idle")
        self._playing_preview_idx = None

    def _check_preview_finished(self) -> None:
        if self._playing_preview_idx is not None and not self._audio.is_preview_playing():
            if self._preview_worker is None or not self._preview_worker.isRunning():
                self._stop_preview_ui()

    def _cancel_active(self) -> None:
        for w in (self._search_worker, self._thumb_worker, self._preview_worker, self._dl_worker):
            if w and w.isRunning():
                w.requestInterruption()
                w.terminate()
        self._stop_preview_ui()
        self._progress.setVisible(False)
        self._progress.setRange(0, 100)
        self._status_lbl.setText("Операция отменена.")
        self._set_busy(False)

    def _on_submit(self) -> None:
        text = self._query_edit.text().strip()
        if not text or self._is_busy():
            return
        if text.startswith("http://") or text.startswith("https://"):
            self._start_download(text)
            return

        self._stop_preview_ui()
        if self._thumb_worker and self._thumb_worker.isRunning():
            self._thumb_worker.requestInterruption()

        source = self._source_combo.currentData()
        self._set_busy(True)
        self._list.clear()
        self._results.clear()
        self._row_widgets.clear()
        self._thumb_bytes.clear()
        self._preview_cache.clear()
        self._progress.setVisible(True)
        self._progress.setRange(0, 0)
        self._status_lbl.setText(f"Поиск в {self._source_combo.currentText()}: «{text}»...")

        self._search_worker = SearchTracksWorker(text, source=source)
        self._search_worker.results_ready.connect(self._on_search_done)
        self._search_worker.failed.connect(self._on_error)
        self._search_worker.start()

    def _on_search_done(self, results: list) -> None:
        self._progress.setVisible(False)
        self._progress.setRange(0, 100)
        self._results = results
        self._list.clear()
        self._row_widgets.clear()

        thumb_jobs: List[Tuple[int, str, str, str, str]] = []
        for idx, r in enumerate(results):
            row = TrackResultRow(idx, r)
            row.preview_clicked.connect(self._on_preview_clicked)
            row.download_clicked.connect(self._on_row_download)
            item = QListWidgetItem(self._list)
            item.setSizeHint(QSize(0, 68))
            self._list.addItem(item)
            self._list.setItemWidget(item, row)
            self._row_widgets[idx] = row
            thumb_jobs.append((
                idx,
                str(r.get("thumbnail") or ""),
                str(r.get("url") or ""),
                str(r.get("title") or ""),
                str(r.get("artist") or ""),
            ))

        if thumb_jobs:
            if self._thumb_worker and self._thumb_worker.isRunning():
                self._thumb_worker.requestInterruption()
                self._thumb_worker.terminate()
                self._thumb_worker.wait(200)
            self._thumb_worker = ThumbnailLoaderWorker(thumb_jobs)
            self._thumb_worker.loaded.connect(self._on_thumb_loaded)
            self._thumb_worker.start()

        self._status_lbl.setText(
            f"Найдено: {len(results)}. Нажмите ▶ для прослушивания или «Скачать»."
            if results else "Ничего не найдено. Попробуйте другой запрос или источник."
        )
        self._set_busy(False)

    def _on_thumb_loaded(self, idx: int, data: bytes, resolved_url: str) -> None:
        self._thumb_bytes[idx] = data
        if idx < len(self._results) and resolved_url:
            self._results[idx]["thumbnail"] = resolved_url
        if idx in self._row_widgets:
            self._row_widgets[idx].set_thumbnail_bytes(data)

    def _on_preview_clicked(self, idx: int) -> None:
        if idx < 0 or idx >= len(self._results):
            return
        if self._playing_preview_idx == idx:
            self._stop_preview_ui()
            self._status_lbl.setText("Предпросмотр остановлен.")
            return
        self._stop_preview_ui()
        if self._preview_worker and self._preview_worker.isRunning():
            self._preview_worker.requestInterruption()
            self._preview_worker.terminate()

        self._playing_preview_idx = idx
        if idx in self._preview_cache and Path(self._preview_cache[idx]).is_file():
            self._play_preview_file(idx, self._preview_cache[idx])
            return
        if idx in self._row_widgets:
            self._row_widgets[idx].set_preview_state("loading")
        r = self._results[idx]
        self._status_lbl.setText(f"Загрузка предпросмотра: {r['title']}...")
        self._preview_worker = PreviewTrackWorker(
            idx,
            str(r["url"]),
            direct=bool(r.get("direct", False)),
            title=str(r.get("title", "")),
            artist=str(r.get("artist", "")),
        )
        self._preview_worker.ready.connect(self._play_preview_file)
        self._preview_worker.failed.connect(self._on_preview_failed)
        self._preview_worker.start()

    def _play_preview_file(self, idx: int, file_path: str) -> None:
        self._preview_cache[idx] = file_path
        if self._playing_preview_idx != idx:
            return
        try:
            self._audio.play_preview(file_path)
            if idx in self._row_widgets:
                self._row_widgets[idx].set_preview_state("playing")
            self._status_lbl.setText(f"Предпросмотр: {self._results[idx]['title']}")
        except Exception as exc:
            self._on_preview_failed(idx, str(exc))

    def _on_preview_failed(self, idx: int, err: str) -> None:
        if idx in self._row_widgets:
            self._row_widgets[idx].set_preview_state("idle")
        if self._playing_preview_idx == idx:
            self._playing_preview_idx = None
        self._status_lbl.setText(f"Не удалось прослушать: {err[:90]}")

    def _on_row_download(self, idx: int) -> None:
        if self._is_busy() or idx < 0 or idx >= len(self._results):
            return
        self._stop_preview_ui()
        r = self._results[idx]
        self._start_download(
            url=str(r["url"]),
            title_hint=str(r.get("title", "")),
            artist_hint=str(r.get("artist", "")),
            direct=bool(r.get("direct", False)),
            thumb_url=str(r.get("thumbnail", "")),
            thumb_bytes=self._thumb_bytes.get(idx, b""),
        )

    def _start_download(
        self, url: str, title_hint: str = "", artist_hint: str = "", direct: bool = False, thumb_url: str = "", thumb_bytes: bytes = b""
    ) -> None:
        self._set_busy(True)
        self._progress.setVisible(True)
        self._progress.setRange(0, 100)
        self._progress.setValue(5)
        self._status_lbl.setText("Подготовка загрузки...")

        self._dl_worker = DownloadTrackWorker(
            url, DOWNLOADS_DIR, title_hint=title_hint, artist_hint=artist_hint,
            direct=direct, thumb_url=thumb_url, thumb_bytes=thumb_bytes,
        )
        self._dl_worker.progress.connect(lambda p, m: (self._progress.setValue(p), self._status_lbl.setText(m)))
        self._dl_worker.finished_ok.connect(self._on_dl_done)
        self._dl_worker.failed.connect(self._on_error)
        self._dl_worker.start()

    def _on_dl_done(self, title: str, artist: str, file_path: str, cover_path: str) -> None:
        self._progress.setValue(100)
        self._status_lbl.setText(f"Добавлено на панель: {title}")
        self._set_busy(False)
        self.track_downloaded.emit(title, artist, file_path, cover_path, self._fav_chk.isChecked())

    def _on_error(self, err: str) -> None:
        self._progress.setVisible(False)
        self._progress.setRange(0, 100)
        self._status_lbl.setText("Ошибка поиска/загрузки.")
        self._set_busy(False)
        QMessageBox.warning(self, "Ошибка", f"Не удалось выполнить операцию:\n{err}")

    def closeEvent(self, event) -> None:
        self._prev_timer.stop()
        self._stop_preview_ui()
        for w in (self._search_worker, self._thumb_worker, self._preview_worker, self._dl_worker):
            if w and w.isRunning():
                w.requestInterruption()
                w.terminate()
        super().closeEvent(event)


# ---------------------------------------------------------------------------
# Всплывающее тост-уведомление и кнопка плейлиста с поддержкой Drag & Drop
# ---------------------------------------------------------------------------

PAD_MIME_TYPE = "application/x-soundboard-pad-id"


class ToastOverlay(QFrame):
    """Плавное всплывающее тост-уведомление в правом нижнем углу окна."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setObjectName("ToastPill")
        self.setVisible(False)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 10, 16, 10)
        self._lbl = QLabel("")
        self._lbl.setStyleSheet("color: #FFFFFF; font-size: 12.5px; font-weight: 600; background: transparent;")
        layout.addWidget(self._lbl)

        self._opacity = QGraphicsOpacityEffect(self)
        self._opacity.setOpacity(0.0)
        self.setGraphicsEffect(self._opacity)

        self._anim = QPropertyAnimation(self._opacity, b"opacity", self)
        self._anim.setDuration(220)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.finished.connect(self._on_anim_done)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._fade_out)
        self._fading_out = False

    def show_message(self, text: str, duration_ms: int = 2600, bottom_margin: int = 20) -> None:
        self._fading_out = False
        self._lbl.setText(text)
        self.setStyleSheet(
            f"QFrame#ToastPill {{ background-color: rgba(20, 23, 34, 240); "
            f"border: 1px solid {ACTIVE_THEME.accent}; border-radius: 12px; }}"
        )
        self.adjustSize()
        self.reposition(bottom_margin)
        self.raise_()
        self.setVisible(True)

        self._anim.stop()
        self._anim.setStartValue(self._opacity.opacity())
        self._anim.setEndValue(1.0)
        self._anim.start()
        self._hide_timer.start(duration_ms)

    def reposition(self, bottom_margin: int = 20) -> None:
        p = self.parentWidget()
        if not p:
            return
        x = max(16, p.width() - self.width() - 22)
        y = max(16, p.height() - self.height() - bottom_margin)
        self.move(x, y)

    def _fade_out(self) -> None:
        self._fading_out = True
        self._anim.stop()
        self._anim.setStartValue(self._opacity.opacity())
        self._anim.setEndValue(0.0)
        self._anim.start()

    def _on_anim_done(self) -> None:
        if self._fading_out:
            self.setVisible(False)


class PlaylistNavButton(QPushButton):
    """Кнопка плейлиста в сайдбаре: принимает перетаскивание (Drag & Drop) карточек треков."""

    pad_dropped = pyqtSignal(str, str)        # (pad_id, playlist_name)
    rename_requested = pyqtSignal(str)
    delete_requested = pyqtSignal(str)

    def __init__(self, playlist_name: str, count: int = 0, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.playlist_name = playlist_name
        self.setObjectName("NavBtn")
        self.setCheckable(True)
        self.setFixedHeight(34)
        self.setAcceptDrops(True)
        self.setIcon(make_icon("folder", "#9CA3AF", 15))
        self.setIconSize(QSize(15, 15))
        self.update_count(count)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._open_menu)

    def update_count(self, count: int) -> None:
        self.setText(f"  {self.playlist_name} ({count})")

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasFormat(PAD_MIME_TYPE):
            event.acceptProposedAction()
            self.setStyleSheet(
                f"QPushButton {{ border: 1.5px dashed {ACTIVE_THEME.accent}; border-radius: 10px; "
                f"background-color: rgba(99, 102, 241, 0.22); }}"
            )
            return
        event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self.setStyleSheet("")
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self.setStyleSheet("")
        if event.mimeData().hasFormat(PAD_MIME_TYPE):
            pad_id = bytes(event.mimeData().data(PAD_MIME_TYPE)).decode("utf-8", errors="ignore")
            if pad_id:
                self.pad_dropped.emit(pad_id, self.playlist_name)
            event.acceptProposedAction()
            return
        event.ignore()

    def _open_menu(self, pos) -> None:
        menu = QMenu(self)
        act_ren = QAction("Переименовать плейлист...", self)
        act_del = QAction("Удалить плейлист", self)
        act_ren.triggered.connect(lambda: self.rename_requested.emit(self.playlist_name))
        act_del.triggered.connect(lambda: self.delete_requested.emit(self.playlist_name))
        menu.addAction(act_ren)
        menu.addAction(act_del)
        menu.exec(self.mapToGlobal(pos))


# ---------------------------------------------------------------------------
# Карточка звука в сетке (с Drag & Drop в плейлисты)
# ---------------------------------------------------------------------------


class SoundPadCard(QWidget):
    play_requested = pyqtSignal(str)
    stop_requested = pyqtSignal(str)
    play_hotkey_requested = pyqtSignal(str)
    stop_hotkey_requested = pyqtSignal(str)
    favorite_toggled = pyqtSignal(str)
    find_cover_requested = pyqtSignal(str)
    playlist_toggled = pyqtSignal(str, str)  # (pad_id, playlist_name)
    edit_requested = pyqtSignal(str)
    delete_requested = pyqtSignal(str)

    def __init__(self, pad: SoundPadConfig, all_playlists: Optional[List[str]] = None, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.pad = pad
        self._all_playlists = list(all_playlists or [])
        self._playing = False
        self._hovered = False
        self._pressed = False
        self._drag_start_pos: Optional[QPointF] = None
        self._phase = 0.0
        self._is_online = str(pad.file_path or "").startswith("online:")
        self._missing = (not self._is_online) and (not Path(pad.file_path).is_file())
        self._cover_pm: Optional[QPixmap] = None
        self._reload_cover()

        self.setFixedHeight(158)
        self.setMinimumWidth(168)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._open_context_menu)

        self._fav_btn = QPushButton(self)
        self._fav_btn.setFixedSize(26, 26)
        self._fav_btn.setObjectName("CardDotsBtn")
        self._fav_btn.setToolTip("Добавить / убрать из избранного")
        self._fav_btn.clicked.connect(lambda: self.favorite_toggled.emit(self.pad.id))

        self._menu_btn = QPushButton(self)
        self._menu_btn.setIcon(make_icon("dots", "#E4E4E7", 15))
        self._menu_btn.setIconSize(QSize(15, 15))
        self._menu_btn.setFixedSize(26, 26)
        self._menu_btn.setObjectName("CardDotsBtn")
        self._menu_btn.setToolTip("Настройки звука")
        self._menu_btn.setVisible(False)
        self._menu_btn.clicked.connect(
            lambda: self._open_context_menu(self._menu_btn.geometry().bottomLeft())
        )
        self._sync_fav_button()

    def _reload_cover(self) -> None:
        if self.pad.cover_path and Path(self.pad.cover_path).is_file():
            self._cover_pm = load_cover_pixmap(self.pad.cover_path, 54, 12.0, self.pad.color)
        else:
            self._cover_pm = None

    def _sync_fav_button(self) -> None:
        if self.pad.favorite:
            self._fav_btn.setIcon(make_icon("star_filled", "#F59E0B", 14))
            self._fav_btn.setVisible(True)
        else:
            self._fav_btn.setIcon(make_icon("star_outline", "#E4E4E7", 14))
            self._fav_btn.setVisible(self._hovered)
        self._fav_btn.setIconSize(QSize(14, 14))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._menu_btn.move(self.width() - 34, 8)
        self._fav_btn.move(self.width() - 64 if self._hovered else self.width() - 34, 8)

    def refresh(self, pad: SoundPadConfig) -> None:
        self.pad = pad
        self._is_online = str(pad.file_path or "").startswith("online:")
        self._missing = (not self._is_online) and (not Path(pad.file_path).is_file())
        self._reload_cover()
        self._sync_fav_button()
        self.update()

    def set_playing(self, playing: bool, phase: float = 0.0) -> None:
        changed = self._playing != playing or (playing and self._phase != phase)
        self._playing = playing
        self._phase = phase
        if changed:
            self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self._menu_btn.setVisible(True)
        self._fav_btn.move(self.width() - 64, 8)
        self._sync_fav_button()
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._pressed = False
        self._menu_btn.setVisible(False)
        self._fav_btn.move(self.width() - 34, 8)
        self._sync_fav_button()
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self._drag_start_pos = event.position()
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if (
            self._drag_start_pos is not None
            and (event.buttons() & Qt.MouseButton.LeftButton)
            and (event.position() - self._drag_start_pos).manhattanLength() >= QApplication.startDragDistance()
        ):
            self._pressed = False
            self._drag_start_pos = None
            self.update()
            drag = QDrag(self)
            mime = QMimeData()
            mime.setData(PAD_MIME_TYPE, self.pad.id.encode("utf-8"))
            drag.setMimeData(mime)
            drag.setPixmap(self.grab().scaled(110, 100, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            drag.exec(Qt.DropAction.CopyAction)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._pressed and event.button() == Qt.MouseButton.LeftButton:
            self._pressed = False
            self._drag_start_pos = None
            self.update()
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                self.stop_requested.emit(self.pad.id)
            else:
                self.play_requested.emit(self.pad.id)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _open_context_menu(self, pos) -> None:
        menu = QMenu(self)
        act_play = QAction("Воспроизвести", self)
        act_stop = QAction("Остановить", self)
        act_fav = QAction("Убрать из избранного" if self.pad.favorite else "Добавить в избранное", self)
        act_hk_play = QAction("Бинд на включение...", self)
        act_hk_stop = QAction("Бинд на выключение...", self)
        act_cover = QAction("Найти обложку по названию и автору...", self)
        act_edit = QAction("Настройки звука...", self)
        act_delete = QAction("Удалить", self)

        act_play.triggered.connect(lambda: self.play_requested.emit(self.pad.id))
        act_stop.triggered.connect(lambda: self.stop_requested.emit(self.pad.id))
        act_fav.triggered.connect(lambda: self.favorite_toggled.emit(self.pad.id))
        act_hk_play.triggered.connect(lambda: self.play_hotkey_requested.emit(self.pad.id))
        act_hk_stop.triggered.connect(lambda: self.stop_hotkey_requested.emit(self.pad.id))
        act_cover.triggered.connect(lambda: self.find_cover_requested.emit(self.pad.id))
        act_edit.triggered.connect(lambda: self.edit_requested.emit(self.pad.id))
        act_delete.triggered.connect(lambda: self.delete_requested.emit(self.pad.id))

        for a in (act_play, act_stop, act_fav):
            menu.addAction(a)

        if self._all_playlists:
            pl_menu = menu.addMenu("В плейлист")
            for pl_name in self._all_playlists:
                act_pl = QAction(pl_name, self)
                act_pl.setCheckable(True)
                act_pl.setChecked(pl_name in self.pad.playlists)
                act_pl.triggered.connect(lambda _c=False, pn=pl_name: self.playlist_toggled.emit(self.pad.id, pn))
                pl_menu.addAction(act_pl)

        menu.addSeparator()
        for a in (act_hk_play, act_hk_stop, act_cover, act_edit):
            menu.addAction(a)
        menu.addSeparator()
        menu.addAction(act_delete)
        menu.exec(self.mapToGlobal(pos))

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        w, h = self.width(), self.height()
        inset = 2.0 if self._pressed else 1.0
        card_rect = QRectF(inset, inset, w - 2 * inset, h - 2 * inset)
        accent = QColor(self.pad.color)
        base_card = QColor(ACTIVE_THEME.card)
        border_col = QColor(ACTIVE_THEME.border)

        grad = QLinearGradient(0, 0, 0, h)
        if self._playing:
            grad.setColorAt(0.0, QColor(accent.red(), accent.green(), accent.blue(), 60 if not ACTIVE_THEME.is_light else 42))
            grad.setColorAt(1.0, base_card)
        elif self._hovered:
            hover_top = QColor(_mix_hex(ACTIVE_THEME.card, ACTIVE_THEME.text, 0.06))
            grad.setColorAt(0.0, hover_top)
            grad.setColorAt(1.0, base_card)
        else:
            grad.setColorAt(0.0, base_card)
            grad.setColorAt(1.0, QColor(_mix_hex(ACTIVE_THEME.card, ACTIVE_THEME.bg, 0.25)))

        p.setBrush(QBrush(grad))
        if self._playing:
            p.setPen(QPen(accent, 1.8))
        elif self._hovered:
            p.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), 170), 1.3))
        else:
            p.setPen(QPen(border_col, 1.0))
        p.drawRoundedRect(card_rect, 14.0, 14.0)

        # Бейджи биндов
        hk_font = QFont("Segoe UI", 8, QFont.Weight.DemiBold)
        p.setFont(hk_font)
        fm = QFontMetrics(hk_font)
        cursor_x = 10.0
        max_right = w - (70.0 if self._hovered else 42.0)

        if self.pad.hotkey and cursor_x < max_right - 20:
            label = f"▶ {self.pad.hotkey}" if self.pad.stop_hotkey else self.pad.hotkey
            bw = min(fm.horizontalAdvance(label) + 12.0, max_right - cursor_x)
            badge_rect = QRectF(cursor_x, 10, bw, 21)
            p.setBrush(QColor(ACTIVE_THEME.bg))
            p.setPen(QPen(border_col, 1.0))
            p.drawRoundedRect(badge_rect, 6, 6)
            p.setPen(QColor(ACTIVE_THEME.text))
            p.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, fm.elidedText(label, Qt.TextElideMode.ElideRight, int(bw - 8)))
            cursor_x += bw + 5.0

        if self.pad.stop_hotkey and cursor_x < max_right - 20:
            label = f"■ {self.pad.stop_hotkey}"
            bw = min(fm.horizontalAdvance(label) + 12.0, max_right - cursor_x)
            badge_rect = QRectF(cursor_x, 10, bw, 21)
            p.setBrush(QColor("#241318" if not ACTIVE_THEME.is_light else "#FFE4E6"))
            p.setPen(QPen(QColor("#F43F5E"), 1.0))
            p.drawRoundedRect(badge_rect, 6, 6)
            p.setPen(QColor("#FDA4AF" if not ACTIVE_THEME.is_light else "#BE123C"))
            p.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, fm.elidedText(label, Qt.TextElideMode.ElideRight, int(bw - 8)))

        # Обложка или круг Play
        cx, cy = w / 2.0, 63.0
        if self._cover_pm is not None:
            size = 54
            rx, ry = cx - size / 2.0, cy - size / 2.0
            p.drawPixmap(int(rx), int(ry), self._cover_pm)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(accent if self._playing else QColor(255, 255, 255, 45), 1.6 if self._playing else 1.0))
            p.drawRoundedRect(QRectF(rx, ry, size, size), 12.0, 12.0)
            if self._playing or self._hovered:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(10, 12, 18, 150 if self._playing else 115))
                p.drawRoundedRect(QRectF(rx, ry, size, size), 12.0, 12.0)
                if self._playing:
                    self._draw_equalizer(p, cx, cy, accent.lighter(130))
                else:
                    p.setBrush(QColor("#FFFFFF"))
                    p.drawPolygon(QPolygonF([QPointF(cx - 5.5, cy - 8.0), QPointF(cx + 9.0, cy), QPointF(cx - 5.5, cy + 8.0)]))
        else:
            p.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 58 if self._playing else 34))
            p.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), 180 if self._playing else 110), 1.2))
            p.drawEllipse(QPointF(cx, cy), 23.0, 23.0)
            if self._playing:
                self._draw_equalizer(p, cx, cy, accent.lighter(125))
            else:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(accent.lighter(120) if self._hovered else accent)
                p.drawPolygon(QPolygonF([QPointF(cx - 5.0, cy - 7.5), QPointF(cx + 8.5, cy), QPointF(cx - 5.0, cy + 7.5)]))

        # Название
        title_font = QFont("Segoe UI", 10, QFont.Weight.DemiBold)
        p.setFont(title_font)
        p.setPen(QColor(ACTIVE_THEME.text))
        fm_t = QFontMetrics(title_font)
        p.drawText(QRectF(12, 97, w - 24, 22), Qt.AlignmentFlag.AlignCenter, fm_t.elidedText(self.pad.name, Qt.TextElideMode.ElideRight, int(w - 24)))

        # Автор / мета
        meta_font = QFont("Segoe UI", 8)
        p.setFont(meta_font)
        if self._missing:
            p.setPen(QColor("#F43F5E"))
            meta_text = "Файл не найден"
        elif self.pad.artist:
            p.setPen(QColor(ACTIVE_THEME.muted))
            meta_text = self.pad.artist
        elif self._is_online:
            p.setPen(QColor(ACTIVE_THEME.muted))
            meta_text = "Онлайн · Облако"
        else:
            p.setPen(QColor(ACTIVE_THEME.muted))
            ext = Path(self.pad.file_path).suffix.upper().lstrip(".") or "AUDIO"
            meta_text = f"{ext}  ·  {int(round(self.pad.volume * 100))}%"
        fm_m = QFontMetrics(meta_font)
        p.drawText(QRectF(12, 119, w - 24, 18), Qt.AlignmentFlag.AlignCenter, fm_m.elidedText(meta_text, Qt.TextElideMode.ElideRight, int(w - 24)))

        # Полоска громкости
        bar_margin = 16.0
        bar_y = h - 9.0
        bar_full_w = w - 2 * bar_margin
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(border_col)
        p.drawRoundedRect(QRectF(bar_margin, bar_y, bar_full_w, 3.0), 1.5, 1.5)
        fill_w = max(0.0, min(1.0, self.pad.volume)) * bar_full_w
        if fill_w > 0:
            p.setBrush(accent if self._playing else QColor(accent.red(), accent.green(), accent.blue(), 180))
            p.drawRoundedRect(QRectF(bar_margin, bar_y, fill_w, 3.0), 1.5, 1.5)
        p.end()

    def _draw_equalizer(self, p: QPainter, cx: float, cy: float, color: QColor) -> None:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        bar_w, gap = 3.8, 3.4
        heights = [
            10 + 9 * abs(math.sin(self._phase)),
            10 + 11 * abs(math.sin(self._phase + 1.3)),
            10 + 8 * abs(math.sin(self._phase + 2.5)),
        ]
        start_x = cx - (3 * bar_w + 2 * gap) / 2
        for idx, bh in enumerate(heights):
            p.drawRoundedRect(QRectF(start_x + idx * (bar_w + gap), cy - bh / 2, bar_w, bh), 1.9, 1.9)


class AddPadCard(QWidget):
    clicked = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._hovered = False
        self.setFixedHeight(158)
        self.setMinimumWidth(168)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        pen_color = QColor(ACTIVE_THEME.accent) if self._hovered else QColor(ACTIVE_THEME.border)
        bg_color = QColor(ACTIVE_THEME.card) if self._hovered else QColor(ACTIVE_THEME.surface)
        p.setPen(QPen(pen_color, 1.4, Qt.PenStyle.DashLine))
        p.setBrush(bg_color)
        p.drawRoundedRect(QRectF(1.5, 1.5, w - 3, h - 3), 14, 14)

        cx, cy = w / 2.0, h / 2.0 - 12
        plus_color = QColor(ACTIVE_THEME.accent) if self._hovered else QColor(ACTIVE_THEME.muted)
        p.setPen(QPen(plus_color, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(cx - 10, cy), QPointF(cx + 10, cy))
        p.drawLine(QPointF(cx, cy - 10), QPointF(cx, cy + 10))
        p.setFont(QFont("Segoe UI", 9, QFont.Weight.Medium))
        p.setPen(QColor(ACTIVE_THEME.text) if self._hovered else QColor(ACTIVE_THEME.muted))
        p.drawText(QRectF(10, cy + 18, w - 20, 22), Qt.AlignmentFlag.AlignCenter, "Добавить с диска")
        p.end()


# ---------------------------------------------------------------------------
# Всплывающая панель играющей песни + Мини-режим + Игровой HUD
# ---------------------------------------------------------------------------


class NowPlayingPopupBar(QFrame):
    prev_clicked = pyqtSignal()
    play_pause_clicked = pyqtSignal()
    next_clicked = pyqtSignal()
    stop_clicked = pyqtSignal()
    seek_requested = pyqtSignal(float)
    mini_mode_clicked = pyqtSignal()
    karaoke_clicked = pyqtSignal()
    locate_clicked = pyqtSignal()
    favorite_clicked = pyqtSignal()
    autoplay_toggled = pyqtSignal(bool)
    shuffle_toggled = pyqtSignal(bool)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("NowPlayingWrap")
        self._expanded_height = 84
        self._is_open = False
        self._duration = 0.0
        self._user_dragging = False
        self.setMaximumHeight(0)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 4, 16, 8)
        outer.setSpacing(0)

        card = QFrame()
        card.setObjectName("NowPlayingCard")
        card.setFixedHeight(72)
        c_layout = QHBoxLayout(card)
        c_layout.setContentsMargins(12, 8, 12, 8)
        c_layout.setSpacing(14)

        self._cover_lbl = QLabel()
        self._cover_lbl.setFixedSize(50, 50)
        c_layout.addWidget(self._cover_lbl)

        info_col = QVBoxLayout()
        info_col.setSpacing(2)
        self._title_lbl = QLabel("Ничего не играет")
        self._title_lbl.setObjectName("NPTitle")
        self._title_lbl.setMaximumWidth(210)
        info_col.addWidget(self._title_lbl)
        self._sub_lbl = QLabel("Воспроизведение")
        self._sub_lbl.setObjectName("NPStatus")
        info_col.addWidget(self._sub_lbl)
        c_layout.addLayout(info_col)

        # Кнопка быстрого избранного
        self._fav_btn = self._icon_btn("star_outline", "Быстро добавить / убрать из избранного", 30, color="#9CA3AF")
        self._fav_btn.clicked.connect(self.favorite_clicked)
        c_layout.addWidget(self._fav_btn)

        center_col = QVBoxLayout()
        center_col.setSpacing(4)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(6)
        ctrl_row.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._shuffle_btn = self._icon_btn("shuffle", "Хаотичный выбор (Shuffle)", 28)
        self._shuffle_btn.setCheckable(True)
        self._shuffle_btn.toggled.connect(self._on_shuffle_toggled)

        self._prev_btn = self._icon_btn("prev", "Предыдущая песня", 28)
        self._play_btn = QPushButton()
        self._play_btn.setObjectName("NPPlayBtn")
        self._play_btn.setFixedSize(32, 32)
        self._play_btn.setIcon(make_icon("pause", "#FFFFFF", 15))
        self._play_btn.setIconSize(QSize(15, 15))
        self._next_btn = self._icon_btn("next", "Следующая песня", 28)

        self._autoplay_btn = self._icon_btn("repeat", "Автовоспроизведение (по кругу с начала)", 28)
        self._autoplay_btn.setCheckable(True)
        self._autoplay_btn.toggled.connect(self._on_autoplay_toggled)

        self._stop_btn = self._icon_btn("stop", "Остановить", 28, color="#F43F5E")

        self._prev_btn.clicked.connect(self.prev_clicked)
        self._play_btn.clicked.connect(self.play_pause_clicked)
        self._next_btn.clicked.connect(self.next_clicked)
        self._stop_btn.clicked.connect(self.stop_clicked)

        for b in (
            self._shuffle_btn, self._prev_btn, self._play_btn,
            self._next_btn, self._autoplay_btn, self._stop_btn
        ):
            ctrl_row.addWidget(b)
        center_col.addLayout(ctrl_row)

        seek_row = QHBoxLayout()
        seek_row.setSpacing(8)
        self._cur_time_lbl = QLabel("0:00")
        self._cur_time_lbl.setObjectName("TimeLabel")
        self._cur_time_lbl.setFixedWidth(38)
        self._cur_time_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        seek_row.addWidget(self._cur_time_lbl)

        self._seek_slider = ClickJumpSlider(Qt.Orientation.Horizontal)
        self._seek_slider.setRange(0, 1000)
        self._seek_slider.sliderPressed.connect(lambda: setattr(self, "_user_dragging", True))
        self._seek_slider.sliderReleased.connect(self._on_drag_end)
        self._seek_slider.sliderMoved.connect(self._on_drag_move)
        seek_row.addWidget(self._seek_slider, 1)

        self._tot_time_lbl = QLabel("0:00")
        self._tot_time_lbl.setObjectName("TimeLabel")
        self._tot_time_lbl.setFixedWidth(38)
        seek_row.addWidget(self._tot_time_lbl)
        center_col.addLayout(seek_row)
        c_layout.addLayout(center_col, 1)

        # Кнопка стрелки «К играющей песне» + Караоке + Мини-режим
        self._locate_btn = self._icon_btn("locate", "Перейти к играющей песне", 32, color=ACTIVE_THEME.accent)
        self._locate_btn.clicked.connect(self.locate_clicked)
        c_layout.addWidget(self._locate_btn)

        self._karaoke_btn = self._icon_btn("mic", "Открыть Караоке (текст песни)", 32, color="#C084FC")
        self._karaoke_btn.clicked.connect(self.karaoke_clicked)
        c_layout.addWidget(self._karaoke_btn)

        self._mini_btn = QPushButton("  Мини")
        self._mini_btn.setObjectName("AccentOutlineBtn")
        self._mini_btn.setIcon(make_icon("mini", ACTIVE_THEME.accent, 15))
        self._mini_btn.setFixedHeight(34)
        self._mini_btn.clicked.connect(self.mini_mode_clicked)
        c_layout.addWidget(self._mini_btn)

        outer.addWidget(card)
        self._anim = QPropertyAnimation(self, b"maximumHeight", self)
        self._anim.setDuration(240)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    @staticmethod
    def _icon_btn(icon_kind: str, tip: str, size: int, color: str = "#9CA3AF") -> QPushButton:
        btn = QPushButton()
        btn.setObjectName("GhostIconBtn")
        btn.setFixedSize(size, size)
        btn.setIcon(make_icon(icon_kind, color, 14))
        btn.setIconSize(QSize(14, 14))
        btn.setToolTip(tip)
        return btn

    def sync_modes(self, autoplay: bool, shuffle: bool) -> None:
        self._autoplay_btn.blockSignals(True)
        self._autoplay_btn.setChecked(autoplay)
        self._autoplay_btn.blockSignals(False)
        self._autoplay_btn.setIcon(make_icon("repeat", ACTIVE_THEME.accent if autoplay else "#9CA3AF", 14))

        self._shuffle_btn.blockSignals(True)
        self._shuffle_btn.setChecked(shuffle)
        self._shuffle_btn.blockSignals(False)
        self._shuffle_btn.setIcon(make_icon("shuffle", ACTIVE_THEME.accent if shuffle else "#9CA3AF", 14))

    def _on_autoplay_toggled(self, checked: bool) -> None:
        self._autoplay_btn.setIcon(make_icon("repeat", ACTIVE_THEME.accent if checked else "#9CA3AF", 14))
        self.autoplay_toggled.emit(checked)

    def _on_shuffle_toggled(self, checked: bool) -> None:
        self._shuffle_btn.setIcon(make_icon("shuffle", ACTIVE_THEME.accent if checked else "#9CA3AF", 14))
        self.shuffle_toggled.emit(checked)

    def set_open(self, should_open: bool) -> None:
        if self._is_open == should_open:
            return
        self._is_open = should_open
        self._anim.stop()
        self._anim.setStartValue(self.maximumHeight())
        self._anim.setEndValue(self._expanded_height if should_open else 0)
        self._anim.start()

    def update_track(self, pad: SoundPadConfig, pos: float, duration: float, is_playing: bool) -> None:
        self._duration = duration
        fm = QFontMetrics(self._title_lbl.font())
        self._title_lbl.setText(fm.elidedText(pad.name, Qt.TextElideMode.ElideRight, 200))
        self._sub_lbl.setText("● Воспроизводится" if is_playing else "❚❚ На паузе")
        self._cover_lbl.setPixmap(load_cover_pixmap(pad.cover_path, 50, 10.0, pad.color))
        self._fav_btn.setIcon(
            make_icon("star_filled" if pad.favorite else "star_outline", "#F59E0B" if pad.favorite else "#9CA3AF", 16)
        )
        self._play_btn.setIcon(make_icon("pause" if is_playing else "play", "#FFFFFF", 15))
        self._tot_time_lbl.setText(format_time(duration))

        if not self._user_dragging:
            self._cur_time_lbl.setText(format_time(pos))
            val = int((pos / duration) * 1000) if duration > 0 else 0
            self._seek_slider.blockSignals(True)
            self._seek_slider.setValue(max(0, min(1000, val)))
            self._seek_slider.blockSignals(False)

    def _on_drag_move(self, val: int) -> None:
        if self._duration > 0:
            self._cur_time_lbl.setText(format_time((val / 1000.0) * self._duration))
        if not self._user_dragging and self._duration > 0:
            self.seek_requested.emit((val / 1000.0) * self._duration)

    def _on_drag_end(self) -> None:
        self._user_dragging = False
        if self._duration > 0:
            self.seek_requested.emit((self._seek_slider.value() / 1000.0) * self._duration)


class AnimatedCoverBadge(QWidget):
    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setFixedSize(68, 68)
        self._pm: Optional[QPixmap] = None
        self._color = QColor("#6366F1")
        self._playing = False
        self._phase = 0.0

    def set_track(self, cover_path: str, color_hex: str) -> None:
        self._color = QColor(color_hex)
        self._pm = load_cover_pixmap(cover_path, 58, 12.0, color_hex)
        self.update()

    def set_anim(self, playing: bool, phase: float) -> None:
        if self._playing != playing or (playing and self._phase != phase):
            self._playing = playing
            self._phase = phase
            self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if self._playing:
            pulse = 0.5 + 0.5 * math.sin(self._phase * 0.9)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(self._color.red(), self._color.green(), self._color.blue(), int(45 + 65 * pulse)))
            p.drawRoundedRect(QRectF(1, 1, 66, 66), 15, 15)
        if self._pm:
            p.drawPixmap(5, 5, self._pm)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(self._color if self._playing else QColor(ACTIVE_THEME.border), 1.6 if self._playing else 1.0))
        p.drawRoundedRect(QRectF(5, 5, 58, 58), 12, 12)
        if self._playing:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(13, 14, 18, 185))
            p.drawRoundedRect(QRectF(40, 42, 20, 18), 5, 5)
            p.setBrush(self._color.lighter(130))
            for i, off in enumerate((0.0, 1.4, 2.6)):
                bh = 4 + 8 * abs(math.sin(self._phase + off))
                p.drawRoundedRect(QRectF(43.5 + i * 5, 57 - bh, 3.0, bh), 1.4, 1.4)
        p.end()


class MiniPlayerWidget(QFrame):
    expand_clicked = pyqtSignal()
    pin_toggled = pyqtSignal(bool)
    prev_clicked = pyqtSignal()
    play_pause_clicked = pyqtSignal()
    next_clicked = pyqtSignal()
    stop_clicked = pyqtSignal()
    favorite_clicked = pyqtSignal()
    seek_requested = pyqtSignal(float)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("MiniPlayerRoot")
        self._duration = 0.0
        self._user_dragging = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(3)

        top = QHBoxLayout()
        top.setSpacing(10)
        self._cover = AnimatedCoverBadge()
        self._cover.set_track("", PAD_COLORS[0])
        top.addWidget(self._cover)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_col.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        self._title_lbl = QLabel("Выберите песню")
        self._title_lbl.setObjectName("MiniTitle")
        title_col.addWidget(self._title_lbl)
        self._status_lbl = QLabel("Готов к воспроизведению")
        self._status_lbl.setObjectName("NPStatus")
        title_col.addWidget(self._status_lbl)
        top.addLayout(title_col, 1)

        top_btns = QHBoxLayout()
        top_btns.setSpacing(6)
        top_btns.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._pin_btn = QPushButton()
        self._pin_btn.setObjectName("GhostPinBtn")
        self._pin_btn.setIcon(make_icon("pin", "#9CA3AF", 14))
        self._pin_btn.setIconSize(QSize(14, 14))
        self._pin_btn.setToolTip("Поверх всех окон")
        self._pin_btn.setCheckable(True)
        self._pin_btn.setFixedSize(30, 30)
        self._pin_btn.toggled.connect(self._on_pin_toggled)
        top_btns.addWidget(self._pin_btn)

        self._expand_btn = QPushButton()
        self._expand_btn.setObjectName("AccentOutlineBtn")
        self._expand_btn.setIcon(make_icon("expand", ACTIVE_THEME.accent, 14))
        self._expand_btn.setIconSize(QSize(14, 14))
        self._expand_btn.setToolTip("Вернуться в полный режим")
        self._expand_btn.setFixedSize(30, 30)
        self._expand_btn.clicked.connect(self.expand_clicked)
        top_btns.addWidget(self._expand_btn)
        top.addLayout(top_btns)
        layout.addLayout(top)
        self._drag_pos: Optional[QPoint] = None

        seek_row = QHBoxLayout()
        seek_row.setSpacing(8)
        self._cur_lbl = QLabel("0:00")
        self._cur_lbl.setObjectName("TimeLabel")
        self._cur_lbl.setFixedWidth(36)
        seek_row.addWidget(self._cur_lbl)

        self._seek = ClickJumpSlider(Qt.Orientation.Horizontal)
        self._seek.setRange(0, 1000)
        self._seek.sliderPressed.connect(lambda: setattr(self, "_user_dragging", True))
        self._seek.sliderReleased.connect(self._on_drag_end)
        self._seek.sliderMoved.connect(self._on_drag_move)
        seek_row.addWidget(self._seek, 1)

        self._tot_lbl = QLabel("0:00")
        self._tot_lbl.setObjectName("TimeLabel")
        self._tot_lbl.setFixedWidth(36)
        self._tot_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        seek_row.addWidget(self._tot_lbl)
        layout.addLayout(seek_row)

        ctrl = QHBoxLayout()
        ctrl.setSpacing(10)
        ctrl.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._fav_btn = self._btn("star_outline", "Быстрое избранное", 34, color="#9CA3AF")
        self._prev_btn = self._btn("prev", "Предыдущий трек", 34)
        self._play_btn = QPushButton()
        self._play_btn.setObjectName("MiniPlayBtn")
        self._play_btn.setFixedSize(42, 42)
        self._play_btn.setIcon(make_icon("play", "#FFFFFF", 18))
        self._play_btn.setIconSize(QSize(18, 18))
        self._next_btn = self._btn("next", "Следующий трек", 34)
        self._stop_btn = self._btn("stop", "Остановить", 34, color="#F43F5E")

        self._fav_btn.clicked.connect(self.favorite_clicked)
        self._prev_btn.clicked.connect(self.prev_clicked)
        self._play_btn.clicked.connect(self.play_pause_clicked)
        self._next_btn.clicked.connect(self.next_clicked)
        self._stop_btn.clicked.connect(self.stop_clicked)

        for b in (self._fav_btn, self._prev_btn, self._play_btn, self._next_btn, self._stop_btn):
            ctrl.addWidget(b)
        layout.addLayout(ctrl)

    @staticmethod
    def _btn(icon_kind: str, tip: str, size: int, color: str = "#9CA3AF") -> QPushButton:
        b = QPushButton()
        b.setObjectName("MiniCtrlBtn")
        b.setFixedSize(size, size)
        b.setIcon(make_icon(icon_kind, color, 15))
        b.setIconSize(QSize(15, 15))
        b.setToolTip(tip)
        return b

    def play_enter_animation(self) -> None:
        pass

    def _on_pin_toggled(self, checked: bool) -> None:
        self._pin_btn.setIcon(make_icon("pin", ACTIVE_THEME.accent if checked else "#9CA3AF", 14))
        self.pin_toggled.emit(checked)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            win = self.window()
            if win is not None:
                self._drag_pos = event.globalPosition().toPoint() - win.frameGeometry().topLeft()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_pos is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            win = self.window()
            if win is not None:
                win.move(event.globalPosition().toPoint() - self._drag_pos)
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_pos = None
        super().mouseReleaseEvent(event)

    def update_state(
        self, pad: Optional[SoundPadConfig], pos: float, duration: float, is_playing: bool, is_paused: bool, phase: float
    ) -> None:
        self._duration = duration
        if pad:
            fm = QFontMetrics(self._title_lbl.font())
            self._title_lbl.setText(fm.elidedText(pad.name, Qt.TextElideMode.ElideRight, 195))
            self._cover.set_track(pad.cover_path, pad.color)
            self._status_lbl.setText("● Воспроизводится" if is_playing else ("❚❚ На паузе" if is_paused else "Остановлено"))
        else:
            self._title_lbl.setText("Ничего не играет")
            self._status_lbl.setText("Запустите песню в полном режиме")
            self._cover.set_track("", ACTIVE_THEME.accent)

        self._cover.set_anim(is_playing, phase)
        self._seek.set_anim(is_playing, phase)
        is_fav = bool(pad and pad.favorite)
        self._fav_btn.setIcon(
            make_icon("star_filled" if is_fav else "star_outline", "#F59E0B" if is_fav else "#9CA3AF", 15)
        )
        self._play_btn.setIcon(make_icon("pause" if is_playing else "play", "#FFFFFF", 18))
        self._tot_lbl.setText(format_time(duration))
        if not self._user_dragging:
            self._cur_lbl.setText(format_time(pos))
            val = int((pos / duration) * 1000) if duration > 0 else 0
            self._seek.blockSignals(True)
            self._seek.setValue(max(0, min(1000, val)))
            self._seek.blockSignals(False)

    def _on_drag_move(self, val: int) -> None:
        if self._duration > 0:
            self._cur_lbl.setText(format_time((val / 1000.0) * self._duration))
        if not self._user_dragging and self._duration > 0:
            self.seek_requested.emit((val / 1000.0) * self._duration)

    def _on_drag_end(self) -> None:
        self._user_dragging = False
        if self._duration > 0:
            self.seek_requested.emit((self._seek.value() / 1000.0) * self._duration)


class SnapGuidesOverlay(QWidget):
    """Полноэкранный прозрачный слой с белыми линиями выравнивания (1:2, 1:3, 1:4) при перетаскивании HUD."""

    RATIOS: List[Tuple[float, str]] = [
        (0.5, "1:2"),
        (1.0 / 3.0, "1:3"),
        (2.0 / 3.0, "2:3"),
        (0.25, "1:4"),
        (0.75, "3:4"),
    ]

    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._active_x: Optional[Tuple[int, str, bool]] = None  # (x_local, label, snapped)
        self._active_y: Optional[Tuple[int, str, bool]] = None  # (y_local, label, snapped)

    def begin_drag(self, screen_geo: QRect) -> None:
        self.setGeometry(screen_geo)
        self._active_x = None
        self._active_y = None
        self.show()

    def end_drag(self) -> None:
        self._active_x = None
        self._active_y = None
        self.hide()

    def compute_snap(self, cx_global: float, cy_global: float, show_radius: float = 48.0, snap_radius: float = 14.0) -> Tuple[Optional[int], Optional[int]]:
        """Находит ближайшую линию (1:2, 1:3, 1:4) по X и Y. Показывает ТОЛЬКО ближайшую активную линию."""
        geo = self.geometry()
        best_x = None
        best_dx = show_radius + 1.0
        for ratio, label in self.RATIOS:
            gx = geo.left() + geo.width() * ratio
            dx = abs(cx_global - gx)
            if dx <= show_radius and dx < best_dx:
                best_dx = dx
                best_x = (int(round(gx)), int(round(gx - geo.left())), label, dx <= snap_radius)

        best_y = None
        best_dy = show_radius + 1.0
        for ratio, label in self.RATIOS:
            gy = geo.top() + geo.height() * ratio
            dy = abs(cy_global - gy)
            if dy <= show_radius and dy < best_dy:
                best_dy = dy
                best_y = (int(round(gy)), int(round(gy - geo.top())), label, dy <= snap_radius)

        self._active_x = (best_x[1], best_x[2], best_x[3]) if best_x else None
        self._active_y = (best_y[1], best_y[2], best_y[3]) if best_y else None
        self.update()

        snapped_cx = best_x[0] if (best_x and best_x[3]) else None
        snapped_cy = best_y[0] if (best_y and best_y[3]) else None
        return snapped_cx, snapped_cy

    def paintEvent(self, event) -> None:
        if not self._active_x and not self._active_y:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        badge_font = QFont("Segoe UI", 8, QFont.Weight.Bold)
        p.setFont(badge_font)

        if self._active_x:
            lx, label, snapped = self._active_x
            pen = QPen(QColor(255, 255, 255, 225 if snapped else 125), 1.5 if snapped else 1.0,
                       Qt.PenStyle.SolidLine if snapped else Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.drawLine(lx, 0, lx, h)
            # Бейдж пропорции сверху
            pill = QRectF(lx - 18, 12, 36, 20)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 230 if snapped else 160))
            p.drawRoundedRect(pill, 6, 6)
            p.setPen(QColor("#0F172A"))
            p.drawText(pill, Qt.AlignmentFlag.AlignCenter, label)

        if self._active_y:
            ly, label, snapped = self._active_y
            pen = QPen(QColor(255, 255, 255, 225 if snapped else 125), 1.5 if snapped else 1.0,
                       Qt.PenStyle.SolidLine if snapped else Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.drawLine(0, ly, w, ly)
            pill = QRectF(12, ly - 10, 36, 20)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 230 if snapped else 160))
            p.drawRoundedRect(pill, 6, 6)
            p.setPen(QColor("#0F172A"))
            p.drawText(pill, Qt.AlignmentFlag.AlignCenter, label)
        p.end()


class GameOverlayWindow(QWidget):
    """Ультра-компактный игровой оверлей поверх всего + плавные всплывающие субтитры караоке."""

    exit_requested = pyqtSignal()
    position_changed = pyqtSignal(int, int)
    lock_changed = pyqtSignal(bool)
    lyrics_toggled = pyqtSignal(bool)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(316, 58)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

        self._title = "Ничего не играет"
        self._pos = 0.0
        self._dur = 0.0
        self._playing = False
        self._phase = 0.0
        self._color = QColor("#6366F1")
        self._cover_pm = make_placeholder_cover("#6366F1", 38, 9.0)

        # По умолчанию текст песни в игровом режиме выключен (включается в Настройках)
        self._show_lyrics = False
        self._cur_lyric = ""
        self._next_lyric = ""
        self._lyric_elapsed = 0.0
        self._lyric_dur = 1.0
        self._lyric_alpha = 0.0
        self._lyric_slide = 0.0

        self._locked = False
        self._click_through = False
        self._drag_offset: Optional[QPointF] = None
        self._guides = SnapGuidesOverlay()

        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._open_menu)

    def set_show_lyrics(self, enabled: bool) -> None:
        self._show_lyrics = enabled
        self.setFixedSize(316, 94 if enabled else 58)
        if not enabled:
            self._lyric_alpha = 0.0
        self.update()

    def set_locked(self, locked: bool) -> None:
        self._locked = locked
        self.setCursor(Qt.CursorShape.ArrowCursor if locked else Qt.CursorShape.OpenHandCursor)
        self.update()

    def set_click_through(self, enabled: bool) -> None:
        self._click_through = enabled
        self.setWindowFlag(Qt.WindowType.WindowTransparentForInput, enabled)
        if self.isVisible():
            self.show()

    def update_state(
        self,
        pad: Optional[SoundPadConfig],
        pos: float,
        dur: float,
        is_playing: bool,
        phase: float,
        lyric_window: Tuple[str, str, float, float] = ("", "", 0.0, 0.0),
    ) -> None:
        if pad:
            self._title = pad.name
            self._color = QColor(pad.color)
            self._cover_pm = load_cover_pixmap(pad.cover_path, 38, 9.0, pad.color)
        else:
            self._title = "Soundboard · ожидание"
            self._color = QColor(ACTIVE_THEME.accent)
            self._cover_pm = make_placeholder_cover(ACTIVE_THEME.accent, 38, 9.0)
        self._pos = pos
        self._dur = dur
        self._playing = is_playing
        self._phase = phase

        cur_l, _next_l, l_el, l_dur = lyric_window
        has_text = self._show_lyrics and is_playing and bool(cur_l)
        if cur_l != self._cur_lyric:
            self._lyric_slide = 8.0
            self._cur_lyric = cur_l
        self._lyric_elapsed = l_el
        self._lyric_dur = max(0.4, l_dur)

        # Плавный fade-in и fade-out (и лёгкое затухание в последние 0.25с строки)
        if has_text:
            target_alpha = 1.0
            if cur_l and l_dur > 0.8 and (l_dur - l_el) < 0.25:
                target_alpha = max(0.35, (l_dur - l_el) / 0.25)
        else:
            target_alpha = 0.0
        self._lyric_alpha += (target_alpha - self._lyric_alpha) * 0.20
        if self._lyric_alpha < 0.01:
            self._lyric_alpha = 0.0
        self._lyric_slide *= 0.72
        if abs(self._lyric_slide) < 0.2:
            self._lyric_slide = 0.0

        self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and not self._locked:
            self._drag_offset = event.globalPosition() - QPointF(self.frameGeometry().topLeft())
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            screen = QApplication.screenAt(event.globalPosition().toPoint()) or QApplication.primaryScreen()
            if screen:
                self._guides.begin_drag(screen.availableGeometry())
                self.raise_()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and not self._locked:
            raw_tl = event.globalPosition() - self._drag_offset
            nx, ny = int(raw_tl.x()), int(raw_tl.y())
            cx = nx + self.width() / 2.0
            cy = ny + self.height() / 2.0
            snap_cx, snap_cy = self._guides.compute_snap(cx, cy)
            if snap_cx is not None:
                nx = int(round(snap_cx - self.width() / 2.0))
            if snap_cy is not None:
                ny = int(round(snap_cy - self.height() / 2.0))
            self.move(nx, ny)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._drag_offset is not None:
            self._drag_offset = None
            self._guides.end_drag()
            self.setCursor(Qt.CursorShape.ArrowCursor if self._locked else Qt.CursorShape.OpenHandCursor)
            self.position_changed.emit(self.x(), self.y())
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def hideEvent(self, event) -> None:
        self._guides.end_drag()
        super().hideEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.exit_requested.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def _open_menu(self, pos) -> None:
        menu = QMenu(self)
        act_lyr = QAction("Показывать текст песни (Караоке)", self)
        act_lyr.setCheckable(True)
        act_lyr.setChecked(self._show_lyrics)
        act_lock = QAction("Открепить позицию" if self._locked else "Закрепить позицию", self)
        act_ct = QAction("Прозрачность для кликов (выход через трей)", self)
        act_ct.setCheckable(True)
        act_ct.setChecked(self._click_through)
        act_exit = QAction("Выйти из игрового режима", self)

        act_lyr.triggered.connect(self._toggle_lyrics)
        act_lock.triggered.connect(self._toggle_lock)
        act_ct.triggered.connect(lambda: self.set_click_through(not self._click_through))
        act_exit.triggered.connect(self.exit_requested.emit)

        menu.addAction(act_lyr)
        menu.addAction(act_lock)
        menu.addAction(act_ct)
        menu.addSeparator()
        menu.addAction(act_exit)
        menu.exec(self.mapToGlobal(pos))

    def _toggle_lyrics(self) -> None:
        self.set_show_lyrics(not self._show_lyrics)
        self.lyrics_toggled.emit(self._show_lyrics)

    def _toggle_lock(self) -> None:
        self.set_locked(not self._locked)
        self.lock_changed.emit(self._locked)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        w = self.width()
        bar_h_box = 58.0
        rect = QRectF(1.5, 1.5, w - 3.0, bar_h_box - 3.0)

        # Статичная стеклянная подложка (верхний бар)
        bg_c = QColor(ACTIVE_THEME.surface)
        bg_c.setAlpha(232)
        p.setBrush(bg_c)
        border_c = self._color if self._playing else QColor(ACTIVE_THEME.border)
        p.setPen(QPen(border_c, 1.3 if self._playing else 1.0))
        p.drawRoundedRect(rect, 14.0, 14.0)

        # Обложка (статичная, 38x38)
        p.drawPixmap(10, 10, self._cover_pm)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(self._color if self._playing else QColor(255, 255, 255, 40), 1.2 if self._playing else 0.8))
        p.drawRoundedRect(QRectF(10, 10, 38, 38), 9.0, 9.0)

        # Название песни + время
        left_x = 58.0
        right_pad = 12.0
        avail_w = w - left_x - right_pad

        time_text = f"{format_time(self._pos)} / {format_time(self._dur)}" if self._dur > 0 else ""
        time_font = QFont("Segoe UI", 8)
        p.setFont(time_font)
        fm_time = QFontMetrics(time_font)
        time_w = fm_time.horizontalAdvance(time_text) + (6 if time_text else 0)

        title_font = QFont("Segoe UI", 9, QFont.Weight.DemiBold)
        p.setFont(title_font)
        p.setPen(QColor(ACTIVE_THEME.text))
        fm_title = QFontMetrics(title_font)
        elided_title = fm_title.elidedText(self._title, Qt.TextElideMode.ElideRight, int(max(40, avail_w - time_w)))
        p.drawText(QRectF(left_x, 9, avail_w - time_w, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided_title)

        if time_text:
            p.setFont(time_font)
            p.setPen(QColor(ACTIVE_THEME.muted))
            p.drawText(QRectF(left_x, 10, avail_w, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, time_text)

        # Вертикально анимированный бар прогресса песни
        bar_center_y = 41.0
        num_bars = 36
        step = avail_w / num_bars
        bar_w = max(2.4, step * 0.56)
        frac = max(0.0, min(1.0, (self._pos / self._dur) if self._dur > 0 else 0.0))
        filled_bars = int(round(frac * num_bars))

        p.setPen(Qt.PenStyle.NoPen)
        inactive_c = QColor(ACTIVE_THEME.muted)
        inactive_c.setAlpha(65)

        for i in range(num_bars):
            bx = left_x + i * step
            is_played = i < filled_bars
            if is_played and self._playing:
                wave = 0.5 + 0.5 * math.sin(self._phase * 1.15 - i * 0.42)
                bh = 4.0 + wave * 10.5
                p.setBrush(self._color.lighter(115) if i == filled_bars - 1 else self._color)
            elif is_played:
                bh = 5.0
                p.setBrush(self._color)
            else:
                bh = 3.5
                p.setBrush(inactive_c)
            p.drawRoundedRect(QRectF(bx, bar_center_y - bh / 2.0, bar_w, bh), bar_w / 2.0, bar_w / 2.0)

        # Чистый текст текущей строки прямо под баром (БЕЗ рамочки и БЕЗ предсказания следующей строки)
        if self._lyric_alpha > 0.01 and self._cur_lyric:
            p.save()
            p.setOpacity(self._lyric_alpha)
            cur_font = QFont("Segoe UI", 10, QFont.Weight.Bold)
            p.setFont(cur_font)
            fm_c = QFontMetrics(cur_font)
            text_y = bar_h_box + 6.0 + self._lyric_slide
            elided = fm_c.elidedText(self._cur_lyric, Qt.TextElideMode.ElideRight, int(w - 12))
            text_rect = QRectF(6, text_y, w - 12, 24)

            # Чёткая тёмная тень, чтобы текст легко читался поверх любой игры без рамки
            p.setPen(QColor(0, 0, 0, 210))
            p.drawText(text_rect.translated(1.2, 1.4), Qt.AlignmentFlag.AlignCenter, elided)
            p.drawText(text_rect.translated(-0.8, 0.8), Qt.AlignmentFlag.AlignCenter, elided)

            p.setPen(QColor("#FFFFFF"))
            p.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, elided)
            p.restore()

        p.end()


# ---------------------------------------------------------------------------
# Диалоги: запись клавиши и настройки звука
# ---------------------------------------------------------------------------


PLAYER_HOTKEY_ACTIONS: List[Tuple[str, str]] = [
    ("player:play_pause", "Пауза / Продолжить"),
    ("player:next", "Следующий трек"),
    ("player:prev", "Предыдущий трек"),
    ("player:vol_up", "Громче (+10%)"),
    ("player:vol_down", "Тише (-10%)"),
    ("player:toggle_game", "Переключить игровой режим (HUD)"),
    ("stop_all", "Стоп все звуки"),
]


class PlayerHotkeysDialog(QDialog):
    """Окно настройки глобальных горячих клавиш управления плеером (работают поверх игр)."""

    def __init__(self, current_binds: Dict[str, str], parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("Глобальные бинды плеера")
        self.setMinimumWidth(480)
        self._binds = dict(current_binds)
        self._labels: Dict[str, QLabel] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)

        hint = QLabel("Эти горячие клавиши работают глобально поверх игр и любых программ:")
        hint.setObjectName("MutedLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        for action_id, title in PLAYER_HOTKEY_ACTIONS:
            row = QHBoxLayout()
            row.setSpacing(8)
            name_lbl = QLabel(title)
            name_lbl.setMinimumWidth(205)
            row.addWidget(name_lbl)

            hk_lbl = QLabel(self._binds.get(action_id) or "Не назначен")
            hk_lbl.setObjectName("HotkeyInline")
            hk_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._labels[action_id] = hk_lbl
            row.addWidget(hk_lbl, 1)

            rec_btn = QPushButton("Записать")
            rec_btn.clicked.connect(lambda _c=False, aid=action_id, t=title: self._record(aid, t))
            clr_btn = QPushButton("×")
            clr_btn.setFixedWidth(30)
            clr_btn.setToolTip("Сбросить")
            clr_btn.clicked.connect(lambda _c=False, aid=action_id: self._clear(aid))
            row.addWidget(rec_btn)
            row.addWidget(clr_btn)
            layout.addLayout(row)

        layout.addSpacing(8)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        ok_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok_btn.setText("Применить")
        ok_btn.setObjectName("PrimaryBtn")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _record(self, action_id: str, title: str) -> None:
        dlg = HotkeyDialog(self._binds.get(action_id, ""), f"Бинд: {title}", self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            hk = dlg.selected_hotkey()
            self._binds[action_id] = hk
            self._labels[action_id].setText(hk or "Не назначен")

    def _clear(self, action_id: str) -> None:
        self._binds[action_id] = ""
        self._labels[action_id].setText("Не назначен")

    def result_binds(self) -> Dict[str, str]:
        return dict(self._binds)


class HotkeyDialog(QDialog):
    def __init__(self, current_hotkey: str = "", title: str = "Горячая клавиша", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setFixedSize(380, 195)
        self._hotkey = current_hotkey

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(14)

        hint = QLabel("Нажмите клавишу или комбинацию (например, Ctrl+Alt+1, F5, Num+1):")
        hint.setWordWrap(True)
        hint.setObjectName("MutedLabel")
        layout.addWidget(hint)

        self._preview = QLabel(current_hotkey if current_hotkey else "Ожидание нажатия...")
        self._preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._preview.setObjectName("HotkeyPreview")
        self._preview.setMinimumHeight(48)
        layout.addWidget(self._preview)

        btn_row = QHBoxLayout()
        clear_btn = QPushButton("Очистить")
        clear_btn.clicked.connect(self._clear)
        btn_row.addWidget(clear_btn)
        btn_row.addStretch()

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        ok_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok_btn.setText("Сохранить")
        ok_btn.setObjectName("PrimaryBtn")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        btn_row.addWidget(buttons)
        layout.addLayout(btn_row)

    def _clear(self) -> None:
        self._hotkey = ""
        self._preview.setText("Не назначена")

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.reject()
            return
        hk = qt_key_event_to_hotkey(event)
        if hk:
            self._hotkey = hk
            self._preview.setText(hk)
        event.accept()

    def selected_hotkey(self) -> str:
        return self._hotkey


class PadEditDialog(QDialog):
    def __init__(self, pad: SoundPadConfig, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("Настройки звука")
        self.setMinimumWidth(470)
        self._play_hotkey = pad.hotkey
        self._stop_hotkey = pad.stop_hotkey
        self._color = pad.color
        self._cover_path = pad.cover_path

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(9)

        name_row = QHBoxLayout()
        name_row.setSpacing(8)
        c1 = QVBoxLayout()
        c1.addWidget(self._lbl("Название песни"))
        self._name_edit = QLineEdit(pad.name)
        c1.addWidget(self._name_edit)
        c2 = QVBoxLayout()
        c2.addWidget(self._lbl("Автор (для обложки)"))
        self._artist_edit = QLineEdit(pad.artist)
        self._artist_edit.setPlaceholderText("Исполнитель")
        c2.addWidget(self._artist_edit)
        name_row.addLayout(c1, 1)
        name_row.addLayout(c2, 1)
        layout.addLayout(name_row)

        layout.addWidget(self._lbl("Аудиофайл (MP3 / WAV)"))
        file_row = QHBoxLayout()
        file_row.setSpacing(8)
        self._path_edit = QLineEdit(pad.file_path)
        browse_btn = QPushButton("Обзор...")
        browse_btn.clicked.connect(self._browse_file)
        file_row.addWidget(self._path_edit, 1)
        file_row.addWidget(browse_btn)
        layout.addLayout(file_row)

        layout.addWidget(self._lbl("Обложка / логотип"))
        cover_row = QHBoxLayout()
        cover_row.setSpacing(8)
        self._cover_preview = QLabel()
        self._cover_preview.setFixedSize(44, 44)
        self._cover_preview.setPixmap(load_cover_pixmap(self._cover_path, 44, 9.0, self._color))
        cover_row.addWidget(self._cover_preview)

        cover_pick = QPushButton("С диска...")
        cover_pick.clicked.connect(self._browse_cover)
        cover_auto = QPushButton("Найти автоматически...")
        cover_auto.clicked.connect(self._auto_cover)
        cover_clear = QPushButton("Убрать")
        cover_clear.clicked.connect(self._clear_cover)
        cover_row.addWidget(cover_pick)
        cover_row.addWidget(cover_auto)
        cover_row.addWidget(cover_clear)
        cover_row.addStretch()
        layout.addLayout(cover_row)

        layout.addWidget(self._lbl("Бинд на включение песни"))
        hk_play_row = QHBoxLayout()
        hk_play_row.setSpacing(8)
        self._play_hk_lbl = QLabel(self._play_hotkey or "Не назначен")
        self._play_hk_lbl.setObjectName("HotkeyInline")
        rec_play = QPushButton("Записать...")
        rec_play.clicked.connect(self._record_play_hotkey)
        clr_play = QPushButton("Сбросить")
        clr_play.clicked.connect(self._clear_play_hotkey)
        hk_play_row.addWidget(self._play_hk_lbl, 1)
        hk_play_row.addWidget(rec_play)
        hk_play_row.addWidget(clr_play)
        layout.addLayout(hk_play_row)

        layout.addWidget(self._lbl("Бинд на выключение этой песни"))
        hk_stop_row = QHBoxLayout()
        hk_stop_row.setSpacing(8)
        self._stop_hk_lbl = QLabel(self._stop_hotkey or "Не назначен")
        self._stop_hk_lbl.setObjectName("HotkeyInlineStop")
        rec_stop = QPushButton("Записать...")
        rec_stop.clicked.connect(self._record_stop_hotkey)
        clr_stop = QPushButton("Сбросить")
        clr_stop.clicked.connect(self._clear_stop_hotkey)
        hk_stop_row.addWidget(self._stop_hk_lbl, 1)
        hk_stop_row.addWidget(rec_stop)
        hk_stop_row.addWidget(clr_stop)
        layout.addLayout(hk_stop_row)

        vol_row = QHBoxLayout()
        vol_row.addWidget(self._lbl("Громкость звука"))
        vol_row.addStretch()
        self._vol_value_lbl = QLabel(f"{int(round(pad.volume * 100))}%")
        self._vol_value_lbl.setObjectName("PercentLabel")
        vol_row.addWidget(self._vol_value_lbl)
        layout.addLayout(vol_row)

        self._vol_slider = QSlider(Qt.Orientation.Horizontal)
        self._vol_slider.setRange(0, 100)
        self._vol_slider.setValue(int(round(pad.volume * 100)))
        self._vol_slider.valueChanged.connect(lambda v: self._vol_value_lbl.setText(f"{v}%"))
        layout.addWidget(self._vol_slider)

        self._fav_chk = QCheckBox("В избранном")
        self._fav_chk.setChecked(pad.favorite)
        layout.addWidget(self._fav_chk)

        layout.addWidget(self._lbl("Цвет акцента"))
        color_row = QHBoxLayout()
        color_row.setSpacing(10)
        self._color_buttons: List[Tuple[str, QPushButton]] = []
        for hex_color in PAD_COLORS:
            btn = QPushButton()
            btn.setFixedSize(28, 28)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, col=hex_color: self._select_color(col))
            self._color_buttons.append((hex_color, btn))
            color_row.addWidget(btn)
        color_row.addStretch()
        layout.addLayout(color_row)
        self._refresh_color_buttons()

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        ok_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok_btn.setText("Сохранить")
        ok_btn.setObjectName("PrimaryBtn")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Отмена")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    @staticmethod
    def _lbl(text: str) -> QLabel:
        l = QLabel(text)
        l.setObjectName("MutedLabel")
        return l

    def _browse_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Выберите аудиофайл", "", "Аудиофайлы (*.mp3 *.wav)")
        if path:
            self._path_edit.setText(path)
            if not self._name_edit.text().strip():
                self._name_edit.setText(Path(path).stem)

    def _browse_cover(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Выберите обложку", "", "Изображения (*.png *.jpg *.jpeg *.webp *.bmp)")
        if path:
            self._cover_path = str(Path(path).resolve())
            self._cover_preview.setPixmap(load_cover_pixmap(self._cover_path, 44, 9.0, self._color))

    def _auto_cover(self) -> None:
        dlg = CoverSearchDialog(self._name_edit.text(), self._artist_edit.text(), self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            cov, art, title = dlg.result_data()
            if cov:
                self._cover_path = cov
                self._cover_preview.setPixmap(load_cover_pixmap(cov, 44, 9.0, self._color))
            if art:
                self._artist_edit.setText(art)
            if title and not self._name_edit.text().strip():
                self._name_edit.setText(title)

    def _clear_cover(self) -> None:
        self._cover_path = ""
        self._cover_preview.setPixmap(load_cover_pixmap("", 44, 9.0, self._color))

    def _record_play_hotkey(self) -> None:
        dlg = HotkeyDialog(self._play_hotkey, "Бинд на включение", self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._play_hotkey = dlg.selected_hotkey()
            self._play_hk_lbl.setText(self._play_hotkey or "Не назначен")

    def _clear_play_hotkey(self) -> None:
        self._play_hotkey = ""
        self._play_hk_lbl.setText("Не назначен")

    def _record_stop_hotkey(self) -> None:
        dlg = HotkeyDialog(self._stop_hotkey, "Бинд на выключение", self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._stop_hotkey = dlg.selected_hotkey()
            self._stop_hk_lbl.setText(self._stop_hotkey or "Не назначен")

    def _clear_stop_hotkey(self) -> None:
        self._stop_hotkey = ""
        self._stop_hk_lbl.setText("Не назначен")

    def _select_color(self, hex_color: str) -> None:
        self._color = hex_color
        self._refresh_color_buttons()
        if not self._cover_path:
            self._cover_preview.setPixmap(load_cover_pixmap("", 44, 9.0, self._color))

    def _refresh_color_buttons(self) -> None:
        for hex_color, btn in self._color_buttons:
            selected = hex_color == self._color
            border = "2.5px solid #FFFFFF" if selected else "1px solid rgba(128,128,128,0.35)"
            btn.setText("✓" if selected else "")
            btn.setStyleSheet(
                f"background-color: {hex_color}; color: #FFFFFF; font-weight: 700; "
                f"border: {border}; border-radius: 14px; padding: 0px;"
            )

    def result_values(self) -> Tuple[str, str, str, str, str, float, str, bool, str]:
        name = self._name_edit.text().strip() or Path(self._path_edit.text()).stem or "Звук"
        return (
            name,
            self._artist_edit.text().strip(),
            self._path_edit.text().strip(),
            self._play_hotkey,
            self._stop_hotkey,
            self._vol_slider.value() / 100.0,
            self._color,
            self._fav_chk.isChecked(),
            self._cover_path,
        )


# ---------------------------------------------------------------------------
# Главное окно приложения
# ---------------------------------------------------------------------------


class DraggableHeaderBar(QFrame):
    """Верхняя шапка-заголовок для frameless-окна: перетаскивание за пустую область и двойной клик для разворота."""

    double_clicked = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._drag_offset: Optional[QPoint] = None

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            win = self.window()
            if win is not None:
                if win.isMaximized():
                    # Плавный выход из развёрнутого состояния с сохранением позиции под курсором
                    ratio = event.position().x() / max(1.0, float(self.width()))
                    win.showNormal()
                    gx = int(event.globalPosition().x())
                    gy = int(event.globalPosition().y())
                    nx = gx - int(win.width() * ratio)
                    ny = gy - int(event.position().y())
                    win.move(nx, ny)
                    self._drag_offset = QPoint(gx - nx, gy - ny)
                else:
                    self._drag_offset = event.globalPosition().toPoint() - win.frameGeometry().topLeft()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            win = self.window()
            if win is not None:
                win.move(event.globalPosition().toPoint() - self._drag_offset)
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.double_clicked.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class SoundboardWindow(QMainWindow):
    def __init__(self, app: QApplication):
        super().__init__()
        clear_session_cache()
        self._app = app
        self.setWindowTitle(APP_TITLE)
        self.setWindowIcon(make_icon("wave", "#6366F1", 24))
        self.resize(1120, 740)
        self.setMinimumSize(820, 560)
        self.setAcceptDrops(True)

        self._audio = AudioEngine()
        self._hotkeys = GlobalHotkeyManager(app)
        self._hotkeys.hotkey_triggered.connect(self._on_global_hotkey)
        self._stats = ProfileStatsStore()
        self._cloud = CloudClient()
        self._last_cloud_push_ts: float = 0.0
        self._last_listen_tick: float = time.monotonic()

        self._pads: List[SoundPadConfig] = []
        self._pad_widgets: Dict[str, SoundPadCard] = {}
        self._playlists: List[str] = []
        self._shared_playlists: List[dict] = []
        self._active_shared_id: Optional[str] = None
        self._sp_play_worker: Optional[PreviewTrackWorker] = None
        self._was_maximized_before_mini: bool = False
        self._active_playlist: Optional[str] = None
        self._offline_cache_limit_mb: int = 2048
        self._import_worker: Optional[PlaylistImportWorker] = None
        self._lib_fullscreen: bool = False
        self._saved_lib_width: int = 260
        self._overlap_sounds: bool = True
        self._autoplay_enabled: bool = True
        self._shuffle_enabled: bool = False
        self._ephemeral_wave_pad: Optional[SoundPadConfig] = None
        self._stop_all_hotkey: str = ""
        self._player_hotkeys: Dict[str, str] = {aid: "" for aid, _ in PLAYER_HOTKEY_ACTIONS if aid != "stop_all"}
        self._secondary_device_name: Optional[str] = None
        self._active_tab: str = "home"  # home | wave | all | fav | playlist | settings | search | karaoke | profile | history
        self._search_query: str = ""
        self._last_columns: int = 0
        self._anim_phase: float = 0.0
        self._last_played_pad_id: Optional[str] = None

        self._custom_theme = ThemeConfig(
            id="custom", name="Кастомная",
            bg="#0D0E12", surface="#13151C", card="#191C26", accent="#6366F1", text="#F4F4F5",
        )
        self._current_theme: ThemeConfig = PRESET_THEMES[0]

        self._mini_mode: bool = False
        self._game_mode: bool = False
        self._win_drag_pos: Optional[QPoint] = None
        self._resize_margin: int = 6
        self.setMouseTracking(True)
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
        )
        self._overlay_pos: Optional[Tuple[int, int]] = None
        self._overlay_locked: bool = False
        self._overlay_lyrics: bool = False
        self._discord_enabled: bool = True
        self._discord_client_id: str = DEFAULT_DISCORD_CLIENT_ID
        self._discord_rpc = DiscordRPCManager()
        self._saved_full_geo: Optional[QRect] = None
        self._geo_anim = QPropertyAnimation(self, b"geometry", self)
        self._geo_anim.setDuration(260)
        self._geo_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        self._overlay = GameOverlayWindow()
        self._overlay.exit_requested.connect(lambda: self._set_game_mode(False))
        self._overlay.position_changed.connect(self._on_overlay_moved)
        self._overlay.lock_changed.connect(self._on_overlay_lock_changed)
        self._overlay.lyrics_toggled.connect(self._on_overlay_lyrics_toggled)
        self._cover_workers: List[CoverAutoFetchWorker] = []

        self._build_ui()
        self._build_tray()
        self._load_config()
        self._apply_theme(self._current_theme, save=False)
        self._now_playing_bar.sync_modes(self._autoplay_enabled, self._shuffle_enabled)
        self._sync_settings_binds()
        self._rebuild_playlist_sidebar()
        self._update_stop_all_button()
        self._rebuild_grid()
        self._switch_tab("home")
        self._refresh_shared_playlists_async()
        self._fetch_dynamic_home_content_async()
        self._last_idle_sig: Optional[tuple] = None
        self._auto_fetch_missing_covers([p for p in self._pads if not p.cover_path])

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(250)  # Адаптивный таймер: 250 мс в простое, 33 мс при игре
        self._poll_timer.timeout.connect(self._sync_playing_states)
        self._poll_timer.start()

        # Если при первом запуске аккаунт не подключён — показываем чистую страницу регистрации (без песен)
        if not self._cloud.is_logged_in:
            self._show_auth_screen("register")
        else:
            # Автоматическая двусторонняя синхронизация с облаком при каждом запуске (статистика, плейлисты, аватарка)
            QTimer.singleShot(2500, self._startup_cloud_sync)

        # Обязательная проверка обновлений с VPS при запуске (автоустановка без спроса / офлайн -> Локалка)
        self._update_checker = UpdateCheckWorker(self._cloud, current_version=APP_VERSION, parent=self)
        self._update_checker.update_required.connect(self._on_mandatory_update_found)
        self._update_checker.offline_detected.connect(self._on_startup_offline)
        self._update_checker.start()

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        self._root_layout = QVBoxLayout(central)
        self._root_layout.setContentsMargins(0, 0, 0, 0)
        self._root_layout.setSpacing(0)

        self._full_container = QWidget()
        full_outer = QVBoxLayout(self._full_container)
        full_outer.setContentsMargins(0, 0, 0, 0)
        full_outer.setSpacing(0)

        # === ВЕРХНЯЯ ШАПКА (Лого + Домой + Поиск + Уведомления / История / Аккаунт + Кнопки окна) ===
        top_bar = DraggableHeaderBar()
        top_bar.setObjectName("TopHeaderBar")
        top_bar.setFixedHeight(48)
        top_bar.double_clicked.connect(self._toggle_maximize)
        tb_l = QHBoxLayout(top_bar)
        tb_l.setContentsMargins(12, 0, 10, 0)
        tb_l.setSpacing(8)

        self._logo_lbl = QPushButton()
        self._logo_lbl.setObjectName("HeaderLogoBtn")
        self._logo_lbl.setFixedSize(34, 34)
        self._logo_lbl.setIcon(make_icon("wave", ACTIVE_THEME.accent, 20))
        self._logo_lbl.setIconSize(QSize(20, 20))
        self._logo_lbl.setToolTip("На главную")
        self._logo_lbl.clicked.connect(lambda: self._switch_tab("home"))
        tb_l.addWidget(self._logo_lbl)

        # Компенсатор ширины правого блока, чтобы «Домой + Поиск» стоял ровно по центру окна
        tb_l.addSpacing(225)
        tb_l.addStretch(1)

        # Центр: иконка «Домой» вплотную к компактному полю поиска
        center_nav = QHBoxLayout()
        center_nav.setContentsMargins(0, 0, 0, 0)
        center_nav.setSpacing(6)

        self._home_btn = QPushButton()
        self._home_btn.setObjectName("HeaderCircleBtn")
        self._home_btn.setCheckable(True)
        self._home_btn.setChecked(True)
        self._home_btn.setFixedSize(34, 34)
        self._home_btn.setIcon(make_ui_icon("home", "#E4E4E7", 16))
        self._home_btn.setIconSize(QSize(16, 16))
        self._home_btn.setToolTip("Главная · Чарты и популярные исполнители")
        self._home_btn.clicked.connect(lambda: self._switch_tab("home"))
        center_nav.addWidget(self._home_btn)

        self._header_search = QLineEdit()
        self._header_search.setObjectName("HeaderSearch")
        self._header_search.setPlaceholderText("Что хочешь послушать?")
        self._header_search.setClearButtonEnabled(True)
        self._header_search.addAction(make_icon("search", "#9CA3AF", 14), QLineEdit.ActionPosition.LeadingPosition)
        self._header_search.setFixedHeight(34)
        self._header_search.setMinimumWidth(220)
        self._header_search.setMaximumWidth(340)
        self._header_search.returnPressed.connect(self._on_header_search)
        center_nav.addWidget(self._header_search)
        tb_l.addLayout(center_nav)

        tb_l.addStretch(1)

        # Правый верхний угол: Друзья (👥), Уведомления (🔔), История (🕒), Аккаунт (👤) + круглые кнопки окна
        self._friends_btn = QPushButton()
        self._friends_btn.setObjectName("HeaderCircleBtn")
        self._friends_btn.setCheckable(True)
        self._friends_btn.setFixedSize(34, 34)
        self._friends_btn.setIcon(make_ui_icon("users", "#D4D4D8", 16))
        self._friends_btn.setIconSize(QSize(16, 16))
        self._friends_btn.setToolTip("Друзья и общие плейлисты")
        self._friends_btn.clicked.connect(lambda: self._switch_tab("friends"))
        tb_l.addWidget(self._friends_btn)

        self._notif_btn = QPushButton()
        self._notif_btn.setObjectName("HeaderCircleBtn")
        self._notif_btn.setFixedSize(34, 34)
        self._notif_btn.setIcon(make_ui_icon("bell", "#D4D4D8", 16))
        self._notif_btn.setIconSize(QSize(16, 16))
        self._notif_btn.setToolTip("Уведомления")
        self._notif_btn.clicked.connect(self._open_notifications_menu)
        tb_l.addWidget(self._notif_btn)

        self._history_btn = QPushButton()
        self._history_btn.setObjectName("HeaderCircleBtn")
        self._history_btn.setCheckable(True)
        self._history_btn.setFixedSize(34, 34)
        self._history_btn.setIcon(make_ui_icon("history", "#D4D4D8", 16))
        self._history_btn.setIconSize(QSize(16, 16))
        self._history_btn.setToolTip("История прослушивания")
        self._history_btn.clicked.connect(lambda: self._switch_tab("history"))
        tb_l.addWidget(self._history_btn)

        self._account_btn = QPushButton()
        self._account_btn.setObjectName("AccountAvatarBtn")
        self._account_btn.setFixedSize(34, 34)
        self._account_btn.setIcon(make_ui_icon("user", "#FFFFFF", 17))
        self._account_btn.setIconSize(QSize(17, 17))
        self._account_btn.setToolTip("Аккаунт")
        self._account_btn.clicked.connect(self._toggle_account_drawer)
        tb_l.addWidget(self._account_btn)

        sep = QFrame()
        sep.setFixedSize(1, 20)
        sep.setStyleSheet("background-color: rgba(255,255,255,0.10);")
        tb_l.addWidget(sep)

        win_btns = QHBoxLayout()
        win_btns.setContentsMargins(0, 0, 0, 0)
        win_btns.setSpacing(6)
        self._win_min_btn = QPushButton()
        self._win_min_btn.setObjectName("WinCtrlBtn")
        self._win_min_btn.setFixedSize(30, 30)
        self._win_min_btn.setIcon(make_ui_icon("win_min", "#D4D4D8", 14))
        self._win_min_btn.setIconSize(QSize(14, 14))
        self._win_min_btn.setToolTip("Свернуть")
        self._win_min_btn.clicked.connect(self.showMinimized)
        win_btns.addWidget(self._win_min_btn)

        self._win_max_btn = QPushButton()
        self._win_max_btn.setObjectName("WinCtrlBtn")
        self._win_max_btn.setFixedSize(30, 30)
        self._win_max_btn.setIcon(make_ui_icon("win_max", "#D4D4D8", 14))
        self._win_max_btn.setIconSize(QSize(14, 14))
        self._win_max_btn.setToolTip("Развернуть")
        self._win_max_btn.clicked.connect(self._toggle_maximize)
        win_btns.addWidget(self._win_max_btn)

        self._win_close_btn = QPushButton()
        self._win_close_btn.setObjectName("WinCloseBtn")
        self._win_close_btn.setFixedSize(30, 30)
        self._win_close_btn.setIcon(make_ui_icon("win_close", "#D4D4D8", 14))
        self._win_close_btn.setIconSize(QSize(14, 14))
        self._win_close_btn.setToolTip("Закрыть")
        self._win_close_btn.clicked.connect(self.close)
        win_btns.addWidget(self._win_close_btn)
        tb_l.addLayout(win_btns)

        full_outer.addWidget(top_bar)

        # === СРЕДНЯЯ ОБЛАСТЬ: Сворачиваемая левая медиатека (QSplitter) + Главный экран ===
        self._splitter = QSplitter(Qt.Orientation.Horizontal)
        self._splitter.setHandleWidth(4)
        self._splitter.setChildrenCollapsible(False)

        self._library_sidebar = LibrarySidebar()
        self._library_sidebar.fav_clicked.connect(lambda: self._switch_tab("fav"))
        self._library_sidebar.local_clicked.connect(lambda: self._switch_tab("all"))
        self._library_sidebar.playlist_clicked.connect(lambda pl: self._switch_tab("playlist", pl))
        self._library_sidebar.shared_playlist_clicked.connect(self._open_shared_playlist)
        self._library_sidebar.create_playlist_clicked.connect(self._create_playlist_dialog)
        self._library_sidebar.pad_dropped_on_playlist.connect(self._add_pad_to_playlist)
        self._library_sidebar.playlist_rename_requested.connect(self._rename_playlist)
        self._library_sidebar.playlist_delete_requested.connect(self._delete_playlist)
        self._library_sidebar.expand_toggle_requested.connect(self._toggle_library_fullscreen)
        self._splitter.addWidget(self._library_sidebar)

        # Правая рабочая область
        right_panel = QWidget()
        right_panel.setMinimumWidth(180)
        right_panel.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        right_col = QVBoxLayout(right_panel)
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.setSpacing(0)

        # Верхняя полоска для «Локалки», «Любимых треков» и «Плейлиста»
        self._content_topbar = QFrame()
        self._content_topbar.setObjectName("ContentTopBar")
        self._content_topbar.setFixedHeight(56)
        ct_layout = QHBoxLayout(self._content_topbar)
        ct_layout.setContentsMargins(24, 0, 24, 0)
        ct_layout.setSpacing(10)

        self._page_heading = QLabel("Локалка")
        self._page_heading.setObjectName("PageHeading")
        ct_layout.addWidget(self._page_heading)
        ct_layout.addStretch()

        self._add_local_btn = QPushButton("  Добавить файл")
        self._add_local_btn.setObjectName("PrimaryBtn")
        self._add_local_btn.setIcon(make_icon("plus", "#FFFFFF", 14))
        self._add_local_btn.setFixedHeight(34)
        self._add_local_btn.setToolTip("Добавить локальный MP3 / WAV файл с диска")
        self._add_local_btn.clicked.connect(self._add_sounds_dialog)
        ct_layout.addWidget(self._add_local_btn)

        self._offline_save_btn = QPushButton("  Сохранить на ПК")
        self._offline_save_btn.setObjectName("AccentOutlineBtn")
        self._offline_save_btn.setIcon(make_icon("download", ACTIVE_THEME.accent, 14))
        self._offline_save_btn.setFixedHeight(34)
        self._offline_save_btn.setToolTip("Сохранить все треки этого плейлиста в постоянный офлайн-кэш на ПК")
        self._offline_save_btn.clicked.connect(self._save_current_playlist_offline)
        self._offline_save_btn.setVisible(False)
        ct_layout.addWidget(self._offline_save_btn)

        self._share_pl_btn = QPushButton("  Добавить друзей")
        self._share_pl_btn.setObjectName("AccentOutlineBtn")
        self._share_pl_btn.setIcon(make_ui_icon("users", "#38BDF8", 14))
        self._share_pl_btn.setFixedHeight(34)
        self._share_pl_btn.setToolTip("Сделать этот плейлист общим и пригласить друзей")
        self._share_pl_btn.clicked.connect(self._share_existing_playlist_with_friends)
        self._share_pl_btn.setVisible(False)
        ct_layout.addWidget(self._share_pl_btn)

        self._board_locate_btn = QPushButton()
        self._board_locate_btn.setIcon(make_icon("locate", ACTIVE_THEME.accent, 16))
        self._board_locate_btn.setFixedSize(34, 34)
        self._board_locate_btn.setToolTip("Пролистать к играющей песне")
        self._board_locate_btn.clicked.connect(self._locate_playing_track)
        ct_layout.addWidget(self._board_locate_btn)

        self._search_edit = QLineEdit()
        self._search_edit.setObjectName("SearchInput")
        self._search_edit.setPlaceholderText("Фильтр по названию, автору или клавише...")
        self._search_edit.setClearButtonEnabled(True)
        self._search_edit.addAction(make_icon("search", "#71717A", 15), QLineEdit.ActionPosition.LeadingPosition)
        self._search_edit.setFixedHeight(34)
        self._search_edit.setMinimumWidth(220)
        self._search_edit.setMaximumWidth(320)
        self._search_edit.textChanged.connect(self._on_search_changed)
        ct_layout.addWidget(self._search_edit)

        right_col.addWidget(self._content_topbar)

        # Стек страниц:
        # [0] Локалка / Любимые / Плейлист (сетка)
        # [1] Главная (большие кубики чартов и исполнителей)
        # [2] Чарт / Исполнитель (WavePage)
        # [3] Настройки
        # [4] Поиск онлайн
        # [5] Караоке
        # [6] Профиль
        # [7] История прослушивания
        self._pages = QStackedWidget()
        self._pages.setMinimumWidth(160)
        self._pages.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._grid_container = QWidget()
        self._grid_container.setObjectName("GridCanvas")
        self._grid_layout = QGridLayout(self._grid_container)
        self._grid_layout.setContentsMargins(24, 20, 24, 20)
        self._grid_layout.setSpacing(16)
        self._grid_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._scroll.setWidget(self._grid_container)
        self._pages.addWidget(self._scroll)  # 0

        self._home_page = HomeDiscoverPage(cloud=self._cloud)
        self._home_page.chart_selected.connect(self._open_home_chart)
        self._home_page.artist_selected.connect(self._open_home_artist)
        self._pages.addWidget(self._home_page)  # 1

        self._wave_page = WavePage(self._audio)
        self._wave_page.set_cloud(self._cloud)
        self._wave_page.can_stream_online = self._require_account_for_online
        self._wave_page.add_track_to_board.connect(self._on_wave_track_added)
        self._wave_page.wave_play_requested.connect(self._on_wave_play_requested)
        self._wave_page.wave_stop_requested.connect(self._on_wave_stop_requested)
        self._wave_page.back_requested.connect(lambda: self._switch_tab("home"))
        self._wave_page.subscribe_toggled.connect(self._on_subscribe_toggled)
        self._pages.addWidget(self._wave_page)  # 2

        self._settings_page = SettingsPage(self._custom_theme)
        self._settings_page.theme_selected.connect(lambda t: self._apply_theme(t, save=True))
        self._settings_page.player_binds_saved.connect(self._apply_player_hotkeys)
        self._device_combo = self._settings_page.device_combo
        self._device_combo.addItem("По умолчанию", None)
        for dev in self._audio.list_output_devices():
            self._device_combo.addItem(dev, dev)
        self._device_combo.currentIndexChanged.connect(self._on_device_changed)

        self._sec_device_combo = self._settings_page.sec_device_combo
        self._sec_device_combo.addItem("Выкл", (None, None))
        for dev_idx, dev_name in self._audio.list_secondary_devices():
            self._sec_device_combo.addItem(dev_name, (dev_idx, dev_name))
        self._sec_device_combo.currentIndexChanged.connect(self._on_secondary_device_changed)

        self._overlap_switch = self._settings_page.overlap_switch
        self._overlap_switch.toggled.connect(self._on_overlap_toggled)

        self._overlay_lyrics_switch = self._settings_page.overlay_lyrics_switch
        self._overlay_lyrics_switch.toggled.connect(self._on_overlay_lyrics_toggled)

        self._discord_switch = self._settings_page.discord_switch
        self._discord_switch.toggled.connect(self._on_discord_toggled)
        self._settings_page.discord_apply_btn.clicked.connect(self._on_discord_apply)
        self._settings_page.discord_id_edit.returnPressed.connect(self._on_discord_apply)
        self._settings_page.offline_limit_combo.currentIndexChanged.connect(self._on_offline_limit_changed)
        self._settings_page.offline_clear_btn.clicked.connect(self._on_clear_offline_cache)
        self._pages.addWidget(self._settings_page)  # 3

        self._search_page = OnlineSearchPage()
        self._search_page.can_stream_online = self._require_account_for_online
        self._search_page.play_requested.connect(self._on_search_play_requested)
        self._search_page.stop_requested.connect(self._on_wave_stop_requested)
        self._search_page.track_downloaded.connect(self._on_track_downloaded)
        self._pages.addWidget(self._search_page)  # 4

        self._karaoke_page = KaraokePage()
        self._karaoke_page.seek_requested.connect(self._audio.seek_current)
        self._pages.addWidget(self._karaoke_page)  # 5

        self._profile_page = ProfilePage()
        self._profile_page.edit_nickname_requested.connect(self._edit_profile_nickname)
        self._profile_page.edit_avatar_requested.connect(self._edit_profile_avatar)
        self._profile_page.playlist_clicked.connect(lambda pl: self._switch_tab("playlist", pl))
        self._profile_page.artist_clicked.connect(
            lambda name: self._open_home_artist({"name": name, "tag": "Исполнитель", "c1": "#6366F1", "c2": "#8B5CF6"})
        )
        self._profile_page.track_clicked.connect(self._play_history_entry)
        self._pages.addWidget(self._profile_page)  # 6

        self._history_page = HistoryPage()
        self._history_page.track_clicked.connect(self._play_history_entry)
        self._history_page.clear_requested.connect(self._clear_history)
        self._pages.addWidget(self._history_page)  # 7

        self._create_playlist_page = CreatePlaylistPage()
        self._create_playlist_page.created.connect(self._on_playlist_created_inline)
        self._create_playlist_page.import_requested.connect(self._start_playlist_import)
        self._create_playlist_page.cancelled.connect(lambda: self._switch_tab("home"))
        self._pages.addWidget(self._create_playlist_page)  # 8

        self._friends_page = FriendsPage(self._cloud)
        self._friends_page.open_shared_playlist.connect(self._open_shared_playlist)
        self._friends_page.shared_playlists_changed.connect(self._refresh_shared_playlists_async)
        self._pages.addWidget(self._friends_page)  # 9

        self._shared_pl_page = SharedPlaylistPage(self._cloud)
        self._shared_pl_page.back_requested.connect(lambda: self._switch_tab("friends"))
        self._shared_pl_page.play_track_requested.connect(self._on_shared_track_play_requested)
        self._shared_pl_page.playlist_deleted.connect(self._on_shared_playlist_deleted)
        self._pages.addWidget(self._shared_pl_page)  # 10

        right_col.addWidget(self._pages, 1)
        self._splitter.addWidget(right_panel)
        # По умолчанию левая панель супер-тонкая (только иконки, ~74px)
        self._splitter.setSizes([74, 1040])
        self._splitter.setStretchFactor(0, 0)
        self._splitter.setStretchFactor(1, 1)
        self._splitter.splitterMoved.connect(self._on_splitter_moved)

        full_outer.addWidget(self._splitter, 1)

        # === ПОЛНОШИРИННАЯ НИЖНЯЯ ПАНЕЛЬ ПЛЕЕРА ===
        self._now_playing_bar = SpotifyBottomBar(make_icon, ClickJumpSlider)
        self._now_playing_bar.prev_clicked.connect(lambda: self._play_adjacent(-1))
        self._now_playing_bar.play_pause_clicked.connect(self._toggle_play_pause_current)
        self._now_playing_bar.next_clicked.connect(lambda: self._play_adjacent(1))
        self._now_playing_bar.stop_all_clicked.connect(self._stop_all)
        self._now_playing_bar.seek_requested.connect(self._audio.seek_current)
        self._now_playing_bar.mini_mode_clicked.connect(lambda: self._set_mini_mode(True))
        self._now_playing_bar.game_mode_clicked.connect(lambda: self._set_game_mode(True))
        self._now_playing_bar.karaoke_clicked.connect(lambda: self._switch_tab("karaoke"))
        self._now_playing_bar.locate_clicked.connect(self._locate_playing_track)
        self._now_playing_bar.track_info_clicked.connect(self._toggle_track_info_drawer)
        self._now_playing_bar.add_to_library_requested.connect(self._open_add_to_library_menu)
        self._now_playing_bar.autoplay_toggled.connect(self._on_autoplay_toggled)
        self._now_playing_bar.shuffle_toggled.connect(self._on_shuffle_toggled)
        self._now_playing_bar.volume_changed.connect(self._on_master_volume_changed)
        self._now_playing_bar.mute_clicked.connect(self._toggle_mute)
        self._master_slider = self._now_playing_bar.volume_slider
        full_outer.addWidget(self._now_playing_bar)

        self._root_layout.addWidget(self._full_container)

        # Отдельная полноэкранная страница входа/регистрации (чисто она, без песен)
        self._auth_gate_page = AuthGatePage(self._cloud)
        self._auth_gate_page.setVisible(False)
        self._auth_gate_page.authenticated.connect(self._on_auth_screen_success)
        self._auth_gate_page.skip_requested.connect(self._hide_auth_screen)
        self._root_layout.addWidget(self._auth_gate_page)

        # Полноэкранный чёрный экран автоматического обновления (без плеера и музыки)
        self._update_screen = UpdateFullScreenPage(self._cloud)
        self._update_screen.setVisible(False)
        self._update_screen.update_ready.connect(self._apply_downloaded_update)
        self._update_screen.offline_fallback.connect(self._on_startup_offline)
        self._root_layout.addWidget(self._update_screen)

        # Мини-плеер
        self._mini_player = MiniPlayerWidget()
        self._mini_player.setVisible(False)
        self._mini_player.expand_clicked.connect(lambda: self._set_mini_mode(False))
        self._mini_player.pin_toggled.connect(self._set_always_on_top)
        self._mini_player.prev_clicked.connect(lambda: self._play_adjacent(-1))
        self._mini_player.play_pause_clicked.connect(self._toggle_play_pause_current)
        self._mini_player.next_clicked.connect(lambda: self._play_adjacent(1))
        self._mini_player.stop_clicked.connect(self._stop_current)
        self._mini_player.favorite_clicked.connect(self._toggle_current_favorite)
        self._mini_player.seek_requested.connect(self._audio.seek_current)
        self._root_layout.addWidget(self._mini_player)

        # Выдвижная правая панель аккаунта (~1/4 окна)
        self._account_drawer = AccountDrawer(self)
        self._account_drawer.set_settings_icon(make_icon("gear", "#A1A1AA", 16))
        self._account_drawer.profile_clicked.connect(lambda: self._switch_tab("profile"))
        self._account_drawer.settings_clicked.connect(lambda: self._switch_tab("settings"))
        self._account_drawer.auth_clicked.connect(self._open_cloud_auth_dialog)
        self._account_drawer.sync_clicked.connect(lambda: self._sync_cloud_now(silent=False))
        self._account_drawer.logout_clicked.connect(self._logout_cloud)

        # Выдвижная правая страница песни (большая обложка, инфо, текст) — шире AccountDrawer
        self._track_drawer = TrackInfoDrawer(self._cloud, self)
        self._track_drawer.karaoke_clicked.connect(lambda: self._switch_tab("karaoke"))

        # Всплывающее тост-уведомление в правом нижнем углу окна
        self._toast = ToastOverlay(self)

    # --- Левая медиатека: растягивание и почти полноэкранный режим ---

    def _on_splitter_moved(self, _pos: int, _index: int) -> None:
        sizes = self._splitter.sizes()
        if sizes:
            w = sizes[0]
            self._lib_fullscreen = w >= 470
            if 150 <= w < 470:
                self._saved_lib_width = w
            self._library_sidebar.apply_width_mode(w)

    def _toggle_library_fullscreen(self) -> None:
        total = max(self.width(), 820)
        if not self._lib_fullscreen:
            cur_w = self._splitter.sizes()[0]
            if 150 <= cur_w < 470:
                self._saved_lib_width = cur_w
            target = int(total * 0.80)
            self._lib_fullscreen = True
            self._splitter.setSizes([target, max(160, total - target)])
            self._library_sidebar.apply_width_mode(target)
        else:
            target = max(250, min(320, self._saved_lib_width))
            self._lib_fullscreen = False
            self._splitter.setSizes([target, max(300, total - target)])
            self._library_sidebar.apply_width_mode(target)

    # --- Верхняя шапка, Чарты, Профиль, История, Аккаунт ---

    def _on_header_search(self) -> None:
        q = self._header_search.text().strip()
        self._switch_tab("search")
        if q:
            self._search_page.search_for(q)
            self._emit_cloud_event("search", title=q, artist=q)

    def _open_home_chart(self, meta: dict) -> None:
        self._wave_page.open_collection(
            category_id=meta["id"],
            title=meta["title"],
            subtitle=meta["subtitle"],
            c1=meta["c1"],
            c2=meta["c2"],
            glyph=meta.get("glyph", ""),
            is_artist=False,
            collage_paths=meta.get("collage_paths") or [],
        )
        self._switch_tab("wave")

    def _open_home_artist(self, art: dict) -> None:
        name = art["name"]
        self._wave_page.open_collection(
            category_id=f"artist:{name}",
            title=name,
            subtitle=art.get("tag", "Популярный исполнитель"),
            c1=art.get("c1", "#6366F1"),
            c2=art.get("c2", "#8B5CF6"),
            is_artist=True,
            subscribed=self._stats.is_subscribed(name),
            photo_path=str(art.get("photo_path") or ""),
        )
        self._switch_tab("wave")

    def _on_subscribe_toggled(self, artist_name: str) -> None:
        if not artist_name:
            return
        now_sub = self._stats.toggle_subscribe(artist_name)
        self._wave_page.set_subscribed_state(now_sub)
        self._save_config()
        if now_sub:
            self._emit_cloud_event("subscribe", artist=artist_name)
        self._show_toast(
            f"Вы подписались на {artist_name}" if now_sub else f"Вы отписались от {artist_name}",
            2200,
        )

    def _open_notifications_menu(self) -> None:
        menu = QMenu(self)
        if not self._stats.notifications:
            empty = QAction("Пока нет уведомлений", self)
            empty.setEnabled(False)
            menu.addAction(empty)
        else:
            for item in self._stats.notifications[:14]:
                ts = float(item.get("ts", 0))
                tstr = time.strftime("%H:%M", time.localtime(ts)) if ts else ""
                act = QAction(f"[{tstr}]  {item.get('text', '')}", self)
                act.setEnabled(False)
                menu.addAction(act)
            menu.addSeparator()
            clr = QAction("Очистить уведомления", self)
            clr.triggered.connect(self._clear_notifications)
            menu.addAction(clr)
        pt = self._notif_btn.mapToGlobal(QPoint(0, self._notif_btn.height() + 4))
        menu.exec(pt)

    def _clear_notifications(self) -> None:
        self._stats.notifications.clear()
        self._save_config()

    def _toggle_account_drawer(self) -> None:
        if hasattr(self, "_track_drawer") and self._track_drawer.is_open:
            self._track_drawer.close_drawer()
        self._account_drawer.set_cloud_user(self._cloud.username)
        self._account_drawer.toggle(self._stats)

    def _toggle_track_info_drawer(self) -> None:
        if hasattr(self, "_account_drawer"):
            self._account_drawer.close_drawer()
        pad_id, _pos, dur, _is_playing, _is_paused = self._audio.current_playback()
        pad = self._find_pad(pad_id) if pad_id else None
        if not pad and self._last_played_pad_id:
            pad = self._find_pad(self._last_played_pad_id)
        if not pad:
            self._show_toast("Сначала включите трек", 2000)
            return
        self._track_drawer.set_track(pad.name, pad.artist, pad.cover_path, dur)
        self._track_drawer.toggle_open()

    # --- Облачный аккаунт и синхронизация с VPS ---

    def _build_cloud_payload(self) -> dict:
        sync_pads: List[dict] = []
        for p in self._pads:
            if p.favorite or p.playlists:
                sync_pads.append({
                    "name": p.name,
                    "artist": p.artist,
                    "cover_url": p.cover_url,
                    "favorite": bool(p.favorite),
                    "playlists": list(p.playlists),
                })
        return {
            "theme_id": self._current_theme.id,
            "playlists": list(self._playlists),
            "pads": sync_pads[:500],
            "offline_cache_limit_mb": self._offline_cache_limit_mb,
            "profile_stats": self._stats.to_dict(),
        }

    def _apply_cloud_payload(self, payload: dict) -> None:
        if not isinstance(payload, dict) or not payload:
            return
        ps = payload.get("profile_stats")
        if isinstance(ps, dict):
            self._stats.load_dict(ps)
        pls = payload.get("playlists")
        if isinstance(pls, list):
            for pl in pls:
                s = str(pl).strip()
                if s and s not in self._playlists:
                    self._playlists.append(s)
        cloud_pads = payload.get("pads")
        if isinstance(cloud_pads, list):
            by_key = {(p.name.strip().lower(), p.artist.strip().lower()): p for p in self._pads}
            for cp in cloud_pads:
                if not isinstance(cp, dict):
                    continue
                nm = str(cp.get("name") or "").strip()
                ar = str(cp.get("artist") or "").strip()
                if not nm:
                    continue
                k = (nm.lower(), ar.lower())
                existing = by_key.get(k)
                if existing:
                    if cp.get("favorite"):
                        existing.favorite = True
                    for pln in (cp.get("playlists") or []):
                        ps_name = str(pln).strip()
                        if ps_name and ps_name not in existing.playlists:
                            existing.playlists.append(ps_name)
                else:
                    new_pad = SoundPadConfig(
                        id=f"cloud_{uuid.uuid4().hex[:8]}",
                        name=nm,
                        artist=ar,
                        file_path=f"online:{ar} - {nm}".strip(" -"),
                        cover_url=str(cp.get("cover_url") or ""),
                        favorite=bool(cp.get("favorite")),
                        playlists=[str(x).strip() for x in (cp.get("playlists") or []) if str(x).strip()],
                    )
                    self._pads.append(new_pad)
                    by_key[k] = new_pad
        tid = str(payload.get("theme_id") or "")
        if tid:
            for t in PRESET_THEMES:
                if t.id == tid:
                    self._apply_theme(t, save=False)
                    break
        self._rebuild_playlist_sidebar()
        if self._active_tab == "profile":
            self._profile_page.refresh(self._stats, self._playlist_summaries())

    def _show_auth_screen(self, initial_mode: str = "register") -> None:
        self._account_drawer.close_drawer()
        self._account_drawer.hide()
        self._full_container.setVisible(False)
        self._mini_player.setVisible(False)
        self._auth_gate_page.prepare(initial_mode, default_nickname=self._stats.nickname)
        self._auth_gate_page.setVisible(True)

    def _hide_auth_screen(self) -> None:
        self._auth_gate_page.setVisible(False)
        self._full_container.setVisible(True)

    def _on_auth_screen_success(self, res: dict) -> None:
        nick = str(res.get("nickname") or "").strip()
        if nick:
            self._stats.nickname = nick
        payload = res.get("payload")
        if isinstance(payload, dict) and payload:
            self._apply_cloud_payload(payload)
        else:
            self._sync_cloud_now(silent=True)
        self._account_drawer.set_cloud_user(self._cloud.username)
        self._save_config()
        self._hide_auth_screen()
        self._show_toast(f"☁ Вход выполнен: @{self._cloud.username}", 3000)

    def _require_account_for_online(self) -> bool:
        """Онлайн-прослушивание доступно только после входа в аккаунт."""
        if self._cloud.is_logged_in:
            return True
        self._show_auth_screen("register")
        return False

    def _open_cloud_auth_dialog(self, initial_mode: str = "register") -> None:
        self._show_auth_screen(initial_mode)

    def _on_mandatory_update_found(self, meta: dict) -> None:
        """Показывает полноэкранный чёрный экран обновления (без плеера) и сразу автоматически скачивает и ставит .exe."""
        self._account_drawer.close_drawer()
        self._account_drawer.hide()
        self._full_container.setVisible(False)
        self._auth_gate_page.setVisible(False)
        self._mini_player.setVisible(False)
        self._update_screen.setVisible(True)
        self._update_screen.start_auto_update(meta, current_version=APP_VERSION)

    def _on_startup_offline(self) -> None:
        """Если при запуске нет интернета — сразу открываем Локалку (офлайн-режим)."""
        self._update_screen.setVisible(False)
        self._auth_gate_page.setVisible(False)
        self._full_container.setVisible(True)
        self._switch_tab("all")
        self._show_toast("Нет интернета — открыта Локалка (офлайн)", 3500)

    def _apply_downloaded_update(self, new_exe_path: str) -> None:
        import subprocess as _sp
        import tempfile as _tf

        # Очищаем переменные окружения PyInstaller (_MEIPASS2 и др.), чтобы новый .exe
        # НЕ пытался загрузить python313.dll из удалённой временной папки _MEI старого процесса!
        clean_env = {
            k: v
            for k, v in os.environ.items()
            if k.upper() not in {
                "_MEIPASS2",
                "_PYI_ARCHIVE_FILE",
                "_PYI_PARENT_PROCESS_LEVEL",
                "_PYI_APPLICATION_HOME_DIR",
                "TCL_LIBRARY",
                "TK_LIBRARY",
                "QT_PLUGIN_PATH",
                "QT_QPA_PLATFORM_PLUGIN_PATH",
            }
        }
        if "PATH" in clean_env:
            clean_env["PATH"] = os.pathsep.join(
                p for p in clean_env["PATH"].split(os.pathsep) if "_MEI" not in p.upper()
            )

        if getattr(sys, "frozen", False):
            cur_exe = str(Path(sys.executable).resolve())
            if sys.platform == "win32":
                # Чистый self-update без cmd.exe / powershell / taskkill / .bat-скриптов:
                # новый exe сам ждёт выхода старого, перезаписывает Sunclo.exe и запускает обновлённую версию.
                _sp.Popen(
                    [str(Path(new_exe_path).resolve()), "--finish-update", cur_exe],
                    env=clean_env,
                    cwd=str(Path(cur_exe).parent),
                )
            else:
                sh_script = (
                    f"sleep 1.2; mv -f '{new_exe_path}' '{cur_exe}' && chmod +x '{cur_exe}' && "
                    f"nohup '{cur_exe}' >/dev/null 2>&1 &"
                )
                _sp.Popen(["/bin/sh", "-c", sh_script], env=clean_env, start_new_session=True)
        else:
            _sp.Popen([new_exe_path], env=clean_env)
        try:
            self._audio.stop_all()
            pygame.mixer.quit()
        except Exception:
            pass
        if getattr(self, "_tray", None):
            self._tray.hide()
        self.close()
        self._app.quit()
        QTimer.singleShot(120, lambda: os._exit(0))

    def _startup_cloud_sync(self) -> None:
        if not self._cloud.is_logged_in:
            return
        def _worker():
            ok, data = self._cloud.pull_sync()
            if ok and isinstance(data, dict) and isinstance(data.get("payload"), dict):
                QTimer.singleShot(0, lambda p=data["payload"]: self._apply_cloud_payload(p))
            QTimer.singleShot(600, lambda: self._sync_cloud_now(silent=True))
        threading.Thread(target=_worker, daemon=True).start()

    def _sync_cloud_now(self, silent: bool = False) -> None:
        if not self._cloud.is_logged_in:
            return
        payload = self._build_cloud_payload()
        av_path = self._stats.avatar_path
        def _worker():
            ok, _ = self._cloud.push_sync(payload)
            if av_path and Path(av_path).is_file() and not getattr(self, "_avatar_synced_once", False):
                av_ok, _ = self._cloud.upload_avatar(av_path)
                if av_ok:
                    self._avatar_synced_once = True
            if not silent:
                QTimer.singleShot(
                    0,
                    lambda: self._show_toast("☁ Синхронизировано с VPS" if ok else "Ошибка синхронизации с VPS", 2200),
                )
        threading.Thread(target=_worker, daemon=True).start()

    def _schedule_cloud_push(self) -> None:
        if not self._cloud.is_logged_in:
            return
        now = time.monotonic()
        if now - self._last_cloud_push_ts < 8.0:
            return
        self._last_cloud_push_ts = now
        self._sync_cloud_now(silent=True)

    def _logout_cloud(self) -> None:
        self._cloud.logout()
        self._account_drawer.set_cloud_user("")
        self._account_drawer.close_drawer()
        self._save_config()
        self._show_toast("Вы вышли из облачного аккаунта", 2200)

    def _playlist_summaries(self) -> List[Tuple[str, int, str]]:
        out: List[Tuple[str, int, str]] = []
        for pl in self._playlists:
            pl_pads = [p for p in self._pads if pl in p.playlists]
            first_cover = ""
            for p in pl_pads:
                if p.cover_path and Path(p.cover_path).is_file():
                    first_cover = p.cover_path
                    break
            out.append((pl, len(pl_pads), first_cover))
        return out

    def _edit_profile_nickname(self) -> None:
        nick, ok = QInputDialog.getText(self, "Никнейм профиля", "Введите новый никнейм:", text=self._stats.nickname)
        nick = nick.strip()
        if ok and nick:
            self._stats.nickname = nick
            self._save_config()
            self._rebuild_playlist_sidebar()
            if self._active_tab == "profile":
                self._profile_page.refresh(self._stats, self._playlist_summaries())
            self._show_toast(f"Никнейм обновлён: {nick}")

    def _edit_profile_avatar(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Выберите аватар", "", "Изображения (*.png *.jpg *.jpeg *.webp)")
        if path and Path(path).is_file():
            self._stats.avatar_path = path
            self._save_config()
            if self._active_tab == "profile":
                self._profile_page.refresh(self._stats, self._playlist_summaries())
            if self._cloud.is_logged_in:
                threading.Thread(target=self._cloud.upload_avatar, args=(path,), daemon=True).start()
            self._show_toast("Фото профиля обновлено")

    def _play_history_entry(self, entry: dict) -> None:
        pid = str(entry.get("pad_id") or "")
        fp = str(entry.get("file_path") or "")
        if pid and self._find_pad(pid):
            self._play_pad(pid)
            return
        if fp and Path(fp).is_file():
            title = str(entry.get("title") or "Трек")
            artist = str(entry.get("artist") or "")
            hid = f"hist:{uuid.uuid4().hex[:6]}"
            self._ephemeral_wave_pad = SoundPadConfig(
                id=hid, name=title, artist=artist, file_path=fp,
                volume=1.0, color=ACTIVE_THEME.accent,
                cover_path=str(entry.get("cover_path") or ""),
                cover_url=str(entry.get("cover_url") or ""),
            )
            try:
                self._audio.play(hid, fp, pad_volume=1.0, overlap=False)
                self._last_played_pad_id = hid
                self._sync_playing_states()
            except Exception:
                pass
            return
        # Если локальный файл из временного кэша уже удалён — сразу ищем онлайн
        q = f"{entry.get('artist', '')} {entry.get('title', '')}".strip()
        if q:
            self._switch_tab("search")
            self._search_page.search_for(q)

    def _clear_history(self) -> None:
        self._stats.history.clear()
        self._save_config()
        self._history_page.refresh(self._stats.history)
        self._show_toast("История прослушивания очищена")

    def _ensure_current_online_saved(self, target_favorite: bool = False, target_playlist: Optional[str] = None) -> Optional[SoundPadConfig]:
        """Гарантирует, что текущий играющий онлайн-трек сохранён в библиотеку, и возвращает SoundPadConfig."""
        cur = self._audio.get_current_playback()
        pid = cur[0] if cur else self._last_played_pad_id
        if not pid:
            return None
        if not (self._ephemeral_wave_pad and self._ephemeral_wave_pad.id == pid):
            return self._find_pad(pid)

        ep = self._ephemeral_wave_pad
        for existing in self._pads:
            if existing.name.lower() == ep.name.lower() and existing.artist.lower() == ep.artist.lower():
                return existing

        src = Path(ep.file_path)
        if not src.is_file():
            return None
        DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
        uid = uuid.uuid4().hex[:6]
        ext = src.suffix if src.suffix else ".mp3"
        dst_audio = DOWNLOADS_DIR / f"{_sanitize_filename(ep.name)}_{uid}{ext}"
        try:
            shutil.copy2(src, dst_audio)
        except OSError:
            return None
        dst_cover = ""
        if ep.cover_path and Path(ep.cover_path).is_file():
            COVERS_DIR.mkdir(parents=True, exist_ok=True)
            cov_target = COVERS_DIR / f"cover_{uid}.jpg"
            try:
                shutil.copy2(ep.cover_path, cov_target)
                dst_cover = str(cov_target.resolve())
            except OSError:
                dst_cover = ""

        new_pad = SoundPadConfig(
            id=uuid.uuid4().hex,
            name=ep.name,
            artist=ep.artist,
            file_path=str(dst_audio.resolve()),
            volume=1.0,
            color=PAD_COLORS[len(self._pads) % len(PAD_COLORS)],
            favorite=target_favorite,
            cover_path=dst_cover,
            cover_url=ep.cover_url,
            playlists=[target_playlist] if target_playlist else [],
        )
        self._pads.append(new_pad)
        return new_pad

    def _open_add_to_library_menu(self, global_pos: QPoint) -> None:
        """Общий знак `+` в нижней панели: выбор — добавить в Любимые треки или в любой Плейлист."""
        cur = self._audio.get_current_playback()
        pid = cur[0] if cur else self._last_played_pad_id
        if not pid:
            self._show_toast("Сначала включите песню", 1800)
            return
        cur_pad = self._find_pad(pid)
        if not cur_pad:
            return

        # Ищем сохранённый аналог, если играет онлайн-трек
        saved_pad = None
        if self._ephemeral_wave_pad and self._ephemeral_wave_pad.id == pid:
            for existing in self._pads:
                if existing.name.lower() == cur_pad.name.lower() and existing.artist.lower() == cur_pad.artist.lower():
                    saved_pad = existing
                    break
        else:
            saved_pad = cur_pad

        menu = QMenu(self)
        act_fav = QAction("❤️  Любимые треки (Избранные)", self)
        act_fav.setCheckable(True)
        act_fav.setChecked(bool(saved_pad.favorite) if saved_pad else False)
        act_fav.triggered.connect(self._toggle_current_favorite)
        menu.addAction(act_fav)

        menu.addSeparator()
        for pl in self._playlists:
            act_pl = QAction(f"📁  {pl}", self)
            act_pl.setCheckable(True)
            act_pl.setChecked(bool(saved_pad and pl in saved_pad.playlists))
            act_pl.triggered.connect(lambda _c=False, name=pl: self._toggle_current_in_playlist(name))
            menu.addAction(act_pl)

        if self._cloud.is_logged_in and self._shared_playlists:
            menu.addSeparator()
            for sp in self._shared_playlists:
                sp_id = str(sp.get("id") or "")
                sp_name = str(sp.get("name") or "Общий плейлист")
                act_sp = QAction(f"👥  {sp_name}", self)
                act_sp.triggered.connect(
                    lambda _c=False, pid=sp_id, nm=sp_name, pad_obj=cur_pad: self._add_track_to_shared_playlist(pid, nm, pad_obj)
                )
                menu.addAction(act_sp)

        menu.addSeparator()
        act_new = QAction("+ Создать новый плейлист...", self)
        act_new.triggered.connect(self._create_playlist_dialog)
        menu.addAction(act_new)

        if self._cloud.is_logged_in:
            menu.addSeparator()
            act_dislike = QAction("👎  Не предлагать этот трек", self)
            act_dislike.triggered.connect(self._dislike_current_track)
            menu.addAction(act_dislike)
            if cur_pad.artist:
                act_block_art = QAction(f"🚫  Не показывать «{cur_pad.artist}»", self)
                act_block_art.triggered.connect(self._block_current_artist)
                menu.addAction(act_block_art)

        menu.exec(global_pos)

    def _emit_cloud_event(
        self,
        event_type: str,
        title: str = "",
        artist: str = "",
        played_sec: float = 0.0,
        duration_sec: float = 0.0,
    ) -> None:
        """Фоновая отправка поведенческого сигнала на VPS для рекомендаций «Моей Волны»."""
        if not self._cloud.is_logged_in:
            return
        t = (title or "").strip()
        a = (artist or "").strip()
        if not t and not a:
            return

        def _send() -> None:
            try:
                self._cloud.send_event(event_type, title=t, artist=a, played_sec=played_sec, duration_sec=duration_sec)
            except Exception:
                pass

        threading.Thread(target=_send, daemon=True).start()

    def _is_online_track_pad(self, pad_id: str, pad: Optional[SoundPadConfig]) -> bool:
        if not pad_id:
            return False
        return bool(
            pad_id.startswith("wave:")
            or pad_id.startswith("search:")
            or pad_id.startswith("hist:")
            or (pad is not None and pad.file_path.startswith("online:"))
        )

    def _report_current_track_outcome(self) -> None:
        """Перед переключением/остановкой трека фиксирует skip_early / play_partial / play_complete."""
        if not self._cloud.is_logged_in:
            return
        cur = self._audio.get_current_playback()
        if not cur:
            return
        pad_id, pos, dur, _is_playing, _is_paused = cur
        pad = self._find_pad(pad_id)
        if not pad or not self._is_online_track_pad(pad_id, pad):
            return
        if pos < 1.5:
            return
        ratio = (pos / dur) if dur > 5.0 else 0.0
        if dur > 25.0 and pos < 20.0 and ratio < 0.25:
            ev = "skip_early"
        elif ratio >= 0.75 or (dur <= 0 and pos >= 90.0):
            ev = "play_complete"
        elif ratio >= 0.25 or pos >= 30.0:
            ev = "play_partial"
        else:
            return
        self._emit_cloud_event(ev, title=pad.name, artist=pad.artist, played_sec=pos, duration_sec=dur)

    def _dislike_current_track(self) -> None:
        cur = self._audio.get_current_playback()
        pid = cur[0] if cur else self._last_played_pad_id
        pad = self._find_pad(pid) if pid else None
        if not pad:
            return
        title, artist = pad.name, pad.artist
        self._emit_cloud_event("dislike", title=title, artist=artist)
        if artist:
            key = f"{artist} - {title}".strip(" -")
        else:
            key = title
        threading.Thread(target=lambda: self._cloud.block_item("track", key), daemon=True).start()
        self._show_toast(f"👎 Больше не будем предлагать: {title}", 2500)
        if cur:
            self._play_adjacent(1)

    def _block_current_artist(self) -> None:
        cur = self._audio.get_current_playback()
        pid = cur[0] if cur else self._last_played_pad_id
        pad = self._find_pad(pid) if pid else None
        if not pad or not pad.artist:
            return
        artist = pad.artist
        self._emit_cloud_event("dislike", title=pad.name, artist=artist)
        threading.Thread(target=lambda: self._cloud.block_item("artist", artist), daemon=True).start()
        self._show_toast(f"🚫 Исполнитель «{artist}» скрыт из рекомендаций", 2600)
        if cur:
            self._play_adjacent(1)

    def _toggle_current_in_playlist(self, pl_name: str) -> None:
        pad = self._ensure_current_online_saved(target_favorite=False, target_playlist=None)
        if not pad:
            return
        self._toggle_pad_playlist(pad.id, pl_name)
        self._sync_playing_states()

    # --- Темы ---

    def _apply_theme(self, theme: ThemeConfig, save: bool = True) -> None:
        global ACTIVE_THEME
        ACTIVE_THEME = theme
        self._current_theme = theme
        if theme.id == "custom":
            self._custom_theme = ThemeConfig(**asdict(theme))

        self._app.setStyleSheet(build_stylesheet(theme))
        self._logo_lbl.setIcon(make_icon("wave", theme.accent, 24))
        self._settings_page.themes_page.set_active_theme(theme)
        self._overlap_switch.update()
        self._overlay.update()
        for w in self._pad_widgets.values():
            w.update()
        if save:
            self._save_config()
            self._show_toast(f"Тема применена: {theme.name}", 2500)

    # --- Вкладки и Настройки ---

    def _toggle_settings_page(self) -> None:
        if self._active_tab == "settings":
            self._switch_tab("home")
        else:
            self._sync_settings_binds()
            self._switch_tab("settings")

    def _sync_settings_binds(self) -> None:
        cur = dict(self._player_hotkeys)
        cur["stop_all"] = self._stop_all_hotkey
        self._settings_page.sync_binds(cur)

    def _switch_tab(self, tab: str, playlist_name: Optional[str] = None) -> None:
        if self._active_tab == "shared_playlist" and tab != "shared_playlist":
            self._shared_pl_page.stop_polling()
        self._active_tab = tab
        self._active_playlist = playlist_name if tab == "playlist" else None
        if tab != "shared_playlist":
            self._active_shared_id = None
        self._home_btn.setChecked(tab == "home")
        self._history_btn.setChecked(tab == "history")
        self._friends_btn.setChecked(tab in ("friends", "shared_playlist"))
        self._rebuild_playlist_sidebar()

        is_board = tab in ("all", "fav", "playlist")
        self._content_topbar.setVisible(is_board)
        self._add_local_btn.setVisible(tab == "all")
        self._offline_save_btn.setVisible(tab in ("fav", "playlist"))
        self._share_pl_btn.setVisible(tab == "playlist" and self._cloud.is_logged_in)
        if is_board:
            if tab == "playlist" and self._active_playlist:
                self._page_heading.setText(f"Плейлист · {self._active_playlist}")
            elif tab == "fav":
                self._page_heading.setText("Любимые треки")
            else:
                self._page_heading.setText("Локалка · Моя панель")
            self._pages.setCurrentIndex(0)
            self._rebuild_grid()
        elif tab == "home":
            self._pages.setCurrentIndex(1)
        elif tab == "wave":
            self._pages.setCurrentIndex(2)
            self._wave_page.ensure_loaded()
        elif tab == "settings":
            self._sync_settings_binds()
            self._refresh_offline_usage_label()
            self._pages.setCurrentIndex(3)
        elif tab == "search":
            self._pages.setCurrentIndex(4)
            self._search_page.focus_input()
        elif tab == "karaoke":
            self._pages.setCurrentIndex(5)
            cur = self._audio.get_current_playback()
            pid = cur[0] if cur else self._last_played_pad_id
            if pid:
                self._karaoke_page.set_track(self._find_pad(pid))
        elif tab == "profile":
            self._profile_page.refresh(self._stats, self._playlist_summaries())
            self._pages.setCurrentIndex(6)
        elif tab == "history":
            self._history_page.refresh(self._stats.history)
            self._pages.setCurrentIndex(7)
        elif tab == "create_playlist":
            self._create_playlist_page.reset_and_focus(len(self._playlists) + 1)
            self._pages.setCurrentIndex(8)
        elif tab == "friends":
            self._friends_page.refresh_data()
            self._pages.setCurrentIndex(9)
        elif tab == "shared_playlist":
            self._pages.setCurrentIndex(10)

    # --- Управление плейлистами / медиатекой ---

    def _rebuild_playlist_sidebar(self) -> None:
        fav_cnt = sum(1 for p in self._pads if p.favorite)
        local_cnt = len(self._pads)
        self._library_sidebar.refresh_items(
            fav_count=fav_cnt,
            local_count=local_cnt,
            playlists=self._playlist_summaries(),
            author_name=self._stats.nickname,
            active_tab=self._active_tab,
            active_playlist=self._active_playlist,
            shared_playlists=self._shared_playlists,
            active_shared_id=self._active_shared_id,
        )

    # --- Друзья и Общие плейлисты ---

    def _refresh_shared_playlists_async(self) -> None:
        if not self._cloud.is_logged_in:
            self._shared_playlists = []
            self._rebuild_playlist_sidebar()
            return

        def _fetch() -> None:
            ok, res = self._cloud.get_shared_playlists(timeout=8.0)
            if ok and isinstance(res, dict):
                pls = list(res.get("playlists") or [])
                QTimer.singleShot(0, lambda p=pls: self._apply_shared_playlists(p))

        threading.Thread(target=_fetch, daemon=True).start()

    def _apply_shared_playlists(self, pls: List[dict]) -> None:
        self._shared_playlists = pls
        self._rebuild_playlist_sidebar()

    def _fetch_dynamic_home_content_async(self) -> None:
        """Фоновая подгрузка динамического списка артистов и объявлений/баннеров из админ-панели VPS."""
        def _worker() -> None:
            artists = self._cloud.get_home_artists(timeout=5.0)
            anns = self._cloud.get_announcements(timeout=5.0)
            if artists:
                QTimer.singleShot(0, lambda a=artists: self._home_page.set_dynamic_artists(a))
            if anns:
                QTimer.singleShot(0, lambda items=anns: self._apply_server_announcements(items))

        threading.Thread(target=_worker, daemon=True).start()

    def _apply_server_announcements(self, items: List[dict]) -> None:
        for ann in items:
            title = str(ann.get("title") or "").strip()
            body = str(ann.get("body") or "").strip()
            kind = str(ann.get("kind") or "banner")
            if title and body:
                msg = f"📢 {title}: {body}"
                if not any(n.get("text") == msg for n in self._stats.notifications[:15]):
                    self._stats.add_notification(msg)
                if kind == "banner":
                    self._home_page.set_banner(title, body)
                    break

    def _open_shared_playlist(self, pid: str) -> None:
        if not pid:
            return
        self._active_shared_id = pid
        self._shared_pl_page.open_playlist(pid)
        self._switch_tab("shared_playlist")

    def _on_shared_playlist_deleted(self) -> None:
        self._show_toast("Общий плейлист удалён", 2200)
        self._refresh_shared_playlists_async()
        self._switch_tab("friends")

    def _share_existing_playlist_with_friends(self) -> None:
        """Превращает текущий существующий плейлист (со всеми его песнями) в общий и добавляет выбранных друзей."""
        if not self._cloud.is_logged_in or not self._active_playlist:
            return
        pl_name = self._active_playlist
        ok, res = self._cloud.get_friends()
        friends = (res.get("friends") or []) if (ok and isinstance(res, dict)) else []
        if not friends:
            self._show_toast("Сначала добавьте друзей во вкладке «Друзья»", 2800)
            self._switch_tab("friends")
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Поделиться плейлистом «{pl_name}»")
        dlg.setMinimumWidth(360)
        vl = QVBoxLayout(dlg)
        vl.setSpacing(10)
        vl.addWidget(QLabel(f"Выберите друзей для общего доступа к «{pl_name}»:"))
        checks: List[Tuple[int, QCheckBox]] = []
        for fr in friends:
            cb = QCheckBox(f"{fr.get('nickname') or fr.get('username')} (@{fr.get('username')})")
            vl.addWidget(cb)
            checks.append((int(fr["id"]), cb))
        br = QHBoxLayout()
        br.addStretch()
        c_btn = QPushButton("Отмена")
        c_btn.clicked.connect(dlg.reject)
        o_btn = QPushButton("Создать общий плейлист")
        o_btn.setObjectName("PrimaryBtn")
        o_btn.clicked.connect(dlg.accept)
        br.addWidget(c_btn)
        br.addWidget(o_btn)
        vl.addLayout(br)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        fids = [fid for fid, cb in checks if cb.isChecked()]
        if not fids:
            self._show_toast("Выберите хотя бы одного друга", 2000)
            return
        pads_in_pl = [p for p in self._pads if pl_name in p.playlists]
        init_tracks = [
            {
                "title": p.name,
                "artist": p.artist,
                "cover_url": p.cover_url,
                "duration": "",
                "search_query": f"{p.artist} - {p.name}" if p.artist else p.name,
            }
            for p in pads_in_pl
        ]
        ok_c, res_c = self._cloud.create_shared_playlist(pl_name, friend_ids=fids, initial_tracks=init_tracks)
        if ok_c and isinstance(res_c, dict):
            self._refresh_shared_playlists_async()
            self._show_toast(f"👥 Плейлист «{pl_name}» стал общим ({len(init_tracks)} треков)!", 2800)
            self._open_shared_playlist(str(res_c.get("id") or ""))
        else:
            self._show_toast(f"Ошибка: {res_c}", 2800)

    def _add_track_to_shared_playlist(self, pid: str, sp_name: str, pad: SoundPadConfig) -> None:
        title = pad.name
        artist = pad.artist
        sq = f"{artist} - {title}" if artist else title
        ok, res = self._cloud.add_shared_playlist_track(
            pid, title=title, artist=artist, cover_url=pad.cover_url, search_query=sq
        )
        if ok:
            self._show_toast(f"👥 Добавлено в «{sp_name}»: {title}", 2400)
            if self._active_tab == "shared_playlist" and self._active_shared_id == pid:
                self._shared_pl_page.reload()
            self._refresh_shared_playlists_async()
        else:
            self._show_toast(f"Ошибка: {res}", 2500)

    def _on_shared_track_play_requested(self, pid: str, idx: int, track: dict) -> None:
        if not self._require_account_for_online():
            return
        self._report_current_track_outcome()
        title = str(track.get("title") or "Трек")
        artist = str(track.get("artist") or "")
        sq = str(track.get("search_query") or (f"{artist} - {title}" if artist else title))
        self._show_toast(f"Загрузка: {title}...", 2200)
        if self._sp_play_worker and self._sp_play_worker.isRunning():
            self._sp_play_worker.requestInterruption()
            self._sp_play_worker.terminate()
            self._sp_play_worker.wait(150)
        self._sp_play_worker = PreviewTrackWorker(
            idx, f"scsearch1:{sq}", title=title, artist=artist, prefer_full=True
        )
        self._sp_play_worker.ready.connect(
            lambda _i, fp, t=track, pl_id=pid, t_idx=idx: self._play_shared_track_file(pl_id, t_idx, t, fp)
        )
        self._sp_play_worker.failed.connect(lambda _i, err: self._show_toast(f"Ошибка загрузки: {err[:60]}", 2800))
        self._sp_play_worker.start()

    def _play_shared_track_file(self, pid: str, idx: int, track: dict, file_path: str) -> None:
        title = str(track.get("title") or "Трек")
        artist = str(track.get("artist") or "")
        sp_id = f"sp:{pid}:{idx}"
        self._ephemeral_wave_pad = SoundPadConfig(
            id=sp_id,
            name=f"{artist} — {title}" if artist else title,
            artist=artist,
            file_path=file_path,
            volume=1.0,
            color=ACTIVE_THEME.accent,
            cover_path="",
            cover_url=str(track.get("thumbnail") or ""),
        )
        try:
            self._audio.play(sp_id, file_path, pad_volume=1.0, overlap=False)
            self._last_played_pad_id = sp_id
            self._stats.record_play(title, artist, "", str(track.get("thumbnail") or ""), file_path, sp_id)
            self._sync_playing_states()
            self._show_toast(f"👥 {self._ephemeral_wave_pad.name}", 2400)
        except Exception as exc:
            self._show_toast(f"Ошибка воспроизведения: {str(exc)[:60]}", 2800)

    def _create_playlist_dialog(self) -> None:
        self._switch_tab("create_playlist")

    def _on_playlist_created_inline(self, name: str) -> None:
        name = name.strip()
        if not name:
            return
        if name in self._playlists:
            self._create_playlist_page.show_error(f"Плейлист «{name}» уже существует")
            return
        self._playlists.append(name)
        self._rebuild_playlist_sidebar()
        self._save_config()
        self._switch_tab("playlist", name)
        self._show_toast(f"Создан плейлист «{name}»")

    # --- Импорт плейлиста по ссылке и Офлайн-режим ---

    def _start_playlist_import(self, name_override: str, raw_input: str, download_immediately: bool = True) -> None:
        if not self._require_account_for_online():
            return
        if self._import_worker and self._import_worker.isRunning():
            self._show_toast("Импорт уже выполняется, подождите...", 2000)
            return
        # Если пользователь оставил дефолтное «Мой плейлист #N» и вставил ссылку — возьмём название с сервиса
        if raw_input.startswith(("http://", "https://")) and name_override.startswith("Мой плейлист #"):
            name_override = ""
        self._create_playlist_page.set_import_progress("Подключаемся к серверу и разбираем плейлист...", 0, 0, busy=True)
        self._import_worker = PlaylistImportWorker(
            self._cloud, name_override, raw_input, self._offline_cache_limit_mb, download_immediately=download_immediately
        )
        self._import_worker.progress.connect(
            lambda txt, cur, tot: self._create_playlist_page.set_import_progress(txt, cur, tot, busy=True)
        )
        self._import_worker.playlist_ready.connect(self._on_import_playlist_ready)
        self._import_worker.track_imported.connect(self._on_import_track_ready)
        self._import_worker.finished_all.connect(self._on_import_finished)
        self._import_worker.failed.connect(self._on_import_failed)
        self._import_worker.start()

    def _on_import_playlist_ready(self, pl_name: str) -> None:
        if pl_name and pl_name not in self._playlists:
            self._playlists.append(pl_name)
            self._rebuild_playlist_sidebar()
            self._save_config()

    def _on_import_track_ready(self, pl_name: str, title: str, artist: str, file_path: str, cover_path: str) -> None:
        pad = SoundPadConfig(
            id=uuid.uuid4().hex,
            name=title,
            artist=artist,
            file_path=file_path,
            color=PAD_COLORS[len(self._pads) % len(PAD_COLORS)],
            favorite=False,
            cover_path=cover_path,
            playlists=[pl_name] if pl_name else [],
        )
        self._pads.append(pad)
        self._rebuild_playlist_sidebar()
        if (self._active_tab == "playlist" and self._active_playlist == pl_name) or self._active_tab == "all":
            self._rebuild_grid()
        self._save_config()

    def _on_import_finished(self, pl_name: str, count: int) -> None:
        self._create_playlist_page.set_import_progress(f"Готово! Импортировано треков: {count}", count, max(1, count), busy=False)
        self._rebuild_playlist_sidebar()
        self._save_config()
        if pl_name in self._playlists:
            self._switch_tab("playlist", pl_name)
        self._show_toast(f"Импорт завершён: «{pl_name}» ({count} треков)", 3500)

    def _on_import_failed(self, err: str) -> None:
        self._create_playlist_page.set_import_progress(f"Ошибка импорта: {err}", 0, 0, busy=False)
        self._show_toast(f"Импорт не удался: {err[:70]}", 3500)

    def _refresh_offline_usage_label(self) -> None:
        used_mb = get_offline_cache_bytes() / (1024 * 1024)
        lim = self._offline_cache_limit_mb
        lim_str = f"{lim} МБ" if lim > 0 else "без лимита"
        self._settings_page.offline_usage_lbl.setText(f"Занято в офлайн-кэше: {used_mb:.1f} МБ (лимит: {lim_str})")

    def _on_offline_limit_changed(self, _index: int) -> None:
        val = self._settings_page.offline_limit_combo.currentData()
        self._offline_cache_limit_mb = int(val) if val is not None else 2048
        removed = enforce_offline_cache_limit(self._offline_cache_limit_mb)
        self._refresh_offline_usage_label()
        self._save_config()
        if removed:
            self._show_toast(f"Лимит применён, удалено старых файлов: {removed}", 2500)

    def _on_clear_offline_cache(self) -> None:
        removed = clear_offline_cache()
        self._refresh_offline_usage_label()
        self._show_toast(f"Офлайн-кэш очищен (удалено файлов: {removed})", 2500)

    def _save_current_playlist_offline(self) -> None:
        """Сохраняет все треки текущего плейлиста / Любимых в постоянный офлайн-кэш на ПК."""
        pads = self._filtered_pads()
        if not pads:
            self._show_toast("В этом списке пока нет треков", 2000)
            return
        OFFLINE_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        saved = 0
        for pad in pads:
            src = Path(pad.file_path)
            if not src.is_file():
                continue
            dst = OFFLINE_CACHE_DIR / f"{pad.id}{src.suffix or '.mp3'}"
            if src.resolve() != dst.resolve():
                try:
                    shutil.copy2(src, dst)
                    pad.file_path = str(dst.resolve())
                except OSError:
                    continue
            saved += 1
        enforce_offline_cache_limit(self._offline_cache_limit_mb)
        self._refresh_offline_usage_label()
        self._save_config()
        self._show_toast(f"✓ Сохранено офлайн на ПК: {saved} треков", 3000)

    def _rename_playlist(self, old_name: str) -> None:
        new_name, ok = QInputDialog.getText(self, "Переименовать плейлист", "Новое название:", text=old_name)
        new_name = new_name.strip()
        if not ok or not new_name or new_name == old_name or new_name in self._playlists:
            return
        self._playlists = [new_name if p == old_name else p for p in self._playlists]
        for pad in self._pads:
            if old_name in pad.playlists:
                pad.playlists = [new_name if x == old_name else x for x in pad.playlists]
        if self._active_playlist == old_name:
            self._active_playlist = new_name
            self._page_heading.setText(f"Плейлист · {new_name}")
        self._rebuild_playlist_sidebar()
        self._save_config()
        self._show_toast(f"Плейлист переименован в «{new_name}»")

    def _delete_playlist(self, pl_name: str) -> None:
        self._playlists = [p for p in self._playlists if p != pl_name]
        for pad in self._pads:
            if pl_name in pad.playlists:
                pad.playlists = [x for x in pad.playlists if x != pl_name]
        if self._active_playlist == pl_name:
            self._switch_tab("all")
        self._rebuild_playlist_sidebar()
        self._save_config()
        self._show_toast(f"Плейлист «{pl_name}» удалён")

    def _add_pad_to_playlist(self, pad_id: str, pl_name: str) -> None:
        pad = self._find_pad(pad_id)
        if not pad:
            return
        if pl_name not in pad.playlists:
            pad.playlists.append(pl_name)
            self._update_tab_counts()
            self._save_config()
            if self._active_tab == "playlist" and self._active_playlist == pl_name:
                self._rebuild_grid()
            self._show_toast(f"Добавлено в «{pl_name}»: {pad.name}")
        else:
            self._show_toast(f"Уже в плейлисте «{pl_name}»", 1800)

    def _toggle_pad_playlist(self, pad_id: str, pl_name: str) -> None:
        pad = self._find_pad(pad_id)
        if not pad:
            return
        if pl_name in pad.playlists:
            pad.playlists.remove(pl_name)
            msg = f"Убрано из «{pl_name}»: {pad.name}"
        else:
            pad.playlists.append(pl_name)
            msg = f"Добавлено в «{pl_name}»: {pad.name}"
            if pad.artist:
                self._emit_cloud_event("playlist_add", title=pad.name, artist=pad.artist)
        self._update_tab_counts()
        self._save_config()
        if self._active_tab == "playlist":
            self._rebuild_grid()
        self._show_toast(msg)

    def _locate_playing_track(self) -> None:
        """Стрелка «К играющей песне»: переключает на нужную вкладку и листает прямо к треку."""
        cur = self._audio.get_current_playback()
        pid = cur[0] if cur else self._last_played_pad_id
        if not pid:
            return
        if pid.startswith("wave:"):
            self._switch_tab("wave")
            self._wave_page.scroll_to_playing()
        elif pid.startswith("search:"):
            self._switch_tab("search")
            self._search_page.scroll_to_playing()
        else:
            if self._active_tab not in ("all", "fav", "playlist"):
                self._switch_tab("all")
            w = self._pad_widgets.get(pid)
            if w is None and self._active_tab != "all":
                self._switch_tab("all")
                w = self._pad_widgets.get(pid)
            if w is not None:
                self._scroll.ensureWidgetVisible(w, 0, 120)

    def _on_search_play_requested(self, idx: int, track: dict, file_path: str, thumb_bytes: bytes) -> None:
        if not self._require_account_for_online():
            self._search_page.clear_playing_indicator()
            return
        self._report_current_track_outcome()
        self._wave_page.clear_playing_indicator()
        cover_path = ""
        if thumb_bytes:
            try:
                tmp_cov = Path(tempfile.gettempdir()) / "soundboard_previews" / f"search_cov_{idx}.jpg"
                tmp_cov.parent.mkdir(parents=True, exist_ok=True)
                tmp_cov.write_bytes(thumb_bytes)
                cover_path = str(tmp_cov)
            except OSError:
                cover_path = ""
        title = str(track.get("title") or "Трек")
        artist = str(track.get("artist") or "")
        sid = f"search:{idx}"
        self._ephemeral_wave_pad = SoundPadConfig(
            id=sid,
            name=title,
            artist=artist,
            file_path=file_path,
            volume=1.0,
            color=ACTIVE_THEME.accent,
            cover_path=cover_path,
            cover_url=str(track.get("thumbnail") or ""),
        )
        try:
            self._audio.play(sid, file_path, pad_volume=1.0, overlap=False)
            self._last_played_pad_id = sid
            self._stats.record_play(title, artist, cover_path, str(track.get("thumbnail") or ""), file_path, sid)
            self._sync_playing_states()
            self._show_toast(f"Онлайн: {title}", 2500)
        except Exception as exc:
            self._show_toast(f"Ошибка: {str(exc)[:60]}", 3000)

    # --- Трей, Мини-режим и Игровой режим ---

    def _build_tray(self) -> None:
        self._tray: Optional[QSystemTrayIcon] = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(make_icon("wave", "#6366F1", 24), self)
        tray.setToolTip("Soundboard")
        menu = QMenu(self)
        act_show = QAction("Открыть Soundboard", self)
        act_game = QAction("Игровой режим (HUD)", self)
        act_unclick = QAction("Отключить прозрачность кликов", self)
        act_stop = QAction("Стоп все", self)
        act_quit = QAction("Выход", self)

        act_show.triggered.connect(self._restore_from_game_or_tray)
        act_game.triggered.connect(lambda: self._set_game_mode(True))
        act_unclick.triggered.connect(lambda: self._overlay.set_click_through(False))
        act_stop.triggered.connect(self._stop_all)
        act_quit.triggered.connect(self.close)

        for a in (act_show, act_game, act_unclick):
            menu.addAction(a)
        menu.addSeparator()
        menu.addAction(act_stop)
        menu.addAction(act_quit)
        tray.setContextMenu(menu)
        tray.activated.connect(
            lambda r: self._restore_from_game_or_tray() if r == QSystemTrayIcon.ActivationReason.DoubleClick else None
        )
        tray.show()
        self._tray = tray

    def _restore_from_game_or_tray(self) -> None:
        if self._game_mode:
            self._set_game_mode(False)
        else:
            self.showNormal()
            self.activateWindow()

    def _set_game_mode(self, enable: bool) -> None:
        if self._game_mode == enable:
            return
        self._game_mode = enable
        if enable:
            self._overlay.set_locked(self._overlay_locked)
            if self._overlay_pos is not None:
                self._overlay.move(self._overlay_pos[0], self._overlay_pos[1])
            else:
                screen = QApplication.primaryScreen()
                if screen:
                    geo = screen.availableGeometry()
                    self._overlay.move(geo.right() - self._overlay.width() - 24, geo.top() + 24)
            self._sync_playing_states()
            self._overlay.show()
            self.hide()
        else:
            self._overlay.set_click_through(False)
            self._overlay.hide()
            self.show()
            self.activateWindow()

    def _on_overlay_moved(self, x: int, y: int) -> None:
        self._overlay_pos = (x, y)
        self._save_config()

    def _on_overlay_lock_changed(self, locked: bool) -> None:
        self._overlay_locked = locked
        self._save_config()

    def _on_overlay_lyrics_toggled(self, enabled: bool) -> None:
        self._overlay_lyrics = enabled
        self._overlay.set_show_lyrics(enabled)
        self._overlay_lyrics_switch.setChecked(enabled)
        self._save_config()

    def _on_discord_toggled(self, enabled: bool) -> None:
        self._discord_enabled = enabled
        self._discord_client_id = DEFAULT_DISCORD_CLIENT_ID
        self._discord_rpc.configure(self._discord_enabled, self._discord_client_id)
        if not enabled:
            self._discord_rpc.clear_activity()
        self._settings_page.discord_status_lbl.setText(f"Статус: {self._discord_rpc.status_text}")
        self._save_config()

    def _on_discord_apply(self) -> None:
        self._discord_client_id = DEFAULT_DISCORD_CLIENT_ID
        self._discord_rpc.configure(self._discord_enabled, self._discord_client_id)
        self._settings_page.discord_status_lbl.setText(f"Статус: {self._discord_rpc.status_text}")
        self._save_config()
        self._show_toast("Настройки Discord сохранены", 2200)

    def _toggle_maximize(self) -> None:
        if self.isMaximized():
            self.showNormal()
            self._win_max_btn.setIcon(make_ui_icon("win_max", "#D4D4D8", 14))
            self._win_max_btn.setToolTip("Развернуть")
        else:
            self.showMaximized()
            self._win_max_btn.setIcon(make_ui_icon("win_restore", "#D4D4D8", 14))
            self._win_max_btn.setToolTip("Восстановить")

    def _edge_at(self, pos: QPoint) -> Qt.Edge:
        if self._mini_mode or self.isMaximized():
            return Qt.Edge(0)
        m = self._resize_margin
        x, y, w, h = pos.x(), pos.y(), self.width(), self.height()
        edges = Qt.Edge(0)
        if x <= m:
            edges |= Qt.Edge.LeftEdge
        elif x >= w - m:
            edges |= Qt.Edge.RightEdge
        if y <= m:
            edges |= Qt.Edge.TopEdge
        elif y >= h - m:
            edges |= Qt.Edge.BottomEdge
        return edges

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and not self.isMaximized():
            edges = self._edge_at(event.position().toPoint())
            if edges and self.windowHandle() is not None:
                self.windowHandle().startSystemResize(edges)
                event.accept()
                return
            if not self._full_container.isVisible():
                self._win_drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._win_drag_pos is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._win_drag_pos)
            event.accept()
            return
        edges = self._edge_at(event.position().toPoint())
        if edges in (Qt.Edge.LeftEdge | Qt.Edge.TopEdge, Qt.Edge.RightEdge | Qt.Edge.BottomEdge):
            self.setCursor(Qt.CursorShape.SizeFDiagCursor)
        elif edges in (Qt.Edge.RightEdge | Qt.Edge.TopEdge, Qt.Edge.LeftEdge | Qt.Edge.BottomEdge):
            self.setCursor(Qt.CursorShape.SizeBDiagCursor)
        elif edges in (Qt.Edge.LeftEdge, Qt.Edge.RightEdge):
            self.setCursor(Qt.CursorShape.SizeHorCursor)
        elif edges in (Qt.Edge.TopEdge, Qt.Edge.BottomEdge):
            self.setCursor(Qt.CursorShape.SizeVerCursor)
        else:
            self.unsetCursor()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._win_drag_pos = None
        super().mouseReleaseEvent(event)

    def _set_mini_mode(self, enable: bool) -> None:
        if self._mini_mode == enable:
            return
        self._mini_mode = enable
        self._geo_anim.stop()
        if enable:
            self._account_drawer.close_drawer()
            self._account_drawer.hide()
            if hasattr(self, "_track_drawer"):
                self._track_drawer.close_drawer()
                self._track_drawer.hide()
            self._toast.hide()
            self._was_maximized_before_mini = self.isMaximized()
            if self._was_maximized_before_mini:
                self.showNormal()
            self._saved_full_geo = self.geometry()
            self._full_container.setVisible(False)
            self._mini_player.setVisible(True)
            self._mini_player.play_enter_animation()
            self.setMinimumSize(400, 160)
            self.setMaximumSize(460, 174)
            cur = self.geometry()
            self.setGeometry(QRect(cur.x(), cur.y(), 420, 166))
        else:
            self._set_always_on_top(False)
            self._mini_player._pin_btn.setChecked(False)
            self._mini_player.setVisible(False)
            self._full_container.setVisible(True)
            self.setMaximumSize(16777215, 16777215)
            self.setMinimumSize(820, 560)
            if self._was_maximized_before_mini:
                self.showMaximized()
            else:
                cur = self.geometry()
                self.setGeometry(self._saved_full_geo or QRect(cur.x(), cur.y(), 1120, 740))
            QTimer.singleShot(80, self._rebuild_grid)
        self._sync_playing_states()

    def _set_always_on_top(self, on_top: bool) -> None:
        was_visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on_top)
        if was_visible:
            self.show()

    def _show_toast(self, text: str, ms: int = 2600) -> None:
        self._stats.add_notification(text)
        self._toast.show_message(text, duration_ms=ms, bottom_margin=96)

    def _update_tab_counts(self) -> None:
        self._rebuild_playlist_sidebar()

    # --- Адаптивная сетка ---

    def _compute_columns(self) -> int:
        width = max(self._scroll.viewport().width() - 40, 360)
        return max(2, min(6, width // 190))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "_toast") and self._toast.isVisible():
            self._toast.reposition(96)
        if hasattr(self, "_account_drawer"):
            self._account_drawer.reposition()
        if hasattr(self, "_track_drawer"):
            self._track_drawer.reposition()
        if not self._mini_mode and self._active_tab in ("all", "fav", "playlist"):
            cols = self._compute_columns()
            if cols != self._last_columns:
                self._rebuild_grid()

    def _filtered_pads(self) -> List[SoundPadConfig]:
        if self._active_tab == "fav":
            pads = [p for p in self._pads if p.favorite]
        elif self._active_tab == "playlist" and self._active_playlist:
            pads = [p for p in self._pads if self._active_playlist in p.playlists]
        else:
            pads = self._pads
        q = self._search_query.strip().lower()
        if not q:
            return pads
        return [
            p for p in pads
            if q in p.name.lower() or q in p.artist.lower() or q in p.hotkey.lower() or q in p.stop_hotkey.lower()
        ]

    def _on_search_changed(self, text: str) -> None:
        self._search_query = text
        if self._active_tab in ("all", "fav", "playlist"):
            self._rebuild_grid()

    def _rebuild_grid(self) -> None:
        while self._grid_layout.count():
            item = self._grid_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)

        self._pad_widgets.clear()
        self._update_tab_counts()

        visible_pads = self._filtered_pads()
        cols = self._compute_columns()
        self._last_columns = cols

        if not self._pads:
            empty_wrap = QFrame()
            empty_wrap.setObjectName("EmptyCard")
            empty_wrap.setMinimumHeight(310)
            ev = QVBoxLayout(empty_wrap)
            ev.setAlignment(Qt.AlignmentFlag.AlignCenter)
            ev.setSpacing(12)

            icon_lbl = QLabel()
            icon_lbl.setPixmap(make_icon("wave", ACTIVE_THEME.accent, 40).pixmap(40, 40))
            icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            ev.addWidget(icon_lbl)

            title = QLabel("Добавьте звуки, скачайте песню или откройте «Волну»")
            title.setObjectName("EmptyTitle")
            title.setAlignment(Qt.AlignmentFlag.AlignCenter)
            ev.addWidget(title)

            sub = QLabel(
                "Перетащите MP3 / WAV файлы сюда, выберите с диска, скачайте песню или послушайте топ во вкладке «Волна / Топ»."
            )
            sub.setObjectName("MutedLabel")
            sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
            sub.setWordWrap(True)
            ev.addWidget(sub)

            btn_row = QHBoxLayout()
            btn_row.setSpacing(10)
            btn_row.setAlignment(Qt.AlignmentFlag.AlignCenter)

            wave_now = QPushButton("  Открыть Волну")
            wave_now.setIcon(make_icon("radio", "#38BDF8", 15))
            wave_now.setFixedHeight(38)
            wave_now.clicked.connect(lambda: self._switch_tab("wave"))
            btn_row.addWidget(wave_now)

            dl_now = QPushButton("  Скачать песню")
            dl_now.setIcon(make_icon("download", ACTIVE_THEME.accent, 15))
            dl_now.setObjectName("AccentOutlineBtn")
            dl_now.setFixedHeight(38)
            dl_now.clicked.connect(self._open_download_dialog)
            btn_row.addWidget(dl_now)

            add_now = QPushButton("  Выбрать с диска")
            add_now.setIcon(make_icon("plus", "#FFFFFF", 15))
            add_now.setObjectName("PrimaryBtn")
            add_now.setFixedHeight(38)
            add_now.clicked.connect(self._add_sounds_dialog)
            btn_row.addWidget(add_now)

            ev.addSpacing(6)
            ev.addLayout(btn_row)
            self._grid_layout.addWidget(empty_wrap, 0, 0, 1, cols)
            return

        if not visible_pads:
            if self._active_tab == "playlist" and not self._search_query.strip():
                msg = f"Плейлист «{self._active_playlist}» пуст — перетащите сюда карточку песни из «Моей панели»!"
            elif self._active_tab == "fav" and not self._search_query.strip():
                msg = "В избранном пока пусто — нажмите на звёздочку на любой карточке"
            else:
                msg = "Ничего не найдено по запросу"
            no_res = QLabel(msg)
            no_res.setObjectName("MutedLabel")
            no_res.setAlignment(Qt.AlignmentFlag.AlignCenter)
            no_res.setMinimumHeight(180)
            self._grid_layout.addWidget(no_res, 0, 0, 1, cols)
            return

        for idx, pad in enumerate(visible_pads):
            card = SoundPadCard(pad, all_playlists=self._playlists)
            card.play_requested.connect(self._play_pad)
            card.stop_requested.connect(self._stop_pad)
            card.play_hotkey_requested.connect(lambda pid: self._assign_pad_hotkey(pid, is_stop=False))
            card.stop_hotkey_requested.connect(lambda pid: self._assign_pad_hotkey(pid, is_stop=True))
            card.favorite_toggled.connect(self._toggle_favorite)
            card.find_cover_requested.connect(self._fetch_cover_for_pad)
            card.playlist_toggled.connect(self._toggle_pad_playlist)
            card.edit_requested.connect(self._edit_pad)
            card.delete_requested.connect(self._delete_pad)
            row, col = divmod(idx, cols)
            self._grid_layout.addWidget(card, row, col)
            self._pad_widgets[pad.id] = card

        if not self._search_query.strip() and self._active_tab == "all":
            add_card = AddPadCard()
            add_card.clicked.connect(self._add_sounds_dialog)
            row, col = divmod(len(visible_pads), cols)
            self._grid_layout.addWidget(add_card, row, col)

        for c in range(cols):
            self._grid_layout.setColumnStretch(c, 1)

    # --- Скачивание, Волна и добавление ---

    def _open_download_dialog(self) -> None:
        self._switch_tab("search")

    def _on_track_downloaded(self, title: str, artist: str, file_path: str, cover_path: str, add_to_favorites: bool) -> None:
        pad = SoundPadConfig(
            id=uuid.uuid4().hex, name=title, artist=artist, file_path=file_path,
            color=PAD_COLORS[len(self._pads) % len(PAD_COLORS)],
            favorite=add_to_favorites, cover_path=cover_path,
        )
        self._pads.append(pad)
        self._rebuild_grid()
        self._save_config()
        self._show_toast(f"Скачано: {title}", 3500)

    def _on_wave_track_added(self, title: str, artist: str, file_path: str, cover_path: str) -> None:
        pad = SoundPadConfig(
            id=uuid.uuid4().hex, name=title, artist=artist, file_path=file_path,
            color=PAD_COLORS[len(self._pads) % len(PAD_COLORS)],
            favorite=False, cover_path=cover_path,
        )
        self._pads.append(pad)
        self._update_tab_counts()
        self._save_config()
        self._show_toast(f"Добавлено из Волны: {title}", 3500)

    def _add_sounds_dialog(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "Выберите аудиофайлы", "", "Аудиофайлы (*.mp3 *.wav)")
        if files:
            self._add_sound_files(files)

    def _add_sound_files(self, paths: List[str]) -> None:
        added = 0
        for raw_path in paths:
            p = Path(raw_path)
            if p.suffix.lower() not in SUPPORTED_EXTS or not p.is_file():
                continue
            resolved = str(p.resolve())
            artist, clean_title = split_artist_title(p.stem)
            pad = SoundPadConfig(
                id=uuid.uuid4().hex,
                name=clean_title or p.stem,
                artist=artist,
                file_path=resolved,
                color=PAD_COLORS[len(self._pads) % len(PAD_COLORS)],
                favorite=(self._active_tab == "fav"),
                cover_path=extract_embedded_cover(resolved),
            )
            self._pads.append(pad)
            added += 1

        if added:
            self._rebuild_grid()
            self._save_config()
            self._show_toast(f"Добавлено звуков: {added}")
            self._auto_fetch_missing_covers([p for p in self._pads[-added:] if not p.cover_path])

    def _auto_fetch_missing_covers(self, pads: List[SoundPadConfig]) -> None:
        jobs = [(p.id, p.name, p.artist) for p in pads if p.name]
        if not jobs:
            return
        worker = CoverAutoFetchWorker(jobs)
        worker.cover_ready.connect(self._on_auto_cover_ready)
        worker.finished.connect(lambda w=worker: self._cover_workers.remove(w) if w in self._cover_workers else None)
        self._cover_workers.append(worker)
        worker.start()

    def _fetch_cover_for_pad(self, pad_id: str) -> None:
        pad = self._find_pad(pad_id)
        if not pad:
            return
        dlg = CoverSearchDialog(pad.name, pad.artist, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            cov, art, title = dlg.result_data()
            if cov:
                pad.cover_path = cov
            if art:
                pad.artist = art
            if title:
                pad.name = title
            if pad.id in self._pad_widgets:
                self._pad_widgets[pad.id].refresh(pad)
            self._save_config()
            self._show_toast(f"Обложка обновлена: {pad.name}", 2200)

    def _on_auto_cover_ready(self, pad_id: str, cover_path: str) -> None:
        pad = self._find_pad(pad_id)
        if not pad:
            return
        pad.cover_path = cover_path
        if pad.id in self._pad_widgets:
            self._pad_widgets[pad.id].refresh(pad)
        self._save_config()
        self._show_toast(f"Обложка найдена: {pad.name}", 2200)

    def _on_wave_play_requested(self, idx: int, track: dict, file_path: str, thumb_bytes: bytes) -> None:
        if not self._require_account_for_online():
            self._wave_page.clear_playing_indicator()
            return
        self._report_current_track_outcome()
        self._search_page.clear_playing_indicator()
        cover_path = ""
        if thumb_bytes:
            try:
                tmp_cov = Path(tempfile.gettempdir()) / "soundboard_previews" / f"wave_cov_{idx}.jpg"
                tmp_cov.parent.mkdir(parents=True, exist_ok=True)
                tmp_cov.write_bytes(thumb_bytes)
                cover_path = str(tmp_cov)
            except OSError:
                cover_path = ""
        title = str(track.get("title") or "Трек из Волны")
        artist = str(track.get("artist") or "")
        wave_id = f"wave:{idx}"
        self._ephemeral_wave_pad = SoundPadConfig(
            id=wave_id,
            name=f"{artist} — {title}" if artist else title,
            artist=artist,
            file_path=file_path,
            volume=1.0,
            color=ACTIVE_THEME.accent,
            cover_path=cover_path,
            cover_url=str(track.get("thumbnail") or ""),
        )
        try:
            self._audio.play(wave_id, file_path, pad_volume=1.0, overlap=False)
            self._last_played_pad_id = wave_id
            self._stats.record_play(title, artist, cover_path, str(track.get("thumbnail") or ""), file_path, wave_id)
            self._sync_playing_states()
            self._show_toast(f"Волна: {self._ephemeral_wave_pad.name}", 2500)
        except Exception as exc:
            self._show_toast(f"Ошибка воспроизведения: {str(exc)[:60]}", 3000)

    def _on_wave_stop_requested(self) -> None:
        if self._ephemeral_wave_pad:
            self._audio.stop_pad(self._ephemeral_wave_pad.id)
            self._ephemeral_wave_pad = None
            self._sync_playing_states()

    def _on_autoplay_toggled(self, checked: bool) -> None:
        self._autoplay_enabled = checked
        self._save_config()
        self._show_toast("Автовоспроизведение включено" if checked else "Автовоспроизведение выключено", 2000)

    def _on_shuffle_toggled(self, checked: bool) -> None:
        self._shuffle_enabled = checked
        self._save_config()
        self._show_toast("Хаотичный режим (Shuffle) включён" if checked else "Хаотичный режим выключен", 2000)

    def _find_pad(self, pad_id: str) -> Optional[SoundPadConfig]:
        if self._ephemeral_wave_pad and self._ephemeral_wave_pad.id == pad_id:
            return self._ephemeral_wave_pad
        for pad in self._pads:
            if pad.id == pad_id:
                return pad
        return None

    def _toggle_current_favorite(self) -> None:
        """Быстрое избранное для текущей играющей песни (работает и для треков с панели, и для онлайн-треков из Волны/Поиска)."""
        cur = self._audio.get_current_playback()
        pid = cur[0] if cur else self._last_played_pad_id
        if not pid:
            return
        # Если это онлайн-трек (Волна / Поиск) — сохраняем его из кэша в sounds/ и сразу добавляем в Избранное!
        if self._ephemeral_wave_pad and self._ephemeral_wave_pad.id == pid:
            ep = self._ephemeral_wave_pad
            # Проверяем, не добавлен ли он уже на панель
            for existing in self._pads:
                if existing.name.lower() == ep.name.lower() and existing.artist.lower() == ep.artist.lower():
                    existing.favorite = not existing.favorite
                    ep.favorite = existing.favorite
                    if existing.favorite and existing.artist:
                        self._emit_cloud_event("like", title=existing.name, artist=existing.artist)
                    self._update_tab_counts()
                    self._save_config()
                    self._show_toast("В избранном!" if existing.favorite else "Убрано из избранного", 2000)
                    self._sync_playing_states()
                    return

            src = Path(ep.file_path)
            if not src.is_file():
                return
            DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
            uid = uuid.uuid4().hex[:6]
            ext = src.suffix if src.suffix else ".mp3"
            dst_audio = DOWNLOADS_DIR / f"{_sanitize_filename(ep.name)}_{uid}{ext}"
            try:
                shutil.copy2(src, dst_audio)
            except OSError:
                return
            dst_cover = ""
            if ep.cover_path and Path(ep.cover_path).is_file():
                COVERS_DIR.mkdir(parents=True, exist_ok=True)
                cov_target = COVERS_DIR / f"cover_{uid}.jpg"
                try:
                    shutil.copy2(ep.cover_path, cov_target)
                    dst_cover = str(cov_target.resolve())
                except OSError:
                    dst_cover = ""

            new_pad = SoundPadConfig(
                id=uuid.uuid4().hex,
                name=ep.name,
                artist=ep.artist,
                file_path=str(dst_audio.resolve()),
                volume=1.0,
                color=PAD_COLORS[len(self._pads) % len(PAD_COLORS)],
                favorite=True,
                cover_path=dst_cover,
            )
            self._pads.append(new_pad)
            ep.favorite = True
            if new_pad.artist:
                self._emit_cloud_event("like", title=new_pad.name, artist=new_pad.artist)
            self._update_tab_counts()
            self._save_config()
            if self._active_tab in ("all", "fav"):
                self._rebuild_grid()
            self._sync_playing_states()
            self._show_toast(f"★ Сохранено в избранное: {new_pad.name}", 2500)
            return

        self._toggle_favorite(pid)
        self._sync_playing_states()

    def _toggle_favorite(self, pad_id: str) -> None:
        pad = self._find_pad(pad_id)
        if not pad:
            return
        pad.favorite = not pad.favorite
        if pad.favorite and pad.artist:
            self._emit_cloud_event("like", title=pad.name, artist=pad.artist)
        self._save_config()
        if self._active_tab == "fav":
            self._rebuild_grid()
        else:
            if pad.id in self._pad_widgets:
                self._pad_widgets[pad.id].refresh(pad)
            self._update_tab_counts()

    # --- Горячие клавиши ---

    def _on_global_hotkey(self, action_id: str) -> None:
        if action_id == "stop_all":
            self._stop_all()
        elif action_id == "player:play_pause":
            self._toggle_play_pause_current()
        elif action_id == "player:next":
            self._play_adjacent(1)
        elif action_id == "player:prev":
            self._play_adjacent(-1)
        elif action_id == "player:vol_up":
            self._adjust_master_volume(10)
        elif action_id == "player:vol_down":
            self._adjust_master_volume(-10)
        elif action_id == "player:toggle_game":
            self._set_game_mode(not self._game_mode)
        elif action_id.startswith("play:"):
            self._play_pad(action_id[5:])
        elif action_id.startswith("stop:"):
            self._stop_pad(action_id[5:])

    def _adjust_master_volume(self, delta_pct: int) -> None:
        new_val = max(0, min(100, self._master_slider.value() + delta_pct))
        self._master_slider.setValue(new_val)
        self._show_toast(f"Громкость: {new_val}%", 1800)

    def _apply_player_hotkeys(self, new_binds: Dict[str, str]) -> None:
        used: Dict[str, str] = {}
        label_map = dict(PLAYER_HOTKEY_ACTIONS)
        for aid, hk in new_binds.items():
            if not hk:
                continue
            if hk in used:
                QMessageBox.warning(
                    self, "Конфликт горячих клавиш",
                    f"Клавиша «{hk}» выбрана сразу для «{label_map.get(used[hk], used[hk])}» и «{label_map.get(aid, aid)}».",
                )
                return
            conflict = self._find_hotkey_conflict(hk, ignore_action_id=aid, ignore_player_actions=True)
            if conflict:
                QMessageBox.warning(
                    self, "Конфликт горячих клавиш",
                    f"Комбинация «{hk}» уже назначена для {conflict}.",
                )
                return
            used[hk] = aid

        errors: List[str] = []
        for aid, _title in PLAYER_HOTKEY_ACTIONS:
            hk = new_binds.get(aid, "")
            ok, err = self._hotkeys.register(aid, hk)
            if not ok:
                errors.append(err)
                hk = ""
            if aid == "stop_all":
                self._stop_all_hotkey = hk
            else:
                self._player_hotkeys[aid] = hk

        self._update_stop_all_button()
        self._sync_settings_binds()
        self._save_config()
        if errors:
            QMessageBox.warning(self, "Часть биндов не зарегистрирована", "\n".join(errors))
        else:
            self._show_toast("Глобальные бинды плеера сохранены", 2500)

    def _find_hotkey_conflict(
        self, hotkey: str, ignore_action_id: str, ignore_player_actions: bool = False
    ) -> Optional[str]:
        if not hotkey:
            return None
        if not ignore_player_actions:
            if ignore_action_id != "stop_all" and self._stop_all_hotkey == hotkey:
                return "«Стоп все»"
            label_map = dict(PLAYER_HOTKEY_ACTIONS)
            for aid, hk in self._player_hotkeys.items():
                if ignore_action_id != aid and hk == hotkey:
                    return f"«{label_map.get(aid, aid)}»"
        for p in self._pads:
            if ignore_action_id != f"play:{p.id}" and p.hotkey == hotkey:
                return f"включения «{p.name}»"
            if ignore_action_id != f"stop:{p.id}" and p.stop_hotkey == hotkey:
                return f"выключения «{p.name}»"
        return None

    def _assign_pad_hotkey(self, pad_id: str, is_stop: bool) -> None:
        pad = self._find_pad(pad_id)
        if not pad:
            return
        current = pad.stop_hotkey if is_stop else pad.hotkey
        title = f"Бинд на выключение — {pad.name}" if is_stop else f"Бинд на включение — {pad.name}"
        dlg = HotkeyDialog(current, title, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        if self._apply_pad_hotkey(pad, dlg.selected_hotkey(), is_stop=is_stop):
            if pad.id in self._pad_widgets:
                self._pad_widgets[pad.id].refresh(pad)
            self._save_config()

    def _apply_pad_hotkey(self, pad: SoundPadConfig, new_hk: str, is_stop: bool) -> bool:
        action_id = f"stop:{pad.id}" if is_stop else f"play:{pad.id}"
        conflict = self._find_hotkey_conflict(new_hk, ignore_action_id=action_id)
        if conflict:
            QMessageBox.warning(self, "Конфликт горячих клавиш", f"Комбинация «{new_hk}» уже назначена для {conflict}.")
            return False
        old_hk = pad.stop_hotkey if is_stop else pad.hotkey
        ok, err = self._hotkeys.register(action_id, new_hk)
        if not ok:
            if old_hk:
                self._hotkeys.register(action_id, old_hk)
            QMessageBox.warning(self, "Ошибка горячей клавиши", err)
            return False
        if is_stop:
            pad.stop_hotkey = new_hk
        else:
            pad.hotkey = new_hk
        return True

    def _open_stop_all_menu(self, pos) -> None:
        menu = QMenu(self)
        act_bind = QAction("Назначить глобальный бинд «Стоп все»...", self)
        act_clear = QAction("Сбросить бинд «Стоп все»", self)
        act_clear.setEnabled(bool(self._stop_all_hotkey))
        act_bind.triggered.connect(self._assign_stop_all_hotkey)
        act_clear.triggered.connect(self._clear_stop_all_hotkey)
        menu.addAction(act_bind)
        menu.addAction(act_clear)
        menu.exec(self._stop_all_btn.mapToGlobal(pos))

    def _assign_stop_all_hotkey(self) -> None:
        dlg = HotkeyDialog(self._stop_all_hotkey, "Глобальный бинд «Стоп все»", self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        new_hk = dlg.selected_hotkey()
        conflict = self._find_hotkey_conflict(new_hk, ignore_action_id="stop_all")
        if conflict:
            QMessageBox.warning(self, "Конфликт", f"Комбинация «{new_hk}» уже назначена для {conflict}.")
            return
        old_hk = self._stop_all_hotkey
        ok, err = self._hotkeys.register("stop_all", new_hk)
        if not ok:
            if old_hk:
                self._hotkeys.register("stop_all", old_hk)
            QMessageBox.warning(self, "Ошибка", err)
            return
        self._stop_all_hotkey = new_hk
        self._update_stop_all_button()
        self._save_config()

    def _clear_stop_all_hotkey(self) -> None:
        self._hotkeys.unregister("stop_all")
        self._stop_all_hotkey = ""
        self._update_stop_all_button()
        self._save_config()

    def _update_stop_all_button(self) -> None:
        pass

    def _edit_pad(self, pad_id: str) -> None:
        pad = self._find_pad(pad_id)
        if not pad:
            return
        dlg = PadEditDialog(pad, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        name, artist, file_path, new_play_hk, new_stop_hk, volume, color, favorite, cover_path = dlg.result_values()
        if new_play_hk and new_play_hk == new_stop_hk:
            QMessageBox.warning(self, "Конфликт", "Бинд на включение и выключение должны быть разными.")
            return
        if new_play_hk != pad.hotkey and not self._apply_pad_hotkey(pad, new_play_hk, is_stop=False):
            return
        if new_stop_hk != pad.stop_hotkey and not self._apply_pad_hotkey(pad, new_stop_hk, is_stop=True):
            return

        pad.name = name
        pad.artist = artist
        pad.file_path = file_path
        pad.volume = volume
        pad.color = color
        pad.cover_path = cover_path
        fav_changed = pad.favorite != favorite
        pad.favorite = favorite
        self._audio.update_pad_volume(pad.id, pad.volume)

        if fav_changed and self._active_tab == "fav":
            self._rebuild_grid()
        else:
            if pad.id in self._pad_widgets:
                self._pad_widgets[pad.id].refresh(pad)
            self._update_tab_counts()
        self._save_config()

    def _delete_pad(self, pad_id: str) -> None:
        pad = self._find_pad(pad_id)
        if not pad:
            return
        self._audio.stop_pad(pad_id)
        self._hotkeys.unregister(f"play:{pad_id}")
        self._hotkeys.unregister(f"stop:{pad_id}")
        self._pads = [p for p in self._pads if p.id != pad_id]
        if self._last_played_pad_id == pad_id:
            self._last_played_pad_id = None
        self._rebuild_grid()
        self._save_config()

    # --- Воспроизведение ---

    def _play_pad(self, pad_id: str) -> None:
        pad = self._find_pad(pad_id)
        if not pad:
            return
        # Если трек добавлен в онлайн-режиме (без скачивания на ПК) — стримим через VPS с кэшем сессии
        if pad.file_path.startswith("online:"):
            if not self._require_account_for_online():
                return
            query = pad.file_path[7:].strip() or f"{pad.artist} - {pad.name}".strip(" -")
            cached = get_cached_track(pad.file_path, pad.name, pad.artist)
            if cached and Path(cached).is_file():
                try:
                    self._audio.play(pad.id, cached, pad.volume, overlap=self._overlap_sounds)
                    self._last_played_pad_id = pad.id
                    self._stats.record_play(pad.name, pad.artist, pad.cover_path, pad.cover_url, cached, pad.id)
                    if pad.id in self._pad_widgets:
                        self._pad_widgets[pad.id].set_playing(True, self._anim_phase)
                    self._sync_playing_states()
                    self._show_toast(f"Играет: {pad.name}", 2000)
                except Exception as exc:
                    self._show_toast(f"Ошибка: {str(exc)[:60]}", 3000)
                return
            self._show_toast(f"Загрузка песни: {pad.name}...", 2500)
            if getattr(self, "_online_pad_worker", None) and self._online_pad_worker.isRunning():
                self._online_pad_worker.requestInterruption()
                self._online_pad_worker.terminate()
            self._online_pad_worker = PreviewTrackWorker(0, f"scsearch1:{query}", direct=False, title=pad.name, artist=pad.artist)
            self._online_pad_worker.ready.connect(lambda _idx, fp, pid=pad.id: self._on_online_pad_ready(pid, fp))
            self._online_pad_worker.failed.connect(lambda _idx, err: self._show_toast(f"Не удалось загрузить: {err[:60]}", 3000))
            self._online_pad_worker.start()
            return
        try:
            self._audio.play(pad.id, pad.file_path, pad.volume, overlap=self._overlap_sounds)
            self._last_played_pad_id = pad.id
            # Треки с локалки НЕ идут в статистику и историю прослушивания
            if pad.id in self._pad_widgets:
                self._pad_widgets[pad.id].set_playing(True, self._anim_phase)
            self._sync_playing_states()
            self._show_toast(f"Играет: {pad.name}", 2000)
        except Exception as exc:
            QMessageBox.critical(self, "Ошибка воспроизведения", f"Не удалось воспроизвести «{pad.name}»:\n{exc}")

    def _on_online_pad_ready(self, pad_id: str, file_path: str) -> None:
        pad = self._find_pad(pad_id)
        if not pad or not Path(file_path).is_file():
            return
        put_cached_track(file_path, pad.file_path, pad.name, pad.artist)
        try:
            self._audio.play(pad.id, file_path, pad.volume, overlap=self._overlap_sounds)
            self._last_played_pad_id = pad.id
            self._stats.record_play(pad.name, pad.artist, pad.cover_path, pad.cover_url, file_path, pad.id)
            if pad.id in self._pad_widgets:
                self._pad_widgets[pad.id].set_playing(True, self._anim_phase)
            self._sync_playing_states()
            self._show_toast(f"Играет: {pad.name}", 2000)
        except Exception as exc:
            self._show_toast(f"Ошибка воспроизведения: {str(exc)[:60]}", 3000)

    def _toggle_play_pause_current(self) -> None:
        if self._audio.get_current_playback() is not None:
            self._audio.toggle_pause_current()
            self._sync_playing_states()
        elif self._last_played_pad_id and self._find_pad(self._last_played_pad_id):
            self._play_pad(self._last_played_pad_id)
        elif self._pads:
            self._play_pad(self._pads[0].id)

    def _play_adjacent(self, step: int) -> None:
        self._report_current_track_outcome()
        cur = self._audio.get_current_playback()
        cur_id = cur[0] if cur else self._last_played_pad_id
        # Если сейчас играет Волна — переключаем трек в Волне
        if cur_id and cur_id.startswith("wave:"):
            self._wave_page.play_next_wave_track(shuffle=self._shuffle_enabled, step=step)
            return
        if cur_id and cur_id.startswith("sp:"):
            self._shared_pl_page.play_adjacent(step=step)
            return

        pool = self._filtered_pads() or self._pads
        if not pool:
            return
        if self._shuffle_enabled and len(pool) > 1:
            candidates = [p for p in pool if p.id != cur_id]
            chosen = random.choice(candidates)
            if cur_id:
                self._audio.stop_pad(cur_id)
            self._play_pad(chosen.id)
            return

        idx = 0
        for i, p in enumerate(pool):
            if p.id == cur_id:
                idx = (i + step) % len(pool)
                break
        if cur_id:
            self._audio.stop_pad(cur_id)
        self._play_pad(pool[idx].id)

    def _stop_current(self) -> None:
        self._report_current_track_outcome()
        cur = self._audio.get_current_playback()
        if cur:
            self._stop_pad(cur[0])

    def _stop_pad(self, pad_id: str) -> None:
        self._audio.stop_pad(pad_id)
        if pad_id in self._pad_widgets:
            self._pad_widgets[pad_id].set_playing(False)
        self._sync_playing_states()

    def _stop_all(self) -> None:
        self._audio.stop_all()
        for w in self._pad_widgets.values():
            w.set_playing(False)
        self._sync_playing_states()
        self._show_toast("Все звуки остановлены", 2000)

    def _sync_playing_states(self) -> None:
        playing = self._audio.get_playing_pad_ids()
        cur = self._audio.get_current_playback()
        finished_id = self._audio.consume_naturally_finished()
        if finished_id:
            fin_pad = self._find_pad(finished_id)
            if fin_pad and self._is_online_track_pad(finished_id, fin_pad):
                self._emit_cloud_event("play_complete", title=fin_pad.name, artist=fin_pad.artist)
            if finished_id.startswith("wave:"):
                self._wave_page.clear_playing_indicator()
                if self._wave_page._wave_autoplay or self._autoplay_enabled:
                    self._wave_page.play_next_wave_track(shuffle=self._shuffle_enabled, step=1)
                    return
            elif finished_id.startswith("sp:"):
                if self._autoplay_enabled:
                    self._shared_pl_page.play_adjacent(step=1)
                    return
            elif self._autoplay_enabled and self._pads:
                self._play_adjacent(1)
                return

        is_active_anim = bool(playing or (cur and cur[3]) or self._game_mode or self._active_tab == "karaoke")
        desired_interval = 33 if is_active_anim else 250
        if self._poll_timer.interval() != desired_interval:
            self._poll_timer.setInterval(desired_interval)

        if is_active_anim:
            self._anim_phase += 0.24
            if self._active_tab == "karaoke":
                self._karaoke_page.set_anim_phase(self._anim_phase)

        for pad_id, widget in self._pad_widgets.items():
            widget.set_playing(pad_id in playing, self._anim_phase)

        now_t = time.monotonic()
        dt = now_t - self._last_listen_tick
        self._last_listen_tick = now_t

        if cur:
            self._last_idle_sig = None
            pad_id, pos, dur, is_playing, is_paused = cur
            pad = self._find_pad(pad_id)
            if pad:
                is_online_track = (
                    pad_id.startswith("wave:")
                    or pad_id.startswith("search:")
                    or pad_id.startswith("hist:")
                    or pad.file_path.startswith("online:")
                )
                if is_playing and not is_paused and is_online_track and self._cloud.is_logged_in:
                    self._stats.add_listen_seconds(dt, pad.name, pad.artist, pad.cover_path, pad.cover_url)
                saved_anywhere = bool(pad.favorite or pad.playlists)
                if not saved_anywhere and self._ephemeral_wave_pad and self._ephemeral_wave_pad.id == pad.id:
                    for ex in self._pads:
                        if ex.name.lower() == pad.name.lower() and ex.artist.lower() == pad.artist.lower():
                            saved_anywhere = bool(ex.favorite or ex.playlists)
                            break
                self._now_playing_bar.update_track(pad, pos, dur, is_playing, saved_anywhere=saved_anywhere, phase=self._anim_phase)
                self._mini_player.update_state(pad, pos, dur, is_playing, is_paused, self._anim_phase)
                if hasattr(self, "_track_drawer") and self._track_drawer.is_open:
                    self._track_drawer.set_track(pad.name, pad.artist, pad.cover_path, dur)
                if self._active_tab == "karaoke" or (self._game_mode and self._overlay_lyrics):
                    self._karaoke_page.set_track(pad)
                if self._active_tab == "karaoke":
                    self._karaoke_page.update_position(pos)
                if self._game_mode:
                    lw = self._karaoke_page.get_lyric_window(pos) if self._overlay_lyrics else ("", "", 0.0, 0.0)
                    self._overlay.update_state(pad, pos, dur, is_playing, self._anim_phase, lw)
                if self._discord_enabled:
                    self._discord_rpc.update_activity(
                        pad.name, pad.artist, pos, dur, is_playing, pad.cover_url
                    )
                    if self._active_tab == "settings":
                        self._settings_page.discord_status_lbl.setText(f"Статус: {self._discord_rpc.status_text}")
                return

        if self._discord_enabled:
            self._discord_rpc.clear_activity()
        fallback = self._find_pad(self._last_played_pad_id) if self._last_played_pad_id else (self._pads[0] if self._pads else None)
        idle_sig = (fallback.id if fallback else None, bool(fallback and (fallback.favorite or fallback.playlists)), self._game_mode)
        if getattr(self, "_last_idle_sig", None) != idle_sig:
            self._last_idle_sig = idle_sig
            self._now_playing_bar.update_track(fallback, 0.0, 0.0, False, saved_anywhere=bool(fallback and (fallback.favorite or fallback.playlists)))
            self._mini_player.update_state(fallback, 0.0, 0.0, False, False, self._anim_phase)
            if self._game_mode:
                self._overlay.update_state(fallback, 0.0, 0.0, False, self._anim_phase)

    def _on_master_volume_changed(self, value: int) -> None:
        self._audio.set_master_volume(value / 100.0)
        if value > 0 and self._audio.muted:
            self._audio.set_muted(False)
        self._now_playing_bar.set_volume_ui(value, self._audio.muted)
        self._save_config()

    def _toggle_mute(self) -> None:
        muted = not self._audio.muted
        self._audio.set_muted(muted)
        self._now_playing_bar.set_volume_ui(self._master_slider.value(), muted)

    def _on_overlap_toggled(self, checked: bool) -> None:
        self._overlap_sounds = checked
        self._save_config()

    def _on_device_changed(self, index: int) -> None:
        device_name = self._device_combo.itemData(index)
        try:
            self._audio.set_output_device(device_name)
        except Exception as exc:
            QMessageBox.warning(self, "Ошибка устройства", str(exc))
            self._device_combo.blockSignals(True)
            self._device_combo.setCurrentIndex(0)
            self._device_combo.blockSignals(False)
            self._audio.set_output_device(None)

    def _on_secondary_device_changed(self, index: int) -> None:
        data = self._sec_device_combo.itemData(index)
        dev_idx, dev_name = data if isinstance(data, tuple) else (None, None)
        try:
            self._audio.set_secondary_device(dev_idx, dev_name)
            self._secondary_device_name = dev_name
            self._save_config()
            self._show_toast(f"2-й вывод: {dev_name}" if dev_name else "2-й вывод отключён", 3000)
        except Exception as exc:
            QMessageBox.warning(
                self,
                "Ошибка 2-го устройства вывода",
                f"Не удалось открыть устройство «{dev_name}»:\n{exc}",
            )
            self._sec_device_combo.blockSignals(True)
            self._sec_device_combo.setCurrentIndex(0)
            self._sec_device_combo.blockSignals(False)
            self._audio.set_secondary_device(None, None)
            self._secondary_device_name = None

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if Path(url.toLocalFile()).suffix.lower() in SUPPORTED_EXTS:
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        self._add_sound_files([url.toLocalFile() for url in event.mimeData().urls()])
        event.acceptProposedAction()

    # --- Конфигурация ---

    def _save_config(self) -> None:
        data = {
            "master_volume": round(self._audio.master_volume, 3),
            "overlap_sounds": self._overlap_sounds,
            "autoplay_enabled": self._autoplay_enabled,
            "shuffle_enabled": self._shuffle_enabled,
            "stop_all_hotkey": self._stop_all_hotkey,
            "player_hotkeys": self._player_hotkeys,
            "secondary_device_name": self._secondary_device_name,
            "overlay_pos": list(self._overlay_pos) if self._overlay_pos else None,
            "overlay_locked": self._overlay_locked,
            "overlay_lyrics": self._overlay_lyrics,
            "discord_enabled": self._discord_enabled,
            "discord_client_id": self._discord_client_id,
            "theme_id": self._current_theme.id,
            "custom_theme": asdict(self._custom_theme),
            "playlists": list(self._playlists),
            "offline_cache_limit_mb": self._offline_cache_limit_mb,
            "profile_stats": self._stats.to_dict(),
            "cloud_token": self._cloud.token,
            "cloud_username": self._cloud.username,
            "pads": [asdict(p) for p in self._pads],
        }
        try:
            CONFIG_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass
        self._schedule_cloud_push()

    def _load_config(self) -> None:
        if not CONFIG_PATH.is_file():
            return
        try:
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            return

        master_vol = float(raw.get("master_volume", 0.85))
        self._audio.set_master_volume(master_vol)
        self._now_playing_bar.set_volume_ui(int(round(master_vol * 100)), False)
        self._stats.load_dict(raw.get("profile_stats"))
        self._offline_cache_limit_mb = int(raw.get("offline_cache_limit_mb", 2048))
        for i in range(self._settings_page.offline_limit_combo.count()):
            if self._settings_page.offline_limit_combo.itemData(i) == self._offline_cache_limit_mb:
                self._settings_page.offline_limit_combo.blockSignals(True)
                self._settings_page.offline_limit_combo.setCurrentIndex(i)
                self._settings_page.offline_limit_combo.blockSignals(False)
                break
        self._refresh_offline_usage_label()
        self._cloud.token = str(raw.get("cloud_token") or "")
        self._cloud.username = str(raw.get("cloud_username") or "")
        self._account_drawer.set_cloud_user(self._cloud.username)

        self._overlap_sounds = bool(raw.get("overlap_sounds", True))
        self._overlap_switch.setChecked(self._overlap_sounds)
        self._autoplay_enabled = bool(raw.get("autoplay_enabled", True))
        self._shuffle_enabled = bool(raw.get("shuffle_enabled", False))

        ov_pos = raw.get("overlay_pos")
        if isinstance(ov_pos, list) and len(ov_pos) == 2:
            self._overlay_pos = (int(ov_pos[0]), int(ov_pos[1]))
        self._overlay_locked = bool(raw.get("overlay_locked", False))
        self._overlay_lyrics = bool(raw.get("overlay_lyrics", False))
        self._overlay.set_show_lyrics(self._overlay_lyrics)
        self._overlay_lyrics_switch.setChecked(self._overlay_lyrics)

        self._discord_enabled = bool(raw.get("discord_enabled", True))
        self._discord_client_id = DEFAULT_DISCORD_CLIENT_ID
        self._discord_switch.setChecked(self._discord_enabled)
        self._settings_page.discord_id_edit.setText(self._discord_client_id)
        self._discord_rpc.configure(self._discord_enabled, self._discord_client_id)
        self._settings_page.discord_status_lbl.setText(f"Статус: {self._discord_rpc.status_text}")

        ct = raw.get("custom_theme")
        if isinstance(ct, dict):
            try:
                self._custom_theme = ThemeConfig(**{k: ct[k] for k in ThemeConfig.__dataclass_fields__ if k in ct})
            except Exception:
                pass

        tid = str(raw.get("theme_id", "studio_dark"))
        if tid == "custom":
            self._current_theme = self._custom_theme
        else:
            for t in PRESET_THEMES:
                if t.id == tid:
                    self._current_theme = t
                    break

        stop_all_hk = str(raw.get("stop_all_hotkey", ""))
        if stop_all_hk:
            ok, _ = self._hotkeys.register("stop_all", stop_all_hk)
            self._stop_all_hotkey = stop_all_hk if ok else ""

        phk = raw.get("player_hotkeys")
        if isinstance(phk, dict):
            for aid in list(self._player_hotkeys.keys()):
                hk = str(phk.get(aid) or "")
                if hk:
                    ok, _ = self._hotkeys.register(aid, hk)
                    self._player_hotkeys[aid] = hk if ok else ""

        sec_name = raw.get("secondary_device_name")
        if sec_name:
            for i in range(1, self._sec_device_combo.count()):
                data = self._sec_device_combo.itemData(i)
                if isinstance(data, tuple) and data[1] == sec_name:
                    self._sec_device_combo.setCurrentIndex(i)
                    break

        saved_pls = raw.get("playlists")
        if isinstance(saved_pls, list):
            self._playlists = [str(x).strip() for x in saved_pls if str(x).strip()]

        self._pads.clear()
        for item in raw.get("pads", []):
            try:
                file_path = str(item.get("file_path", ""))
                cover_path = str(item.get("cover_path", ""))
                if not cover_path and file_path:
                    cover_path = extract_embedded_cover(file_path)
                pad_pls = item.get("playlists")
                pad = SoundPadConfig(
                    id=str(item.get("id") or uuid.uuid4().hex),
                    name=str(item.get("name", "Звук")),
                    artist=str(item.get("artist", "")),
                    file_path=file_path,
                    hotkey=str(item.get("hotkey", "")),
                    stop_hotkey=str(item.get("stop_hotkey", "")),
                    volume=float(item.get("volume", 1.0)),
                    color=str(item.get("color", PAD_COLORS[0])),
                    favorite=bool(item.get("favorite", False)),
                    cover_path=cover_path,
                    cover_url=str(item.get("cover_url", "")),
                    playlists=[str(x) for x in pad_pls] if isinstance(pad_pls, list) else [],
                )
                self._pads.append(pad)
                if pad.hotkey:
                    ok, _ = self._hotkeys.register(f"play:{pad.id}", pad.hotkey)
                    if not ok:
                        pad.hotkey = ""
                if pad.stop_hotkey:
                    ok, _ = self._hotkeys.register(f"stop:{pad.id}", pad.stop_hotkey)
                    if not ok:
                        pad.stop_hotkey = ""
            except Exception:
                continue

    def closeEvent(self, event: QEvent) -> None:
        self._poll_timer.stop()
        self._home_page.shutdown()
        self._wave_page.shutdown()
        self._search_page.shutdown()
        self._karaoke_page.shutdown()
        if self._import_worker and self._import_worker.isRunning():
            self._import_worker.requestInterruption()
            self._import_worker.terminate()
        for w in list(self._cover_workers):
            if w.isRunning():
                w.requestInterruption()
                w.terminate()
        self._overlay.hide()
        self._overlay.close()
        if self._tray:
            self._tray.hide()
        self._save_config()
        self._hotkeys.unregister_all()
        self._discord_rpc.shutdown()
        self._audio.shutdown()
        super().closeEvent(event)


def _run_finish_update(target_exe: str) -> int:
    import subprocess as _sp

    src_exe = str(Path(sys.executable).resolve())
    dst = Path(target_exe).resolve()
    clean_env = {
        k: v
        for k, v in os.environ.items()
        if k.upper() not in {
            "_MEIPASS2",
            "_PYI_ARCHIVE_FILE",
            "_PYI_PARENT_PROCESS_LEVEL",
            "_PYI_APPLICATION_HOME_DIR",
            "TCL_LIBRARY",
            "TK_LIBRARY",
            "QT_PLUGIN_PATH",
            "QT_QPA_PLATFORM_PLUGIN_PATH",
        }
    }
    if "PATH" in clean_env:
        clean_env["PATH"] = os.pathsep.join(
            p for p in clean_env["PATH"].split(os.pathsep) if "_MEI" not in p.upper()
        )
    for _ in range(45):
        time.sleep(0.35)
        try:
            shutil.copy2(src_exe, str(dst))
            break
        except Exception:
            continue
    time.sleep(0.25)
    try:
        _sp.Popen([str(dst), "--cleanup-update", src_exe], env=clean_env, cwd=str(dst.parent))
    except Exception:
        pass
    return 0


def main() -> int:
    if len(sys.argv) >= 3 and sys.argv[1] == "--finish-update":
        return _run_finish_update(sys.argv[2])
    if len(sys.argv) >= 3 and sys.argv[1] == "--cleanup-update":
        old_tmp = sys.argv[2]
        def _rm_later():
            for _ in range(10):
                time.sleep(0.6)
                try:
                    Path(old_tmp).unlink(missing_ok=True)
                    break
                except Exception:
                    pass
        threading.Thread(target=_rm_later, daemon=True).start()
    app = QApplication(sys.argv)
    app.setStyleSheet(build_stylesheet(ACTIVE_THEME))
    window = SoundboardWindow(app)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
