# SEMOSS factory

Checks SEMOSS end to end without changing anything in the product repositories.

The factory only reads SEMOSS/Semoss, SEMOSS/Monolith and SEMOSS/semoss-ui. It checks out
their code, builds and starts SEMOSS on its own runner, runs the gates, and keeps
the results here. It writes nothing to any other repository, so nobody's PRs or merges change.
How it should grow is in [FACTORY.md](FACTORY.md), which is a draft.

## What runs

| Workflow | When | What it does |
| --- | --- | --- |
| [Factory run](.github/workflows/factory.yml) | Weekdays at 06:00 UTC on `dev`, and by hand | Runs gates 1 to 4 and writes one table to the run's summary. While the scheduled run is red, it keeps one `factory-red` issue open here |
| [Base database](.github/workflows/base.yml) | By hand | Makes the next version of the standard, made-up database that live copies start from, starts SEMOSS from it, and checks it. Stores it only when asked |
| [Factory self-test](.github/workflows/selftest.yml) | Every push to `main` and every PR here | Lints the workflows and runs the API journeys against a stand-in server, including one planted failure that must be caught. Also stores a small image and packs a small base on a registry of its own. Builds no SEMOSS code |

The gates in a factory run:

| Job | Gate | Passes when |
| --- | --- | --- |
| `ui-quality` | 1 | semoss-ui builds and its `pnpm test` passes. Biome's result is shown but never fails the run |
| `stack` | 2 | Semoss builds and its unit tests pass, and Monolith builds against it and its tests pass. Monolith's tests run even when Semoss's fail. The product repos' own CI skips these tests |
| `e2e-smoke` | 3 | SEMOSS starts from this code with PostgreSQL and a fake model server, reports ready, and the API journeys pass: sign in, run a pixel, create and delete a project, call a model |
| `browser-smoke` | 4 | The factory's own browser checks pass against this code and this semoss-ui: the sign-in page, signing in, the sidebar's Home button, a project's page, and no uncaught script errors. Report only: it never makes the run red |

A run first turns every branch, tag or PR into one commit (`plan`), so a push in the middle of a
run changes nothing. It then builds one image (`image`), and gates 3 and 4 both use that file. If
semoss-ui doesn't build, gate 3 still runs, on the published UI, and gate 4 is skipped.

## Checking a branch or an open PR

Actions, **Factory run**, **Run workflow**, then set any of the refs:

- a branch, tag or commit, such as `dev` or `3f2c1a9`
- an open PR as `refs/pull/123/head`, which reads the PR and changes nothing on it
- a fork, by setting the repository too, such as `example/Semoss`

## Storing the image for a live copy

Tick **store_image** and the `store` job puts the image that the gates used in a registry. It then
writes `image-record.json` (artifact `image-record`): the image by digest, and the repository, ref
and commit of each part. The jobs that run the code under test have no registry login. `store` has
one, and runs none of that code.

- Images go to `ghcr.io/<owner>/<repo>/semoss`, or to the registry in the variable
  `FACTORY_REGISTRY`. **Anyone can download an image from a public one.**
- With `store_image` off, nothing is stored. The image still passes between jobs as an artifact
  that is deleted after a day. In a public repository, anyone signed in to GitHub can download it
  until then.
- Set `FACTORY_KEEP_DAYS`, for example to `14`, and the scheduled run deletes older stored images.

A base version is an image too: `semoss-base`, tagged `v1`, `v2` and so on, and never replaced. It
is Postgres with the starter set inside. On an empty data folder it restores the databases, and
`/base/files.tar.gz` holds the files that belong to them. SEMOSS deletes catalog rows whose files
are missing, so always use both. `gate/compose.base.yml` shows how.

## Where it runs

On GitHub's own `ubuntu-latest` runners unless the repository variable `FACTORY_RUNNER` names
an AWS CodeBuild runner project (for example `codebuild-semoss-github-runner`); the run then
adds its own run id, as the product repos do. That runner is a VM with Docker, which the
product repos already use to build and run images. Switching to it works only once its CodeBuild
webhook also covers this repository; until then, leave `FACTORY_RUNNER` unset. No secrets or
other variables are needed: the
version comes from Monolith's `pom.xml`, and each run makes its own test password.

## Files

| Path | What it is |
| --- | --- |
| `gate/build-image/` | Builds Semoss, Monolith and semoss-ui from the given commits into the product image, and saves it to a file |
| `gate/start-stack/` | Loads that file, checks it, and starts it under names and a port of its own |
| `gate/image/image.py` | Finds commits, saves, loads and stores images, and writes the records. `bash gate/image/selftest.sh` checks it |
| `gate/base/` | Builds, packs and checks a base version. `bash gate/base/selftest.sh` checks the packing |
| `gate/compose.base.yml` | Starts the stack from a base version instead of an empty database |
| `gate/compose.e2e.yml`, `init.sql` | The stack: the product image, PostgreSQL for the system databases, and the fake model server. It names a first admin (`SMSS_INITIAL_ADMIN`), because a server with none sends every API call to its setup page |
| `gate/fake-llm/` | An OpenAI-compatible server that answers `FAKE-LLM: <your message>`, so runs never call a real model |
| `gate/journeys/smoke.py` | The API journeys, with a JUnit report |
| `gate/journeys/stub_monolith.py`, `compose.selftest.yml`, `selftest.sh` | A stand-in server for checking the journeys themselves. Run `bash gate/selftest.sh` |
| `gate/browser/checks.py` | The browser checks, with Playwright for Python. Each finds the page by semoss-ui's own `data-testid`, waits for what it needs instead of sleeping, and saves a screenshot when it fails. Nothing is retried |
| `.github/ISSUE_TEMPLATE/agent-task.yml` | Tasks for agents in the trial, which work only in forks |
| `later/` | Files for the stage after the trial, which needs the maintainers. Nothing in it runs |

## What the first run showed (Dec 22, 2026, run 51056049924)

GitHub's runners reached `maven.semoss.org` and `quay.io`, the build fit on the disk, and SEMOSS
started from `dev` and reported ready. All four jobs were red:

- `e2e-smoke` and `browser-smoke` failed on the factory's own setup (no first admin, and a
  Playwright version that does not install on Ubuntu 26.04). Both are fixed here, and the self-test now checks the first one.
- `stack`: 106 of Semoss's 11,367 unit tests failed. 13 need fixture `.log` files that Semoss's
  `.gitignore` keeps out of the repository, and 2 expect New York's time zone.
- `ui-quality`: semoss-ui's tests import built packages but its test task does not build them,
  so the factory now builds first.

The browser checks have not run against a real server yet.
