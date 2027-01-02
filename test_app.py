from fastapi.testclient import TestClient
from app import app
c=TestClient(app)
def start():
 return c.post("/sessions").json()["session_id"]
def send(s,m):
 return c.post("/turn",json={"session_id":s,"message":m}).json()
def test_flow():
 s=start()
 assert send(s,"Ada")["state"]=="request"
 assert send(s,"Book consultation")["state"]=="contact"
 assert send(s,"invalid")["state"]=="contact"
 assert send(s,"ada@example.test")["state"]=="confirm"
 assert send(s,"yes")["handoff"]["name"]=="Ada"
def test_decline():
 s=start()
 for m in ["Ada","Help","ada@example.test"]: send(s,m)
 assert send(s,"no")["handoff"] is None
def test_unknown():
 assert c.post("/turn",json={"session_id":"missing","message":"hi"}).status_code==404

def test_decline_remains_declined_and_forget():
 s=start()
 for m in ["Ada","Help","ada@example.test"]: send(s,m)
 assert send(s,"no")["handoff"] is None
 assert send(s,"yes")["handoff"] is None
 assert c.delete("/sessions/"+s).json()=={"deleted":True}
 assert c.post("/turn",json={"session_id":s,"message":"hi"}).status_code==404
def test_contact_rejection():
 s=start()
 send(s,"Ada");send(s,"Help")
 for invalid in ["@example.test","ada@@example.test","ada@ex ample.test","ada@example..test"]:
  assert send(s,invalid)["state"]=="contact"
 assert send(s,"ada@example.test")["state"]=="confirm"

def test_websocket_intake_and_cleanup():
 with c.websocket_connect("/ws/intake") as ws:
  start=ws.receive_json()
  sid=start["session_id"]
  assert start["type"]=="session"
  ws.send_json({"session_id":"other","message":"hello"})
  assert ws.receive_json()["type"]=="error"
  for msg in ["Ada","Help","ada@example.test","yes"]:
   ws.send_json({"session_id":sid,"message":msg})
   reply=ws.receive_json()
  assert reply["handoff"]["name"]=="Ada"
 assert c.post("/turn",json={"session_id":sid,"message":"hello"}).status_code==404

def test_websocket_origin_rejected():
 from starlette.websockets import WebSocketDisconnect
 try:
  with c.websocket_connect("/ws/intake",headers={"Origin":"https://untrusted.example"}):
   raise AssertionError("Origin was accepted")
 except WebSocketDisconnect as exc:
  assert exc.code==1008

def test_voice_adapter_and_explicit_confirmation(monkeypatch):
 import app as module
 import base64,wave
 from io import BytesIO
 import httpx
 raw=BytesIO()
 with wave.open(raw,"wb") as w:
  w.setnchannels(1);w.setsampwidth(2);w.setframerate(16000);w.writeframes(b"\x00\x00"*160)
 audio=base64.b64encode(raw.getvalue()).decode()
 monkeypatch.setenv("RELAY_STT_URL","https://example.test/speech")
 assert module.stt_config() is None
 monkeypatch.setenv("RELAY_STT_URL","http://127.0.0.1:9000/transcribe")
 real=httpx.Client
 texts=iter(["Ada","Support","ada@example.test","yes"])
 def responder(req):
  assert req.url.host=="127.0.0.1" and b"turn.wav" in req.content
  return httpx.Response(200,json={"text":next(texts)})
 monkeypatch.setattr(module.httpx,"Client",lambda **kw:real(transport=httpx.MockTransport(responder),**kw))
 s=start()
 assert c.post("/voice/turn",json={"session_id":s,"wav_base64":"invalid"}).status_code==422
 for expected in ("request","contact","confirm","confirm"):
  r=c.post("/voice/turn",json={"session_id":s,"wav_base64":audio})
  assert r.status_code==200,r.text
  assert r.json()["state"]==expected
 assert "handoff" not in r.json()
 assert send(s,"yes")["handoff"]["name"]=="Ada"

def test_local_speech_synthesis(monkeypatch):
 import app as module
 import json,wave,httpx
 from io import BytesIO
 raw=BytesIO()
 with wave.open(raw,"wb") as w:
  w.setnchannels(1);w.setsampwidth(2);w.setframerate(16000);w.writeframes(b"\x00\x00"*160)
 audio=raw.getvalue()
 monkeypatch.setenv("RELAY_TTS_URL","https://example.test/speak")
 assert c.post("/voice/speak",json={"text":"Hello"}).status_code==503
 monkeypatch.setenv("RELAY_TTS_URL","http://127.0.0.1:9000/speak")
 real=httpx.Client
 content=[audio]
 def responder(req):
  assert req.url.host=="127.0.0.1" and json.loads(req.content)=={"text":"Hello"}
  return httpx.Response(200,content=content[0])
 monkeypatch.setattr(module.httpx,"Client",lambda **kw:real(transport=httpx.MockTransport(responder),**kw))
 r=c.post("/voice/speak",json={"text":"Hello"})
 assert r.status_code==200 and r.content==audio and r.headers["cache-control"]=="no-store"
 for bad in (b"invalid",b"x"*750001):
  content[0]=bad
  assert c.post("/voice/speak",json={"text":"Hello"}).status_code==503

