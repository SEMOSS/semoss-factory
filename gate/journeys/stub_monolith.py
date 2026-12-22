#!/usr/bin/env python3
"""A tiny stand-in for Monolith, used only to test smoke.py itself.

It answers the endpoints the journeys call, the way Monolith does: health probes, the
CSRF fetch, native sign-in, the signed-in login list and runPixel for the pixels the journeys send. LLM
pixels are forwarded to FAKE_LLM_URL, so the model journey's network path is real.
Set STUB_FAIL_PIXEL to a pixel name to make that pixel return an ERROR, which checks
that smoke.py reports a failure. It proves nothing about SEMOSS.
"""
import json
import os
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

FAKE_LLM = os.environ.get("FAKE_LLM_URL", "http://fake-llm:8000/v1")
FAIL = os.environ.get("STUB_FAIL_PIXEL", "")
SESSIONS, USERS, PROJECTS, ENGINES = {}, {}, {}, {}
TOKEN = "stub-csrf-token"
# Like Monolith's NoUserExistsFilter: until an admin exists, every /api call except the
# config ones is answered with 302 to the setup page. SMSS_INITIAL_ADMIN names one.
INITIAL_ADMIN = os.environ.get("SMSS_INITIAL_ADMIN", "")
OPEN_WITHOUT_USERS = {"/Monolith/api/config", "/Monolith/api/config/fetchCsrf"}


def needs_admin(path):
    return (not INITIAL_ADMIN and path.startswith("/Monolith/api/")
            and path not in OPEN_WITHOUT_USERS)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _session(self):
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "JSESSIONID" and v in SESSIONS:
                return v
        return None

    def _send(self, code, body, extra=None, new_session=False):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        if new_session:
            sid = uuid.uuid4().hex
            SESSIONS[sid] = None
            # Secure, as Monolith marks its session cookie, so the journeys must send it back
            self.send_header("Set-Cookie", f"JSESSIONID={sid}; Path=/Monolith; Secure")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        p = self.path.split("?")[0]
        if needs_admin(p):
            self._send(302, {"errorMessage": "Need to redirect to /setAdmin/"})
            return
        if p == "/Monolith/health/ready":
            self._send(200, {"status": "READY", "startupComplete": True})
        elif p == "/Monolith/health/details":
            self._send(200, {"status": "UP", "resources": {"LocalMasterDatabase": "UP", "security": "UP"}})
        elif p == "/Monolith/api/config/fetchCsrf":
            self._send(200, True, {"X-CSRF-Token": TOKEN}, new_session=self._session() is None)
        elif p == "/Monolith/api/auth/logins":
            sid = self._session()
            user = SESSIONS.get(sid) if sid else None
            self._send(200, {"NATIVE": "E2E Smoke"} if user else {})
        else:
            self._send(404, {"errorMessage": "not found"})

    def do_POST(self):
        p = self.path.split("?")[0]
        if needs_admin(p):
            self._send(302, {"errorMessage": "Need to redirect to /setAdmin/"})
            return
        if self.headers.get("X-CSRF-Token") != TOKEN:
            self._send(403, {"errorMessage": "CSRF token missing"})
            return
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        sid = self._session()
        if p == "/Monolith/api/auth/createUser":
            f = {k: v[0] for k, v in parse_qs(raw).items()}
            USERS.setdefault(f["username"], f["password"])
            self._send(200, {"success": True})
        elif p == "/Monolith/api/auth/login":
            f = {k: v[0] for k, v in parse_qs(raw).items()}
            if USERS.get(f.get("username")) == f.get("password") and sid:
                SESSIONS[sid] = f["username"]
                self._send(200, {"success": True})
            else:
                self._send(401, {"errorMessage": "bad login"})
        elif p == "/Monolith/api/engine/runPixel":
            if not sid or not SESSIONS.get(sid):
                self._send(401, {"errorMessage": "not signed in"})
                return
            body = json.loads(raw)
            expr = body["expression"]
            name = expr.split("(")[0]
            if FAIL and name == FAIL:
                out, types = "stub failure", ["ERROR"]
            elif name == "MyEngines":
                out, types = list(ENGINES.values()), ["OPERATION"]
            elif name == "CreateProject":
                pname = expr.split('project=["')[1].split('"')[0]
                pid = uuid.uuid4().hex
                PROJECTS[pid] = pname
                out, types = {"project_id": pid, "project_name": pname}, ["MARKET_PLACE_ADDITION"]
            elif name == "MyProjects":
                out, types = [{"project_id": k, "project_name": v} for k, v in PROJECTS.items()], ["OPERATION"]
            elif name == "DeleteProject":
                PROJECTS.pop(expr.split('project=["')[1].split('"')[0], None)
                out, types = True, ["DELETE_PROJECT"]
            elif name == "CreateModelEngine":
                eid = uuid.uuid4().hex
                ENGINES[eid] = {"engine_id": eid}
                out, types = {"engine_id": eid}, ["MARKET_PLACE_ADDITION"]
            elif name == "LLM":
                command = expr.split('command=["')[1].split('"')[0]
                req = urllib.request.Request(FAKE_LLM + "/chat/completions", method="POST",
                                             data=json.dumps({"model": "fake-model", "messages": [
                                                 {"role": "user", "content": command}]}).encode(),
                                             headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=10) as r:
                    text = json.load(r)["choices"][0]["message"]["content"]
                out, types = {"response": text}, ["OPERATION"]
            else:
                out, types = f"unknown pixel {name}", ["INVALID_SYNTAX"]
            self._send(200, {"insightID": body.get("insightId") if body.get("insightId") != "new" else uuid.uuid4().hex,
                             "pixelReturn": [{"pixelExpression": expr, "output": out, "operationType": types}]})
        else:
            self._send(404, {"errorMessage": "not found"})


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8080"))), H).serve_forever()
