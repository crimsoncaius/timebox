# Reach AI providers only through `app.ai`

Accepted 2026-12-20.

## Decision

Only [`backend/app/ai`](../../backend/app/ai/) reads AI provider credentials or calls AI providers. A [boundary test](../../backend/tests/test_ai_boundary.py) fails when other backend code reads a provider key, the local plan flag, the OpenRouter SDK or a provider URL.

| Module | Owns |
| --- | --- |
| [providers](../../backend/app/ai/providers.py) | Which provider serves a request, what can run, configuration checks and credentials for redaction |
| [chat](../../backend/app/ai/chat.py) | Assistant and summary chat models, fallback and retries |
| [decisions](../../backend/app/ai/decisions.py) | SubQ choice requests, answer checks and traces |
| [structured](../../backend/app/ai/structured.py) | OpenAI JSON-schema decisions |
| [transcription](../../backend/app/ai/transcription.py) | Cloud voice transcription |

Features keep their prompts, choices, confidence thresholds and abstention rules. For example, routing still accepts SubQ answers from 0.8 and Task Type picker matching from 0.83 ([ADR 0033](0033-shared-task-type-recommendations.md)). `app.ai` decides whether a provider is configured and whether its answer is usable. A failed request or malformed response raises `ProviderUnavailable` without provider text. A SubQ answer is usable only when it is one of the offered choices with a finite confidence from 0 to 1. Every SubQ call records one `subq.decision` span with stage, model, latency and token counts, but not the request state.

A phone turn replaces only the conversational providers: chat, summaries and in-turn OpenAI command decisions. SubQ routing and background Task Type inference keep the server's credentials ([ADR 0035](0035-agent-task-type-inference.md)). `providers` reads the phone turn directly instead of a copied Settings object.

Screen commands and Task Type inference still require `OPENAI_API_KEY`. They do not run with only OpenRouter or a ChatGPT plan. Changing that is a product decision for a later change.

## Consequences

Adding a provider or a new kind of model call means adding or extending a module here, not calling a provider from a service. Tests replace `decisions.send` for SubQ and patch `httpx` for the other modules. Benchmarks and evaluation scripts in `backend/scripts` may still call providers directly, because the provider is what they measure.