def test_session_expiry_and_capacity(monkeypatch):
 import app as module
 now=[10.0]
 monkeypatch.setattr(module,"monotonic",lambda:now[0])
 monkeypatch.setattr(module,"sessions",{})
 monkeypatch.setattr(module,"MAX_SESSIONS",1)
 sid=start()
 assert c.post("/sessions").status_code==503
 now[0]+=module.SESSION_TTL-1
 assert send(sid,"Ada")["state"]=="request"
 now[0]+=2
 assert send(sid,"Help")["state"]=="contact"
 now[0]+=module.SESSION_TTL
 assert c.post("/turn",json={"session_id":sid,"message":"hi"}).status_code==404
 assert c.post("/sessions").status_code==200

def test_voice_roundtrip_and_tts_failure_does_not_repeat_turn(monkeypatch):
 import app as module
 import base64,wave,httpx
 from io import BytesIO
 raw=BytesIO()
 with wave.open(raw,"wb") as w:
  w.setnchannels(1);w.setsampwidth(2);w.setframerate(16000);w.writeframes(b"\x00\x00"*160)
 audio=base64.b64encode(raw.getvalue()).decode()
 monkeypatch.setenv("RELAY_STT_URL","http://127.0.0.1:9000/stt")
 monkeypatch.setenv("RELAY_TTS_URL","http://127.0.0.1:9000/tts")
 actual=httpx.Client
 texts=iter(["Ada","Help","ada@example.test","yes"])
 tts=[True]
 def handler(req):
  if req.url.path=="/stt":
   return httpx.Response(200,json={"text":next(texts)})
  return httpx.Response(200,content=raw.getvalue()) if tts[0] else httpx.Response(503)
 monkeypatch.setattr(module.httpx,"Client",lambda **kw:actual(transport=httpx.MockTransport(handler),**kw))
 sid=start()
 payload={"session_id":sid,"wav_base64":audio,"synthesize_reply":True}
 r=c.post("/voice/turn",json=payload).json()
 assert r["state"]=="request" and r["reply_wav_base64"]==audio
 tts[0]=False
 r=c.post("/voice/turn",json=payload)
 assert r.status_code==200 and r.json()["state"]=="contact" and "speech_error" in r.json()
 tts[0]=True
 assert c.post("/voice/turn",json=payload).json()["state"]=="confirm"
 r=c.post("/voice/turn",json=payload).json()
 assert r["state"]=="confirm" and "handoff" not in r
 assert send(sid,"yes")["handoff"]["request"]=="Help"

def test_websocket_voice_frame_keeps_session_and_consent(monkeypatch):
 import app as module
 monkeypatch.setattr(module,"decode_audio",lambda x:b"wav")
 monkeypatch.setattr(module,"stt_config",lambda:"http://127.0.0.1:1/stt")
 texts=iter(["Ada","Help","ada@example.test","yes"])
 monkeypatch.setattr(module,"transcribe_wav",lambda *args:next(texts))
 with c.websocket_connect("/ws/intake") as ws:
  sid=ws.receive_json()["session_id"]
  ws.send_json({"type":"voice","session_id":"wrong","wav_base64":"a"})
  assert ws.receive_json()["type"]=="error"
  for state in ("request","contact","confirm","confirm"):
   ws.send_json({"type":"voice","session_id":sid,"wav_base64":"a"})
   assert ws.receive_json()["state"]==state
  ws.send_json({"session_id":sid,"message":"yes"})
  assert ws.receive_json()["handoff"]["name"]=="Ada"

def test_voice_rejects_same_state_intervening_turn(monkeypatch):
    import app as module
    sid=module.create()["session_id"]
    module.turn(module.Turn(session_id=sid,message="Alice"))
    module.turn(module.Turn(session_id=sid,message="Support"))
    monkeypatch.setattr(module,"stt_config",lambda:"local")
    monkeypatch.setattr(module,"decode_audio",lambda _:b"wav")
    def transcribe(*args):
        module.turn(module.Turn(session_id=sid,message="invalid email"))
        return "alice@example.com"
    monkeypatch.setattr(module,"transcribe_wav",transcribe)
    try:
        module.voice_turn(module.VoiceTurn(session_id=sid,wav_base64="x"))
        assert False,"stale voice turn accepted"
    except module.HTTPException as exc:
        assert exc.status_code==409
    assert module.sessions[sid]["state"]=="contact"
    module.forget(sid)


def test_websocket_binary_wav_turn():
    import app as module
    from io import BytesIO
    import wave
    raw=BytesIO()
    with wave.open(raw,"wb") as w:
        w.setnchannels(1);w.setsampwidth(2);w.setframerate(16000);w.writeframes(b"\0\0"*160)
    old_config,old_transcribe=module.stt_config,module.transcribe_wav
    module.stt_config=lambda:"local"
    module.transcribe_wav=lambda data,url:"Ada" if data==raw.getvalue() else ""
    try:
        with c.websocket_connect("/ws/intake") as ws:
            sid=ws.receive_json()["session_id"]
            ws.send_bytes(b"bad")
            assert ws.receive_json()["type"]=="error"
            ws.send_bytes(raw.getvalue())
            assert ws.receive_json()["state"]=="request"
        assert sid not in module.sessions
    finally:
        module.stt_config,module.transcribe_wav=old_config,old_transcribe

