# Daily checks

Every morning GitHub runs the checks below on the code in this repository and writes one issue with the result (label
`daily-report`). Later runs on the same day bring that issue up to date. When a new day's issue is written, the older one is closed.
The workflow is [.github/workflows/daily-checks.yml](../.github/workflows/daily-checks.yml); the scripts are in [ci/](../ci).

## What is checked

| Check | Tool | Runs on GitHub |
|---|---|---|
| Tests | pytest, every file in its own process | yes, on a Mac runner, because some tests need the macOS sandbox. They are a workflow of their own, "Tests on a Mac", which the daily run starts and waits for. When no Mac comes free within 6 minutes the daily run stops it and the tests run on Linux; the ones that need a Mac are then Blocked, the report says how many, and the check is at best a Warning. A Mac that was not free, or that GitHub took away, no longer turns the daily run red: it is green when Linux passed. It is red when a test failed on either machine or the tests left no result. "Cancelled" in the list of "Tests on a Mac" only means that GitHub had no Mac to give. To try the Linux way by hand, start the workflow with `tests_on: linux` |
| Lint | ruff, errors only (`ci/ruff.toml`) | yes |
| Type checks | mypy | yes |
| Dependency scan | pip-audit on the versions in `ci/requirements.txt` | yes |
| Secret scan | gitleaks on every commit on GitHub; values are never shown | yes |
| No client files on GitHub | file names in every commit, and the commits of the private history | yes |
| Practice assignment | the local model does one whole assignment | **Blocked**: there is no local model there |
| Live server check | the running application on port 8787 | **Blocked**: it does not run there |
| AI review | Claude reads the latest changes | **Blocked** until its secret is set, see below |

## What the words mean

- **Passed**: it ran and found nothing.
- **Warning**: it ran and found only what is already known (`ci/baseline.json`), or a vulnerability without a fix so far.
- **Failed**: it found something new or serious, or the check itself broke, or left no result.
- **Blocked**: it could not run. The reason is given. It never counts as passed, and a report with something blocked never says "Passed".

A test says what it needs with `@pytest.mark.needs("model")` (also `server`, `sandbox`, `ocr`, `file:<path>`). Any test that is skipped is
reported as Blocked. When known findings have been fixed, lower the number in `ci/baseline.json`; do not raise it to make a report look better.

## Changing the time

The time is one line in the workflow file, in UTC: `cron: "15 23 * * *"` (minute, hour). Nepal is 5 hours 45 minutes ahead, so take that
away from the Nepal time:

| Nepal time | UTC | Line |
|---|---|---|
| 5:00 in the morning | 23:15 the day before | `15 23 * * *` |
| 6:00 in the morning | 00:15 | `15 0 * * *` |
| 9:00 in the evening | 15:15 | `15 15 * * *` |

On GitHub: open the file, press the pencil, change the line, commit to the default branch. GitHub may start a scheduled run late when it is
busy. In a public repository it switches a schedule off after 60 days without activity; **Actions → Daily checks → Enable workflow** turns
it on again. To run it now: **Actions → Daily checks → Run workflow**.

## Settings

Stage 1 needs no secret and no paid service. The workflow asks for its own permissions; only the last job may write, and only issues and the
branch `check-history`. **Settings → General → Features → Issues** and **Settings → Actions → General → Allow all actions** must stay on.

The repository is public, so the reports are public too. If it is made private, the tests move to a Linux runner by themselves, because Mac
minutes would use up the free allowance about ten times as fast. The tests that need the macOS sandbox are then Blocked.

### Turning on the AI review (stage 2)

It uses the owner's own Claude subscription (Pro, Max, Ultra, Team or Enterprise) and counts towards its usage limits.

1. On your computer, run `claude setup-token` in a terminal, sign in and approve. It prints a token that is valid for one year.
2. On GitHub: **Settings → Secrets and variables → Actions → New repository secret**.
3. Name: `CLAUDE_CODE_OAUTH_TOKEN`. Secret: the token. **Add secret**. Do not put the token in a file, an issue or a chat.
4. To spend nothing beyond the plan, keep extra usage switched off in the Claude account's usage settings.

The review runs only on the schedule and when started by hand, never for an issue, a comment or a pull request. Claude can only read the files
of this public repository: no commands, no network tools, no GitHub access. Its findings are opinions and show as a Warning. Delete the
secret to switch it off.

## On this computer

```bash
python -m venv /tmp/checks && /tmp/checks/bin/pip install -r ci/requirements.txt -r ci/requirements-tools.txt
/tmp/checks/bin/python ci/checks.py tests lint types dependencies client-data practice live-server
```

`practice` uses the local model and takes a few minutes. The history of all runs is `runs.json` on the branch `check-history`.
