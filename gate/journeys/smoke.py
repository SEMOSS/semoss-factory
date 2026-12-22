#!/usr/bin/env python3
"""API journeys for the SEMOSS end-to-end smoke gate.

Each journey goes through Monolith's HTTP API into Semoss and its databases, the way
semoss-ui does, and checks one thing a user depends on. Standard library only, so the
runner needs no install. Results go to stdout and to a JUnit XML file for CI.

Settings come from the environment:
  SEMOSS_URL        base URL of Monolith, default http://localhost:9090/Monolith
  E2E_USER, E2E_PASSWORD   a native account to create (if registration is on) and use
  E2E_MODEL_ENDPOINT       if set, also run the model journey against this
                           OpenAI-compatible endpoint (the fake-llm service in CI)
  E2E_READY_TIMEOUT        seconds to wait for /health/ready, default 600
  E2E_JUNIT                path of the JUnit XML report, default e2e-junit.xml
"""
import http.cookiejar
import json
import os
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
from xml.sax.saxutils import escape

BASE = os.environ.get("SEMOSS_URL", "http://localhost:9090/Monolith").rstrip("/")
USER = os.environ.get("E2E_USER", "e2e-smoke")
PASSWORD = os.environ.get("E2E_PASSWORD", "")
MODEL_ENDPOINT = os.environ.get("E2E_MODEL_ENDPOINT", "")
READY_TIMEOUT = int(os.environ.get("E2E_READY_TIMEOUT", "600"))
JUNIT = os.environ.get("E2E_JUNIT", "e2e-junit.xml")
RUN_ID = uuid.uuid4().hex[:8]


class Fail(Exception):
    pass


class Client:
    """One browser-like session: cookies plus the CSRF token Monolith hands out."""

    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.csrf = None

    def call(self, method, path, form=None, body=None, headers=None, ok=(200,)):
        url = BASE + path
        data = None
        hdrs = {"Accept": "application/json"}
        if form is not None:
            data = urllib.parse.urlencode(form).encode()
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        elif body is not None:
            data = json.dumps(body).encode()
            hdrs["Content-Type"] = "application/json"
        if self.csrf and method != "GET":
            hdrs["X-CSRF-Token"] = self.csrf
        hdrs.update(headers or {})
        # Monolith marks its session cookie Secure. Over this stack's plain http a browser
        # still sends it to localhost, but Python's cookie jar would not, so the flag is
        # dropped here. The stack is local and thrown away after the run.
        for cookie in self.jar:
            cookie.secure = False
        req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
        try:
            with self.opener.open(req, timeout=120) as resp:
                status, raw, rh = resp.status, resp.read(), resp.headers
        except urllib.error.HTTPError as e:
            status, raw, rh = e.code, e.read(), e.headers
        text = raw.decode("utf-8", "replace")
        try:
            payload = json.loads(text) if text else None
        except json.JSONDecodeError:
            payload = text
        if status not in ok:
            raise Fail(f"{method} {path} returned {status}: {text[:300]}")
        return status, payload, rh

    def fetch_csrf(self):
        _, _, rh = self.call("GET", "/api/config/fetchCsrf", headers={"X-CSRF-Token": "Fetch"})
        token = rh.get("X-CSRF-Token")
        if token and token.lower() != "fetch":
            self.csrf = token

    def pixel(self, expression, insight_id="new"):
        _, out, _ = self.call("POST", "/api/engine/runPixel",
                              body={"expression": expression, "insightId": insight_id})
        if not isinstance(out, dict) or "pixelReturn" not in out:
            raise Fail(f"runPixel gave no pixelReturn for {expression!r}: {str(out)[:300]}")
        for r in out["pixelReturn"]:
            types = r.get("operationType") or []
            if "ERROR" in types or "INVALID_SYNTAX" in types:
                raise Fail(f"pixel {expression!r} failed: {str(r.get('output'))[:300]}")
        return out


def wait_ready(client):
    deadline = time.time() + READY_TIMEOUT
    last = None
    while time.time() < deadline:
        try:
            status, body, _ = client.call("GET", "/health/ready", ok=(200, 503))
            last = body
            if status == 200:
                return
        except (urllib.error.URLError, ConnectionError, OSError) as e:
            last = repr(e)
        time.sleep(5)
    raise Fail(f"/health/ready not READY after {READY_TIMEOUT}s; last answer: {last}")


# ---------------------------------------------------------------- journeys

def j_server_healthy(c):
    """The server finished starting and every required system database is connected."""
    wait_ready(c)
    _, body, _ = c.call("GET", "/health/details")
    if not isinstance(body, dict) or body.get("status") != "UP":
        raise Fail(f"/health/details is not UP: {body}")


