#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use serde::Serialize;
use std::net::{SocketAddr, TcpStream};
use std::path::PathBuf;
use std::process::Command;
use std::time::Duration;
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager, WindowEvent};
use tauri_plugin_notification::NotificationExt;

#[derive(Serialize)]
struct StackStatus {
    api_up: bool,
    web_up: bool,
    compose_dir: Option<String>,
}

fn is_port_open(port: u16) -> bool {
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    TcpStream::connect_timeout(&addr, Duration::from_millis(600)).is_ok()
}

fn find_compose_dir() -> Option<PathBuf> {
    if let Ok(explicit) = std::env::var("ADE_WORKSPACE_DIR") {
        let p = PathBuf::from(explicit);
        if p.join("docker-compose.yml").exists() {
            return Some(p);
        }
    }
    for start in [std::env::current_dir().ok(), std::env::current_exe().ok()]
        .into_iter()
        .flatten()
    {
        let mut cursor = if start.is_file() {
            start.parent().map(|p| p.to_path_buf())
        } else {
            Some(start)
        };
        while let Some(dir) = cursor {
            if dir.join("docker-compose.yml").exists() {
                return Some(dir);
            }
            cursor = dir.parent().map(|p| p.to_path_buf());
        }
    }
    None
}

fn run_compose(args: &[&str]) -> Result<String, String> {
    let dir = find_compose_dir()
        .ok_or_else(|| "No se encontró docker-compose.yml (definí ADE_WORKSPACE_DIR).".to_string())?;
    let output = Command::new("docker")
        .arg("compose")
        .args(args)
        .current_dir(&dir)
        .output()
        .map_err(|e| format!("No se pudo ejecutar `docker compose`: {e}"))?;
    if output.status.success() {
        Ok(String::from_utf8_lossy(&output.stdout).trim().to_string())
    } else {
        Err(String::from_utf8_lossy(&output.stderr).trim().to_string())
    }
}

#[tauri::command]
fn check_local_stack() -> StackStatus {
    StackStatus {
        api_up: is_port_open(8000),
        web_up: is_port_open(3000),
        compose_dir: find_compose_dir().map(|p| p.to_string_lossy().into_owned()),
    }
}

#[tauri::command]
fn start_local_stack() -> Result<String, String> {
    run_compose(&["up", "-d"])
}

#[tauri::command]
fn stop_local_stack() -> Result<String, String> {
    run_compose(&["stop"])
}

#[tauri::command]
fn send_native_notification(app: AppHandle, title: String, body: String) -> Result<(), String> {
    app.notification()
        .builder()
        .title(&title)
        .body(&body)
        .show()
        .map_err(|e| e.to_string())
}

fn toggle_main_window(app: &AppHandle) {
    if let Some(win) = app.get_webview_window("main") {
        let visible = win.is_visible().unwrap_or(true);
        if visible {
            let _ = win.hide();
        } else {
            let _ = win.show();
            let _ = win.set_focus();
        }
    }
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_notification::init())
        .invoke_handler(tauri::generate_handler![
            check_local_stack,
            start_local_stack,
            stop_local_stack,
            send_native_notification
        ])
        .setup(|app| {
            let show_item = MenuItem::with_id(app, "toggle", "Mostrar / Ocultar", true, None::<&str>)?;
            let start_item = MenuItem::with_id(app, "start_docker", "Iniciar Docker (up -d)", true, None::<&str>)?;
            let stop_item = MenuItem::with_id(app, "stop_docker", "Detener Docker", true, None::<&str>)?;
            let quit_item = MenuItem::with_id(app, "quit", "Salir", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&show_item, &start_item, &stop_item, &quit_item])?;

            let mut tray_builder = TrayIconBuilder::new()
                .menu(&menu)
                .tooltip("Multi-Bot ADE");
            if let Some(icon) = app.default_window_icon() {
                tray_builder = tray_builder.icon(icon.clone());
            }
            let _tray = tray_builder
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "toggle" => toggle_main_window(app),
                    "start_docker" => {
                        let handle = app.clone();
                        std::thread::spawn(move || {
                            let msg = match start_local_stack() {
                                Ok(_) => "Stack Docker iniciado en http://localhost:3000",
                                Err(e) => {
                                    let _ = send_native_notification(
                                        handle,
                                        "Error al iniciar Docker".into(),
                                        e,
                                    );
                                    return;
                                }
                            };
                            let _ = send_native_notification(
                                handle,
                                "Multi-Bot ADE".into(),
                                msg.into(),
                            );
                        });
                    }
                    "stop_docker" => {
                        let handle = app.clone();
                        std::thread::spawn(move || {
                            let _ = stop_local_stack();
                            let _ = send_native_notification(
                                handle,
                                "Multi-Bot ADE".into(),
                                "Contenedores Docker detenidos.".into(),
                            );
                        });
                    }
                    "quit" => app.exit(0),
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        toggle_main_window(tray.app_handle());
                    }
                })
                .build(app)?;

            // Auto-arranque del stack Docker si la API local no responde al abrir la app.
            let handle = app.handle().clone();
            std::thread::spawn(move || {
                if !is_port_open(8000) && find_compose_dir().is_some() {
                    if start_local_stack().is_ok() {
                        for _ in 0..30 {
                            if is_port_open(8000) && is_port_open(3000) {
                                let _ = send_native_notification(
                                    handle,
                                    "Multi-Bot ADE listo".into(),
                                    "Servicios Docker iniciados correctamente.".into(),
                                );
                                break;
                            }
                            std::thread::sleep(Duration::from_secs(1));
                        }
                    }
                }
            });

            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                let _ = window.hide();
                api.prevent_close();
            }
        })
        .run(tauri::generate_context!())
        .expect("error al iniciar la ventana de Multi-Bot ADE");
}
