use serde::{Deserialize, Serialize};
use std::fs;
use std::path::PathBuf;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SavedPad {
    pub id: String,
    pub name: String,
    pub ext: String,
    pub mime: String,
    pub hotkey: String,
}

fn soundpad_dir() -> PathBuf {
    let base = std::env::var("LOCALAPPDATA")
        .or_else(|_| std::env::var("HOME"))
        .unwrap_or_else(|_| ".".to_string());
    let dir = PathBuf::from(base).join("Sunclo").join("soundpad");
    let _ = fs::create_dir_all(&dir);
    dir
}

fn meta_path() -> PathBuf {
    soundpad_dir().join("pads.json")
}

fn load_meta() -> Vec<SavedPad> {
    let p = meta_path();
    let Ok(txt) = fs::read_to_string(p) else {
        return Vec::new();
    };
    serde_json::from_str(&txt).unwrap_or_default()
}

fn save_meta(list: &[SavedPad]) {
    if let Ok(txt) = serde_json::to_string_pretty(list) {
        let _ = fs::write(meta_path(), txt);
    }
}

fn b64_decode(input: &str) -> Vec<u8> {
    let mut out = Vec::with_capacity(input.len() * 3 / 4);
    let mut buf: u32 = 0;
    let mut bits: u8 = 0;
    for b in input.bytes() {
        let val = match b {
            b'A'..=b'Z' => b - b'A',
            b'a'..=b'z' => b - b'a' + 26,
            b'0'..=b'9' => b - b'0' + 52,
            b'+' => 62,
            b'/' => 63,
            b'=' => break,
            _ => continue,
        };
        buf = (buf << 6) | (val as u32);
        bits += 6;
        if bits >= 8 {
            bits -= 8;
            out.push(((buf >> bits) & 0xFF) as u8);
        }
    }
    out
}

fn b64_encode(bytes: &[u8]) -> String {
    const TBL: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity((bytes.len() + 2) / 3 * 4);
    for chunk in bytes.chunks(3) {
        let b0 = chunk[0] as u32;
        let b1 = if chunk.len() > 1 { chunk[1] as u32 } else { 0 };
        let b2 = if chunk.len() > 2 { chunk[2] as u32 } else { 0 };
        let n = (b0 << 16) | (b1 << 8) | b2;
        out.push(TBL[((n >> 18) & 63) as usize] as char);
        out.push(TBL[((n >> 12) & 63) as usize] as char);
        out.push(if chunk.len() > 1 { TBL[((n >> 6) & 63) as usize] as char } else { '=' });
        out.push(if chunk.len() > 2 { TBL[(n & 63) as usize] as char } else { '=' });
    }
    out
}

fn sanitize_id(id: &str) -> String {
    id.chars()
        .filter(|c| c.is_ascii_alphanumeric() || *c == '_' || *c == '-')
        .collect()
}

pub fn list_pads() -> Vec<SavedPad> {
    let dir = soundpad_dir();
    load_meta()
        .into_iter()
        .filter(|p| {
            let sid = sanitize_id(&p.id);
            let ext = sanitize_id(&p.ext);
            dir.join(format!("{}.{}", sid, ext)).exists()
        })
        .collect()
}

pub fn save_pad(id: String, name: String, ext: String, mime: String, data_b64: String) -> Result<(), String> {
    let sid = sanitize_id(&id);
    let sext = sanitize_id(&ext);
    if sid.is_empty() || sext.is_empty() {
        return Err("Invalid pad id or extension".into());
    }
    let bytes = b64_decode(&data_b64);
    if bytes.is_empty() {
        return Err("Empty audio data".into());
    }
    let file_path = soundpad_dir().join(format!("{}.{}", sid, sext));
    fs::write(&file_path, bytes).map_err(|e| e.to_string())?;
    let mut list = load_meta();
    list.retain(|p| p.id != sid);
    list.push(SavedPad {
        id: sid,
        name,
        ext: sext,
        mime,
        hotkey: String::new(),
    });
    save_meta(&list);
    Ok(())
}

pub fn read_pad_data_url(id: &str) -> Result<String, String> {
    let sid = sanitize_id(id);
    let list = load_meta();
    let pad = list
        .into_iter()
        .find(|p| p.id == sid)
        .ok_or_else(|| "Pad not found".to_string())?;
    let file_path = soundpad_dir().join(format!("{}.{}", sid, sanitize_id(&pad.ext)));
    let bytes = fs::read(file_path).map_err(|e| e.to_string())?;
    let mime = if pad.mime.is_empty() { "audio/mpeg" } else { &pad.mime };
    Ok(format!("data:{};base64,{}", mime, b64_encode(&bytes)))
}

pub fn update_pad_hotkey(id: &str, hotkey: String) {
    let sid = sanitize_id(id);
    let mut list = load_meta();
    for p in &mut list {
        if p.id == sid {
            p.hotkey = hotkey.clone();
        }
    }
    save_meta(&list);
}

pub fn delete_pad(id: &str) {
    let sid = sanitize_id(id);
    let mut list = load_meta();
    if let Some(pad) = list.iter().find(|p| p.id == sid) {
        let _ = fs::remove_file(soundpad_dir().join(format!("{}.{}", sid, sanitize_id(&pad.ext))));
    }
    list.retain(|p| p.id != sid);
    save_meta(&list);
}
