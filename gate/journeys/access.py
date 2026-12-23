#!/usr/bin/env python3
"""Test users, teams and shared resources, and the journeys that check who can use what.

Every run starts from an empty server, so this builds the same starter set each time,
through SEMOSS's own API, the way a person would in the UI:

  people   e2e-admin     the first admin (the server names it with SMSS_INITIAL_ADMIN,
                         and signing up as it turns it into a native admin)
           e2e-owner     creates the project and the model
           e2e-editor    in the team factory-editors
           e2e-reader    in the team factory-readers, and given Read-Only on the project
           e2e-outsider  in no team and given nothing
  teams    factory-editors, factory-readers (custom teams; only an admin can make one)
  things   a project (CODE), a model pointed at the fake model server, and a file store
           (local file system storage, which only an admin can make)

Who gets what is in GRANTS, and what each person should then see is in EXPECTED. The
journeys check every cell of EXPECTED, then that people below a level are refused the
changes above it, and that taking someone out of a team takes their access away.

Settings come from the environment, as for smoke.py:
  SEMOSS_URL, E2E_PASSWORD, E2E_MODEL_ENDPOINT, ACCESS_JUNIT (default access-junit.xml)
  E2E_SET_NAME, E2E_STORE_ROOT   only for the base database job; see gate/base/
"""
import json
import os
import sys
import time
import traceback
import urllib.request
import uuid
from xml.sax.saxutils import escape

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import smoke  # noqa: E402

Fail = smoke.Fail
PASSWORD = smoke.PASSWORD
MODEL_ENDPOINT = smoke.MODEL_ENDPOINT or "http://fake-llm:8000/v1"
JUNIT = os.environ.get("ACCESS_JUNIT", "access-junit.xml")
# The base database job names its starter set "base" and keeps the file store's folder where
# the base's files are packed from. Every other run makes up names of its own.
RUN_ID = os.environ.get("E2E_SET_NAME") or uuid.uuid4().hex[:8]
STORE_ROOT = os.environ.get("E2E_STORE_ROOT", "/opt/semosshome")

PEOPLE = ["e2e-admin", "e2e-owner", "e2e-editor", "e2e-reader", "e2e-outsider"]
TEAMS = {"factory-editors": ["e2e-editor"], "factory-readers": ["e2e-reader"]}

# (resource, who gives it, to whom, kind, level). "team" grants go through the admin API,
# which takes a level as its number; the calls that share with a person take its name.
LEVEL_ID = {"OWNER": "1", "EDIT": "2", "READ_ONLY": "3"}
GRANTS = [
    ("project", "admin", "factory-editors", "team", "EDIT"),
    ("project", "owner", "e2e-reader", "user", "READ_ONLY"),
    ("model", "admin", "factory-readers", "team", "READ_ONLY"),
    ("store", "admin", "e2e-owner", "user", "READ_ONLY"),
]

# What each person's level should be afterwards. None means no access at all.
EXPECTED = {
    "project": {"e2e-owner": "OWNER", "e2e-editor": "EDIT", "e2e-reader": "READ_ONLY", "e2e-outsider": None},
    "model": {"e2e-owner": "OWNER", "e2e-editor": None, "e2e-reader": "READ_ONLY", "e2e-outsider": None},
    "store": {"e2e-owner": "READ_ONLY", "e2e-editor": None, "e2e-reader": None, "e2e-outsider": None},
}

