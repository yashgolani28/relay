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
