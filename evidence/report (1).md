# Campus Wallet — Receipt Backup and Recovery
## CSS4004 Distributed and Cloud Computing — Final Project Report

**Student:** Ruslan Mansurov, S23068624  **RUN_ID:** `CWFB-RUSLAN-RUN01`
**Repository:** https://github.com/RusalnMansurov/final  **Release tag:** `final-release` (code deployed and tested at commit `dbb0f9f`)
**Endterm tag:** `endterm-pre-defense` (`2e6b995`)  **Instructor:** Kazi Golam Rabbany

> Every number in this report comes from runs on the author's machine under `RUN_ID=CWFB-RUSLAN-RUN01`.
> Raw logs are in `evidence/`; the run manifest (`evidence/run_manifest.txt`) is in the appendix.

---

## 1. Goal and scope

Campus Wallet stores simulated student credits. A transfer debits one account, credits another and
writes two ledger entries in one database transaction. Every transfer creates a JSON receipt that is
stored in MinIO, backed up and can be restored.

The final project extends the endterm (file upload, backup worker, SHA-256 verification, restore) with:
an atomic wallet with a double-entry ledger; idempotent transfers that stay correct under concurrency;
deterministic receipts through the same backup pipeline; a 3-node YugabyteDB cluster (Raft, RF 3) with
failure experiments; two backup workers with lease-based recovery; local Docker Compose deployment from
a Git tag; and a load test at three concurrency levels.

## 2. Architecture

```
                 HTTP (X-Admin-Token, Idempotency-Key)
   client  ───────────────────────────────►  api (FastAPI, uvicorn)
                                               │  │
                     SQL (multi-host DSN)      │  │  S3 (originals/)
              ┌────────────────────────────────┘  └──────────────┐
              ▼                                                  ▼
   ┌───────────────────── YugabyteDB, RF = 3 ─────────────┐    MinIO (S3)
   │   yb1 (master + tserver)                             │   originals/<RUN_ID>/...
   │   yb2 (master + tserver)     Raft group per tablet   │   backups/<RUN_ID>/...
   │   yb3 (master + tserver)                             │      ▲
   └───────────────────▲──────────────────────────────────┘      │ copy + SHA-256 verify
                       │  claim job (lease), complete (worker_id) │
              backup-worker-1  ,  backup-worker-2  ────────────────┘
```

Seven containers run on one host with Docker Compose: `yb1`, `yb2`, `yb3`, `minio`, `api`,
`backup-worker-1`, `backup-worker-2`. Persistent volumes: `yb1-data`, `yb2-data`, `yb3-data`, `minio-data`.
Services talk over the private Compose network; the host exposes only the API (8000), MinIO (9000/9001)
and the YugabyteDB UI (15433).

**Main tables:** `accounts`, `transfers` (unique `idempotency_key` per run), `ledger_entries`
(one DEBIT and one CREDIT per transfer), `files`, `backup_jobs` (`status`, `worker_id`, `attempts`, `lease_until`).

**Transfer flow:**

1. `POST /transfers` opens one database transaction.
2. Checks the idempotency key. Same key and same body → returns the existing transfer (HTTP 200).
   Same key with a different body → HTTP 422.
3. Locks both account rows with `SELECT ... FOR UPDATE` **in `account_id` order**.
4. Checks the balance (not enough → HTTP 409), updates both balances, inserts the transfer, two ledger rows
   and the pending receipt record.
5. Commits → HTTP 201, transfer status `RECEIPT_PENDING`. Any error rolls everything back.
6. A worker writes the receipt JSON to `originals/<RUN_ID>/receipts/<transfer_id>.json` and queues a backup job.
7. A worker copies it to `backups/...`, checks SHA-256, marks the job `VERIFIED`, the file `BACKED_UP`
   and the transfer `RECEIPT_READY`.

## 3. Design decisions

### 3.1 Atomicity
Balance changes, both ledger rows, the transfer row and the pending receipt are written in **one SQL
transaction**. Either all are visible or none. `CHECK (balance >= 0)` is a second line of defence.
The invariant "transfers do not change the total balance" is checked by `/reconcile` and by the SQL query
from B7 (every transfer must have exactly one DEBIT and one CREDIT of equal amount).

### 3.2 Locking order
Transfers A→B and B→A could each lock one row and wait for the other (deadlock). Locking both rows in
ascending `account_id` order means every transaction takes locks in the same order, so no cycle can form.

