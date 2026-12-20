"""The only place Timebox reaches AI providers (ADR 0038).

Features own their prompts, choices and confidence thresholds. This package owns
provider choice, credentials, transport, response checks, errors and traces:

- providers: which provider serves a request and what can run
- chat: Assistant chat models, fallback and retries
- decisions: SubQ choice decisions
- structured: OpenAI JSON-schema decisions
- transcription: cloud voice transcription
"""
