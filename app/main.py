
import uuid
import hashlib
from contextlib import asynccontextmanager

from fastapi import FastAPI, File, Header, HTTPException, UploadFile
from fastapi.responses import StreamingResponse

from .config import settings
from .db import connect, init_db
from .storage import copy_object, delete_object, get_bytes, put_bytes, s3


@asynccontextmanager
async def lifespan(_app):
    init_db()
    yield


app = FastAPI(
    title="Campus Wallet File Backup and Recovery",
    lifespan=lifespan,
)

MAX_FILE_BYTES = 5 * 1024 * 1024


def require_admin(x_admin_token):
    if x_admin_token != settings.admin_token:
        raise HTTPException(
            status_code=401,
            detail="Valid X-Admin-Token is required",
        )


def public_file(row):
    return {
        "file_id": str(row["file_id"]),
        "run_id": row["run_id"],
        "owner_name": row["owner_name"],
        "original_name": row["original_name"],
        "file_kind": row["file_kind"],
        "sha256": row["sha256"],
        "size_bytes": row["size_bytes"],
        "status": row["status"],
    }


@app.get("/health")
def health():
    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute("SELECT 1 AS ok")
            cur.fetchone()

        s3.head_bucket(Bucket=settings.s3_bucket)

        return {
            "status": "ok",
            "run_id": settings.run_id,
        }

    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Dependency unavailable: {type(exc).__name__}",
        )


@app.post("/files", status_code=201)
async def upload_file(
    owner_name: str = "student",
    file: UploadFile = File(...),
    x_admin_token: str | None = Header(default=None),
):
    require_admin(x_admin_token)

    data = await file.read(MAX_FILE_BYTES + 1)

    if len(data) > MAX_FILE_BYTES:
        raise HTTPException(
            status_code=413,
            detail="Maximum file size is 5 MiB",
        )

    if not data:
        raise HTTPException(
            status_code=422,
            detail="Empty files are not allowed",
        )

    file_id = uuid.uuid4()

    key = (
        f"originals/{settings.run_id}/"
        f"{file_id}/{file.filename}"
    )

    digest = put_bytes(key, data)

    try:
        with connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO files(
                    file_id, run_id, owner_name, original_name,
                    file_kind, original_key, sha256,
                    size_bytes, status
                )
                VALUES (%s, %s, %s, %s, 'UPLOAD', %s, %s, %s, 'UPLOADED')
                """,
                (
                    file_id,
                    settings.run_id,
                    owner_name,
                    file.filename,
                    key,
                    digest,
                    len(data),
                ),
            )

            cur.execute(
                """
                INSERT INTO backup_jobs(job_id, file_id, status)
                VALUES (%s, %s, 'PENDING')
                """,
                (uuid.uuid4(), file_id),
            )

            conn.commit()

    except Exception:
        delete_object(key)
        raise

    return {
        "file_id": str(file_id),
        "sha256": digest,
        "status": "UPLOADED",
        "run_id": settings.run_id,
    }


@app.get("/files")
def list_files():
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT * FROM files
            WHERE run_id = %s
            ORDER BY created_at DESC
            """,
            (settings.run_id,),
        )

        return [public_file(row) for row in cur.fetchall()]


@app.get("/files/{file_id}")
def file_details(file_id: uuid.UUID):
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT * FROM files
            WHERE file_id = %s AND run_id = %s
            """,
            (file_id, settings.run_id),
        )

        row = cur.fetchone()

        if not row:
            raise HTTPException(404, "File not found")

        cur.execute(
            """
            SELECT status, worker_id, attempts, last_error
            FROM backup_jobs
            WHERE file_id = %s
            """,
            (file_id,),
        )

        return {
            "file": public_file(row),
            "backup_job": cur.fetchone(),
        }


@app.get("/files/{file_id}/download/{copy_kind}")
def download_file(file_id: uuid.UUID, copy_kind: str):
    if copy_kind not in {"original", "backup", "restored"}:
        raise HTTPException(
            422,
            "copy_kind must be original, backup, or restored",
        )

    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT * FROM files
            WHERE file_id = %s AND run_id = %s
            """,
            (file_id, settings.run_id),
        )

        row = cur.fetchone()

    if not row:
        raise HTTPException(404, "File not found")

    key = row[f"{copy_kind}_key"]

    if not key:
        raise HTTPException(
            404,
            f"No {copy_kind} copy is available",
        )

    response = s3.get_object(
        Bucket=settings.s3_bucket,
        Key=key,
    )

    return StreamingResponse(
        response["Body"].iter_chunks(),
        media_type="application/octet-stream",
        headers={
            "Content-Disposition":
                f'attachment; filename="{row["original_name"]}"'
        },
    )


@app.post("/files/{file_id}/restore")
def restore_file(
    file_id: uuid.UUID,
    x_admin_token: str | None = Header(default=None),
):
    require_admin(x_admin_token)

    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT f.*, j.status AS job_status
            FROM files f
            JOIN backup_jobs j ON j.file_id = f.file_id
            WHERE f.file_id = %s AND f.run_id = %s
            """,
            (file_id, settings.run_id),
        )

        row = cur.fetchone()

        if not row:
            raise HTTPException(
                404,
                "File or backup job not found",
            )

        if row["job_status"] != "VERIFIED" or not row["backup_key"]:
            raise HTTPException(
                409,
                "A verified backup is required",
            )

        restored_key = (
            f"restored/{settings.run_id}/"
            f"{file_id}/{row['original_name']}"
        )

        copy_object(row["backup_key"], restored_key)

        restored = get_bytes(restored_key)

        restored_hash = hashlib.sha256(restored).hexdigest()

        if restored_hash != row["sha256"]:
            raise HTTPException(
                500,
                "Restored checksum does not match catalogue",
            )

        cur.execute(
            """
            UPDATE files
            SET restored_key = %s,
                status = 'RESTORED',
                updated_at = now()
            WHERE file_id = %s
            """,
            (restored_key, file_id),
        )

        conn.commit()

    return {
        "file_id": str(file_id),
        "status": "RESTORED",
        "restored_key": restored_key,
        "sha256": row["sha256"],
    }
