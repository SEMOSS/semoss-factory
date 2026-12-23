#!/usr/bin/env python3
"""Builds the starter set for the base, or checks a server that started from a base.

  seed.py make OUT      make the people, teams, project, model and store; write their ids to OUT
  seed.py check IDS     sign everyone in with this copy's password, check who can use what, that
                        the lists hide what isn't shared, and that the model answers

It uses the access journeys' own code, so the base always holds what those journeys expect.
Settings are the ones access.py takes.
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "journeys"))
os.environ.setdefault("E2E_SET_NAME", "base")
os.environ.setdefault("E2E_STORE_ROOT", "/opt/semosshome/storage")
import access  # noqa: E402

NAMES = {kind: f"factory-{kind}-{access.RUN_ID}" for kind in ("project", "model", "store")}


def make(out):
    access.smoke.wait_ready(access.client())
    state = {"clients": {}, "ids": {}}
    access.seed(state)
    access.a_levels_match(state)
    with open(out, "w") as f:
        json.dump({k: {"id": state["ids"][k], "name": NAMES[k]} for k in NAMES}, f, indent=2)
    print(f"made {', '.join(NAMES.values())}")


def check(ids):
    access.smoke.wait_ready(access.client())
    with open(ids) as f:
        found = json.load(f)
    state = {"clients": {}, "ids": {k: found[k]["id"] for k in NAMES}}
    for user in access.PEOPLE:
        c = state["clients"][user] = access.client()
        c.fetch_csrf()
        # No createUser here: signing up again would hide a base that lost its people.
        _, body, _ = c.call("POST", "/api/auth/login", ok=(200, 400, 401, 403),
                            form={"username": user, "password": access.PASSWORD, "disableRedirect": "true"})
        c.fetch_csrf()
        if not access.signed_in(c):
            raise access.Fail(f"{user} can't sign in on the base: {str(body)[:200]}")
    print("PASS everyone signs in with this copy's password")
    for journey in (access.a_levels_match, access.a_lists_hide_what_is_not_shared):
        journey(state)
        print(f"PASS {journey.__name__}")
    owner = state["clients"]["e2e-owner"]
    if NAMES["project"] not in json.dumps(owner.pixel("MyProjects();")):
        raise access.Fail("the project's row is there but it isn't in its owner's list")
    print("PASS the project is in its owner's list")
    answer = owner.pixel(f'LLM(engine=["{state["ids"]["model"]}"], command=["ping base"]);')
    if "FAKE-LLM: ping base" not in json.dumps(answer):
        raise access.Fail(f"the base's model didn't answer: {str(answer)[:300]}")
    print("PASS the model answers")


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("make", "check") or not access.PASSWORD:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    try:
        {"make": make, "check": check}[sys.argv[1]](sys.argv[2])
    except access.Fail as e:
        print(f"FAIL {e}", flush=True)
        sys.exit(1)
