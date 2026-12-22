# Later: connecting the gates to the product repositories

Nothing in this folder runs. GitHub only runs workflows from this repository's top-level
`.github/workflows`, and only reads issue and PR templates from the top-level `.github`.

These files are for the stage after the trial, once the maintainers of Semoss, Monolith and
semoss-ui choose to run the gates on their own PRs. Each needs their agreement and an admin.

| Path | Goes into | What it does |
| --- | --- | --- |
| `SEMOSS.github/.github/workflows/semoss-stack.yml` | SEMOSS/.github | Reusable gate 2 for product PRs |
| `SEMOSS.github/.github/workflows/semoss-e2e.yml` | SEMOSS/.github, with this repo's `gate/` copied in as `e2e-gate/` | Reusable gates 3 and 4 for product PRs, on per-run CodeBuild runners |
| `SEMOSS.github/.github/workflows/semoss-nightly.yml.example` | SEMOSS/Semoss | Gate 5, the nightly full run |
| `SEMOSS.github/.github/ISSUE_TEMPLATE/agent-task.yml` | SEMOSS/.github | The org's Agent-ready Task template |
| `SEMOSS.github/.github/PULL_REQUEST_TEMPLATE.md`, `Semoss/.github/PULL_REQUEST_TEMPLATE.md` | SEMOSS/.github and SEMOSS/Semoss | PR template with issue, verification and agent sections |
| `Semoss/…/stack-check.yml`, `monolith/…/stack-check.yml`, `semoss-ui/…/quality.yml` | Each product repo | Call the gates on every PR |
| `org-rulesets/dev-required-checks.json` | Org settings, Rulesets, Import | Makes gate 2 required on Semoss and Monolith. Ships disabled |
| `e2e/patches/0001-smoke-tags-and-branch-vars.patch` | SEMOSS/e2e | Makes `FeSmokeSuite` select the `@Smoke` scenarios and makes the branch settings in `docker.yaml` take effect |

Semoss already has rulesets on `dev` and `main` (no deletion, no force-push, 3 approvals with
code-owner review), which org admins and one team bypass. Changing the review rule is a decision
for the maintainers (FACTORY.md, section 4).
