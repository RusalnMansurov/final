
# Campus Wallet — File Backup and Recovery

## 1. Project Description

This project implements a file backup and recovery system for Campus Wallet.

The system allows users to upload files, store file metadata, create backup copies, verify file integrity using SHA-256 checksums, and restore files after simulated data loss.

This implementation covers the Endterm Part A requirements: File Backup and Recovery.

## 2. Architecture

The project uses the following components:

- **FastAPI** — provides the REST API for uploading, listing, downloading, and restoring files.
- **YugabyteDB** — stores file metadata and backup job statuses.
- **MinIO** — stores original files, backup copies, and restored files.
- **Backup Worker** — processes backup jobs and verifies file integrity.
- **Docker Compose** — runs all required services.

## 3. Backup Workflow

1. A user uploads a file through the API.
2. The original file is stored in MinIO.
3. File metadata and a backup job are saved in YugabyteDB.
4. The Backup Worker claims the pending job.
5. The worker copies the original file into the backup storage.
6. SHA-256 checksums are compared.
7. The job receives the `VERIFIED` status.
8. The file receives the `BACKED_UP` status.

## 4. Recovery Workflow

1. The original file is deleted to simulate data loss.
2. The system verifies that the original object is missing.
3. The API restores the file from its verified backup.
4. The restored file is downloaded.
5. Its SHA-256 checksum and content are compared with the original.

## 5. Project Structure

```text
campus-wallet-backup/
├── app/
│   ├── __init__.py
│   ├── config.py
│   ├── db.py
│   ├── main.py
│   ├── schema.sql
│   ├── storage.py
│   └── worker.py
├── scripts/
│   └── simulate_loss.py
├── tests/
│   └── test_integration.py
├── evidence/
├── report/
│   └── slides/
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
├── .env.example
├── .gitignore
└── README.md
```

## 6. Configuration

Create a local `.env` file based on `.env.example`.

Set a unique `RUN_ID`, a strong `ADMIN_TOKEN`, MinIO credentials, and a unique bucket name.

Do not commit `.env` or expose credentials.

## 7. Run the Project

Start the required services:

```bash
docker compose up -d --build
```

Check service status:

```bash
docker compose ps
```

Check API health:

```bash
curl http://localhost:8000/health
```

Open API documentation:

http://localhost:8000/docs

## 8. Integration Test

Run the Endterm integration test:

```bash
docker compose exec api pytest -q tests/test_integration.py::test_upload_backup_loss_and_restore
```

The test verifies upload, backup creation, simulated original loss, restoration, and file integrity.

## 9. Endterm Scope

This implementation focuses only on Part A: File Backup and Recovery.

Wallet transfers, multi-node cluster experiments, and additional workers are outside the current Endterm scope.
