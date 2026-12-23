#!/usr/bin/env python3
"""One image per factory run: build it once, hand it to every job, and store it by digest.

The jobs that build and test run a pull request's code, so they never hold a registry
login. They pass the image on as a file. The storing job runs none of that code: it checks
the file, pushes it, and reads the digest back from the registry.

  image.py resolve OWNER/REPO REF            print the commit a branch, tag, SHA or PR ref is at
  image.py pin IMAGE                         print IMAGE's repository@digest as the registry has it
  image.py save IMAGE FILE                   write the image to FILE, print its sha256
  image.py load FILE SHA256 IMAGE            check FILE, load it, and check it holds only IMAGE
  image.py store FILE SHA256 IMAGE TARGET TAG [TAG ...]
                                             load, push as TARGET:TAG, print the image part of a record
  image.py record KIND OUT                   write image-record.json or base-record.json (see record())
  image.py prune OWNER PACKAGE DAYS [--yes]  list, or with --yes delete, stored run images past DAYS

Standard library, docker and zstd only. GH_TOKEN is used for GitHub's API when it is set.
"""
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
import urllib.error
import urllib.request

DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
COMMIT = re.compile(r"^[0-9a-f]{40}$")
REPO = re.compile(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$")
TAG = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,127}$")


def die(message):
    print(f"::error::{message}", file=sys.stderr)
    sys.exit(1)


def run(*args):
    done = subprocess.run(args, capture_output=True, text=True)
    if done.returncode:
        die(f"{' '.join(args[:4])} failed: {done.stderr.strip()[-800:]}")
    return done.stdout


def github(path, method="GET"):
    req = urllib.request.Request("https://api.github.com" + path, method=method,
                                 headers={"Accept": "application/vnd.github+json"})
    if os.environ.get("GH_TOKEN"):
        req.add_header("Authorization", "Bearer " + os.environ["GH_TOKEN"])
    with urllib.request.urlopen(req, timeout=60) as resp:
        raw = resp.read()
    return json.loads(raw) if raw else None


# ------------------------------------------------------------- commits and images

def resolve(repo, ref, base="https://github.com/"):
    """The full commit a ref is at now, so every job of a run builds the same code."""
    if not REPO.match(repo):
        die(f"not a repository name: {repo}")
    if not ref or ref.startswith("-") or re.search(r"[\s~^:?*\[\\]", ref):
        die(f"not a ref: {ref!r}")
    if COMMIT.match(ref):
        return ref
    found = {}
    for line in run("git", "ls-remote", f"{base}{repo}", ref, f"{ref}^{{}}").splitlines():
        commit, name = line.split("\t")
        found[name] = commit
    # An annotated tag lists its own object first and the commit it points at under ^{}.
    for name in (ref, f"refs/heads/{ref}", f"refs/tags/{ref}^{{}}", f"refs/tags/{ref}"):
        if name in found:
            return found[name]
    if re.match(r"^[0-9a-f]{7,39}$", ref):
        try:
            return github(f"/repos/{repo}/commits/{ref}")["sha"]
        except (urllib.error.URLError, KeyError):
            pass
    die(f"{repo} has no branch, tag or commit {ref}")


def in_registry(ref):
    """(digest, config digest) of a linux/amd64 image, both as the registry has them."""
    top = json.loads(run("docker", "buildx", "imagetools", "inspect", ref, "--format", "{{json .Manifest}}"))
    digest = top.get("digest", "")
    if not DIGEST.match(digest):
        die(f"the registry gave no digest for {ref}")
    repo = re.sub(r"(@sha256:[0-9a-f]+|:[^:/]+)$", "", ref)
    manifest = json.loads(run("docker", "buildx", "imagetools", "inspect", "--raw", f"{repo}@{digest}"))
    if "manifests" in manifest:
        ours = [m for m in manifest["manifests"]
                if m.get("platform", {}).get("os") == "linux" and m["platform"].get("architecture") == "amd64"]
        if len(ours) != 1:
            die(f"{ref} has {len(ours)} linux/amd64 images, not one")
        manifest = json.loads(run("docker", "buildx", "imagetools", "inspect", "--raw", f"{repo}@{ours[0]['digest']}"))
    return digest, manifest["config"]["digest"]


def pin(ref):
    repo = re.sub(r"(@sha256:[0-9a-f]+|:[^:/]+)$", "", ref)
    return f"{repo}@{in_registry(ref)[0]}"


# --------------------------------------------------------------------- the file

def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 22):
            h.update(chunk)
    return h.hexdigest()


def save(image, path):
    with open(path, "wb") as out:
        docker = subprocess.Popen(["docker", "save", image], stdout=subprocess.PIPE)
        zstd = subprocess.Popen(["zstd", "-q", "-3", "-T0", "-c"], stdin=docker.stdout, stdout=out)
        docker.stdout.close()
        if zstd.wait() or docker.wait():
            die(f"could not save {image}")
    return sha256(path)


def contents(path):
    """(names, config digest) of the one image in the file. Refuses a file with more than one."""
    zstd = subprocess.Popen(["zstd", "-q", "-d", "-c", path], stdout=subprocess.PIPE)
    small = {}
    with tarfile.open(fileobj=zstd.stdout, mode="r|") as tar:
        for member in tar:
            # The two files needed, manifest.json and the image's config, are both small.
            if member.isfile() and member.size < 1 << 20:
                small[member.name] = tar.extractfile(member).read()
    if zstd.wait():
        die("the image file is damaged")
    images = json.loads(small.get("manifest.json", b"[]"))
    if len(images) != 1:
        die(f"the image file holds {len(images)} images, not one")
    config = small.get(images[0]["Config"])
    if config is None:
        die("the image file has no config")
    return images[0].get("RepoTags") or [], "sha256:" + hashlib.sha256(config).hexdigest()


