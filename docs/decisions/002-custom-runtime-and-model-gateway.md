# ADR-002: Runtime propio explícito y ModelGateway liviano antes que LangGraph/LiteLLM

- **Estado:** Aceptada
- **Contexto:** El dominio exige trazabilidad explícita por tabla (`agent_runs`, `execution_events`, `approvals`) y bajo consumo de memoria en un VPS personal.
- **Decisión:** Implementar un `AgentRuntime` async explícito sobre nuestras tablas relacionales y un `ModelGateway` liviano basado en el SDK oficial `openai` (`AsyncOpenAI` con `base_url` configurable para OpenAI/OpenRouter/Groq/Ollama/vLLM), evitando el bloat del SDK Python de LiteLLM y evitando doble fuente de verdad con checkpoints binarios de LangGraph en el MVP.
- **Consecuencias:** Código más transparente, tests deterministas simples y arranque rápido. LangGraph o un proxy sidecar de LiteLLM siguen siendo incorporables detrás de `AgentRunner` / `ModelGateway` en Fase 6 si aportan valor concreto.
