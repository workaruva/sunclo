use serde::{Deserialize, Serialize};
use std::fs::{self, File};
use std::io::{BufRead, BufReader, Read, Seek, SeekFrom, Write};
use std::net::{TcpListener, TcpStream};
use std::path::PathBuf;
use std::sync::Mutex;
use std::thread;
use std::time::{SystemTime, UNIX_EPOCH};

const MAX_CACHE_BYTES: u64 = 2 * 1024 * 1024 * 1024; // 2 GB

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CachedTrackMeta {
    pub key: String,
    pub title: String,
    pub artist: String,
    pub cover_url: String,
    pub ext: String,
    pub mime: String,
    pub size: u64,
    pub played_at: u64,
}

#[derive(Debug, Clone, Serialize)]
pub struct CacheInfo {
    pub port: u16,
    pub count: usize,
    pub total_bytes: u64,
    pub tracks: Vec<CachedTrackMeta>,
}

pub struct TrackCache {
    port: u16,
    lock: Mutex<()>,
}

fn cache_dir() -> PathBuf {
    let base = std::env::var("LOCALAPPDATA")
        .or_else(|_| std::env::var("HOME"))
        .unwrap_or_else(|_| ".".to_string());
    let dir = PathBuf::from(base).join("Sunclo").join("track_cache");
    let _ = fs::create_dir_all(&dir);
    dir
}

fn index_path() -> PathBuf {
    cache_dir().join("index.json")
}

fn sanitize(s: &str) -> String {
    s.chars()
        .filter(|c| c.is_ascii_alphanumeric() || *c == '_' || *c == '-')
        .take(48)
        .collect()
}

fn now_sec() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

fn load_index() -> Vec<CachedTrackMeta> {
    let Ok(txt) = fs::read_to_string(index_path()) else {
        return Vec::new();
    };
    let dir = cache_dir();
    let list: Vec<CachedTrackMeta> = serde_json::from_str(&txt).unwrap_or_default();
    list.into_iter()
        .filter(|t| dir.join(format!("{}.{}", sanitize(&t.key), sanitize(&t.ext))).is_file())
        .collect()
}

fn save_index(list: &[CachedTrackMeta]) {
    if let Ok(txt) = serde_json::to_string_pretty(list) {
        let _ = fs::write(index_path(), txt);
    }
}

fn find_file_for_key(key: &str) -> Option<(PathBuf, String)> {
    let sk = sanitize(key);
    let dir = cache_dir();
    for (ext, mime) in [
        ("m4a", "audio/mp4"),
        ("mp3", "audio/mpeg"),
        ("webm", "audio/webm"),
        ("ogg", "audio/ogg"),
    ] {
        let p = dir.join(format!("{}.{}", sk, ext));
        if p.is_file() {
            return Some((p, mime.to_string()));
        }
    }
    None
}

