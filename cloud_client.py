from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_VPS_URL = "https://music.satanicvpn.xyz"
APP_VERSION = "1.42a"


class CloudClient:
    """Клиент для Sunclo Cloud API на VPS (авторизация, синхронизация профиля/плейлистов, кэш чартов и фото)."""

    def __init__(self, base_url: str = DEFAULT_VPS_URL, token: str = "", username: str = "") -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.username = username

    @property
    def is_logged_in(self) -> bool:
        return bool(self.token and self.username)

    def _request(
        self,
        method: str,
        path: str,
        body: Optional[dict] = None,
        timeout: float = 8.0,
    ) -> Tuple[bool, Any]:
        url = f"{self.base_url}{path}"
        headers = {"User-Agent": "SuncloDesktop/1.0"}
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="ignore")
                return True, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            try:
                err_body = json.loads(exc.read().decode("utf-8", errors="ignore"))
                msg = str(err_body.get("detail") or exc.reason)
            except Exception:
                msg = f"HTTP {exc.code}"
            return False, msg
        except Exception as exc:
            return False, str(exc)

    def send_email_code(self, email: str, purpose: str = "register") -> Tuple[bool, Any]:
        return self._request(
            "POST",
            "/api/auth/send-code",
            {"email": email.strip(), "purpose": purpose},
            timeout=12.0,
        )

    def register(
        self,
        username: str,
        password: str,
        nickname: str = "",
        email: str = "",
        code: str = "",
    ) -> Tuple[bool, Any]:
        payload: Dict[str, Any] = {
            "username": username,
            "password": password,
            "nickname": nickname or username,
        }
        if email.strip():
            payload["email"] = email.strip()
            payload["code"] = code.strip()
        ok, res = self._request("POST", "/api/auth/register", payload)
        if ok and isinstance(res, dict):
            self.token = str(res.get("token") or "")
            self.username = str(res.get("username") or username)
        return ok, res

    def login(self, username: str, password: str) -> Tuple[bool, Any]:
        ok, res = self._request("POST", "/api/auth/login", {"username": username, "password": password})
        if ok and isinstance(res, dict):
            self.token = str(res.get("token") or "")
            self.username = str(res.get("username") or username)
        return ok, res

    def logout(self) -> None:
        self.token = ""
        self.username = ""

    def pull_sync(self) -> Tuple[bool, Any]:
        if not self.is_logged_in:
            return False, "Не выполнен вход"
        return self._request("GET", "/api/sync")

    def push_sync(self, payload: Dict[str, Any]) -> Tuple[bool, Any]:
        if not self.is_logged_in:
            return False, "Не выполнен вход"
        return self._request("PUT", "/api/sync", {"payload": payload})

    def get_chart(self, chart_id: str, timeout: float = 6.0) -> List[dict]:
        encoded = urllib.parse.quote(chart_id, safe="")
        ok, res = self._request("GET", f"/api/charts/{encoded}", timeout=timeout)
        if ok and isinstance(res, dict):
            tracks = res.get("tracks")
            if isinstance(tracks, list) and tracks:
                return tracks
        return []

    def get_artist_photo(self, name: str, timeout: float = 5.0) -> str:
        qs = urllib.parse.urlencode({"name": name})
        ok, res = self._request("GET", f"/api/artist_photo?{qs}", timeout=timeout)
        if ok and isinstance(res, dict):
            return str(res.get("photo_url") or "")
        return ""

    def check_version(self, timeout: float = 6.0) -> Tuple[bool, Any]:
        """Возвращает (ok, meta_dict) с актуальной версией с VPS."""
        return self._request("GET", "/api/version", timeout=timeout)

    def download_latest_exe(self, dest_path: str, progress_cb=None, timeout: float = 120.0) -> Tuple[bool, str]:
        """Скачивает свежий бинарник с VPS (Windows .exe или Linux binary) с коллбэком прогресса."""
        import sys as _sys
        endpoint = "/api/download/latest" if _sys.platform == "win32" else "/api/download/linux"
        url = f"{self.base_url}{endpoint}"
        req = urllib.request.Request(url, headers={"User-Agent": f"SuncloDesktop/{APP_VERSION}"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                total = int(resp.headers.get("Content-Length") or 0)
                downloaded = 0
                with open(dest_path, "wb") as f:
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        f.write(chunk)
                        downloaded += len(chunk)
                        if progress_cb:
                            progress_cb(downloaded, total)
            return True, dest_path
        except Exception as exc:
            return False, str(exc)

    def download_full_audio(
        self,
        dest_path: str,
        query: str = "",
        title: str = "",
        artist: str = "",
        timeout: float = 45.0,
    ) -> Optional[str]:
        """Быстро скачивает полную MP3-версию трека через VPS (работает без VPN и с серверным кэшем)."""
        qs = urllib.parse.urlencode({"q": query, "title": title, "artist": artist})
        url = f"{self.base_url}/api/audio/stream?{qs}"
        req = urllib.request.Request(url, headers={"User-Agent": f"SuncloDesktop/{APP_VERSION}"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if resp.status != 200:
                    return None
                data_len = 0
                tmp = dest_path + ".part"
                with open(tmp, "wb") as f:
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        f.write(chunk)
                        data_len += len(chunk)
                if data_len < 100_000:
                    try:
                        import os as _os
                        _os.remove(tmp)
                    except OSError:
                        pass
                    return None
                import os as _os
                _os.replace(tmp, dest_path)
                return dest_path
        except Exception:
            return None

    def import_playlist(self, url: str, timeout: float = 30.0) -> Tuple[bool, Any]:
        """Парсит публичный плейлист (Spotify, YouTube, SoundCloud, Яндекс Музыка, VK) через VPS."""
        return self._request("POST", "/api/playlist/import", {"url": url.strip()}, timeout=timeout)

    @staticmethod
    def _current_context() -> Tuple[str, bool]:
        from datetime import datetime
        now = datetime.now()
        h = now.hour
        tb = "morning" if 6 <= h < 12 else ("day" if 12 <= h < 18 else ("evening" if 18 <= h < 24 else "night"))
        return tb, (now.weekday() >= 5)

    def send_event(
        self,
        event_type: str,
        title: str = "",
        artist: str = "",
        played_sec: float = 0.0,
        duration_sec: float = 0.0,
    ) -> None:
        """Отправляет поведенческий сигнал (complete/skip_early/like/dislike/subscribe/search) на VPS."""
        if not self.is_logged_in:
            return
        tb, is_wknd = self._current_context()
        self._request(
            "POST",
            "/api/events",
            {
                "event_type": event_type,
                "title": title,
                "artist": artist,
                "played_sec": round(float(played_sec), 1),
                "duration_sec": round(float(duration_sec), 1),
                "time_bucket": tb,
                "is_weekend": is_wknd,
            },
            timeout=5.0,
        )

    def block_item(self, block_type: str, value: str) -> Tuple[bool, Any]:
        """Добавляет трек или артиста в чёрный список рекомендаций."""
        if not self.is_logged_in:
            return False, "Не выполнен вход"
        return self._request("POST", "/api/blocks", {"block_type": block_type, "value": value}, timeout=5.0)

    def get_recommendations(self, timeout: float = 15.0) -> Tuple[List[dict], str]:
        """Загружает персональную «Мою Волну» с VPS с учётом вкусов, времени суток и похожих пользователей."""
        if not self.is_logged_in:
            return [], ""
        tb, _ = self._current_context()
        ok, res = self._request("GET", f"/api/recommendations?time_bucket={tb}", timeout=timeout)
        if ok and isinstance(res, dict):
            return list(res.get("tracks") or []), str(res.get("subtitle") or "")
        return [], ""

    # --- Друзья и Общие плейлисты ---

    def get_friends(self, timeout: float = 8.0) -> Tuple[bool, Any]:
        if not self.is_logged_in:
            return False, "Не выполнен вход"
        return self._request("GET", "/api/friends", timeout=timeout)

    def send_friend_request(self, username: str) -> Tuple[bool, Any]:
        if not self.is_logged_in:
            return False, "Не выполнен вход"
        return self._request("POST", "/api/friends/request", {"username": username.strip()})

    def respond_friend_request(self, requester_id: int, accept: bool = True) -> Tuple[bool, Any]:
        if not self.is_logged_in:
            return False, "Не выполнен вход"
        return self._request("POST", "/api/friends/respond", {"requester_id": requester_id, "accept": accept})

    def remove_friend(self, friend_id: int) -> Tuple[bool, Any]:
        if not self.is_logged_in:
            return False, "Не выполнен вход"
        return self._request("DELETE", f"/api/friends/{friend_id}")

    def get_shared_playlists(self, timeout: float = 8.0) -> Tuple[bool, Any]:
        if not self.is_logged_in:
            return False, "Не выполнен вход"
        return self._request("GET", "/api/shared-playlists", timeout=timeout)

    def create_shared_playlist(
        self,
        name: str,
        friend_ids: Optional[List[int]] = None,
        initial_tracks: Optional[List[dict]] = None,
    ) -> Tuple[bool, Any]:
        if not self.is_logged_in:
            return False, "Не выполнен вход"
        return self._request(
            "POST",
            "/api/shared-playlists",
            {
                "name": name.strip(),
                "friend_ids": list(friend_ids or []),
                "initial_tracks": list(initial_tracks or []),
            },
            timeout=15.0,
        )

    def get_shared_playlist(self, pid: str, timeout: float = 8.0) -> Tuple[bool, Any]:
        if not self.is_logged_in:
            return False, "Не выполнен вход"
        return self._request("GET", f"/api/shared-playlists/{pid}", timeout=timeout)

    def add_shared_playlist_member(self, pid: str, friend_id: int) -> Tuple[bool, Any]:
        if not self.is_logged_in:
            return False, "Не выполнен вход"
        return self._request("POST", f"/api/shared-playlists/{pid}/members", {"friend_id": friend_id})

    def remove_shared_playlist_member(self, pid: str, member_id: int) -> Tuple[bool, Any]:
        if not self.is_logged_in:
            return False, "Не выполнен вход"
        return self._request("DELETE", f"/api/shared-playlists/{pid}/members/{member_id}")

    def add_shared_playlist_track(
        self,
        pid: str,
        title: str,
        artist: str = "",
        cover_url: str = "",
        duration: str = "",
        search_query: str = "",
    ) -> Tuple[bool, Any]:
        if not self.is_logged_in:
            return False, "Не выполнен вход"
        return self._request(
            "POST",
            f"/api/shared-playlists/{pid}/tracks",
            {
                "title": title,
                "artist": artist,
                "cover_url": cover_url,
                "duration": duration,
                "search_query": search_query,
            },
        )

    def delete_shared_playlist_track(self, pid: str, track_id: str) -> Tuple[bool, Any]:
        if not self.is_logged_in:
            return False, "Не выполнен вход"
        return self._request("DELETE", f"/api/shared-playlists/{pid}/tracks/{track_id}")

    def delete_shared_playlist(self, pid: str) -> Tuple[bool, Any]:
        if not self.is_logged_in:
            return False, "Не выполнен вход"
        return self._request("DELETE", f"/api/shared-playlists/{pid}")

    def get_home_artists(self, timeout: float = 5.0) -> List[dict]:
        ok, res = self._request("GET", "/api/home/artists", timeout=timeout)
        if ok and isinstance(res, dict):
            return list(res.get("artists") or [])
        return []

    def get_announcements(self, timeout: float = 5.0) -> List[dict]:
        ok, res = self._request("GET", "/api/announcements", timeout=timeout)
        if ok and isinstance(res, dict):
            return list(res.get("announcements") or [])
        return []

    def get_lyrics(self, title: str, artist: str = "", timeout: float = 8.0) -> Dict[str, Any]:
        q = urllib.parse.urlencode({"title": title or "", "artist": artist or ""})
        ok, res = self._request("GET", f"/api/lyrics?{q}", timeout=timeout)
        if ok and isinstance(res, dict):
            return res
        return {"found": False, "plain": "", "synced": ""}

    def upload_avatar(self, file_path: str, timeout: float = 12.0) -> Tuple[bool, Any]:
        if not self.is_logged_in:
            return False, "Не выполнен вход"
        import base64 as _b64
        from pathlib import Path as _P
        p = _P(file_path)
        if not p.is_file():
            return False, "Файл не найден"
        data = p.read_bytes()
        if len(data) > 2_400_000:
            return False, "Файл слишком большой (>2.4 МБ)"
        b64 = _b64.b64encode(data).decode("ascii")
        return self._request("POST", "/api/account/avatar", {"data_url": b64}, timeout=timeout)