### 3.3 Idempotency
The client sends `Idempotency-Key`. The key is unique per run and is re-checked **after** the row locks are
taken, so two parallel requests with the same key cannot both create a transfer. A repeat returns HTTP 200
with the same `transfer_id` and moves no money. This protects a client that retries after a lost response.

### 3.4 Retries and honest failure
YugabyteDB uses optimistic concurrency, so conflicting transactions can fail with SQLSTATE `40001`.
The API retries such errors and lost connections with backoff (up to 6 attempts). If the database is still
unavailable, the API returns **HTTP 503** instead of a fake success.

### 3.5 Deterministic receipts
The receipt key and JSON content (serialized with sorted keys) depend only on the transfer: RUN_ID,
transfer_id, accounts, amount and the two ledger rows. Re-creating a receipt after a crash produces the same
object key, the same bytes and the same SHA-256, and never a second financial transaction.

### 3.6 Database and S3 are not atomic
A YugabyteDB commit and a MinIO write cannot be one transaction. The transfer is committed first with
`RECEIPT_PENDING`; the receipt and its backup job can be retried; the transfer becomes `RECEIPT_READY` only
after the backup is verified. The S3 step never moves money.

### 3.7 Lease-based worker recovery
A worker claims a job with one `UPDATE`: the job must be `PENDING`, or `RUNNING` with `lease_until < now()`;
it sets `status=RUNNING`, its `worker_id` and `lease_until = now() + LEASE_SECONDS`. Candidate selection uses
`FOR UPDATE SKIP LOCKED`. Completion contains `WHERE worker_id = <me>`, so a worker that lost its lease
changes 0 rows and cannot overwrite the newer owner's result.

### 3.8 Raft in YugabyteDB
Tables are split into **tablets**; each tablet is its own Raft group with a leader and two followers (RF 3).
There is no single "database leader"; `yb_servers()` shows membership, while tablet leadership is seen in
the UI and with `yb-admin list_tablets`. A write needs a majority (2 of 3 replicas), so the cluster
tolerates **one** node failure for tablets with replicas on the remaining nodes, but **not two**.

## 4. Experiments and results

**Environment:** one laptop — Intel Core i5-12450H (8 cores / 12 threads), 7.7 GB RAM, Windows 11 Home;
Docker 29.2.1 (Docker Desktop, WSL2). The Docker VM had **4 CPUs and 4.8 GiB** for all 7 containers,
below the recommended 8 GB free RAM (see Limitations). YugabyteDB `2026.1.3.2-b1` on all nodes.

### 4.1 Endterm workflow in the integrated system (A1)
`test.txt` was uploaded, backed up by worker-1 (`VERIFIED`, attempts 1), the original was deleted
(download → HTTP 404) and restored from the verified backup. Original and restored SHA-256 are identical
(`44265686…6e47ef6`). `test_upload_backup_loss_and_restore` still passes in the final suite.

### 4.2 Cluster (B1)
`yb_servers()` shows 3 nodes (`yb1`, `yb2`, `yb3`, `primary`, zone `rack1`). UI: 3 nodes RUNNING,
40 tablets, 0 under-replicated, 0 unavailable, RF 3.

### 4.3 Wallet, idempotency, race and receipt (B2–B4)

| Check | Expected | Observed |
|---|---|---|
| Transfer 25.00 Alice→Bob, key `pay-CWFB-RUSLAN-RUN01-001` | 201 | **201**, run_id = CWFB-RUSLAN-RUN01 |
| Balances | 975.00 / 125.00 | **975.00 / 125.00** |
| Ledger for the transfer | 1 DEBIT + 1 CREDIT | **DEBIT 25.00 + CREDIT 25.00** |
| Transfer status | RECEIPT_READY | **RECEIPT_READY**, receipt **BACKED_UP** |
| Repeat with same key | 200, same id, no money moved | **200, same transfer_id, balances unchanged** |
| Race: two parallel 80.00 from a 100.00 account | one 201, one 409, balance 20.00 | **201 + 409 "Insufficient balance", balance 20.00** |
| Receipt original vs backup SHA-256 | equal | **equal** (`AFF7990C…EF4AD`) |
| Receipt content | RUN_ID, transfer, accounts, amount, 2 ledger rows | **all present** |

