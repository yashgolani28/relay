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
