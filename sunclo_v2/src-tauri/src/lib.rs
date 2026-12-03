mod discord_rpc;
mod hotkeys;
mod soundpad_store;
mod track_cache;

use discord_rpc::DiscordRpc;
use hotkeys::GlobalHotkeys;
use soundpad_store::SavedPad;
use track_cache::{CacheInfo, TrackCache};
use std::collections::HashMap;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Arc;
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{
    AppHandle, Emitter, LogicalSize, Manager, PhysicalPosition, PhysicalSize, Position, Size,
    State, WebviewUrl, WebviewWindowBuilder, WindowEvent,
};

struct CompactState {
    in_compact: AtomicBool,
    last_move_ms: AtomicU64,
    minimize_to_tray: AtomicBool,
}

impl Default for CompactState {
    fn default() -> Self {
        Self {
            in_compact: AtomicBool::new(false),
            last_move_ms: AtomicU64::new(0),
            minimize_to_tray: AtomicBool::new(true),
        }
    }
}

fn now_ms() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0)
}

const SNAP_RATIOS: [f64; 5] = [0.25, 1.0 / 3.0, 0.5, 2.0 / 3.0, 0.75];

#[tauri::command]
fn get_app_version() -> &'static str {
    "2.0.1"
}

#[tauri::command]
fn apply_self_update(app: AppHandle) -> Result<(), String> {
    #[cfg(target_os = "windows")]
    {
        let cur = std::env::current_exe().map_err(|e| e.to_string())?;
        let new_exe = cur.with_extension("exe.new");
        let old_exe = cur.with_extension("exe.old");
        if !new_exe.is_file() {
            return Err("Файл обновления не найден".into());
        }
        // Windows разрешает переименовать запущенный .exe напрямую — без cmd.exe и без скриптов!
        let _ = std::fs::remove_file(&old_exe);
        std::fs::rename(&cur, &old_exe).map_err(|e| e.to_string())?;
        if let Err(e) = std::fs::rename(&new_exe, &cur) {
            let _ = std::fs::rename(&old_exe, &cur);
            return Err(e.to_string());
        }
        let _ = std::process::Command::new(&cur).spawn();
        app.exit(0);
        Ok(())
    }
    #[cfg(not(target_os = "windows"))]
    {
        let _ = app;
        Err("Автообновление поддерживается на Windows".into())
    }
}

#[tauri::command]
fn win_minimize(window: tauri::Window) {
    let _ = window.minimize();
}

#[tauri::command]
fn win_toggle_maximize(window: tauri::Window) {
    if let Ok(is_max) = window.is_maximized() {
        if is_max {
            let _ = window.unmaximize();
        } else {
            let _ = window.maximize();
        }
    }
}

#[tauri::command]
fn win_close(app: AppHandle, window: tauri::Window, cst: State<'_, Arc<CompactState>>) {
    if cst.minimize_to_tray.load(Ordering::SeqCst) {
        let _ = window.hide();
    } else {
        app.exit(0);
    }
}

#[tauri::command]
fn set_minimize_to_tray(cst: State<'_, Arc<CompactState>>, enabled: bool) {
    cst.minimize_to_tray.store(enabled, Ordering::SeqCst);
}

#[tauri::command]
fn soundpad_list() -> Vec<SavedPad> {
    soundpad_store::list_pads()
}

#[tauri::command]
fn soundpad_save(
    id: String,
    name: String,
    ext: String,
    mime: String,
    data_b64: String,
) -> Result<(), String> {
    soundpad_store::save_pad(id, name, ext, mime, data_b64)
}

#[tauri::command]
fn soundpad_read(id: String) -> Result<String, String> {
    soundpad_store::read_pad_data_url(&id)
}

#[tauri::command]
fn soundpad_set_hotkey(id: String, hotkey: String) {
    soundpad_store::update_pad_hotkey(&id, hotkey);
}

#[tauri::command]
fn soundpad_delete(id: String) {
    soundpad_store::delete_pad(&id);
}

#[tauri::command]
fn hotkeys_set(hk: State<'_, GlobalHotkeys>, binds: HashMap<String, String>) {
    hk.set_binds(binds);
}

