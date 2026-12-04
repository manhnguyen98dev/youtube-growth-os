//! Desktop shell (Milestone 8).
//! - Starts the bundled Python backend (`growth-os-backend` sidecar) on 127.0.0.1:8765 with a fresh random
//!   token per launch, restarts it if it crashes, and stops it on quit.
//! - Closing the window hides it to the system tray so background work (reports, backups, refresh) keeps running.
//! - Tray: open, pause/resume all automation, start with Windows, quit.
//! - Single instance: launching the app again focuses the existing window.
//! - Updates: checks the public releases feed (signed with the project's updater key); the user clicks
//!   "Cập nhật", the backend is stopped so its files can be replaced, the installer runs and the app restarts.
use std::sync::{
    atomic::{AtomicBool, AtomicU32, Ordering},
    Mutex,
};
use std::time::Duration;

use serde::Serialize;
use tauri::{
    menu::{CheckMenuItem, Menu, MenuItem, PredefinedMenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    AppHandle, Manager, RunEvent, WindowEvent,
};
use tauri_plugin_autostart::{MacosLauncher, ManagerExt};
use tauri_plugin_shell::{process::CommandChild, process::CommandEvent, ShellExt};
use tauri_plugin_updater::UpdaterExt;

const API_BASE: &str = "http://127.0.0.1:8765";

struct Backend {
    token: String,
    child: Mutex<Option<CommandChild>>,
    quitting: AtomicBool,
    restarts: AtomicU32,
}

#[derive(Serialize)]
struct ApiConfig {
    base: String,
    token: String,
    desktop: bool,
}

#[tauri::command]
fn api_config(state: tauri::State<'_, Backend>) -> ApiConfig {
    ApiConfig { base: API_BASE.into(), token: state.token.clone(), desktop: true }
}

#[tauri::command]
fn autostart_get(app: AppHandle) -> bool {
    app.autolaunch().is_enabled().unwrap_or(false)
}

#[tauri::command]
fn autostart_set(app: AppHandle, enabled: bool) -> Result<bool, String> {
    let al = app.autolaunch();
    let r = if enabled { al.enable() } else { al.disable() };
    r.map_err(|e| e.to_string())?;
    Ok(al.is_enabled().unwrap_or(false))
}

#[derive(Serialize)]
struct UpdateInfo {
    version: String,
    current: String,
    notes: Option<String>,
    date: Option<String>,
}

#[tauri::command]
async fn update_check(app: AppHandle) -> Result<Option<UpdateInfo>, String> {
    let updater = app.updater().map_err(|e| e.to_string())?;
    match updater.check().await {
        Ok(Some(u)) => Ok(Some(UpdateInfo {
            version: u.version.clone(),
            current: u.current_version.clone(),
            notes: u.body.clone(),
            date: u.date.map(|d| d.to_string()),
        })),
        Ok(None) => Ok(None),
        Err(e) => Err(e.to_string()),
    }
}

#[tauri::command]
async fn update_install(app: AppHandle) -> Result<(), String> {
    let updater = app.updater().map_err(|e| e.to_string())?;
    let update = updater.check().await.map_err(|e| e.to_string())?.ok_or("Không có bản mới")?;
    let bytes = update.download(|_, _| {}, || {}).await.map_err(|e| e.to_string())?;
    // the installer must be able to replace the backend's files: stop it first
    let h = app.clone();
    let _ = tauri::async_runtime::spawn_blocking(move || stop_backend(&h)).await;
    update.install(bytes).map_err(|e| e.to_string())?;
    app.restart();
}

fn random_token() -> String {
    let mut buf = [0u8; 32];
    getrandom::getrandom(&mut buf).expect("OS random generator unavailable");
    buf.iter().map(|b| format!("{b:02x}")).collect()
}

fn spawn_backend(app: &AppHandle) {
    let state = app.state::<Backend>();
    let mut cmd = match app.shell().sidecar("growth-os-backend") {
        Ok(c) => c,
        Err(e) => {
            eprintln!("backend sidecar missing: {e}");
            return;
        }
    };
    cmd = cmd
        .env("LOCAL_API_TOKEN", &state.token)
        .env("PYTHONIOENCODING", "utf-8")
        .env("GROWTH_OS_PARENT_PID", std::process::id().to_string());
    // ffmpeg/ffprobe ship as resources next to the app
    if let Ok(res) = app.path().resource_dir() {
        let bin = res.join("bin");
        let ff = bin.join(if cfg!(windows) { "ffmpeg.exe" } else { "ffmpeg" });
        let fp = bin.join(if cfg!(windows) { "ffprobe.exe" } else { "ffprobe" });
        if ff.exists() {
            cmd = cmd.env("FFMPEG_PATH", ff.to_string_lossy().to_string());
        }
        if fp.exists() {
            cmd = cmd.env("FFPROBE_PATH", fp.to_string_lossy().to_string());
        }
    }
    let (mut rx, child) = match cmd.spawn() {
        Ok(v) => v,
        Err(e) => {
            eprintln!("could not start backend: {e}");
            return;
        }
    };
    *state.child.lock().unwrap() = Some(child);
    let handle = app.clone();
    tauri::async_runtime::spawn(async move {
        while let Some(ev) = rx.recv().await {
            if let CommandEvent::Terminated(_) = ev {
                let st = handle.state::<Backend>();
                {
                    let mut g = st.child.lock().unwrap();
                    *g = None;
                }
                if st.quitting.load(Ordering::SeqCst) {
                    break;
                }
                // supervised restart with back-off; give up after 5 quick crashes
                let n = st.restarts.fetch_add(1, Ordering::SeqCst);
                if n >= 5 {
                    eprintln!("backend keeps crashing; not restarting again");
                    break;
                }
                tokio_sleep(Duration::from_secs(2u64.pow(n.min(4)))).await;
                spawn_backend(&handle);
                break;
            }
        }
    });
}

async fn tokio_sleep(d: Duration) {
    let _ = tauri::async_runtime::spawn_blocking(move || std::thread::sleep(d)).await;
}

fn stop_backend(app: &AppHandle) {
    let st = app.state::<Backend>();
    if st.quitting.swap(true, Ordering::SeqCst) {
        return;
    }
    // ask for a graceful stop first (lets running jobs record their state), then make sure it is gone
    let _ = ureq::post(&format!("{API_BASE}/api/system/shutdown"))
        .set("X-Local-Token", &st.token)
        .timeout(Duration::from_secs(3))
        .call();
    for _ in 0..30 {
        if ureq::get(&format!("{API_BASE}/health")).timeout(Duration::from_millis(300)).call().is_err() {
            break;
        }
        std::thread::sleep(Duration::from_millis(200));
    }
    let child = st.child.lock().unwrap().take();
    if let Some(child) = child {
        let _ = child.kill();
    }
}

fn show_main(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.show();
        let _ = w.unminimize();
        let _ = w.set_focus();
    }
}

