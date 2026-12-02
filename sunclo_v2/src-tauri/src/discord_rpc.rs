use serde_json::json;
use std::io::{Read, Write};
use std::sync::Mutex;
use std::time::{SystemTime, UNIX_EPOCH};

const DISCORD_CLIENT_ID: &str = "1576169443392888882";
const TELEGRAM_URL: &str = "https://t.me/sunclo_music";

struct RpcState {
    enabled: bool,
    connected: bool,
    status: String,
    #[cfg(target_os = "windows")]
    pipe: Option<std::fs::File>,
}

pub struct DiscordRpc {
    state: Mutex<RpcState>,
}

impl DiscordRpc {
    pub fn new() -> Self {
        Self {
            state: Mutex::new(RpcState {
                enabled: true,
                connected: false,
                status: "Ожидание Discord".to_string(),
                #[cfg(target_os = "windows")]
                pipe: None,
            }),
        }
    }

    pub fn set_enabled(&self, enabled: bool) -> String {
        let mut st = self.state.lock().unwrap();
        st.enabled = enabled;
        if !enabled {
            #[cfg(target_os = "windows")]
            {
                st.pipe = None;
            }
            st.connected = false;
            st.status = "Отключён".to_string();
        } else {
            st.status = "Подключение к Discord...".to_string();
        }
        st.status.clone()
    }

    pub fn status(&self) -> String {
        self.state.lock().unwrap().status.clone()
    }

    #[cfg(target_os = "windows")]
    fn send_frame(pipe: &mut std::fs::File, opcode: u32, payload: &str) -> std::io::Result<()> {
        let bytes = payload.as_bytes();
        let mut header = [0u8; 8];
        header[0..4].copy_from_slice(&opcode.to_le_bytes());
        header[4..8].copy_from_slice(&(bytes.len() as u32).to_le_bytes());
        pipe.write_all(&header)?;
        pipe.write_all(bytes)?;
        pipe.flush()?;
        Ok(())
    }

    #[cfg(target_os = "windows")]
    fn read_frame(pipe: &mut std::fs::File) -> std::io::Result<String> {
        let mut header = [0u8; 8];
        pipe.read_exact(&mut header)?;
        let len = u32::from_le_bytes([header[4], header[5], header[6], header[7]]) as usize;
        if len > 65536 {
            return Ok(String::new());
        }
        let mut buf = vec![0u8; len];
        pipe.read_exact(&mut buf)?;
        Ok(String::from_utf8_lossy(&buf).to_string())
    }

    #[cfg(target_os = "windows")]
    fn ensure_connected(st: &mut RpcState) -> bool {
        if st.connected && st.pipe.is_some() {
            return true;
        }
        for i in 0..10 {
            let path = format!(r"\\.\pipe\discord-ipc-{}", i);
            if let Ok(mut f) = std::fs::OpenOptions::new().read(true).write(true).open(&path) {
                let hs = json!({ "v": 1, "client_id": DISCORD_CLIENT_ID }).to_string();
                if Self::send_frame(&mut f, 0, &hs).is_ok() && Self::read_frame(&mut f).is_ok() {
                    st.pipe = Some(f);
                    st.connected = true;
                    st.status = "Подключён к Discord".to_string();
                    return true;
                }
            }
        }
        st.connected = false;
        st.pipe = None;
        st.status = "Discord не запущен".to_string();
        false
    }

    pub fn update_activity(
        &self,
        title: String,
        artist: String,
        pos_sec: f64,
        dur_sec: f64,
        playing: bool,
        cover_url: String,
    ) -> String {
        let mut st = self.state.lock().unwrap();
        if !st.enabled {
            return st.status.clone();
        }
        #[cfg(target_os = "windows")]
        {
            if !Self::ensure_connected(&mut st) {
                return st.status.clone();
            }
            let now_ms = SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .map(|d| d.as_millis() as i64)
                .unwrap_or(0);
            let mut clean_title = title.trim().to_string();
            let clean_artist = artist.trim().to_string();
            if !clean_artist.is_empty()
                && clean_title
                    .to_lowercase()
                    .starts_with(&clean_artist.to_lowercase())
            {
                let rest = clean_title[clean_artist.len()..]
                    .trim_start_matches(|c: char| " -—–:".contains(c))
                    .to_string();
                if !rest.is_empty() {
                    clean_title = rest;
                }
            }
            if clean_title.is_empty() {
                clean_title = "Sunclo".to_string();
            }
            let mut activity = json!({
                "type": 2,
                "details": clean_title,
                "state": if clean_artist.is_empty() { "Sunclo Music".to_string() } else { clean_artist },
                "assets": {
                    "large_image": if cover_url.starts_with("http") { cover_url } else { "music".to_string() },
                    "large_text": "Sunclo 2.0"
                },
                "buttons": [
                    { "label": "Слушать в Sunclo", "url": TELEGRAM_URL }
                ]
            });
            if playing && dur_sec > 5.0 {
                let start_ms = now_ms - (pos_sec * 1000.0) as i64;
                let end_ms = start_ms + (dur_sec * 1000.0) as i64;
                activity["timestamps"] = json!({ "start": start_ms, "end": end_ms });
            }
            let pid = std::process::id();
            let cmd = json!({
                "cmd": "SET_ACTIVITY",
                "args": { "pid": pid, "activity": activity },
                "nonce": format!("sunclo-{}", now_ms)
            })
            .to_string();

            if let Some(ref mut pipe) = st.pipe {
                if Self::send_frame(pipe, 1, &cmd).is_ok() {
                    let _ = Self::read_frame(pipe);
                    st.status = "Активен в Discord".to_string();
                } else {
                    st.pipe = None;
                    st.connected = false;
                    st.status = "Переподключение...".to_string();
                }
            }
            return st.status.clone();
        }
        #[cfg(not(target_os = "windows"))]
        {
            let _ = (title, artist, pos_sec, dur_sec, playing, cover_url);
            st.status.clone()
        }
    }

    pub fn clear_activity(&self) {
        let mut st = self.state.lock().unwrap();
        #[cfg(target_os = "windows")]
        if let Some(ref mut pipe) = st.pipe {
            let pid = std::process::id();
            let cmd = json!({
                "cmd": "SET_ACTIVITY",
                "args": { "pid": pid, "activity": null },
                "nonce": "sunclo-clear"
            })
            .to_string();
            let _ = Self::send_frame(pipe, 1, &cmd);
        }
    }
}