#[tauri::command]
fn cache_get_info(tc: State<'_, TrackCache>) -> CacheInfo {
    tc.info()
}

#[tauri::command]
fn cache_record_meta(
    tc: State<'_, TrackCache>,
    key: String,
    title: String,
    artist: String,
    cover_url: String,
    ext: String,
    mime: String,
    size: u64,
) {
    tc.record_meta(key, title, artist, cover_url, ext, mime, size);
}

#[tauri::command]
fn cache_clear(tc: State<'_, TrackCache>) {
    tc.clear();
}

#[tauri::command]
fn set_window_mode(
    app: AppHandle,
    window: tauri::Window,
    cst: State<'_, Arc<CompactState>>,
    mode: String,
) {
    match mode.as_str() {
        "mini" => {
            cst.in_compact.store(true, Ordering::SeqCst);
            let _ = window.unmaximize();
            let _ = window.set_resizable(false);
            let _ = window.set_min_size(Some(Size::Logical(LogicalSize::new(240.0, 110.0))));
            let _ = window.set_size(Size::Logical(LogicalSize::new(372.0, 162.0)));
            let _ = window.set_always_on_top(true);
        }
        "hud" => {
            cst.in_compact.store(true, Ordering::SeqCst);
            let _ = window.unmaximize();
            let _ = window.set_resizable(false);
            let _ = window.set_min_size(Some(Size::Logical(LogicalSize::new(240.0, 46.0))));
            let _ = window.set_size(Size::Logical(LogicalSize::new(320.0, 62.0)));
            let _ = window.set_always_on_top(true);
        }
        "hud_lyrics" => {
            cst.in_compact.store(true, Ordering::SeqCst);
            let _ = window.unmaximize();
            let _ = window.set_resizable(false);
            let _ = window.set_min_size(Some(Size::Logical(LogicalSize::new(240.0, 74.0))));
            let _ = window.set_size(Size::Logical(LogicalSize::new(320.0, 100.0)));
            let _ = window.set_always_on_top(true);
        }
        _ => {
            cst.in_compact.store(false, Ordering::SeqCst);
            if let Some(g) = app.get_webview_window("guides") {
                let _ = g.hide();
            }
            let _ = window.set_always_on_top(false);
            let _ = window.set_resizable(true);
            let _ = window.set_min_size(Some(Size::Logical(LogicalSize::new(900.0, 600.0))));
            let _ = window.set_size(Size::Logical(LogicalSize::new(1240.0, 780.0)));
            let _ = window.center();
        }
    }
}

#[tauri::command]
fn set_always_on_top(window: tauri::Window, enabled: bool) {
    let _ = window.set_always_on_top(enabled);
}

#[tauri::command]
fn set_compact_size(window: tauri::Window, width: f64, height: f64) {
    let w = width.clamp(240.0, 720.0);
    let h = height.clamp(46.0, 340.0);
    let _ = window.set_min_size(Some(Size::Logical(LogicalSize::new(240.0, 46.0))));
    let _ = window.set_size(Size::Logical(LogicalSize::new(w, h)));
}

