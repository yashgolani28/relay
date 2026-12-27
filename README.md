# Relay
**Voice agent workflow | MVP v0.1**

Run a deterministic customer intake state machine and produce a structured handoff.

## Run locally

```bash
python -m venv .venv
# Activate the environment for your OS.
pip install -r requirements.txt
uvicorn app:app --reload
```

Open http://127.0.0.1:8000/docs for an interactive API. Use `POST /turn` with the sample request in `example.json`.

```bash
python -m pytest -q
```

## Scope

Text simulation only; no live calls, speech models or durable session storage.

## Next milestones

- Add production-grade identity, observability and secure configuration where applicable.
- Add domain-specific integration and evaluation against representative data.
- Publish a reproducible end-to-end demo and measured results.

Built with Python and FastAPI. All examples use synthetic data.

Create a session via `POST /sessions`, then use its returned ID for each turn. The workflow only records a handoff after the caller confirms. No external CRM is contacted.

Declining consent permanently discards intake data for that session, including subsequent turns. `DELETE /sessions/{session_id}` explicitly forgets a conversation and any recorded handoff. Session IDs act as bearer-like random identifiers in this local demo; do not expose it publicly without authentication and expiry controls.
