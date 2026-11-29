from __future__ import annotations

import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional


class ProfileStatsStore:
    """Хранилище профиля, истории прослушивания, уведомлений и статистики минут."""

    def __init__(self) -> None:
        self.nickname: str = "Пользователь"
        self.avatar_path: str = ""
        self.subscribed_artists: List[str] = []
        self.history: List[Dict[str, Any]] = []
        self.notifications: List[Dict[str, Any]] = []
        self.daily_seconds: Dict[str, float] = {}
        self.monthly_tracks: Dict[str, Dict[str, Dict[str, Any]]] = {}
        self.monthly_artists: Dict[str, Dict[str, Dict[str, Any]]] = {}
        self.all_tracks: Dict[str, Dict[str, Any]] = {}
        self.all_artists: Dict[str, Dict[str, Any]] = {}

    @staticmethod
    def _today_key() -> str:
        return datetime.now().strftime("%Y-%m-%d")

    @staticmethod
    def _month_key() -> str:
        return datetime.now().strftime("%Y-%m")

    @staticmethod
    def _track_key(title: str, artist: str) -> str:
        return f"{artist.strip().lower()}::{title.strip().lower()}"

    def record_play(
        self,
        title: str,
        artist: str = "",
        cover_path: str = "",
        cover_url: str = "",
        file_path: str = "",
        pad_id: str = "",
    ) -> None:
        title = (title or "").strip()
        artist = (artist or "").strip()
        if not title:
            return
        now = time.time()
        # Не дублируем подряд ту же песню в течение 15 секунд
        if self.history:
            last = self.history[0]
            if (
                last.get("title") == title
                and last.get("artist") == artist
                and (now - float(last.get("ts", 0))) < 15.0
            ):
                if cover_path and not last.get("cover_path"):
                    last["cover_path"] = cover_path
                return

        entry = {
            "ts": now,
            "title": title,
            "artist": artist,
            "cover_path": cover_path,
            "cover_url": cover_url,
            "file_path": file_path,
            "pad_id": pad_id,
        }
        self.history.insert(0, entry)
        if len(self.history) > 300:
            self.history = self.history[:300]

        mk = self._month_key()
        tk = self._track_key(title, artist)

        for bucket in (self.monthly_tracks.setdefault(mk, {}), self.all_tracks):
            rec = bucket.get(tk)
            if rec is None:
                bucket[tk] = {
                    "title": title,
                    "artist": artist,
                    "cover_path": cover_path,
                    "cover_url": cover_url,
                    "file_path": file_path,
                    "pad_id": pad_id,
                    "count": 1,
                    "seconds": 0.0,
                }
            else:
                rec["count"] = int(rec.get("count", 0)) + 1
                if cover_path:
                    rec["cover_path"] = cover_path
                if cover_url:
                    rec["cover_url"] = cover_url
                if file_path:
                    rec["file_path"] = file_path

        if artist:
            primary_artist = artist.split(",")[0].strip()
            ak = primary_artist.lower()
            for bucket in (self.monthly_artists.setdefault(mk, {}), self.all_artists):
                rec = bucket.get(ak)
                if rec is None:
                    bucket[ak] = {
                        "name": primary_artist,
                        "cover_path": cover_path,
                        "cover_url": cover_url,
                        "count": 1,
                        "seconds": 0.0,
                    }
                else:
                    rec["count"] = int(rec.get("count", 0)) + 1
                    if cover_path and not rec.get("cover_path"):
                        rec["cover_path"] = cover_path
                    if cover_url and not rec.get("cover_url"):
                        rec["cover_url"] = cover_url

    def add_listen_seconds(
        self,
        dt: float,
        title: str,
        artist: str = "",
        cover_path: str = "",
        cover_url: str = "",
    ) -> None:
        if dt <= 0 or dt > 5.0:
            return
        dk = self._today_key()
        self.daily_seconds[dk] = float(self.daily_seconds.get(dk, 0.0)) + dt

        mk = self._month_key()
        if title:
            tk = self._track_key(title, artist)
            for bucket in (self.monthly_tracks.setdefault(mk, {}), self.all_tracks):
                rec = bucket.get(tk)
                if rec is not None:
                    rec["seconds"] = float(rec.get("seconds", 0.0)) + dt
                    if cover_path and not rec.get("cover_path"):
                        rec["cover_path"] = cover_path

        if artist:
            primary_artist = artist.split(",")[0].strip()
            ak = primary_artist.lower()
            for bucket in (self.monthly_artists.setdefault(mk, {}), self.all_artists):
                rec = bucket.get(ak)
                if rec is not None:
                    rec["seconds"] = float(rec.get("seconds", 0.0)) + dt
                    if cover_path and not rec.get("cover_path"):
                        rec["cover_path"] = cover_path

    def add_notification(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        self.notifications.insert(0, {"ts": time.time(), "text": text})
        if len(self.notifications) > 60:
            self.notifications = self.notifications[:60]

    def minutes_for_period(self, days: int) -> int:
        now = datetime.now().date()
        total_sec = 0.0
        for i in range(days):
            d_str = (now - timedelta(days=i)).strftime("%Y-%m-%d")
            total_sec += float(self.daily_seconds.get(d_str, 0.0))
        return int(round(total_sec / 60.0))

    def favorite_track(self) -> Optional[Dict[str, Any]]:
        if not self.all_tracks:
            return None
        return max(
            self.all_tracks.values(),
            key=lambda r: (float(r.get("seconds", 0.0)), int(r.get("count", 0))),
        )

    def favorite_artist(self) -> Optional[Dict[str, Any]]:
        if not self.all_artists:
            return None
        return max(
            self.all_artists.values(),
            key=lambda r: (float(r.get("seconds", 0.0)), int(r.get("count", 0))),
        )

    def top_artists_this_month(self, limit: int = 7) -> List[Dict[str, Any]]:
        mk = self._month_key()
        source = self.monthly_artists.get(mk) or self.all_artists
        items = sorted(
            source.values(),
            key=lambda r: (float(r.get("seconds", 0.0)), int(r.get("count", 0))),
            reverse=True,
        )
        return items[:limit]

    def top_tracks_this_month(self, limit: int = 5) -> List[Dict[str, Any]]:
        mk = self._month_key()
        source = self.monthly_tracks.get(mk) or self.all_tracks
        items = sorted(
            source.values(),
            key=lambda r: (float(r.get("seconds", 0.0)), int(r.get("count", 0))),
            reverse=True,
        )
        return items[:limit]

    def is_subscribed(self, artist: str) -> bool:
        a = artist.strip().lower()
        return any(x.lower() == a for x in self.subscribed_artists)

    def toggle_subscribe(self, artist: str) -> bool:
        artist = artist.strip()
        if not artist:
            return False
        low = artist.lower()
        for i, existing in enumerate(self.subscribed_artists):
            if existing.lower() == low:
                self.subscribed_artists.pop(i)
                return False
        self.subscribed_artists.append(artist)
        return True

    def to_dict(self) -> Dict[str, Any]:
        # Оставляем статистику за последние 400 дней
        cutoff = (datetime.now().date() - timedelta(days=400)).strftime("%Y-%m-%d")
        pruned_daily = {k: round(float(v), 2) for k, v in self.daily_seconds.items() if k >= cutoff}
        return {
            "nickname": self.nickname,
            "avatar_path": self.avatar_path,
            "subscribed_artists": list(self.subscribed_artists),
            "history": self.history[:200],
            "notifications": self.notifications[:40],
            "daily_seconds": pruned_daily,
            "monthly_tracks": self.monthly_tracks,
            "monthly_artists": self.monthly_artists,
            "all_tracks": self.all_tracks,
            "all_artists": self.all_artists,
        }

    def load_dict(self, data: Any) -> None:
        if not isinstance(data, dict):
            return
        self.nickname = str(data.get("nickname") or "Пользователь").strip() or "Пользователь"
        self.avatar_path = str(data.get("avatar_path") or "")
        subs = data.get("subscribed_artists")
        if isinstance(subs, list):
            self.subscribed_artists = [str(x).strip() for x in subs if str(x).strip()]
        hist = data.get("history")
        if isinstance(hist, list):
            self.history = [x for x in hist if isinstance(x, dict)][:200]
        notifs = data.get("notifications")
        if isinstance(notifs, list):
            self.notifications = [x for x in notifs if isinstance(x, dict)][:40]
        ds = data.get("daily_seconds")
        if isinstance(ds, dict):
            self.daily_seconds = {str(k): float(v) for k, v in ds.items()}
        mt = data.get("monthly_tracks")
        if isinstance(mt, dict):
            self.monthly_tracks = mt
        ma = data.get("monthly_artists")
        if isinstance(ma, dict):
            self.monthly_artists = ma
        at = data.get("all_tracks")
        if isinstance(at, dict):
            self.all_tracks = at
        aa = data.get("all_artists")
        if isinstance(aa, dict):
            self.all_artists = aa
