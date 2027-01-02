import re
import json
import os
import base64
import binascii
import wave
from io import BytesIO
from urllib.parse import urlsplit
import httpx
from threading import RLock
from time import monotonic
from uuid import uuid4
from starlette.concurrency import run_in_threadpool
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import ValidationError
from pydantic import BaseModel, Field
app=FastAPI(title="Relay",version="0.1.0")
sessions={}
lock=RLock()
SESSION_TTL=1800
MAX_SESSIONS=1000

def prune_sessions():
    now=monotonic()
    for sid in [key for key,value in sessions.items() if value["expires"]<=now]:
        sessions.pop(sid,None)
class Turn(BaseModel):
    session_id: str=Field(min_length=1,max_length=100)
    message: str=Field(min_length=1,max_length=1000)
@app.post("/sessions")
def create():
    sid=str(uuid4())
    with lock:
        prune_sessions()
        if len(sessions)>=MAX_SESSIONS:
            raise HTTPException(503,"Session capacity reached")
        sessions[sid]={"state":"name","data":{},"revision":0,"expires":monotonic()+SESSION_TTL}
    return {"session_id":sid,"reply":"What is your name?"}
@app.post("/turn")
def turn(t:Turn):
    with lock:
        prune_sessions()
        if t.session_id not in sessions: raise HTTPException(404,"Unknown session")
        s=sessions[t.session_id]
        message=t.message.strip()
        if not message: raise HTTPException(422,"Message is empty")
        s["expires"]=monotonic()+SESSION_TTL
        s["revision"]+=1
        if s["state"]=="declined": return {"reply":"Request discarded.","state":"done","handoff":None}
        if s["state"]=="done": return {"reply":"Intake already complete.","state":"done","handoff":dict(s["data"])}
        if s["state"]=="name":
            s["data"]["name"]=message;s["state"]="request";reply="How can we help?"
        elif s["state"]=="request":
            s["data"]["request"]=message;s["state"]="contact";reply="What is your email address?"
        elif s["state"]=="contact":
            if not re.fullmatch(r"[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+",message):
                return {"reply":"Please enter a valid email address.","state":"contact"}
            s["data"]["email"]=message;s["state"]="confirm";reply="May we send this request to our support team? Reply yes or no."
        elif message.lower()=="yes":
            s["state"]="done";return {"reply":"Request recorded for handoff.","state":"done","handoff":dict(s["data"])}
        elif message.lower()=="no":
            s["data"].clear();s["state"]="declined";return {"reply":"Request discarded.","state":"done","handoff":None}
        else: reply="Please reply yes or no."
        return {"reply":reply,"state":s["state"]}

@app.delete("/sessions/{session_id}")
def forget(session_id: str):
    """Discard the in-memory conversation and any recorded handoff."""
    with lock:
        if sessions.pop(session_id,None) is None:
            raise HTTPException(404,"Unknown session")
    return {"deleted":True}

@app.websocket("/ws/intake")
async def intake_socket(ws: WebSocket):
    # Native local clients can omit Origin; browser cross-origin access is rejected.
    origin=ws.headers.get("origin")
    if origin and origin not in {"http://127.0.0.1:8000","http://localhost:8000"}:
        await ws.close(code=1008)
        return
    try:
        session=create()
    except HTTPException:
        await ws.close(code=1013)
        return
    await ws.accept()
    sid=session["session_id"]
    try:
        await ws.send_json({"type":"session",**session})
        while True:
            frame=await ws.receive()
            if frame["type"]=="websocket.disconnect":
                break
            binary=frame.get("bytes")
            if binary is not None:
                if len(binary)>750_000:
                    await ws.close(code=1009)
                    return
                raw=json.dumps({"type":"voice","session_id":sid,
                    "wav_base64":base64.b64encode(binary).decode("ascii")})
            else:
                raw=frame.get("text") or ""
            if len(raw)>1_005_000:
                await ws.close(code=1009)
                return
            try:
                envelope=json.loads(raw)
                if not isinstance(envelope,dict):
                    raise ValueError("Invalid frame")
                kind=envelope.pop("type","text")
                if kind=="voice":
                    data=VoiceTurn.model_validate(envelope)
                elif kind=="text" and len(raw)<=4096:
                    data=Turn.model_validate(envelope)
                else:
                    raise ValueError("Invalid frame")
                if data.session_id!=sid:
                    raise HTTPException(403,"Session mismatch")
                result=await run_in_threadpool(voice_turn,data) if kind=="voice" else turn(data)
                await ws.send_json({"type":"reply",**result})
            except (ValidationError,ValueError):
                await ws.send_json({"type":"error","detail":"Invalid turn"})
            except HTTPException as exc:
                await ws.send_json({"type":"error","detail":exc.detail})
    except WebSocketDisconnect:
        pass
    finally:
        with lock:
            sessions.pop(sid,None)