#[tauri::command]
async fn start_compact_drag(
    app: AppHandle,
    window: tauri::Window,
    cst: State<'_, Arc<CompactState>>,
) -> Result<(), String> {
    cst.last_move_ms.store(now_ms(), Ordering::SeqCst);

    // Показываем полноэкранные линии выравнивания поверх экрана (не блокируя клики)
    if let Ok(Some(m)) = window.current_monitor() {
        let mp = m.position();
        let ms = m.size();
        let guides = match app.get_webview_window("guides") {
            Some(w) => Some(w),
            None => {
                let mut builder = WebviewWindowBuilder::new(&app, "guides", WebviewUrl::App("guides.html".into()))
                    .title("Sunclo Guides")
                    .decorations(false)
                    .transparent(true)
                    .always_on_top(true)
                    .skip_taskbar(true)
                    .resizable(false)
                    .focused(false)
                    .visible(false);
                #[cfg(not(target_os = "linux"))]
                {
                    builder = builder.shadow(false);
                }
                builder.build().ok()
            }
        };
        if let Some(g) = guides {
            let _ = g.set_ignore_cursor_events(true);
            let _ = g.set_position(Position::Physical(PhysicalPosition::new(mp.x, mp.y)));
            let _ = g.set_size(Size::Physical(PhysicalSize::new(ms.width, ms.height)));
            let _ = g.eval("window.__setSnap && window.__setSnap(-1,-1)");
            let _ = g.show();
            let _ = window.set_always_on_top(true);
        }
    }

    // Нативное перетаскивание окна ОС (100% плавное, без лагов и зависаний)
    let _ = window.start_dragging();

    // Автоматически скрываем линии через 450мс после прекращения движения
    let app_c = app.clone();
    let cst_c = cst.inner().clone();
    tauri::async_runtime::spawn(async move {
        loop {
            std::thread::sleep(Duration::from_millis(120));
            let elapsed = now_ms().saturating_sub(cst_c.last_move_ms.load(Ordering::SeqCst));
            if elapsed >= 450 || !cst_c.in_compact.load(Ordering::SeqCst) {
                if let Some(g) = app_c.get_webview_window("guides") {
                    let _ = g.hide();
                }
                break;
            }
        }
    });
    Ok(())
}

#[tauri::command]
fn rpc_set_enabled(rpc: State<'_, DiscordRpc>, enabled: bool) -> String {
    rpc.set_enabled(enabled)
}

#[tauri::command]
fn rpc_status(rpc: State<'_, DiscordRpc>) -> String {
    rpc.status()
}

#[tauri::command]
fn rpc_update(
    rpc: State<'_, DiscordRpc>,
    title: String,
    artist: String,
    pos_sec: f64,
    dur_sec: f64,
    playing: bool,
    cover_url: String,
) -> String {
    rpc.update_activity(title, artist, pos_sec, dur_sec, playing, cover_url)
}

#[tauri::command]
fn rpc_clear(rpc: State<'_, DiscordRpc>) {
    rpc.clear_activity();
}