/// Calls the local API to pause/resume everything (same switch as Automation Center).
fn set_pause(app: &AppHandle, paused: bool) {
    let token = app.state::<Backend>().token.clone();
    let path = if paused { "/api/system/pause" } else { "/api/system/resume" };
    std::thread::spawn(move || {
        let _ = ureq::post(&format!("{API_BASE}{path}"))
            .set("X-Local-Token", &token)
            .set("X-Actor", "tray")
            .call();
    });
}

pub fn run() {
    let launched_hidden = std::env::args().any(|a| a == "--hidden");
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| show_main(app)))
        .plugin(tauri_plugin_autostart::init(MacosLauncher::LaunchAgent, Some(vec!["--hidden"])))
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .manage(Backend {
            token: random_token(),
            child: Mutex::new(None),
            quitting: AtomicBool::new(false),
            restarts: AtomicU32::new(0),
        })
        .invoke_handler(tauri::generate_handler![api_config, autostart_get, autostart_set, update_check, update_install])
        .setup(move |app| {
            let handle = app.handle().clone();
            spawn_backend(&handle);

            // first run: start with Windows by default (user can switch it off in the tray or Settings)
            let marker = app.path().app_config_dir()?.join("autostart-initialised");
            if !marker.exists() {
                let _ = app.autolaunch().enable();
                if let Some(p) = marker.parent() {
                    let _ = std::fs::create_dir_all(p);
                }
                let _ = std::fs::write(&marker, b"1");
            }

            let open = MenuItem::with_id(app, "open", "Mở Growth OS", true, None::<&str>)?;
            let pause = CheckMenuItem::with_id(app, "pause", "Tạm dừng mọi tự động hoá", true, false, None::<&str>)?;
            let auto = CheckMenuItem::with_id(app, "autostart", "Chạy cùng Windows", true,
                                              app.autolaunch().is_enabled().unwrap_or(false), None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "Thoát hẳn", true, None::<&str>)?;
            let sep = PredefinedMenuItem::separator(app)?;
            let menu = Menu::with_items(app, &[&open, &pause, &auto, &sep, &quit])?;
            let pause_c = pause.clone();
            let auto_c = auto.clone();
            TrayIconBuilder::with_id("main")
                .icon(app.default_window_icon().unwrap().clone())
                .tooltip("YouTube Growth OS — đang chạy nền")
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_menu_event(move |app, event| match event.id.as_ref() {
                    "open" => show_main(app),
                    "pause" => set_pause(app, pause_c.is_checked().unwrap_or(false)),
                    "autostart" => {
                        let on = auto_c.is_checked().unwrap_or(false);
                        let al = app.autolaunch();
                        let _ = if on { al.enable() } else { al.disable() };
                    }
                    "quit" => {
                        stop_backend(app);
                        app.exit(0);
                    }
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } = event {
                        show_main(tray.app_handle());
                    }
                })
                .build(app)?;

            if launched_hidden {
                if let Some(w) = app.get_webview_window("main") {
                    let _ = w.hide();
                }
            }
            Ok(())
        })
        .on_window_event(|window, event| {
            // closing the window keeps the app (and its scheduled work) running in the tray
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .build(tauri::generate_context!())
        .expect("error while building YouTube Growth OS")
        .run(|app, event| {
            if let RunEvent::ExitRequested { .. } | RunEvent::Exit = event {
                stop_backend(app);
            }
        });
}
