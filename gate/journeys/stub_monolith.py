#!/usr/bin/env python3
"""A tiny stand-in for Monolith, used only to test the factory's own journeys.

It answers the endpoints the journeys call, the way Monolith does: health probes, the
CSRF fetch, native sign-up and sign-in, the signed-in login list, runPixel for the pixels the journeys
send, and the user, team and sharing endpoints that access.py uses, with SEMOSS's rules
on who may change what (see Semoss's src/prerna/auth/access/AGENTS.md). LLM pixels are
forwarded to FAKE_LLM_URL, so the model journey's network path is real. It proves
nothing about SEMOSS.

Settings for checking that the journeys catch a fault:
  STUB_FAIL_PIXEL=<name>              that pixel returns an ERROR
  SMSS_INITIAL_ADMIN unset or empty   every /api call is redirected, as on a fresh server
  STUB_LEAK=outsider-reads            everyone gets Read-Only on everything (a leak)
  STUB_LEAK=reader-can-share          sharing skips the caller's own level (a leak)
"""
import json
import os
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

FAKE_LLM = os.environ.get("FAKE_LLM_URL", "http://fake-llm:8000/v1")
FAIL = os.environ.get("STUB_FAIL_PIXEL", "")
LEAK = os.environ.get("STUB_LEAK", "")
TOKEN = "stub-csrf-token"
# Like Monolith's NoUserExistsFilter: until an admin exists, every /api call except the
# config ones is answered with 302 to the setup page. SMSS_INITIAL_ADMIN names one, and
# signing up under that id claims the account.
INITIAL_ADMIN = os.environ.get("SMSS_INITIAL_ADMIN", "")
OPEN_WITHOUT_USERS = {"/Monolith/api/config", "/Monolith/api/config/fetchCsrf"}

SESSIONS, USERS = {}, {}
NAMES = {}                       # resource id -> name
KINDS = {}                       # resource id -> "project" or "engine"
GRANTS = {}                      # resource id -> {"users": {user: level}, "teams": {team: level}}
TEAMS = {}                       # team -> set of members
RANK = {"READ_ONLY": 1, "EDIT": 2, "OWNER": 3}


def needs_admin(path):
    return (not INITIAL_ADMIN and path.startswith("/Monolith/api/")
            and path not in OPEN_WITHOUT_USERS)


def is_admin(user):
    return bool(INITIAL_ADMIN) and user == INITIAL_ADMIN


def level_of(user, rid):
    if rid not in GRANTS:
        return None
    g = GRANTS[rid]
    levels = [g["users"].get(user)] + [lvl for t, lvl in g["teams"].items() if user in TEAMS.get(t, set())]
    levels = [lvl for lvl in levels if lvl]
    if not levels:
        return "READ_ONLY" if LEAK == "outsider-reads" else None
    return max(levels, key=RANK.get)


