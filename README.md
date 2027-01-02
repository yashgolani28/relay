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

### Streaming intake transport
Connect to `ws://127.0.0.1:8000/ws/intake`. The server sends a session ID and greeting; send JSON turns with that ID and `message`, then receive `reply` events (or recoverable errors). The session is bound to the socket and discarded on disconnect; consume any confirmed handoff before closing. This is a text transport for future speech adapters, not STT, TTS or telephony. Browser origins are restricted to local port 8000 and other clients should be trusted; production requires authentication, transport limits and TLS.

### Optional local speech recognition
Set `RELAY_STT_URL` to a trusted, locally running HTTP transcription endpoint on numeric loopback (127.0.0.1 or ::1), with an explicit port. It must accept multipart `file` WAV data and return JSON `{"text":"transcript"}`. `POST /voice/turn` accepts session_id and base64 WAV (mono 16-bit PCM at 16/24/32 kHz, up to ten seconds). Transcripts feed the existing intake state machine; consent must still be confirmed explicitly with a text turn. No audio is written to disk by Relay or sent to cloud endpoints. Provider-side retention is outside Relay's control. The adapter is exercised using mocked HTTP, not a real recognition model; streaming audio and synthesis remain future work.

Optional local speech output: set `RELAY_TTS_URL=http://127.0.0.1:9000/speak` to your own HTTP synthesis service accepting JSON `{"text":"..."}` and returning mono 16-bit PCM WAV at 16/24/32 kHz (up to 10 seconds). `POST /voice/speak` returns validated WAV bytes. No external provider, recording persistence, or automatic speech confirmation.

In-memory intake sessions expire after 30 minutes of inactivity and the process accepts at most 1,000 active sessions. Expired sessions are pruned on creation or turn access, including voice requests; capacity exhaustion returns 503 (WebSocket close 1013).

Add `synthesize_reply: true` to a voice turn to return an optional `reply_wav_base64` using the configured local speech synthesis adapter. A TTS failure returns the already-committed text reply plus `speech_error` (do not repeat the voice turn). Consent still requires explicit text. STT responses have a 16 KB decoded limit.

The intake WebSocket also accepts `{"type":"voice","session_id":"...","wav_base64":"...", "synthesize_reply":true}` for complete bounded WAV turns. Local provider calls run off the event loop. Responses retain the same reply envelope; text consent remains mandatory. This is turn-based audio, not continuous streaming.

The intake WebSocket also accepts one complete binary mono PCM WAV per voice turn (same size and duration limits as JSON voice turns). Binary frames use the socket-owned session, return text replies, and cannot grant handoff consent.
