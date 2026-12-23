#!/usr/bin/env python3
"""Turns a seeded stack into a base version: a Postgres image that restores the same data.

  pack.py next-version REPOSITORY       print v1, or one more than the newest stored version
  pack.py pack SEMOSS_CONTAINER DB_CONTAINER IDS VERSION OUT
                                        stop SEMOSS, then fill the folder OUT, which is the
                                        base image's build context
  pack.py password PASSWORD             print COPY_PASSWORD_SALT=... and COPY_PASSWORD_HASH=...

A base is a database and its files, saved together. SEMOSS deletes catalog rows whose files
are missing when it starts, so one without the other loses what it holds. Everything in it is
made up, and it holds no password that works. Standard library and docker only.
"""
import base64
import datetime
import gzip
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tarfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "image"))
import image  # noqa: E402

HOME = "/opt/semosshome"
# Where SEMOSS keeps what people make. Anything added elsewhere is a cache or a log.
FOLDERS = ("db", "project", "model", "vector", "storage", "function", "guardrail", "user")
DB_USER = "myuser"
# Tables that can hold something that signs a person in, emptied before the dump.
SECRETS = ("password_history", "password_reset", "smss_user_access_keys", "session_share")
PEOPLE = {"e2e-admin": "admin", "e2e-owner": "owns the project and the model",
          "e2e-editor": "in the team factory-editors", "e2e-reader": "in the team factory-readers",
          "e2e-outsider": "in no team and given nothing"}


def docker(*args, raw=False):
    done = subprocess.run(["docker", *args], capture_output=True)
    if done.returncode:
        image.die(f"docker {' '.join(args[:3])} failed: {done.stderr.decode(errors='replace').strip()[-800:]}")
    return done.stdout if raw else done.stdout.decode()


def psql(db, database, sql):
    return docker("exec", db, "psql", "-U", DB_USER, "-d", database, "-v", "ON_ERROR_STOP=1", "-Atqc", sql).strip()


def next_version(repository):
    """Counts up from the versions already stored. A repository that isn't there yet gives v1."""
    done = subprocess.run(["docker", "buildx", "imagetools", "inspect", f"{repository}:latest-version"],
                          capture_output=True, text=True)
    if done.returncode:
        if re.search(r"not found|unknown|denied|does not exist|no such|404|403", done.stderr, re.I):
            return "v1"
        image.die(f"could not look up the newest base: {done.stderr.strip()[-400:]}")
    newest = 0
    config = json.loads(docker("buildx", "imagetools", "inspect", f"{repository}:latest-version", "--format", "{{json .Image}}"))
    label = (config.get("config", {}).get("Labels") or {}).get("org.semoss.factory.base-version", "")
    if re.match(r"^v\d+$", label):
        newest = int(label[1:])
    else:
        image.die("the newest base has no version label")
    return f"v{newest + 1}"


def added(semoss):
    """What the seed added under the folders above, as db/x, project/y and so on. Everything
    the image shipped, changed or not, stays out: a copy has its own."""
    out = set()
    for line in docker("diff", semoss).splitlines():
        kind, path = line.split(" ", 1)
        m = re.match(rf"^{HOME}/([^/]+)/([^/]+)$", path)
        if kind == "A" and m and m[1] in FOLDERS:
            out.add(f"{m[1]}/{m[2]}")
    return sorted(out)


def files(semoss, entries, path):
    """One archive of those entries, owned by SEMOSS's user, with the same bytes every time."""
    with open(path, "wb") as f, gzip.GzipFile(fileobj=f, mode="wb", mtime=0) as gz, \
            tarfile.open(fileobj=gz, mode="w") as tar:
        for entry in entries:
            top = entry.split("/")[0]
            with tarfile.open(fileobj=io.BytesIO(docker("cp", f"{semoss}:{HOME}/{entry}", "-", raw=True))) as one:
                for m in one:
                    m.name = f"{top}/{m.name}"
                    if m.islnk():
                        m.linkname = f"{top}/{m.linkname}"
                    if ".." in m.name.split("/") or not (m.isfile() or m.isdir() or m.issym() or m.islnk()):
                        image.die(f"unexpected entry {m.name}")
                    m.uid, m.gid, m.uname, m.gname = 1001, 0, "", ""
                    tar.addfile(m, one.extractfile(m) if m.isfile() else None)