class VoiceTurn(BaseModel):
    session_id: str=Field(min_length=1,max_length=100)
    wav_base64: str=Field(min_length=1,max_length=1_000_000)
    synthesize_reply: bool=False

def decode_audio(encoded):
    try:
        data=base64.b64decode(encoded,validate=True)
        if len(data)>750_000:
            raise ValueError("Too large")
        with wave.open(BytesIO(data),"rb") as wav:
            rate=wav.getframerate()
            frames=wav.getnframes()
            if wav.getnchannels()!=1 or wav.getsampwidth()!=2 or rate not in (16000,24000,32000) or not 0<frames<=rate*10:
                raise ValueError("Unsupported format or duration")
            if len(wav.readframes(frames))!=frames*2:
                raise ValueError("Truncated audio")
        return data
    except (ValueError,binascii.Error,wave.Error,EOFError):
        raise HTTPException(422,"Use a complete mono 16-bit PCM WAV, 16/24/32 kHz, at most 10 seconds")

def local_speech_url(variable):
    url=os.getenv(variable,"")
    if not url:
        return None
    try:
        parts=urlsplit(url)
        if parts.scheme!="http" or parts.hostname not in {"127.0.0.1","::1"} or not parts.port or parts.username or parts.password or parts.query or parts.fragment:
            return None
    except ValueError:
        return None
    return url

def stt_config():
    return local_speech_url("RELAY_STT_URL")

def transcribe_wav(data,url):
    try:
        with httpx.Client(timeout=httpx.Timeout(20,connect=3),follow_redirects=False,trust_env=False) as client:
            raw=bytearray()
            with client.stream("POST",url,files={"file":("turn.wav",data,"audio/wav")}) as response:
                response.raise_for_status()
                for chunk in response.iter_bytes():
                    if len(raw)+len(chunk)>16_000:
                        raise ValueError("Transcription response exceeds limit")
                    raw.extend(chunk)
            transcript=json.loads(raw)["text"]
            if not isinstance(transcript,str) or not transcript.strip() or len(transcript)>1000:
                raise ValueError("Invalid transcription")
            return transcript.strip()
    except (httpx.HTTPError,ValueError,TypeError,KeyError):
        raise HTTPException(503,"Local speech recognition unavailable") from None

@app.post("/voice/turn")
def voice_turn(request:VoiceTurn):
    # Explicit opt-in local STT only; no remote services or recording persistence.
    with lock:
        prune_sessions()
        session=sessions.get(request.session_id)
        if session is None:
            raise HTTPException(404,"Unknown session")
        if session["state"] in {"done","declined"}:
            raise HTTPException(409,"Intake already closed")
        state=session["state"]
        revision=session["revision"]
    config=stt_config()
    if config is None:
        raise HTTPException(503,"Local speech recognition is not configured")
    audio=decode_audio(request.wav_base64)
    transcript=transcribe_wav(audio,config)
    # Keep check and transition atomic; never auto-approve via audio.
    with lock:
        prune_sessions()
        current=sessions.get(request.session_id)
        if current is not session or current["state"]!=state or current["revision"]!=revision:
            raise HTTPException(409,"Session changed during transcription")
        if state=="confirm":
            current["revision"]+=1
            result={"reply":"Please confirm by text.","state":"confirm"}
        else:
            result=turn(Turn(session_id=request.session_id,message=transcript))
    result={"transcript":transcript,**result}
    if request.synthesize_reply:
        try:
            wav=speak(SpeechRequest(text=result["reply"]))
            result["reply_wav_base64"]=base64.b64encode(wav.body).decode("ascii")
        except HTTPException:
            # The intake has already advanced. Return the text, not a retryable
            # error that could cause a caller to apply the same turn twice.
            result["speech_error"]="Local speech synthesis unavailable"
    return result

class SpeechRequest(BaseModel):
    text: str = Field(min_length=1,max_length=500)

@app.post("/voice/speak")
def speak(request: SpeechRequest):
    """Synthesize a prompt via an explicitly configured loopback provider."""
    from fastapi.responses import Response
    text=request.text.strip()
    if not text:
        raise HTTPException(422,"Text is empty")
    url=local_speech_url("RELAY_TTS_URL")
    if url is None:
        raise HTTPException(503,"Local speech synthesis is not configured")
    try:
        data=bytearray()
        with httpx.Client(timeout=httpx.Timeout(20,connect=3),follow_redirects=False,trust_env=False) as client:
            with client.stream("POST",url,json={"text":text}) as upstream:
                upstream.raise_for_status()
                for chunk in upstream.iter_bytes():
                    if len(data)+len(chunk)>750_000:
                        raise ValueError("Audio exceeds limit")
                    data.extend(chunk)
        decode_audio(base64.b64encode(data).decode("ascii"))
    except (httpx.HTTPError,ValueError,HTTPException):
        raise HTTPException(503,"Local speech synthesis unavailable") from None
    return Response(bytes(data),media_type="audio/wav",headers={"Cache-Control":"no-store"})