def j_sign_in(c):
    """A native user can sign in and the server knows who they are (session + security DB)."""
    if not PASSWORD:
        raise Fail("E2E_PASSWORD is not set")
    c.fetch_csrf()
    # Registration may be off or the user may exist from an earlier run; either is fine.
    c.call("POST", "/api/auth/createUser",
           form={"username": USER, "name": "E2E Smoke", "password": PASSWORD,
                 "email": f"{USER}@example.invalid"}, ok=(200, 400, 401, 403))
    _, body, _ = c.call("POST", "/api/auth/login",
                        form={"username": USER, "password": PASSWORD, "disableRedirect": "true"})
    if isinstance(body, dict) and body.get("errorMessage"):
        raise Fail(f"login refused: {body['errorMessage']}")
    c.fetch_csrf()
    # /api/auth/logins names who is signed in to this session, by login type. (whoami
    # answers with the servlet container's own principal, which a native login never sets.)
    _, logins, _ = c.call("GET", "/api/auth/logins")
    if not isinstance(logins, dict) or "NATIVE" not in logins:
        cookies = ", ".join(f"{k.name} (path {k.path})" for k in c.jar)
        raise Fail(f"no native sign-in in this session after login: {str(logins)[:300]}; "
                   f"cookies held: {cookies or 'none'}")


def j_pixel_round_trip(c):
    """semoss-ui's main call works: a pixel runs in a new insight and reads the user's engines."""
    out = c.pixel("MyEngines();")
    if not out.get("insightID"):
        raise Fail("runPixel did not open an insight")


def j_project_lifecycle(c):
    """A user can create a project, find it in their list and delete it again."""
    name = f"e2e-smoke-{RUN_ID}"
    created = c.pixel(f'CreateProject(project=["{name}"], projectType=["CODE"], global=[false]);')
    output = created["pixelReturn"][0].get("output") or {}
    project_id = (output.get("project_id") or output.get("projectId")) if isinstance(output, dict) else None
    listed = c.pixel("MyProjects();")
    if name not in json.dumps(listed):
        raise Fail(f"new project {name} is not in MyProjects")
    if project_id:
        c.pixel(f'DeleteProject(project=["{project_id}"]);')


def j_model_round_trip(c):
    """A model engine pointed at the fake model server answers through SEMOSS (no real provider)."""
    details = {
        "MODEL_TYPE": "OPEN_AI",
        "MODEL": "fake-model",
        "ENDPOINT": MODEL_ENDPOINT,
        "OPEN_AI_KEY": "not-a-real-key",
        "VAR_NAME": "e2eModel",
        "INIT_MODEL_ENGINE": "import genai_client;${VAR_NAME} = genai_client.OpenAiClient("
                             "api_key='${OPEN_AI_KEY}', endpoint='${ENDPOINT}', model_name='${MODEL}')",
    }
    created = c.pixel(f"CreateModelEngine(catalogName=[\"e2e-model-{RUN_ID}\"], "
                      f"modelDetails=[{json.dumps(details)}], global=[false]);")
    output = created["pixelReturn"][0].get("output") or {}
    engine_id = (output.get("engine_id") or output.get("database_id")) if isinstance(output, dict) else None
    if not engine_id:
        raise Fail(f"no engine id in CreateModelEngine output: {str(output)[:300]}")
    answer = c.pixel(f'LLM(engine=["{engine_id}"], command=["ping {RUN_ID}"]);')
    if f"FAKE-LLM: ping {RUN_ID}" not in json.dumps(answer):
        raise Fail(f"model answer did not come from the fake model: {str(answer)[:300]}")


JOURNEYS = [j_server_healthy, j_sign_in, j_pixel_round_trip, j_project_lifecycle]
if MODEL_ENDPOINT:
    JOURNEYS.append(j_model_round_trip)


def main():
    c = Client()
    results = []
    for j in JOURNEYS:
        start = time.time()
        try:
            j(c)
            results.append((j.__name__, j.__doc__, time.time() - start, None))
            print(f"PASS {j.__name__} ({time.time() - start:.1f}s)", flush=True)
        except Exception as e:  # report every journey, keep going
            detail = str(e) if isinstance(e, Fail) else traceback.format_exc()
            results.append((j.__name__, j.__doc__, time.time() - start, detail))
            print(f"FAIL {j.__name__}: {detail}", flush=True)
            if j is j_server_healthy:
                break  # nothing else can pass on a server that never came up
    failures = sum(1 for r in results if r[3])
    with open(JUNIT, "w") as f:
        f.write(f'<testsuite name="semoss-e2e-smoke" tests="{len(results)}" failures="{failures}">\n')
        for name, doc, secs, err in results:
            f.write(f'  <testcase classname="smoke" name="{name}" time="{secs:.2f}">')
            if err:
                f.write(f'<failure message="{escape(err[:200], {chr(34): "&quot;"})}">{escape(err)}</failure>')
            f.write("</testcase>\n")
        f.write("</testsuite>\n")
    print(f"{len(results) - failures} passed, {failures} failed", flush=True)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
