# Multi-Bot ADE — Cliente Mobile (Expo / React Native)

Cliente móvil liviano conectado directamente a la API REST de `mb-ade` sin duplicar lógica de agentes ni permisos. Permite supervisar el estado observable de los bots (incluyendo `in_call`, `awaiting_approval` y `waiting_for_input`), aprobar o rechazar operaciones sensibles y responder solicitudes de información humana desde el teléfono.

## Requisitos

- Node.js 20+ y `pnpm`.
- Expo Go en el dispositivo o emulador Android/iOS.
- API de `mb-ade` accesible desde el dispositivo en la red local o VPS.

## Uso local

```bash
cd mobile
pnpm install
pnpm start
```
