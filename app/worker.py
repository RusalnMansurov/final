
import hashlib
import logging
import time

from .config import settings
from .db import connect, init_db
from .storage import copy_object, get_bytes


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)

log = logging.getLogger("backup-worker")


def claim_job():
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            """
            WITH candidate AS (
                SELECT job_id
                FROM backup_jobs
                WHERE status = 'PENDING'
                   OR (status = 'RUNNING' AND lease_until < now())
                ORDER BY created_at
                LIMIT 1
            )
            UPDATE backup_jobs j
            SET status = 'RUNNING',
                worker_id = %s,
                lease_until = now() + (%s || ' seconds')::interval,
                attempts = j.attempts + 1,
                updated_at = now()
            FROM candidate c
            WHERE j.job_id = c.job_id
              AND (
                  j.status = 'PENDING'
                  OR (j.status = 'RUNNING' AND j.lease_until < now())
              )
            RETURNING j.job_id, j.file_id, j.attempts
            """,
            (settings.worker_id, settings.lease_seconds),
        )

        row = cur.fetchone()
        conn.commit()

        return row


def fail_job(job_id, message):
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE backup_jobs
            SET status = CASE
                    WHEN attempts < 3 THEN 'PENDING'
                    ELSE 'FAILED'
                END,
                last_error = %s,
                worker_id = NULL,
                lease_until = NULL,
                updated_at = now()
            WHERE job_id = %s
              AND worker_id = %s
              AND status = 'RUNNING'
            """,
            (message[:1000], job_id, settings.worker_id),
        )

        conn.commit()

    log.error("job failed job=%s error=%s", job_id, message)


def process_job(job):
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM files WHERE file_id = %s",
                (job["file_id"],),
            )

            row = cur.fetchone()

        if not row or not row["original_key"]:
            raise ValueError("Original object is not ready")

        original = get_bytes(row["original_key"])

        original_hash = hashlib.sha256(original).hexdigest()

        if original_hash != row["sha256"]:
            raise ValueError("Original checksum differs from catalogue")

        if settings.worker_delay_seconds:
            time.sleep(settings.worker_delay_seconds)

        backup_key = (
            f"backups/{row['run_id']}/"
            f"{row['file_id']}/{row['original_name']}"
        )

        copy_object(row["original_key"], backup_key)

        backup = get_bytes(backup_key)

        backup_hash = hashlib.sha256(backup).hexdigest()

        if backup_hash != row["sha256"]:
            raise ValueError("Backup checksum differs from catalogue")

        with connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                UPDATE backup_jobs
                SET status = 'VERIFIED',
                    last_error = NULL,
                    lease_until = NULL,
                    updated_at = now()
                WHERE job_id = %s
                  AND worker_id = %s
                  AND status = 'RUNNING'
                """,
                (job["job_id"], settings.worker_id),
            )

            if cur.rowcount != 1:
                conn.rollback()
                log.warning(
                    "completion ignored because another worker owns job=%s",
                    job["job_id"],
                )
                return

            cur.execute(
                """
                UPDATE files
                SET backup_key = %s,
                    status = 'BACKED_UP',
                    updated_at = now()
                WHERE file_id = %s
                """,
                (backup_key, row["file_id"]),
            )

            conn.commit()

        log.info(
            "backup verified file=%s attempts=%s",
            row["file_id"],
            job["attempts"],
        )

    except Exception as exc:
        fail_job(
            job["job_id"],
            f"{type(exc).__name__}: {exc}",
        )


def run():
    init_db()

    log.info(
        "starting worker=%s run=%s",
        settings.worker_id,
        settings.run_id,
    )

    while True:
        try:
            job = claim_job()

            if job:
                process_job(job)
            else:
                time.sleep(2)

        except Exception as exc:
            log.exception("worker loop error: %s", exc)
            time.sleep(3)


if __name__ == "__main__":
    run()
