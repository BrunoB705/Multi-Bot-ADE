# Multi-Bot ADE — Cliente Desktop (Tauri v2)

Cliente de escritorio local-first en **Tauri v2 (Rust)** que envuelve la interfaz web (`frontend/`, Next.js 16) y gestiona el stack de Docker Compose automáticamente:

- **Auto-arranque de Docker:** al abrir la app verifica `127.0.0.1:8000` y `127.0.0.1:3000`; si están caídos y encuentra `docker-compose.yml` (o la ruta definida en `ADE_WORKSPACE_DIR`), levanta el stack con `docker compose up -d`.
- **System Tray:** menú con *Mostrar / Ocultar*, *Iniciar Docker (`up -d`)*, *Detener Docker* y *Salir*. Cerrar la ventana minimiza la app a la bandeja sin detener tus agentes.
- **Notificaciones nativas:** avisa en el sistema operativo cuando el stack queda listo y cuando un agente solicita una aprobación humana.

## Requisitos

- Rust toolchain (`rustup` / `cargo`) y dependencias del sistema para Tauri v2.
- Tauri CLI (`cargo install tauri-cli` o `pnpm dlx @tauri-apps/cli`).
- Docker Desktop / Docker Engine para el manejo automático del stack.

## Desarrollo y build

```bash
cd desktop

# Desarrollo (conecta al frontend en http://localhost:3000)
cargo tauri dev

# Build de release
cargo tauri build
```

> Si ejecutás el binario fuera del directorio raíz del repositorio, definí la variable de entorno `ADE_WORKSPACE_DIR` apuntando a la carpeta que contiene `docker-compose.yml`.
