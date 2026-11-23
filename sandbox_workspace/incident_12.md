# Incidente #12 — Latencia intermitente en servicio de pagos (Entorno Sandbox)

- Servicio: `checkout-worker`
- Síntoma: Timeouts esporádicos al confirmar webhooks en horario pico.
- Últimos logs observados:
  - `2026-11-23T14:02:11Z WARN retry_attempt=2 target=payment_gateway duration_ms=12400`
  - `2026-11-23T14:02:25Z ERROR webhook_timeout order_id=ord_98412`
- Hipótesis inicial: pool de conexiones HTTP sin límite de concurrencia ni circuit breaker.
