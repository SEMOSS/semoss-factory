# How work moves through SEMOSS

> **DRAFT.** Nothing on this page is agreed yet. It is a proposal for the SEMOSS maintainers.
> Today only the trial below is running, in this repository alone.

## 0. The trial, in this repository only

The factory starts here, in its own repository, so that nothing changes for Semoss, Monolith or
semoss-ui. In this stage:

- The factory only **reads** the product repositories. It checks out their `dev` branches, or
  an open PR as `refs/pull/N/head`, builds and starts SEMOSS on its own runner, and runs gates
  1 to 4 below.
- Every result stays here: the run's checks, its summary and reports, and one issue in this
  repository while the scheduled run on `dev` is red.
- No workflow, check, comment, ruleset or push goes to any product repository. Nobody's PRs or
  merges change. Sections 1, 2 and 4 describe the later stage, once maintainers choose to connect
  the gates to their repositories (the files for that are in `later/`).
- Agents in the trial work only in forks (see section 5).


This is the shared contract for everyone who changes SEMOSS code, people and coding agents
alike. Repository rules still live in each repository's `AGENTS.md` (Semoss and semoss-ui
already have one) and in its `CONTRIBUTING.md`. This page covers what is shared
across repositories.

## 1. Work starts from an issue

- Every change has an issue in a SEMOSS repository, on the org project board.
- Work meant for an agent uses the **Agent-ready Task** template and gets the `agent-ready`
  label from a maintainer. That label is the only thing that hands a task to an agent.
- An issue is ready when its acceptance criteria and its "How to verify" commands are filled in.
  If an agent cannot tell what done looks like from the issue alone, the issue is not ready.

## 2. Work ends in a pull request

- Branch from `dev` in the SEMOSS repository, or from a fork for outside contributors.
- Commits follow the Conventional Commits rule the repositories already enforce
  (`hooks/commit-msg` in Semoss, commitlint in semoss-ui).
- The PR links its issue, fills in **What Was Verified** honestly, and says whether an agent was
  involved. Nothing stays only on someone's machine: push the branch even if it is a draft.

## 3. Machines decide pass or fail first

The gates run in this order. A later gate only runs once the earlier ones pass, so the
cheap checks fail fast and the slow ones run on code that already builds.

| Gate | When | Proves | Blocks merge |
| --- | --- | --- | --- |
| 1. Lint and unit tests | Every PR, each repo | The changed code is well formed and its own tests pass (Semoss, Monolith, semoss-ui) | Yes |
| 2. `stack / build-and-test` | Every Semoss and Monolith PR | This Semoss and this Monolith build together, and both test suites pass, including Monolith's OpenAPI and server-config contract tests | Yes |
| 3. `e2e / e2e-smoke` | Every PR in Semoss, Monolith and semoss-ui | The product starts from this PR's code, reports ready and healthy, and the core journeys pass through its API: sign in, run a pixel, create and delete a project, call a model | Yes, once it has been stable for two weeks |
| 4. `browser-smoke` (`gate/browser/checks.py`) | Every semoss-ui PR, as its own check | A person can open the sign-in page, sign in, use the sidebar and open a project's page in a real browser, with no uncaught script errors | No; report only until the team decides |
| 5. Nightly run (proposal) | Every night on `dev` | Gates 1 to 4, plus a longer set of the factory's own API journeys and browser checks, each added for a break that really happened, across sandbox modes, and a Snyk scan | No; a failure opens an issue |
| 6. Release check | Before each release | The nightly run is green and the release image starts and passes gate 3 | Yes, for the release |

The factory's checks are its own (Kunal Patel, Dec 22, 2026) and use no other test suite. They
start small, find pages only by the `data-testid` values that semoss-ui sets, and wait for what
they need instead of sleeping. A new check is added for a break that really happened.

Rules for every gate:

- **Repeatable runs.** Model calls go to a fake OpenAI-compatible server, data comes from
  fixtures in the repository, and scheduled jobs are off. A gate never calls a real model
  provider or an outside data source.
- **A red check is fixed in the PR.** Tests are not skipped or deleted to get green, and
  `SKIP_TESTS` is not used on pull requests.
- **Flaky tests.** Nothing is retried automatically. A test that fails and then passes on a
  rerun of the same commit is flaky. Tag it `@Quarantined`, open an issue for its owner, and it stops blocking. A
  quarantined test that is not fixed in two weeks is fixed or deleted by its owner.
- **No stored secrets.** Each run starts a new stack and makes its own test password,
  so the gates need no org secret and run the same for pull requests from forks.
- **Where gates run.** In the trial, every gate runs here on GitHub's own `ubuntu-latest`
  runners, or on a CodeBuild runner if the `FACTORY_RUNNER` variable names one. The org's
  `codebuild-semoss-github-runner` is a VM with Docker, but it picks up this repository's jobs
  only once its CodeBuild webhook covers this repository. Later,
  gates 3 and 4 run the pull request's code with Docker. They run on
  the org's per-run CodeBuild runners, which exist for one job and are then destroyed,
  never on a long-lived or shared machine. First-time contributors' runs wait for a
  maintainer's approval (the repository's Actions setting for outside contributors).
- **Agent PRs.** A PR from an agent must pass gates 1 to 3 before a person is asked to
  review it. A person reviews only green agent PRs.

## 4. People approve

- `CODEOWNERS` routes every PR to `@SEMOSS/backend-reviewer` or `@SEMOSS/frontend-reviewer`.
- Today Semoss requires 3 approvals with code-owner review, but org admins and one team bypass
  that rule, and recent merges show no approvals at all. A starting proposal: one code-owner
  approval, given after the last push, with the bypass kept for emergencies only.
- An agent can review and comment, but its review never counts as the approval.
- Security-sensitive changes (auth, permissions, sandboxing, secrets, data migrations) need a
  reviewer from the owning area, not only any code owner.

## 5. What agents may do

Proposed by Kunal Patel (Dec 22, 2026): **agents stop at draft pull requests.** A person
always marks a PR ready for review and merges it.

- **Agents may:** read code, run tests and the gates, open draft PRs from `agent-ready`
  issues, push fixes to their own draft PRs, and comment on PRs.
- **Agents never:** mark a PR ready for review, approve or merge, push to `dev` or `main`,
  change workflows, rulesets or secrets, or deploy.
- **In the trial:** agents work only in a fork (such as `kunal0137/Semoss`), from an
  issue in this repository made with the Agent trial task template. They open their draft PR
  inside that fork, with the fork's own branch as its base, never against a SEMOSS repository.
  The factory then checks the draft by a manual run with `semoss_repo` set to the fork and
  `semoss_ref` set to the draft's branch. A person decides whether the change goes further.
- **In this repository:** commits and PRs carry the person's own name only, as author and
  committer, with no AI co-author line, no "Generated with" line and no agent name in the
  branch. The PR's Agent Involvement section is where an agent's part is recorded.
- **Still to agree, for the product repositories:** how an agent's part in a commit is shown
  (some contributors add a co-author line today, others add none). The PR template's Agent
  Involvement section records it either way.

## 6. Decisions are written down

Choices that more than one PR depends on (for example, which sandbox model the namespace jail
uses) go in a short decision note in the owning repository's `docs/`, linked from the PR, so the
next reviewer and the next agent do not re-argue them.