def pack(semoss, db, ids, version, out):
    if not re.match(r"^v\d+$", version):
        image.die(f"not a version: {version}")
    password = os.environ["E2E_PASSWORD"].encode()
    docker("stop", "-t", "60", semoss)
    entries = added(semoss)
    if not any(e.startswith("project/") for e in entries):
        image.die(f"the seed added no project files; added: {entries}")

    psql(db, "semoss_security", "UPDATE smss_user SET password = NULL, salt = NULL")
    for table in SECRETS:
        if psql(db, "semoss_security", f"SELECT to_regclass('public.{table}') IS NOT NULL") == "t":
            psql(db, "semoss_security", f"DELETE FROM {table}")
    if psql(db, "semoss_security", "SELECT count(*) FROM smss_user WHERE password IS NOT NULL") != "0":
        image.die("a password is left")

    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(f"{out}/db")
    databases = []
    for name in psql(db, DB_USER, r"SELECT datname FROM pg_database WHERE datname LIKE 'semoss\_%' ORDER BY 1").split():
        path = f"db/{name}.sql"
        dump = docker("exec", db, "pg_dump", "-U", DB_USER, "--no-owner", "--no-privileges", name, raw=True)
        if password in dump:
            image.die(f"this run's password is in {name}")
        with open(f"{out}/{path}", "wb") as f:
            f.write(dump)
        databases.append({"name": name, "path": path, "sha256": hashlib.sha256(dump).hexdigest(), "bytes": len(dump)})

    files(semoss, entries, f"{out}/files.tar.gz")
    with gzip.open(f"{out}/files.tar.gz") as f:
        if password in f.read():
            image.die("this run's password is in the files")

    os.makedirs(f"{out}/fake-llm")
    shutil.copy(os.path.join(HERE, "..", "fake-llm", "server.py"), f"{out}/fake-llm/server.py")
    shutil.copy(os.path.join(HERE, "10-restore.sh"), out)
    os.chmod(f"{out}/10-restore.sh", 0o755)
    shutil.copy(os.path.join(HERE, "Dockerfile"), out)
    with open(ids) as f:
        resources = json.load(f)
    manifest = {
        "schema": "semoss-factory/base-manifest/v1", "version": version,
        "createdAt": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sources": image.sources(),
        "postgresMajor": int(psql(db, DB_USER, "SHOW server_version_num")) // 10000,
        "databases": databases,
        "files": {"path": "files.tar.gz", "sha256": image.sha256(f"{out}/files.tar.gz"),
                  "bytes": os.path.getsize(f"{out}/files.tar.gz"), "root": HOME, "entries": entries},
        "modelServer": {"path": "fake-llm/server.py", "host": "fake-llm", "port": 8000},
        "people": [{"id": k, "role": v} for k, v in PEOPLE.items()],
        "resources": resources,
    }
    with open(f"{out}/manifest.json", "w") as f:
        json.dump(manifest, f, indent=2)
        f.write("\n")
    print(f"{version}: {len(databases)} databases, {len(entries)} added entries: {', '.join(entries)}")


def password_settings(password):
    """SEMOSS's own format: Semoss 2cade8b, src/prerna/auth/utils/AbstractSecurityUtils.java."""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 210_000, 32)
    print(f"COPY_PASSWORD_SALT=pbkdf2-sha256$210000${base64.b64encode(salt).decode()}")
    print(f"COPY_PASSWORD_HASH={base64.b64encode(digest).decode()}")


def main(a):
    if a[:1] == ["next-version"] and len(a) == 2:
        print(next_version(a[1]))
    elif a[:1] == ["pack"] and len(a) == 6:
        pack(*a[1:])
    elif a[:1] == ["password"] and len(a) == 2:
        password_settings(a[1])
    else:
        print(__doc__, file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main(sys.argv[1:])
