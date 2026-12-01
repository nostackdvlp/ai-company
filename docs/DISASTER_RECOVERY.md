# AI Company — Disaster Recovery Runbook

Last reviewed: 2026-12-01
Production: Supabase project `brigade-ai` (Free), Render service `ai-company`.
This runbook is operational guidance, not proof that a full Supabase restore has already been tested.

## 1. Current recovery position

- A custom-format PostgreSQL dump exists at:
  `backups/pre_security_migration_20261201_134050.dump`
- SHA-256:
  `9b904926810f5dda999dfcf14d77874d3f865f6551de41eaf88b0fbe79896f5c`
- Size: 1,005,637 bytes.
- Archive TOC inspection succeeded (484 entries).
- A local restore test succeeded for application schemas/data after excluding Supabase Vault, because the local Postgres.app instance does not provide the Supabase-specific `supabase_vault` extension.
- Therefore this is a verified partial restore, **not** a full-fidelity Supabase restore.
- The backup directory is ignored by Git and restricted locally. Keep a second encrypted copy outside this computer; never commit dumps or keys.

## 2. What the PostgreSQL dump does and does not protect

The dump protects the database objects and rows captured by `pg_dump`. It is not a complete Supabase project backup.

Explicitly account for:

1. **Vault / encrypted database values.** The dump contains encrypted values, not the Supabase project root encryption key. A restore into a different project needs the original project's root key to read Vault secrets and other values encrypted with that key.
2. **Storage objects.** PostgreSQL stores Storage metadata, but the actual uploaded objects are not included in a database dump. Back up bucket objects separately.
3. **Supabase-managed services and configuration.** Auth provider settings, redirect URLs, SMTP, Edge Functions, project secrets, webhooks, Realtime publication configuration, custom domains, network restrictions and other dashboard settings may require separate export/reconfiguration.
4. **Database roles and passwords.** Confirm roles and grants in the target. Passwords for custom roles may need resetting.
5. **Application secrets.** Render environment variables (including `APP_MASTER_KEY`) are separate from the database and must be retained in a secure password manager / deployment secret store. Never put them in Git or this runbook.

## 3. Routine backup procedure

1. Confirm the target project ref and database identity before running any export.
2. Create a timestamped custom-format dump using `pg_dump` with SSL. Supply the connection string through a protected environment/temporary credential file; never place it in shell history or command output.
3. Use restrictive permissions: backup directory `0700`, dump file `0600`.
4. Record file size and SHA-256. Verify the archive with `pg_restore --list`.
5. Copy the dump to an encrypted off-device location. Verify the copied checksum.
6. Maintain a rotation policy (at least daily while data changes, with weekly/monthly retention). The current Free plan does not provide Supabase-managed daily backups or PITR.
7. Periodically perform a restore drill into an isolated non-production target and record the results.

Suggested verification commands (run from repository root):

```sh
shasum -a 256 backups/<backup-file>.dump
pg_restore --list backups/<backup-file>.dump >/dev/null
```

## 4. Recovery into a new Supabase project (preferred)

Do not experiment against the live production database. Create a separate recovery project and restore there first.

1. Create a new Supabase project with a compatible PostgreSQL version and required extensions.
2. Restore the database archive into that project using a Supabase-compatible restore environment. Do not assume stock local PostgreSQL can restore Supabase-managed extensions or schemas.
3. Resolve extension dependencies before restoring dependent schemas/data. Do not silently omit Vault or any other schema in a production recovery.
4. **Restore the original Supabase root encryption key before relying on Vault data.**
   - Obtain the old project's root key through the official Supabase Management API while the old project is still active.
   - Apply that key to the new project's corresponding endpoint using a Personal Access Token held only in a secure local environment.
   - Treat the key as a production secret: do not print it, paste it into chat, commit it, or save it in this repository.
   - The key is project-wide and replacing a target project's key can make values encrypted with its previous key unreadable. Confirm the target project ref twice before applying it.
   - If the old project is paused/deleted or the key is unavailable, Vault data may not be recoverable.
5. Restore Storage objects separately, preserving bucket names and object paths; then verify object access and metadata.
6. Reconfigure Auth providers, URLs, SMTP, project secrets, Edge Functions, webhooks, Realtime publications, custom domains, network restrictions and other project settings as applicable.
7. Recreate/reset custom database role passwords and verify grants/default privileges.
8. Update application connection settings only after the recovery project passes validation.
9. Validate application login, reads/writes, background jobs, secret decryption, uploads/downloads and health checks.
10. Switch traffic only after explicit approval and a documented rollback plan. Keep the old project intact until the new one is proven.

Official Supabase references:
- Backup and restore: https://supabase.com/docs/guides/platform/migrating-within-supabase/backup-restore
- Database backups: https://supabase.com/docs/guides/platform/backups
- Vault and key portability: https://supabase.com/docs/guides/database/vault
- Restore to a new project: https://supabase.com/docs/guides/platform/clone-project

## 5. Restore drill acceptance criteria

A restore drill is complete only when all of the following pass:

- [ ] Dump checksum matches the recorded value.
- [ ] Restore completes without excluding application data or required Supabase components.
- [ ] All expected application schemas, tables, views, functions, indexes and policies are present.
- [ ] Row counts / application-level invariants match the source snapshot.
- [ ] Vault secrets can be decrypted by the intended authorized database role.
- [ ] Storage objects are present and readable.
- [ ] Auth configuration and login flow work.
- [ ] Application can read/write data and execute background jobs.
- [ ] Render health check passes after pointing a staging instance at the recovery project.
- [ ] Recovery time and any data loss window are recorded.

Until a Supabase-compatible Vault restore drill passes, status remains **PARTIALLY VERIFIED**.

## 6. Incident response order

1. Stop deployments and automated schema changes.
2. Determine whether the incident is application-only, database corruption, credential compromise, or project loss.
3. Preserve current evidence and take a fresh snapshot if the database is still readable.
4. Choose a recovery point and target. Prefer a new project to destructive in-place recovery.
5. Restore database, Vault key, Storage objects and service configuration in that order.
6. Validate against the acceptance criteria.
7. Obtain explicit owner approval before switching production traffic.
8. Rotate any credentials suspected to be exposed; update the application secret store and Render environment.
9. Document cause, recovery point, data loss, actions and follow-up controls.