LEVEL_PATH = {"project": ("/api/auth/project/getUserProjectPermission", "projectId"),
              "model": ("/api/auth/engine/getUserEnginePermission", "engineId"),
              "store": ("/api/auth/engine/getUserEnginePermission", "engineId")}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Report a redirect instead of following it. A server that has lost the session
    redirects to its sign-in page, at the container's own port (8080), which is not
    reachable from the runner; followed, that reads as a refused connection, and a
    redirect must never be taken for "no access"."""

    def redirect_request(self, *args, **kwargs):
        return None


def client():
    c = smoke.Client()
    c.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(c.jar), NoRedirect())
    return c


def signed_in(c):
    _, logins, _ = c.call("GET", "/api/auth/logins")
    return isinstance(logins, dict) and "NATIVE" in logins


def sign_in(user):
    """A client signed in as one person, registering them first."""
    c = client()
    c.fetch_csrf()
    c.call("POST", "/api/auth/createUser",
           form={"username": user, "name": user, "password": PASSWORD,
                 "email": f"{user}@example.invalid"}, ok=(200, 400))
    _, body, _ = c.call("POST", "/api/auth/login",
                        form={"username": user, "password": PASSWORD, "disableRedirect": "true"})
    if isinstance(body, dict) and body.get("errorMessage"):
        raise Fail(f"{user} could not sign in: {body['errorMessage']}")
    c.fetch_csrf()
    _, logins, _ = c.call("GET", "/api/auth/logins")
    if not isinstance(logins, dict) or "NATIVE" not in logins:
        raise Fail(f"{user} is not signed in after login: {str(logins)[:200]}")
    return c


def new_id(out, *keys):
    o = out["pixelReturn"][0].get("output") or {}
    if isinstance(o, dict):
        for k in keys:
            if o.get(k):
                return o[k]
    raise Fail(f"no id ({', '.join(keys)}) in output: {str(o)[:300]}")


def level(c, resource, rid):
    path, param = LEVEL_PATH[resource]
    status, body, _ = c.call("GET", f"{path}?{param}={rid}", ok=(200, 400, 401, 403))
    if status == 401:
        raise Fail(f"the session was lost while reading {resource} (401)")
    if status != 200:
        return None
    return body.get("permission") if isinstance(body, dict) else None


# ------------------------------------------------------------------ seed

def seed(state):
    """The starter set is built: five people, two teams, a project, a model and a file store."""
    clients = state["clients"]
    for user in PEOPLE:
        clients[user] = sign_in(user)
    admin, owner = clients["e2e-admin"], clients["e2e-owner"]
    _, is_admin, _ = admin.call("GET", "/api/auth/admin/user/isAdminUser", ok=(200, 401, 403))
    if is_admin is not True and not (isinstance(is_admin, dict) and is_admin.get("admin")):
        raise Fail(f"e2e-admin is not an admin after claiming the first admin: {str(is_admin)[:200]}")

    for team, members in TEAMS.items():
        admin.call("POST", "/api/auth/admin/group/addGroup",
                   form={"groupId": team, "type": "CUSTOM", "description": "factory test team"})
        for m in members:
            admin.call("POST", "/api/auth/admin/group/addGroupMember",
                       form={"groupId": team, "userId": m, "type": "NATIVE"})

    ids = state["ids"]
    ids["project"] = new_id(owner.pixel(
        f'CreateProject(project=["factory-project-{RUN_ID}"], projectType=["CODE"], global=[false]);'),
        "project_id", "projectId")
    details = {"MODEL_TYPE": "OPEN_AI", "MODEL": "fake-model", "ENDPOINT": MODEL_ENDPOINT,
               "OPEN_AI_KEY": "not-a-real-key", "VAR_NAME": "factoryModel",
               "INIT_MODEL_ENGINE": "import genai_client;${VAR_NAME} = genai_client.OpenAiClient("
                                    "api_key='${OPEN_AI_KEY}', endpoint='${ENDPOINT}', model_name='${MODEL}')"}
    ids["model"] = new_id(owner.pixel(
        f'CreateModelEngine(catalogName=["factory-model-{RUN_ID}"], modelDetails=[{json.dumps(details)}], global=[false]);'),
        "engine_id", "database_id")
    store = {"STORAGE_TYPE": "LOCAL_FILE_SYSTEM", "PATH_PREFIX": f"{STORE_ROOT}/factory-store-{RUN_ID}"}
    ids["store"] = new_id(admin.pixel(
        f'CreateStorageEngine(storage=["factory-store-{RUN_ID}"], storageDetails=[{json.dumps(store)}], global=[false]);'),
        "engine_id", "database_id")

    for resource, giver, to, kind, lvl in GRANTS:
        c = clients["e2e-admin" if giver == "admin" else "e2e-owner"]
        rid = ids[resource]
        if kind == "team":
            if resource == "project":
                c.call("POST", "/api/auth/admin/group/addGroupProjectPermission",
                       form={"groupId": to, "type": "CUSTOM", "projectId": rid, "permission": LEVEL_ID[lvl]})
            else:
                c.call("POST", "/api/auth/admin/group/addGroupEnginePermission",
                       form={"groupId": to, "type": "CUSTOM", "engineId": rid, "permission": LEVEL_ID[lvl]})
        elif resource == "project":
            c.call("POST", "/api/auth/project/addProjectUserPermission",
                   form={"projectId": rid, "id": to, "type": "NATIVE", "permission": lvl})
        else:
            c.call("POST", "/api/auth/engine/addEngineUserPermission",
                   form={"engineId": rid, "id": to, "type": "NATIVE", "permission": lvl})


# --------------------------------------------------------------- journeys

def a_levels_match(state):
    """Each person has exactly the level the starter set gives them on each thing, and no more."""
    lost = [u for u in EXPECTED["project"] if not signed_in(state["clients"][u])]
    if lost:
        raise Fail(f"not signed in any more, so no level can be read: {', '.join(lost)}")
    wrong = []
    for resource, row in EXPECTED.items():
        for user, want in row.items():
            got = level(state["clients"][user], resource, state["ids"][resource])
            if got != want:
                wrong.append(f"{user} on {resource}: expected {want or 'no access'}, got {got or 'no access'}")
    if wrong:
        raise Fail("; ".join(wrong))


def a_lists_hide_what_is_not_shared(state):
    """The outsider's own lists of projects and engines leave out everything they were not given."""
    c = state["clients"]["e2e-outsider"]
    seen = json.dumps(c.pixel("MyProjects();")) + json.dumps(c.pixel("MyEngines();"))
    leaked = [r for r, rid in state["ids"].items() if rid in seen]
    if leaked:
        raise Fail(f"the outsider's lists show: {', '.join(leaked)}")


