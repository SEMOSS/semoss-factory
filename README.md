# SEMOSS factory

Checks SEMOSS end to end without changing anything in the product repositories.

The factory only reads SEMOSS/Semoss, SEMOSS/Monolith, SEMOSS/semoss-ui and SEMOSS/e2e. It
checks out their code, builds and starts SEMOSS on its own runner, runs the gates, and keeps
the results here. It writes nothing to any other repository, so nobody's PRs or merges change.
How it should grow is in [FACTORY.md](FACTORY.md), which is a draft.

## What runs

| Workflow | When | What it does |
| --- | --- | --- |
| [Factory run](.github/workflows/factory.yml) | Weekdays at 06:00 UTC on `dev`, and by hand | Runs gates 1 to 4 and writes one table to the run's summary. While the scheduled run is red, it keeps one `factory-red` issue open here |
| [Factory self-test](.github/workflows/selftest.yml) | Every push to `main` and every PR here | Lints the workflows and runs the API journeys against a stand-in server, including one planted failure that must be caught. Builds no SEMOSS code |

The gates in a factory run:

| Job | Gate | Passes when |
| --- | --- | --- |
| `ui-quality` | 1 | semoss-ui's `pnpm test` passes. Biome's result is shown but never fails the run |
| `stack` | 2 | Semoss builds and its unit tests pass, then Monolith builds against it and its tests pass. The product repos' own CI skips these tests |
| `e2e-smoke` | 3 | SEMOSS starts from this code with PostgreSQL and a fake model server, reports ready, and the API journeys pass: sign in, run a pixel, create and delete a project, call a model |
| `browser-smoke` | 4 | SEMOSS/e2e's `@Smoke` browser scenarios pass against this code and this semoss-ui. Report only: it never makes the run red |

## Checking a branch or an open PR

Actions, **Factory run**, **Run workflow**, then set any of the refs:

- a branch, tag or commit, such as `dev` or `3f2c1a9`
- an open PR as `refs/pull/123/head`, which reads the PR and changes nothing on it
- a fork, by setting the repository too, such as `kunal0137/Semoss`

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
| `gate/start-stack/` | Builds Semoss, Monolith and (optionally) semoss-ui from the given refs, builds the product image, and starts it under names and a port of its own |
| `gate/compose.e2e.yml`, `init.sql` | The stack: the product image, PostgreSQL for the system databases, and the fake model server |
| `gate/fake-llm/` | An OpenAI-compatible server that answers `FAKE-LLM: <your message>`, so runs never call a real model |
| `gate/journeys/smoke.py` | The API journeys, with a JUnit report |
| `gate/journeys/stub_monolith.py`, `compose.selftest.yml`, `selftest.sh` | A stand-in server for checking the journeys themselves. Run `bash gate/selftest.sh` |
| `gate/browser/FactorySmokeSuite.java` | Copied into the run's own checkout of SEMOSS/e2e to select its `@Smoke` scenarios. Never pushed there |
| `.github/ISSUE_TEMPLATE/agent-task.yml` | Tasks for agents in the trial, which work only in forks |
| `later/` | Files for the stage after the trial, which needs the maintainers. Nothing in it runs |

## What is not known yet

The first real run will show whether GitHub's runners can reach `maven.semoss.org` (where
`semoss-jdbc` lives) and `quay.io` (the product's base image), whether the build fits on their
disk after the cleanup step, and whether the journeys pass on a real server. The journeys have
only run against the stand-in server so far.
