use std::collections::HashMap;
use std::sync::mpsc::{self, Sender};
use std::sync::Mutex;
use std::thread;
use tauri::{AppHandle, Emitter};

pub struct GlobalHotkeys {
    tx: Mutex<Option<Sender<HashMap<String, String>>>>,
}

impl GlobalHotkeys {
    pub fn new(app: AppHandle) -> Self {
        #[cfg(target_os = "windows")]
        {
            let (tx, rx) = mpsc::channel::<HashMap<String, String>>();
            let app_clone = app.clone();
            thread::spawn(move || {
                win_hotkey_loop(app_clone, rx);
            });
            Self {
                tx: Mutex::new(Some(tx)),
            }
        }
        #[cfg(not(target_os = "windows"))]
        {
            let _ = app;
            Self {
                tx: Mutex::new(None),
            }
        }
    }

    pub fn set_binds(&self, binds: HashMap<String, String>) {
        if let Ok(guard) = self.tx.lock() {
            if let Some(tx) = guard.as_ref() {
                let _ = tx.send(binds);
            }
        }
    }
}

#[cfg(target_os = "windows")]
mod win {
    use std::ffi::c_void;

    pub const WM_HOTKEY: u32 = 0x0312;
    pub const PM_REMOVE: u32 = 0x0001;
    pub const MOD_ALT: u32 = 0x0001;
    pub const MOD_CONTROL: u32 = 0x0002;
    pub const MOD_SHIFT: u32 = 0x0004;
    pub const MOD_NOREPEAT: u32 = 0x4000;

    #[repr(C)]
    #[derive(Default, Copy, Clone)]
    pub struct POINT {
        pub x: i32,
        pub y: i32,
    }

    #[repr(C)]
    #[derive(Default, Copy, Clone)]
    pub struct MSG {
        pub hwnd: *mut c_void,
        pub message: u32,
        pub w_param: usize,
        pub l_param: isize,
        pub time: u32,
        pub pt: POINT,
    }

    #[link(name = "user32")]
    extern "system" {
        pub fn RegisterHotKey(hwnd: *mut c_void, id: i32, fs_modifiers: u32, vk: u32) -> i32;
        pub fn UnregisterHotKey(hwnd: *mut c_void, id: i32) -> i32;
        pub fn PeekMessageW(
            lp_msg: *mut MSG,
            hwnd: *mut c_void,
            w_msg_filter_min: u32,
            w_msg_filter_max: u32,
            w_remove_msg: u32,
        ) -> i32;
    }

    pub fn parse_combo(combo: &str) -> Option<(u32, u32)> {
        let mut mods: u32 = MOD_NOREPEAT;
        let mut key_part = "";
        for part in combo.split('+') {
            let p = part.trim();
            match p {
                "Ctrl" | "Control" => mods |= MOD_CONTROL,
                "Alt" => mods |= MOD_ALT,
                "Shift" => mods |= MOD_SHIFT,
                other => key_part = other,
            }
        }
        let vk = match key_part {
            "F1" => 0x70,
            "F2" => 0x71,
            "F3" => 0x72,
            "F4" => 0x73,
            "F5" => 0x74,
            "F6" => 0x75,
            "F7" => 0x76,
            "F8" => 0x77,
            "F9" => 0x78,
            "F10" => 0x79,
            "F11" => 0x7A,
            "F12" => 0x7B,
            "ArrowUp" | "Up" => 0x26,
            "ArrowDown" | "Down" => 0x28,
            "ArrowLeft" | "Left" => 0x25,
            "ArrowRight" | "Right" => 0x27,
            "Space" => 0x20,
            "Numpad0" => 0x60,
            "Numpad1" => 0x61,
            "Numpad2" => 0x62,
            "Numpad3" => 0x63,
            "Numpad4" => 0x64,
            "Numpad5" => 0x65,
            "Numpad6" => 0x66,
            "Numpad7" => 0x67,
            "Numpad8" => 0x68,
            "Numpad9" => 0x69,
            "NumpadMultiply" => 0x6A,
            "NumpadAdd" => 0x6B,
            "NumpadSubtract" => 0x6D,
            "NumpadDivide" => 0x6F,
            s if s.starts_with("Key") && s.len() == 4 => {
                let b = s.as_bytes()[3].to_ascii_uppercase();
                if b.is_ascii_uppercase() { b as u32 } else { return None; }
            }
            s if s.starts_with("Digit") && s.len() == 6 => {
                let b = s.as_bytes()[5];
                if b.is_ascii_digit() { b as u32 } else { return None; }
            }
            s if s.len() == 1 => {
                let b = s.as_bytes()[0].to_ascii_uppercase();
                if b.is_ascii_alphanumeric() { b as u32 } else { return None; }
            }
            _ => return None,
        };
        Some((mods, vk))
    }
}

#[cfg(target_os = "windows")]
fn win_hotkey_loop(app: AppHandle, rx: mpsc::Receiver<HashMap<String, String>>) {
    use std::ptr::null_mut;
    use std::time::Duration;

    let mut id_to_action: HashMap<i32, String> = HashMap::new();
    let mut msg = win::MSG::default();

    loop {
        while let Ok(new_binds) = rx.try_recv() {
            for &id in id_to_action.keys() {
                unsafe {
                    win::UnregisterHotKey(null_mut(), id);
                }
            }
            id_to_action.clear();

            let mut next_id: i32 = 1;
            for (action, combo) in new_binds {
                if combo.trim().is_empty() {
                    continue;
                }
                if let Some((mods, vk)) = win::parse_combo(&combo) {
                    let ok = unsafe { win::RegisterHotKey(null_mut(), next_id, mods, vk) };
                    if ok != 0 {
                        id_to_action.insert(next_id, action);
                        next_id += 1;
                    }
                }
            }
        }

        unsafe {
            while win::PeekMessageW(&mut msg, null_mut(), 0, 0, win::PM_REMOVE) != 0 {
                if msg.message == win::WM_HOTKEY {
                    let id = msg.w_param as i32;
                    if let Some(action) = id_to_action.get(&id) {
                        let _ = app.emit("global-hotkey", action.clone());
                    }
                }
            }
        }
        thread::sleep(Duration::from_millis(25));
    }
}