#[tauri::command]
fn open_external(url: String) {
    if !(url.starts_with("https://") || url.starts_with("http://")) {
        return;
    }
    #[cfg(target_os = "windows")]
    {
        let _ = std::process::Command::new("explorer.exe")
            .arg(&url)
            .spawn();
    }
    #[cfg(target_os = "linux")]
    {
        let _ = std::process::Command::new("xdg-open").arg(&url).spawn();
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    // Single-instance lock: если Sunclo уже запущен (в трее или свёрнут),
    // повторный запуск .exe просто поднимает существующее окно на передний план!
    let single_instance_listener = match std::net::TcpListener::bind("127.0.0.1:47921") {
        Ok(l) => Some(l),
        Err(_) => {
            if let Ok(mut s) = std::net::TcpStream::connect("127.0.0.1:47921") {
                use std::io::Write;
                let _ = s.write_all(b"SHOW");
                let _ = s.flush();
            }
            return;
        }
    };

    #[cfg(target_os = "windows")]
    if let Ok(cur) = std::env::current_exe() {
        let _ = std::fs::remove_file(cur.with_extension("exe.old"));
    }

    let compact_state = Arc::new(CompactState::default());
    let cst_for_events = compact_state.clone();

    tauri::Builder::default()
        .manage(DiscordRpc::new())
        .manage(TrackCache::new())
        .manage(compact_state)
        .invoke_handler(tauri::generate_handler![
            get_app_version,
            apply_self_update,
            win_minimize,
            win_toggle_maximize,
            win_close,
            set_minimize_to_tray,
            set_window_mode,
            set_always_on_top,
            set_compact_size,
            start_compact_drag,
            soundpad_list,
            soundpad_save,
            soundpad_read,
            soundpad_set_hotkey,
            soundpad_delete,
            hotkeys_set,
            cache_get_info,
            cache_record_meta,
            cache_clear,
            rpc_set_enabled,
            rpc_status,
            rpc_update,
            rpc_clear,
            open_external
        ])
        .on_window_event(move |window, event| {
            if window.label() != "main" {
                return;
            }
            match event {
                WindowEvent::CloseRequested { api, .. } => {
                    if cst_for_events.minimize_to_tray.load(Ordering::SeqCst) {
                        api.prevent_close();
                        let _ = window.hide();
                    } else {
                        window.app_handle().exit(0);
                    }
                }
                WindowEvent::Moved(pos) => {
                    if !cst_for_events.in_compact.load(Ordering::SeqCst) {
                        return;
                    }
                    cst_for_events.last_move_ms.store(now_ms(), Ordering::SeqCst);
                    if let (Ok(sz), Ok(Some(m))) = (window.outer_size(), window.current_monitor()) {
                        let scale = window.scale_factor().unwrap_or(1.0);
                        let mp = m.position();
                        let ms = m.size();
                        let cx = pos.x as f64 + sz.width as f64 * 0.5;
                        let cy = pos.y as f64 + sz.height as f64 * 0.5;
                        let thresh = 16.0 * scale;
                        let mut sx = -1.0;
                        let mut sy = -1.0;
                        for r in SNAP_RATIOS {
                            if (cx - (mp.x as f64 + ms.width as f64 * r)).abs() <= thresh {
                                sx = r;
                                break;
                            }
                        }
                        for r in SNAP_RATIOS {
                            if (cy - (mp.y as f64 + ms.height as f64 * r)).abs() <= thresh {
                                sy = r;
                                break;
                            }
                        }
                        if let Some(g) = window.app_handle().get_webview_window("guides") {
                            let _ = g.eval(&format!(
                                "window.__setSnap && window.__setSnap({:.4},{:.4})",
                                sx, sy
                            ));
                        }
                    }
                }
                _ => {}
            }
        })
        .setup(move |app| {
            app.manage(GlobalHotkeys::new(app.handle().clone()));

            if let Some(listener) = single_instance_listener {
                let app_si = app.handle().clone();
                std::thread::spawn(move || {
                    for stream in listener.incoming().flatten() {
                        drop(stream);
                        if let Some(w) = app_si.get_webview_window("main") {
                            let _ = w.unminimize();
                            let _ = w.show();
                            let _ = w.set_focus();
                        }
                    }
                });
            }

            if let Some(w) = app.get_webview_window("main") {
                let _ = w.set_title("Sunclo");
            }

            // System Tray icon & menu
            let mi_show = MenuItem::with_id(app, "show", "Показать Sunclo", true, None::<&str>)?;
            let mi_mini = MenuItem::with_id(app, "mini", "Мини-плеер", true, None::<&str>)?;
            let mi_hud = MenuItem::with_id(app, "hud", "Игровой HUD", true, None::<&str>)?;
            let mi_play = MenuItem::with_id(app, "play_pause", "Пауза / Продолжить", true, None::<&str>)?;
            let mi_stop = MenuItem::with_id(app, "stop_all", "Стоп все звуки", true, None::<&str>)?;
            let mi_quit = MenuItem::with_id(app, "quit", "Выход", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&mi_show, &mi_mini, &mi_hud, &mi_play, &mi_stop, &mi_quit])?;

            let mut tb = TrayIconBuilder::new()
                .menu(&menu)
                .tooltip("Sunclo 2.0")
                .show_menu_on_left_click(false)
                .on_menu_event(|app, event| match event.id().as_ref() {
                    "show" => {
                        if let Some(w) = app.get_webview_window("main") {
                            let _ = w.unminimize();
                            let _ = w.show();
                            let _ = w.set_focus();
                        }
                    }
                    "mini" | "hud" => {
                        if let Some(w) = app.get_webview_window("main") {
                            let _ = w.unminimize();
                            let _ = w.show();
                            let _ = w.set_focus();
                        }
                        let _ = app.emit("tray-action", event.id().as_ref().to_string());
                    }
                    "play_pause" | "stop_all" => {
                        let _ = app.emit("tray-action", event.id().as_ref().to_string());
                    }
                    "quit" => {
                        app.exit(0);
                    }
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        if let Some(w) = tray.app_handle().get_webview_window("main") {
                            let _ = w.unminimize();
                            let _ = w.show();
                            let _ = w.set_focus();
                        }
                    }
                });

            if let Some(icon) = app.default_window_icon() {
                tb = tb.icon(icon.clone());
            }
            let _ = tb.build(app);
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running Sunclo");
}