### 4.4 Worker lease recovery (B5)
`WORKER_DELAY_SECONDS=10`, `LEASE_SECONDS=15` (`evidence/lease_recovery.txt`).

| Local time | Event |
|---|---|
| 22:07:16 | worker-1 claims the job, attempt 1 |
| 22:07:17 | worker-1 is killed (`docker compose kill`) |
| 22:07:20–30 | job stays `RUNNING` owned by worker-1 (lease not expired) |
| 22:07:31 | lease expires, worker-2 claims the job, attempt 2 |
| 22:07:41 | worker-2 finishes: `VERIFIED`, attempts = 2, file `BACKED_UP` |

**Lesson learned.** In an earlier run the lease was shorter than the processing time (`LEASE=5`, `DELAY=10`).
The lease expired while the worker was still busy, the job was claimed again and again (`attempts = 4`), and the
logs showed `completion ignored because another worker owns job` (`evidence/lease_race_before_fix_worker*.txt`).
No data was corrupted — the `worker_id` condition rejected the stale completions — but work was repeated. The lease
must be clearly longer than normal job time.

### 4.5 One node down under load (B6)
Load: same sender/receiver, 5 concurrent clients, 150 s, 1.00 transfers; the node was stopped for ~80 s.

| Run | Requests | Req/s | Median | p95 | Max | Errors |
|---|---|---|---|---|---|---|
| No failure (control) | 1595 | 10.61 | 439 ms | 654 ms | 1 395 ms | 0 |
| `yb2` stopped | 823 | 5.48 | 415 ms | 7 703 ms | 20 017 ms | 0 |
| `yb3` stopped | 801 | 5.33 | 414 ms | 7 710 ms | ≈20 000 ms | 0 |

- Writes continued with **zero client errors** while one of three nodes was down.
- The **median did not change**, but **tail latency grew 10–15×** and throughput fell about 2×. Both runs showed one
  ~20 s stall near the stop, then groups of 4–5 requests delayed ~8 s every ~8 s until the node returned.
  The control run had no such stalls (max 1.4 s).
- The node stayed `ALIVE` 15 s after the stop and became `DEAD` after ~80 s; only then did `yb_servers()` show 2 rows.
- **Leaders moved:** with `yb3` stopped, leaders of `ledger_entries` and `transfers` moved from `yb3` to `yb1` within
  15 s. With `yb2` stopped nothing moved, because `yb2` led none of these tables. After recovery leaders were
  redistributed, not necessarily to their old nodes.
- Consistency: the transfer count grew exactly by the number of successful requests (+823, +801) and the total
  balance stayed 44 680.00 with no unbalanced transfers.

The cause of the periodic ~8 s stalls was **not determined**. They appear for both nodes, so leader moves of the
observed tables do not explain them; RPC timeouts to the unreachable node are a possible, unverified explanation.

### 4.6 Two nodes down — quorum lost, and recovery (B6)
`yb2` and `yb3` stopped, only `yb1` running (`evidence/raft_two_nodes_log.txt`).

- 3 write attempts → **HTTP 503** after ~50–53 s each ("Database unavailable or too contended"). No success.
- `GET /accounts` → HTTP 500 after 8 s; `/health` → 503; `yb-admin` could not reach a master leader.
- After restarting both nodes, all 3 tablet servers were `ALIVE` within 6 s, `/health` was ok and a recovery transfer
  returned 201.
- Transfer count unchanged during the outage, none of the `quorum-*` keys appeared later, total balance unchanged,
  `/reconcile` ok.

### 4.7 Reconciliation and integration tests (B7)
The B7 SQL check for transfers without exactly one DEBIT and one CREDIT of equal amount returned **0 rows**
(`evidence/reconcile_sql.txt`). The integration suite — the six reference tests plus added tests for the
last-balance race and key reuse — gives **9 passed** (`evidence/pytest_final.txt`). Totals per RUN_ID change only
when new accounts are created (tests create their own); transfers never change them. Early runs under the template
RUN_ID are kept in the database and excluded from the results.

### 4.8 Deployment from a clean tag (B8)
On 2026-12-19 at 23:30 (+05:00) the repository was cloned into a new folder (`C:\dev\final-check`), tag
`final-release` (commit `dbb0f9f`) was checked out and `.env` was created locally (never committed). Docker Compose
v5.0.2, project name `final-check`, fresh volumes.

