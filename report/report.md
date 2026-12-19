# Campus Wallet, Receipt Backup and Recovery — Final Report
Student: Rusalan Mansurov  |  RUN_ID: `<RUN_ID>`  |  Commit: `<hash>`  |  Tag: final-release

## 1. Architecture
Client → FastAPI → YugabyteDB (3 nodes, RF3) ; FastAPI/workers → MinIO (`originals/ backups/ restored/`) ; 2 backup workers ; Docker Compose (7 services, volumes yb1/2/3-data, minio-data). *(вставьте диаграмму)*

## 2. Design decisions
**Atomicity.** `POST /transfers` is one transaction: lock both account rows (`ORDER BY account_id FOR UPDATE`) → balance check → 2 UPDATEs → INSERT transfer → 2 INSERT ledger (DEBIT/CREDIT) → INSERT pending receipt row → COMMIT. Any error rolls everything back. `CHECK (balance >= 0)` is a second line of defence.
**Idempotency.** `UNIQUE(run_id, idempotency_key)`; the key is re-checked after the row locks; replay returns HTTP 200 with the same transfer_id; same key + different body → 422. Retries after a lost response/connection are therefore safe.
**Concurrency control.** Row locks serialize spenders of the same account; the second request sees the reduced balance and gets 409. Consistent lock order prevents deadlocks. Write conflicts in YugabyteDB (SQLSTATE 40001) are retried with backoff (max 6 attempts).
**Receipts.** Written by workers after commit (DB and S3 are not atomic). Key `originals/<RUN_ID>/receipts/<transfer_id>.json`, JSON with `sort_keys` → identical bytes on retry → no duplicate financial effect.
**Backup & lease.** Job claim = single UPDATE with `status=PENDING OR (RUNNING AND lease_until<now())`; completion requires `worker_id` match → stale worker cannot overwrite the new owner. SHA-256 verified on original and on backup copy.
**Raft.** Each tablet has its own leader and 3 replicas; a write commits with majority (2/3). Not one global leader.

## 3. Experiments (ВСТАВИТЬ СВОИ РЕЗУЛЬТАТЫ)
| Test | Action | Observation | Evidence |
|---|---|---|---|
| Worker crash | stop worker-1 while RUNNING | `<state before/after, attempts, seconds>` | evidence/… |
| 1 DB node down | stop yb2 under load | `<errors/503 count, latency spike, leaders moved?>` | evidence/raft_failure_log.txt |
| 2 DB nodes down | stop yb2+yb3 | `<HTTP codes, timestamps>` | evidence/raft_two_nodes_log.txt |
| Recovery | start nodes | `<time to healthy, reconcile ok=true, totals equal>` | … |
| Redeploy | down/up | `<data survived>` | … |

## 4. Load tests (50 requests per level, 1.00 transfers)
| Concurrency | req/s | median ms | p95 ms | errors |
|---|---|---|---|---|
| 1 | | | | |
| 5 | | | | |
| 10 | | | | |
Environment: `<CPU/RAM/OS/Docker>`; WORKER_DELAY_SECONDS=0.

## 5. Limitations
Single Docker host (no host-level HA); DB commit and S3 write not atomic (receipt may lag; worker reconciles); single MinIO node; admin-token auth only; RF3 tolerates 1 node failure, not 2; load numbers are from one laptop.

## 6. Contributions & AI disclosure
`<commit summary / work log>`; Claude was used for code review and docs drafting; I verified and ran everything myself.

## References
YugabyteDB docs (Docker quick start, scaling tutorial); MinIO docs; psycopg 3; FastAPI.