fn handle_client(mut stream: TcpStream) {
    let _ = stream.set_read_timeout(Some(std::time::Duration::from_secs(15)));
    let mut reader = BufReader::new(match stream.try_clone() {
        Ok(s) => s,
        Err(_) => return,
    });

    let mut req_line = String::new();
    if reader.read_line(&mut req_line).unwrap_or(0) == 0 {
        return;
    }
    let parts: Vec<&str> = req_line.trim().split_whitespace().collect();
    if parts.len() < 2 {
        return;
    }
    let method = parts[0];
    let raw_path = parts[1];
    let (path, query) = raw_path.split_once('?').unwrap_or((raw_path, ""));

    let mut content_len: usize = 0;
    let mut range_hdr = String::new();
    loop {
        let mut line = String::new();
        if reader.read_line(&mut line).unwrap_or(0) == 0 {
            break;
        }
        let tr = line.trim();
        if tr.is_empty() {
            break;
        }
        if let Some((k, v)) = tr.split_once(':') {
            let kl = k.trim().to_ascii_lowercase();
            let vl = v.trim();
            if kl == "content-length" {
                content_len = vl.parse().unwrap_or(0);
            } else if kl == "range" {
                range_hdr = vl.to_string();
            }
        }
    }

    if method == "OPTIONS" {
        let _ = stream.write_all(
            b"HTTP/1.1 204 No Content\r\nAccess-Control-Allow-Origin: *\r\nAccess-Control-Allow-Methods: GET, POST, OPTIONS\r\nAccess-Control-Allow-Headers: *\r\nConnection: close\r\n\r\n",
        );
        return;
    }

    if method == "POST" && path == "/save_update" {
        if content_len < 1_000_000 || content_len > 100_000_000 {
            let _ = stream.write_all(b"HTTP/1.1 400 Bad Request\r\nAccess-Control-Allow-Origin: *\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
            return;
        }
        if let Ok(cur_exe) = std::env::current_exe() {
            let dest = cur_exe.with_extension("exe.new");
            if let Ok(mut f) = File::create(&dest) {
                let mut rem = content_len;
                let mut buf = [0u8; 32768];
                let mut ok = true;
                while rem > 0 {
                    let to_read = rem.min(buf.len());
                    match reader.read(&mut buf[..to_read]) {
                        Ok(0) | Err(_) => { ok = false; break; }
                        Ok(n) => {
                            if f.write_all(&buf[..n]).is_err() { ok = false; break; }
                            rem -= n;
                        }
                    }
                }
                drop(f);
                if ok {
                    let _ = stream.write_all(b"HTTP/1.1 200 OK\r\nAccess-Control-Allow-Origin: *\r\nContent-Length: 2\r\nConnection: close\r\n\r\nOK");
                    return;
                }
                let _ = fs::remove_file(&dest);
            }
        }
        let _ = stream.write_all(b"HTTP/1.1 500 Error\r\nAccess-Control-Allow-Origin: *\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
        return;
    }

    if method == "POST" && path.starts_with("/put/") {
        let key = sanitize(&path[5..]);
        let mut ext = "m4a".to_string();
        for pair in query.split('&') {
            if let Some((k, v)) = pair.split_once('=') {
                if k == "ext" {
                    let s = sanitize(v);
                    if !s.is_empty() {
                        ext = s;
                    }
                }
            }
        }
        if key.is_empty() || content_len < 30_000 || content_len > 60_000_000 {
            let _ = stream.write_all(b"HTTP/1.1 400 Bad Request\r\nAccess-Control-Allow-Origin: *\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
            return;
        }
        let dest = cache_dir().join(format!("{}.{}", key, ext));
        let tmp = cache_dir().join(format!("{}.{}.tmp", key, ext));
        if let Ok(mut f) = File::create(&tmp) {
            let mut rem = content_len;
            let mut buf = [0u8; 32768];
            let mut ok = true;
            while rem > 0 {
                let to_read = rem.min(buf.len());
                match reader.read(&mut buf[..to_read]) {
                    Ok(0) | Err(_) => {
                        ok = false;
                        break;
                    }
                    Ok(n) => {
                        if f.write_all(&buf[..n]).is_err() {
                            ok = false;
                            break;
                        }
                        rem -= n;
                    }
                }
            }
            drop(f);
            if ok {
                let _ = fs::rename(&tmp, &dest);
                let _ = stream.write_all(b"HTTP/1.1 200 OK\r\nAccess-Control-Allow-Origin: *\r\nContent-Length: 2\r\nConnection: close\r\n\r\nOK");
                return;
            }
            let _ = fs::remove_file(&tmp);
        }
        let _ = stream.write_all(b"HTTP/1.1 500 Error\r\nAccess-Control-Allow-Origin: *\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
        return;
    }

    if method == "GET" && path.starts_with("/track/") {
        let key = sanitize(&path[7..]);
        let Some((fpath, mime)) = find_file_for_key(&key) else {
            let _ = stream.write_all(b"HTTP/1.1 404 Not Found\r\nAccess-Control-Allow-Origin: *\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
            return;
        };
        let Ok(mut f) = File::open(&fpath) else {
            return;
        };
        let total = f.metadata().map(|m| m.len()).unwrap_or(0);
        if total == 0 {
            return;
        }

        let (start, end, is_partial) = if let Some(spec) = range_hdr.strip_prefix("bytes=") {
            let (a, b) = spec.split_once('-').unwrap_or(("0", ""));
            let s: u64 = a.trim().parse().unwrap_or(0).min(total.saturating_sub(1));
            let e: u64 = if b.trim().is_empty() {
                total - 1
            } else {
                b.trim().parse().unwrap_or(total - 1).min(total - 1)
            };
            (s, e.max(s), true)
        } else {
            (0, total - 1, false)
        };

        let len = end - start + 1;
        let hdr = if is_partial {
            format!(
                "HTTP/1.1 206 Partial Content\r\nContent-Type: {}\r\nContent-Length: {}\r\nContent-Range: bytes {}-{}/{}\r\nAccept-Ranges: bytes\r\nAccess-Control-Allow-Origin: *\r\nConnection: close\r\n\r\n",
                mime, len, start, end, total
            )
        } else {
            format!(
                "HTTP/1.1 200 OK\r\nContent-Type: {}\r\nContent-Length: {}\r\nAccept-Ranges: bytes\r\nAccess-Control-Allow-Origin: *\r\nConnection: close\r\n\r\n",
                mime, len
            )
        };

        if stream.write_all(hdr.as_bytes()).is_err() {
            return;
        }
        let _ = f.seek(SeekFrom::Start(start));
        let mut rem = len;
        let mut buf = [0u8; 32768];
        while rem > 0 {
            let to_read = (rem as usize).min(buf.len());
            match f.read(&mut buf[..to_read]) {
                Ok(0) | Err(_) => break,
                Ok(n) => {
                    if stream.write_all(&buf[..n]).is_err() {
                        break;
                    }
                    rem -= n as u64;
                }
            }
        }
    }
}

impl TrackCache {
    pub fn new() -> Self {
        let _ = cache_dir();
        let listener = TcpListener::bind("127.0.0.1:0").expect("bind local track cache");
        let port = listener.local_addr().map(|a| a.port()).unwrap_or(0);
        thread::spawn(move || {
            for conn in listener.incoming().flatten() {
                thread::spawn(move || handle_client(conn));
            }
        });
        Self {
            port,
            lock: Mutex::new(()),
        }
    }

    pub fn info(&self) -> CacheInfo {
        let _g = self.lock.lock();
        let mut tracks = load_index();
        tracks.sort_by(|a, b| b.played_at.cmp(&a.played_at));
        let total_bytes: u64 = tracks.iter().map(|t| t.size).sum();
        CacheInfo {
            port: self.port,
            count: tracks.len(),
            total_bytes,
            tracks,
        }
    }

    pub fn record_meta(
        &self,
        key: String,
        title: String,
        artist: String,
        cover_url: String,
        ext: String,
        mime: String,
        size: u64,
    ) {
        let _g = self.lock.lock();
        let sk = sanitize(&key);
        let se = sanitize(&ext);
        let mut list = load_index();
        list.retain(|t| t.key != sk);
        list.push(CachedTrackMeta {
            key: sk,
            title,
            artist,
            cover_url,
            ext: se,
            mime,
            size,
            played_at: now_sec(),
        });

        // LRU очистка если превысили 2 ГБ
        let mut total: u64 = list.iter().map(|t| t.size).sum();
        if total > MAX_CACHE_BYTES {
            list.sort_by(|a, b| a.played_at.cmp(&b.played_at));
            let dir = cache_dir();
            while total > (MAX_CACHE_BYTES * 8 / 10) && !list.is_empty() {
                let old = list.remove(0);
                total = total.saturating_sub(old.size);
                let _ = fs::remove_file(dir.join(format!("{}.{}", sanitize(&old.key), sanitize(&old.ext))));
            }
        }
        save_index(&list);
    }

    pub fn clear(&self) {
        let _g = self.lock.lock();
        let dir = cache_dir();
        if let Ok(rd) = fs::read_dir(&dir) {
            for ent in rd.flatten() {
                let _ = fs::remove_file(ent.path());
            }
        }
    }
}