def load(path, expected, image):
    actual = sha256(path)
    if actual != expected:
        die(f"the image file changed on the way: expected {expected}, got {actual}")
    names, config = contents(path)
    if names != [image]:
        die(f"the image file holds {names}, not {image}")
    zstd = subprocess.Popen(["zstd", "-q", "-d", "-c", path], stdout=subprocess.PIPE)
    done = subprocess.run(["docker", "load", "-q"], stdin=zstd.stdout, stdout=subprocess.DEVNULL)
    if done.returncode or zstd.wait():
        die("docker could not load the image file")
    return config


def store(path, expected, image, target, tags):
    if target != target.lower() or not all(TAG.match(t) for t in tags):
        die(f"not a registry name and tags: {target} {tags}")
    # Base versions are never replaced: a copy opened from v3 today and next month is the same.
    for tag in tags:
        if re.match(r"^v\d+$", tag) and subprocess.run(
                ["docker", "buildx", "imagetools", "inspect", f"{target}:{tag}"], capture_output=True).returncode == 0:
            die(f"{target}:{tag} is already stored")
    config = load(path, expected, image)
    digests = set()
    for tag in tags:
        run("docker", "tag", image, f"{target}:{tag}")
        run("docker", "push", "-q", f"{target}:{tag}")
        digest, pushed = in_registry(f"{target}:{tag}")
        if pushed != config:
            die(f"the registry has config {pushed} for {tag}, but the tested image has {config}")
        digests.add(digest)
    if len(digests) != 1:
        die(f"the tags point at different images: {sorted(digests)}")
    return {"repository": target, "digest": digests.pop(), "runTag": tags[0],
            "configDigest": config, "platform": "linux/amd64"}


# ------------------------------------------------------------------- the record

def sources():
    out = {}
    for key in ("semoss", "monolith", "ui"):
        repo, ref, commit = (os.environ[f"{key.upper()}_{x}"] for x in ("REPO", "REF", "SHA"))
        if not REPO.match(repo) or not COMMIT.match(commit) or len(ref) > 255:
            die(f"bad source for {key}: {repo} {ref} {commit}")
        out[key] = {"repository": repo, "ref": ref, "commit": commit}
    return out


def record(kind, out):
    """Writes the record the live copies are opened from. Settings come from the environment:
    IMAGE_JSON (what store printed), the three sources, VERSION and BUILT_FROM for an image,
    MANIFEST (a path) for a base, and GitHub's own GITHUB_* variables."""
    env = os.environ
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    rec = {"schema": f"semoss-factory/{kind}-record/v1", "image": json.loads(env["IMAGE_JSON"])}
    if kind == "image":
        # The version was read from the pull request's own pom, so only its shape is trusted.
        if not re.match(r"^[0-9A-Za-z][0-9A-Za-z.+-]{0,63}$", env["VERSION"]):
            die("the version is not a version")
        rec.update(version=env["VERSION"], sources=sources(), builtFrom=env["BUILT_FROM"])
    elif kind == "base":
        with open(env["MANIFEST"]) as f:
            rec["manifest"] = json.load(f)
        if rec["manifest"]["sources"] != sources():
            die("the base was made from other code than this run's")
    else:
        die(f"no record of kind {kind}")
    rec["run"] = {"id": env["GITHUB_RUN_ID"], "attempt": int(env["GITHUB_RUN_ATTEMPT"]),
                  "url": f"{env['GITHUB_SERVER_URL']}/{env['GITHUB_REPOSITORY']}/actions/runs/{env['GITHUB_RUN_ID']}",
                  "factoryCommit": env["GITHUB_SHA"]}
    rec["createdAt"] = now
    with open(out, "w") as f:
        json.dump(rec, f, indent=2)
        f.write("\n")


def code_tag():
    s = sources()
    return "_".join(f"{k}-{s[k]['commit'][:12]}" for k in ("semoss", "monolith", "ui"))


# ---------------------------------------------------------------------- cleanup

def expired(versions, days, now):
    """Stored images that only a run's own tags name and that are older than the limit."""
    limit = now - datetime.timedelta(days=days)
    out = []
    for v in versions:
        tags = v.get("metadata", {}).get("container", {}).get("tags", [])
        made = datetime.datetime.fromisoformat(v["created_at"].replace("Z", "+00:00"))
        if made < limit and tags and all(re.match(r"^(run-\d+-\d+|semoss-[0-9a-f]{12}_)", t) for t in tags):
            out.append((v["id"], tags))
    return out


def prune(owner, package, days, yes):
    root = f"/orgs/{owner}/packages/container/{urllib.request.quote(package, safe='')}/versions"
    versions, page = [], 1
    while batch := github(f"{root}?per_page=100&page={page}"):
        versions += batch
        page += 1
    for vid, tags in expired(versions, days, datetime.datetime.now(datetime.timezone.utc)):
        print(("deleting " if yes else "would delete ") + ", ".join(tags))
        if yes:
            github(f"{root}/{vid}", "DELETE")


def main(a):
    if not a:
        die("say what to do; see the top of image.py")
    cmd, a = a[0], a[1:]
    if cmd == "resolve":
        print(resolve(*a))
    elif cmd == "pin":
        print(pin(*a))
    elif cmd == "save":
        print(save(*a))
    elif cmd == "load":
        print(load(*a))
    elif cmd == "store":
        print(json.dumps(store(a[0], a[1], a[2], a[3], a[4:])))
    elif cmd == "record":
        record(*a)
    elif cmd == "code-tag":
        print(code_tag())
    elif cmd == "prune":
        prune(a[0], a[1], int(a[2]), "--yes" in a[3:])
    else:
        die(f"no command {cmd}")


if __name__ == "__main__":
    main(sys.argv[1:])
