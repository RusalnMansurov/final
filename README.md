# Campus Wallet, Receipt Backup and Recovery

CSS4004 Distributed and Cloud Computing - endterm (file backup/restore) + final (wallet, receipts, 3-node YugabyteDB, 2 workers, Compose).

## Architecture
FastAPI -> YugabyteDB (YSQL): accounts, transfers, ledger, file catalogue, backup jobs.
Files and receipts -> MinIO (`originals/`, `backups/`, `restored/`). Two workers generate receipts, claim jobs with a lease, copy, and verify SHA-256.

* A transfer (balance check, 2 updates, transfer row, 2 ledger entries, pending receipt row) is **one DB transaction**; rows are locked in `account_id` order.
* `UNIQUE(run_id, idempotency_key)` + re-check after locking = idempotent; replay returns **200** with the same `transfer_id`; same key with a different body -> **422**.
* Write conflicts / node loss are retried (safe thanks to the idempotency key); if the DB cannot answer, the API returns **503**, never fake success.
* Receipt JSON + S3 key are deterministic -> worker crash/retry creates no second transaction. DB and S3 are **not** atomic with each other.
* Lease: `claim_job` takes PENDING or expired RUNNING jobs; completion requires `worker_id` match.
* Raft: one leader **per tablet**, not per database. 3 containers on 1 host = no host-level HA.

## Quick start (see RUNBOOK.md for the full B1-B9 sequence)
```powershell
copy .env.example .env      # edit RUN_ID, ADMIN_TOKEN, S3_BUCKET, MinIO creds
docker compose --profile cluster up -d --build
curl.exe http://localhost:8000/health
docker compose exec api pytest -q tests/test_integration.py
```
The API creates the bucket automatically if it does not exist.

## Routes
`GET /health` `POST/GET /accounts` `POST /transfers` `GET /transfers/{id}` `GET /ledger/{id}` `GET /reconcile`
`POST/GET /files` `GET /files/{id}` `GET /files/{id}/download/{original|backup|restored}` `POST /files/{id}/restore`

## Security
Never commit `.env`. Do not expose ports 5433, 7000, 9000, 9001, 15433 beyond your machine. Docker volumes are not backups.
AI assistance (Claude) was used for code review and documentation drafting; all results come from my own runs.