| Check | Result |
|---|---|
| `docker compose --profile cluster up -d --build` | **7 services Up**, api `healthy` |
| `/health` | `{"status":"ok","run_id":"CWFB-RUSLAN-RUN01"}` |
| Smoke transfer 10.00, key `b8-CWFB-RUSLAN-RUN01-001` | **RECEIPT_READY**, receipt `BACKED_UP`, SHA-256 `eb85accd…8e4555` |
| Smoke upload → original deleted → restore | original and restored SHA-256 **equal** (`01F12D03…E7416C`) |
| Integration suite on the clean deployment | **9 passed** |
| Redeploy (`down` without `-v`, then `up -d`) | accounts **8 before / 8 after**, `/health` ok |

The only manual step was the known volume-ownership fix: Docker created the named volumes as root while YugabyteDB
runs as uid 10001, so `chown` was applied to the three `yb*-data` volumes before the first start
(full B8 output: `evidence/b8_deployment.txt`). A persistent volume is not a backup: it does not survive host loss; the verified MinIO copy and the
restore procedure are the recovery mechanism.

### 4.9 Load test (B9)
50 requests per level, 1.00 transfers, unique keys, `WORKER_DELAY_SECONDS=0`, fresh accounts, commit `c1413a8`
(`evidence/load_results.txt`).

| Clients | Duration | Req/s | Median | p95 | Max | Errors |
|---|---|---|---|---|---|---|
| 1 | 11.30 s | 4.43 | 216 ms | 263 ms | 315 ms | 0 |
| 5 | 4.53 s | 11.04 | 440 ms | 498 ms | 652 ms | 0 |
| 10 | 4.76 s | 10.50 | 756 ms | 1 594 ms | 2 322 ms | 0 |

![B9 load chart](b9_load_chart.png)

From 1 to 5 clients throughput rose about 2.5×; from 5 to 10 it did not rise, while median latency grew 1.7× and
p95 3.2×. The system plateaued at about 11 transfers/s and the total balance was the same before and after.
A likely reason is that every request debits the **same sender row** and credits the **same receiver row**, so row
locks are taken one after another (hypothesis, not tested with many account pairs). One run per level; results
are not comparable across machines or settings.

## 5. Limitations

- **Single host:** all 7 containers run on one machine, so the host is a single point of failure; a node "failure"
  is a stopped container, not a lost machine, disk or network partition. All nodes are in one zone (`rack1`).
- **Resources:** 4 CPUs and 4.8 GiB in the Docker VM for 3 DB nodes, MinIO, API and 2 workers.
- **DB/S3 consistency boundary:** not atomic; relies on retries and the `RECEIPT_PENDING` state.
- **Slow failure:** with quorum lost the API answers 503 only after ~50 s (retries × connect timeout).
- **Read errors:** `GET /accounts` returns 500 instead of 503 when the database is down.
- **Hidden retries:** "0 errors" is client-side; internal API retries were not counted.
- **Security:** no TLS or authentication inside the cluster; single MinIO instance holds originals and backups.
- **Load pattern:** one hot sender/receiver pair measures contention, not peak capacity.

## 6. Contributions and AI use

Individual project by Ruslan Mansurov (S23068624): code integration and fixes, cluster setup, all experiments,
evidence, report and slides. The commit history in the repository records the work from endterm to final release.

AI disclosure: Claude (Anthropic) was used to review code, suggest fixes (HTTP 200 on idempotent repeat, key
re-check after locking, retry/503 handling, `SKIP LOCKED` in the claim query), write helper PowerShell scripts and
draft this report. All experiments were run and all numbers were measured by the author, who remains responsible
for every result.

## 7. References

- YugabyteDB Docker quick start: https://docs.yugabyte.com/stable/quick-start/docker/
- YugabyteDB scaling tutorial: https://docs.yugabyte.com/stable/develop/tutorials/build-and-learn/chapter2-scaling-with-yugabytedb/
- MinIO documentation: https://docs.min.io/
- PostgreSQL documentation (`SELECT ... FOR UPDATE`, `SKIP LOCKED`, SQLSTATE 40001): https://www.postgresql.org/docs/
- CSS4004 Final Project specification (Parts A–D).

## Appendix — Run manifest
See `evidence/run_manifest.txt`.
