#!/usr/bin/env python3
"""Browser checks for gate 4: a person can use semoss-ui on this build.

They are few on purpose, and each one finds
the page by the data-testid that semoss-ui itself sets, never by XPath or page text,
and waits for what it needs instead of sleeping. A check that fails once is reported as
it is: nothing is retried, so a flaky check shows up as flaky.

Settings come from the environment:
  SEMOSS_URL     Monolith's base URL, such as http://localhost:32768/Monolith
  UI_URL         semoss-ui's base URL, default SEMOSS_URL's host + /SemossWeb/
  E2E_USER, E2E_PASSWORD   the native account to create and sign in with
  E2E_JUNIT      path of the JUnit XML report, default browser-junit.xml
  E2E_SHOTS      folder for a screenshot of each failed check, default browser-shots
  E2E_TIMEOUT_MS how long to wait for one thing on a page, default 60000
"""
import json
import os
import sys
import time
import traceback
import uuid
from xml.sax.saxutils import escape

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "journeys"))
os.environ.setdefault("E2E_USER", "e2e-browser")
import smoke  # noqa: E402  (the API journeys' client, for creating the account)

from playwright.sync_api import expect, sync_playwright  # noqa: E402

BASE = smoke.BASE
UI = os.environ.get("UI_URL") or BASE.rsplit("/", 1)[0] + "/SemossWeb/"
USER = os.environ["E2E_USER"]
PASSWORD = os.environ.get("E2E_PASSWORD", "")
JUNIT = os.environ.get("E2E_JUNIT", "browser-junit.xml")
SHOTS = os.environ.get("E2E_SHOTS", "browser-shots")
TIMEOUT = int(os.environ.get("E2E_TIMEOUT_MS", "60000"))
RUN_ID = uuid.uuid4().hex[:8]


class Fail(Exception):
    pass


def create_account():
    """Register the native account through the API, the way the API journeys do."""
    c = smoke.Client()
    smoke.wait_ready(c)
    c.fetch_csrf()
    c.call("POST", "/api/auth/createUser",
           form={"username": USER, "name": "E2E Browser", "password": PASSWORD,
                 "email": f"{USER}@example.invalid"}, ok=(200, 400))


def api_pixel(page, expression):
    """Run a pixel as the signed-in browser user, with the browser's own cookies."""
    r = page.request.get(f"{BASE}/api/config/fetchCsrf", headers={"X-CSRF-Token": "Fetch"})
    token = r.headers.get("x-csrf-token", "")
    headers = {"Accept": "application/json"}
    if token and token.lower() != "fetch":
        headers["X-CSRF-Token"] = token
    r = page.request.post(f"{BASE}/api/engine/runPixel", headers=headers,
                          data={"expression": expression, "insightId": "new"})
    if r.status != 200:
        raise Fail(f"runPixel returned {r.status} for {expression!r}")
    out = r.json()
    for ret in out.get("pixelReturn", []):
        if "ERROR" in (ret.get("operationType") or []):
            raise Fail(f"pixel {expression!r} failed: {str(ret.get('output'))[:300]}")
    return out


def open_sidebar(page):
    """The sidebar exists only while open. The top bar's menu button opens it; that
    button has no data-testid, so it is found by its accessible name."""
    sidebar = page.get_by_test_id("sidebar")
    button = page.get_by_role("button", name="Open sidebar")
    expect(sidebar.or_(button).first).to_be_visible(timeout=TIMEOUT)
    if not sidebar.is_visible():
        # Pressed from the keyboard: moving the mouse onto it already opens the sidebar
        # over the button, so a click never finds it stable.
        button.press("Enter")
    expect(sidebar).to_be_visible(timeout=TIMEOUT)


# ------------------------------------------------------------------ checks

def b_login_page(page, state):
    """The sign-in page loads and offers a native username and password."""
    page.goto(UI + "#/login")
    username = page.get_by_test_id("loginPage-textField-username")
    native = page.get_by_test_id("loginPage-button-native")
    expect(username.or_(native).first).to_be_visible(timeout=TIMEOUT)
    if native.is_visible():
        native.click()
    expect(username).to_be_visible(timeout=TIMEOUT)
    expect(page.get_by_test_id("loginPage-textField-password")).to_be_visible(timeout=TIMEOUT)


