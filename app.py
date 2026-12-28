import re
from threading import Lock
from uuid import uuid4
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import ValidationError
from pydantic import BaseModel, Field
app=FastAPI(title="Relay",version="0.1.0")
sessions={}
lock=Lock()
class Turn(BaseModel):
    session_id: str=Field(min_length=1,max_length=100)
    message: str=Field(min_length=1,max_length=1000)
@app.post("/sessions")
def create():
    sid=str(uuid4())
    with lock: sessions[sid]={"state":"name","data":{}}
    return {"session_id":sid,"reply":"What is your name?"}
@app.post("/turn")
def turn(t:Turn):
    with lock:
        if t.session_id not in sessions: raise HTTPException(404,"Unknown session")
        s=sessions[t.session_id]
        message=t.message.strip()
        if not message: raise HTTPException(422,"Message is empty")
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
    await ws.accept()
    session=create()
    sid=session["session_id"]
    try:
        await ws.send_json({"type":"session",**session})
        while True:
            raw=await ws.receive_text()
            if len(raw)>4096:
                await ws.close(code=1009)
                return
            try:
                data=Turn.model_validate_json(raw)
                if data.session_id!=sid:
                    raise HTTPException(403,"Session mismatch")
                result=turn(data)
                await ws.send_json({"type":"reply",**result})
            except ValidationError:
                await ws.send_json({"type":"error","detail":"Invalid turn"})
            except HTTPException as exc:
                await ws.send_json({"type":"error","detail":exc.detail})
    except WebSocketDisconnect:
        pass
    finally:
        with lock:
            sessions.pop(sid,None)