def create(kind, name, owner):
    rid = uuid.uuid4().hex
    NAMES[rid], KINDS[rid] = name, kind
    GRANTS[rid] = {"users": {owner: "OWNER"}, "teams": {}}
    return rid


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _session(self):
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "JSESSIONID" and v in SESSIONS:
                return v
        return None

    def _user(self):
        sid = self._session()
        return SESSIONS.get(sid) if sid else None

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
        url = urlsplit(self.path)
        p, q = url.path, {k: v[0] for k, v in parse_qs(url.query).items()}
        if needs_admin(p):
            self._send(302, {"errorMessage": "Need to redirect to /setAdmin/"})
        elif p == "/Monolith/health/ready":
            self._send(200, {"status": "READY", "startupComplete": True})
        elif p == "/Monolith/health/details":
            self._send(200, {"status": "UP", "resources": {"LocalMasterDatabase": "UP", "security": "UP"}})
        elif p == "/Monolith/api/config/fetchCsrf":
            self._send(200, True, {"X-CSRF-Token": TOKEN}, new_session=self._session() is None)
        elif p == "/Monolith/api/auth/logins":
            user = self._user()
            self._send(200, {"NATIVE": user} if user else {})
        elif p == "/Monolith/api/auth/admin/user/isAdminUser":
            user = self._user()
            self._send(200, is_admin(user)) if user else self._send(401, {"errorMessage": "User session is invalid"})
        elif p in ("/Monolith/api/auth/project/getUserProjectPermission",
                   "/Monolith/api/auth/engine/getUserEnginePermission"):
            user = self._user()
            rid = q.get("projectId") or q.get("engineId")
            lvl = level_of(user, rid) if user else None
            if lvl:
                self._send(200, {"permission": lvl})
            else:
                self._send(403, {"errorMessage": "User does not have access"})
        else:
            self._send(404, {"errorMessage": "not found"})

    def do_POST(self):
        p = urlsplit(self.path).path
        if needs_admin(p):
            self._send(302, {"errorMessage": "Need to redirect to /setAdmin/"})
            return
        if self.headers.get("X-CSRF-Token") != TOKEN:
            self._send(403, {"errorMessage": "CSRF token missing"})
            return
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        sid = self._session()
        user = SESSIONS.get(sid) if sid else None
        f = {k: v[0] for k, v in parse_qs(raw).items()}
        if p == "/Monolith/api/auth/createUser":
            if f["username"] in USERS:
                self._send(400, {"errorMessage": "The user name or email aready exists."})
            else:
                USERS[f["username"]] = f["password"]
                self._send(200, {"success": "true", "username": f["username"]})
        elif p == "/Monolith/api/auth/login":
            if USERS.get(f.get("username")) == f.get("password") and sid:
                SESSIONS[sid] = f["username"]
                self._send(200, {"success": True})
            else:
                self._send(401, {"errorMessage": "bad login"})
        elif not user:
            self._send(401, {"errorMessage": "User session is invalid"})
        elif p.startswith("/Monolith/api/auth/admin/group/"):
            self._admin_group(p.rsplit("/", 1)[1], f, user)
        elif p in ("/Monolith/api/auth/project/addProjectUserPermission",
                   "/Monolith/api/auth/engine/addEngineUserPermission"):
            rid = f.get("projectId") or f.get("engineId")
            mine, wanted = level_of(user, rid), f.get("permission")
            if wanted not in RANK:
                self._send(400, {"errorMessage": "Unknown permission"})
            elif LEAK != "reader-can-share" and RANK.get(mine, 0) < RANK["EDIT"]:
                self._send(403, {"errorMessage": "You need Editor access to share this"})
            elif LEAK != "reader-can-share" and wanted == "OWNER" and mine != "OWNER":
                self._send(403, {"errorMessage": "Cannot give owner level access to this project since you are not currently an owner."})
            else:
                GRANTS[rid]["users"][f["id"]] = wanted
                self._send(200, {"success": True})
        elif p == "/Monolith/api/engine/runPixel":
            self._pixel(json.loads(raw), user)
        else:
            self._send(404, {"errorMessage": "not found"})

    def _admin_group(self, action, f, user):
        if not is_admin(user):
            self._send(403, {"errorMessage": "User is not an admin"})
            return
        team = f.get("groupId")
        if action == "addGroup":
            if team in TEAMS:
                self._send(400, {"errorMessage": f"Group {team} already exists"})
                return
            TEAMS[team] = set()
        elif action == "addGroupMember":
            TEAMS[team].add(f["userId"])
        elif action == "deleteGroupMember":
            TEAMS[team].discard(f["userId"])
        elif action in ("addGroupProjectPermission", "addGroupEnginePermission"):
            rid = f.get("projectId") or f.get("engineId")
            # SEMOSS takes a team's level as its number here, not its name
            level = {"1": "OWNER", "2": "EDIT", "3": "READ_ONLY"}.get(f.get("permission"))
            if not level:
                self._send(400, {"errorMessage": f"Must pass a valid integer value. Received value = {f.get('permission')}"})
                return
            GRANTS[rid]["teams"][team] = level
        else:
            self._send(404, {"errorMessage": "not found"})
            return
        self._send(200, {"success": True})

    def _pixel(self, body, user):
        expr = body["expression"]
        name = expr.split("(")[0]

        def arg(key):
            return expr.split(f'{key}=["')[1].split('"')[0]

        def mine(kind):
            return [{"project_id" if kind == "project" else "engine_id": rid, "name": NAMES[rid]}
                    for rid in GRANTS if KINDS[rid] == kind and level_of(user, rid)]

        if FAIL and name == FAIL:
            out, types = "stub failure", ["ERROR"]
        elif name == "MyEngines":
            out, types = mine("engine"), ["OPERATION"]
        elif name == "MyProjects":
            out, types = [dict(r, project_name=r["name"]) for r in mine("project")], ["OPERATION"]
        elif name == "CreateProject":
            pid = create("project", arg("project"), user)
            out, types = {"project_id": pid, "project_name": NAMES[pid]}, ["MARKET_PLACE_ADDITION"]
        elif name == "DeleteProject":
            pid = arg("project")
            if level_of(user, pid) == "OWNER":
                GRANTS.pop(pid, None)
                out, types = True, ["DELETE_PROJECT"]
            else:
                out, types = "You do not own this project", ["ERROR"]
        elif name == "CreateModelEngine":
            eid = create("engine", arg("catalogName"), user)
            out, types = {"engine_id": eid}, ["MARKET_PLACE_ADDITION"]
        elif name == "CreateStorageEngine":
            if not is_admin(user):
                out, types = "Only an admin can create a local file system storage engine", ["ERROR"]
            else:
                eid = create("engine", arg("storage"), user)
                out, types = {"engine_id": eid}, ["MARKET_PLACE_ADDITION"]
        elif name == "LLM":
            command = arg("command")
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


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8080"))), H).serve_forever()