def b_sign_in(page, state):
    """A person can sign in with a native account and lands in the app with its sidebar."""
    page.get_by_test_id("loginPage-textField-username").fill(USER)
    page.get_by_test_id("loginPage-textField-password").fill(PASSWORD)
    page.get_by_test_id("loginPage-button-login").click()
    open_sidebar(page)


def b_home(page, state):
    """The sidebar's Home button opens the home page."""
    open_sidebar(page)
    page.get_by_test_id("sidebar-home-btn").click()
    page.wait_for_url(lambda url: url.split("#", 1)[-1] in ("/", ""), timeout=TIMEOUT)


def b_open_project(page, state):
    """A project made through the API shows its page in the UI, with its Open button."""
    name = f"e2e-browser-{RUN_ID}"
    out = api_pixel(page, f'CreateProject(project=["{name}"], projectType=["CODE"], global=[false]);')
    output = out["pixelReturn"][0].get("output") or {}
    project_id = (output.get("project_id") or output.get("projectId")) if isinstance(output, dict) else None
    if not project_id:
        raise Fail(f"no project id in CreateProject output: {str(output)[:300]}")
    state["project_id"] = project_id
    page.goto(UI + f"#/app/{project_id}")
    expect(page.get_by_test_id("appDetail-open-btn")).to_be_visible(timeout=TIMEOUT)


def b_no_page_errors(page, state):
    """No page threw an uncaught script error during the checks above."""
    errors = state["page_errors"]
    if errors:
        raise Fail(f"{len(errors)} uncaught page error(s), first: " + " | ".join(errors[:3]))


CHECKS = [b_login_page, b_sign_in, b_home, b_open_project, b_no_page_errors]
# Each check needs the one before it, except the last, which always runs.
NEEDS_PREVIOUS = {b_sign_in, b_home, b_open_project}


def main():
    if not PASSWORD:
        print("E2E_PASSWORD is not set", file=sys.stderr)
        sys.exit(2)
    create_account()
    os.makedirs(SHOTS, exist_ok=True)
    results, state = [], {"page_errors": []}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()
        page.on("pageerror", lambda e: state["page_errors"].append(str(e)[:300]))
        broken = False
        for check in CHECKS:
            start = time.time()
            if broken and check in NEEDS_PREVIOUS:
                results.append((check.__name__, check.__doc__, 0.0, "skipped: an earlier check failed"))
                print(f"SKIP {check.__name__}", flush=True)
                continue
            try:
                check(page, state)
                results.append((check.__name__, check.__doc__, time.time() - start, None))
                print(f"PASS {check.__name__} ({time.time() - start:.1f}s)", flush=True)
            except Exception as e:  # report every check, keep going where it can
                detail = str(e) if isinstance(e, Fail) else traceback.format_exc(limit=3)
                results.append((check.__name__, check.__doc__, time.time() - start, detail))
                print(f"FAIL {check.__name__}: {detail}", flush=True)
                try:
                    text = " ".join(page.inner_text("body", timeout=5000).split())[:500]
                    print(f"  the page was {page.url} and showed: {text}", flush=True)
                except Exception:
                    pass
                try:
                    page.screenshot(path=os.path.join(SHOTS, f"{check.__name__}.png"), full_page=True)
                except Exception:
                    pass
                if check in NEEDS_PREVIOUS or check is b_login_page:
                    broken = True
        if state.get("project_id"):
            try:
                api_pixel(page, f'DeleteProject(project=["{state["project_id"]}"]);')
            except Exception as e:
                print(f"note: could not delete the test project: {e}", flush=True)
        browser.close()
    failures = sum(1 for r in results if r[3])
    with open(JUNIT, "w") as f:
        f.write(f'<testsuite name="semoss-browser-smoke" tests="{len(results)}" failures="{failures}">\n')
        for name, doc, secs, err in results:
            f.write(f'  <testcase classname="browser" name="{name}" time="{secs:.2f}">')
            if err:
                f.write(f'<failure message="{escape(err[:200], {chr(34): "&quot;"})}">{escape(err)}</failure>')
            f.write("</testcase>\n")
        f.write("</testsuite>\n")
    print(f"{len(results) - failures} passed, {failures} failed", flush=True)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