def a_reader_cannot_share(state):
    """A Read-Only person cannot give anyone access to the project."""
    c = state["clients"]["e2e-reader"]
    status, body, _ = c.call("POST", "/api/auth/project/addProjectUserPermission",
                             form={"projectId": state["ids"]["project"], "id": "e2e-outsider",
                                   "type": "NATIVE", "permission": "READ_ONLY"}, ok=(200, 400, 401, 403))
    if status == 200:
        raise Fail("the reader was allowed to share the project")
    if status != 403:
        raise Fail(f"the share was not refused for lack of permission: got {status} {str(body)[:200]}")
    if level(state["clients"]["e2e-outsider"], "project", state["ids"]["project"]) is not None:
        raise Fail("the outsider has access to the project after the reader's refused share")


def a_editor_cannot_make_an_owner(state):
    """An editor can share, but cannot give anyone Author (owner) access."""
    c = state["clients"]["e2e-editor"]
    status, body, _ = c.call("POST", "/api/auth/project/addProjectUserPermission",
                          form={"projectId": state["ids"]["project"], "id": "e2e-outsider",
                                "type": "NATIVE", "permission": "OWNER"}, ok=(200, 400, 401, 403))
    if status == 200 or level(state["clients"]["e2e-outsider"], "project", state["ids"]["project"]) == "OWNER":
        raise Fail("the editor was allowed to make the outsider an owner of the project")
    if status != 403:
        raise Fail(f"giving Author access was not refused for lack of permission: got {status} {str(body)[:200]}")


def a_leaving_a_team_takes_access_away(state):
    """When the admin takes the reader out of factory-readers, the reader loses the model."""
    state["clients"]["e2e-admin"].call("POST", "/api/auth/admin/group/deleteGroupMember",
                                       form={"groupId": "factory-readers", "userId": "e2e-reader", "type": "NATIVE"})
    got = level(state["clients"]["e2e-reader"], "model", state["ids"]["model"])
    if got is not None:
        raise Fail(f"the reader still has {got} on the model after leaving factory-readers")


CHECKS = [seed, a_levels_match, a_lists_hide_what_is_not_shared, a_reader_cannot_share,
          a_editor_cannot_make_an_owner, a_leaving_a_team_takes_access_away]


def main():
    if not PASSWORD:
        print("E2E_PASSWORD is not set", file=sys.stderr)
        sys.exit(2)
    smoke.wait_ready(client())
    state = {"clients": {}, "ids": {}}
    results = []
    for check in CHECKS:
        start = time.time()
        if check is not seed and results and results[0][3]:
            results.append((check.__name__, check.__doc__, 0.0, "skipped: the seed step failed"))
            print(f"SKIP {check.__name__}", flush=True)
            continue
        try:
            check(state)
            results.append((check.__name__, check.__doc__, time.time() - start, None))
            print(f"PASS {check.__name__} ({time.time() - start:.1f}s)", flush=True)
        except Exception as e:
            detail = str(e) if isinstance(e, Fail) else traceback.format_exc(limit=3)
            results.append((check.__name__, check.__doc__, time.time() - start, detail))
            print(f"FAIL {check.__name__}: {detail}", flush=True)
    failures = sum(1 for r in results if r[3])
    with open(JUNIT, "w") as f:
        f.write(f'<testsuite name="semoss-access" tests="{len(results)}" failures="{failures}">\n')
        for name, doc, secs, err in results:
            f.write(f'  <testcase classname="access" name="{name}" time="{secs:.2f}">')
            if err:
                f.write(f'<failure message="{escape(err[:200], {chr(34): "&quot;"})}">{escape(err)}</failure>')
            f.write("</testcase>\n")
        f.write("</testsuite>\n")
    print(f"{len(results) - failures} passed, {failures} failed", flush=True)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
