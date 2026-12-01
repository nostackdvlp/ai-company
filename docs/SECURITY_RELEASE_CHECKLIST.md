# AI Company — Security Release Checklist

Current working branch: `ai/audit-qa-fail-closed`
Baseline commit: `f0fa1d7` (matches `origin/main` at last inspection)
Production remains on the baseline commit. No merge, push or deployment is authorized by this checklist.

## Included local changes

- [x] QA orchestration accepts only explicit normalized `approve` / `revise`; unknown or missing verdict fails closed.
- [x] Dashboard token is held in memory rather than localStorage.
- [x] URL query-string token authentication removed.
- [x] Auth cookie uses HttpOnly, SameSite=Strict and Secure on HTTPS.
- [x] Secrets stored encrypted with Fernet using external `APP_MASTER_KEY`.
- [x] Legacy plaintext secret entries migrate on startup.
- [x] Environment-key update no longer writes secret values into `.env`.
- [x] Render Blueprint declares a generated `APP_MASTER_KEY`.
- [x] Tests cover QA guard, encrypted storage, migration, query-token rejection and cookie flags.

## Verification completed locally

- [x] `APP_MASTER_KEY='<test-only-value>' .venv/bin/python -m pytest -q tests` — 17 passed.
- [x] `git diff --check` — clean.
- [x] Test-only key used; it is not the production key.
- [x] Production service was not changed by these source edits.

## Required before release

- [ ] Confirm production `APP_MASTER_KEY` is securely stored and stable. Never regenerate it casually: existing encrypted application secrets depend on it.
- [ ] Confirm backup is copied off-device and checksum verified.
- [ ] Complete a Supabase-compatible restore drill including Vault key portability and Storage objects.
- [ ] Review the complete diff, including untracked files, for accidental secrets and unintended behavior.
- [ ] Run the CI workflow in GitHub on the candidate commit.
- [ ] Deploy to a staging service first; test login, dashboard, secret reads/writes, QA approve/revise/reject paths, and health check.
- [ ] Confirm rollback path and access to the previous Render deployment.
- [ ] Obtain explicit owner approval before merging/pushing to `main` or triggering Render auto-deploy.

## Deployment guard

The Render Blueprint has `autoDeploy: true` on `main`. A push to `main` may deploy automatically. Do not push or merge until the release gates above are satisfied and explicit approval is given.
