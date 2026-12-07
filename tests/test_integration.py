
import hashlib
import time

import pytest
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app
from app.storage import s3


def test_upload_backup_loss_and_restore():
    original_content = (
        b"Campus Wallet Endterm Integration Test"
    )

    original_hash = hashlib.sha256(
        original_content
    ).hexdigest()

    headers = {
        "X-Admin-Token": settings.admin_token
    }

    with TestClient(app) as client:

        # 1. Upload a file
        response = client.post(
            "/files",
            params={"owner_name": "integration-test"},
            files={
                "file": (
                    "integration-test.txt",
                    original_content,
                    "text/plain",
                )
            },
            headers=headers,
        )

        assert response.status_code == 201

        uploaded = response.json()
        file_id = uploaded["file_id"]

        assert uploaded["sha256"] == original_hash

        # 2. Wait for the backup worker
        deadline = time.time() + 60
        details = None

        while time.time() < deadline:
            response = client.get(
                f"/files/{file_id}"
            )

            assert response.status_code == 200

            details = response.json()

            if details["backup_job"]["status"] == "VERIFIED":
                break

            if details["backup_job"]["status"] == "FAILED":
                pytest.fail("Backup worker failed")

            time.sleep(2)

        assert details is not None
        assert details["backup_job"]["status"] == "VERIFIED"
        assert details["file"]["status"] == "BACKED_UP"

        # 3. Delete the original object
        original_key = (
            f"originals/{settings.run_id}/"
            f"{file_id}/integration-test.txt"
        )

        s3.delete_object(
            Bucket=settings.s3_bucket,
            Key=original_key,
        )

        # 4. Confirm that the original is missing
        with pytest.raises(ClientError):
            s3.head_object(
                Bucket=settings.s3_bucket,
                Key=original_key,
            )

        # 5. Restore the file from backup
        response = client.post(
            f"/files/{file_id}/restore",
            headers=headers,
        )

        assert response.status_code == 200
        assert response.json()["status"] == "RESTORED"

        # 6. Download the restored file
        response = client.get(
            f"/files/{file_id}/download/restored"
        )

        assert response.status_code == 200

        restored_content = response.content

        # 7. Compare the restored content
        restored_hash = hashlib.sha256(
            restored_content
        ).hexdigest()

        assert restored_hash == original_hash
        assert restored_content == original_content

        print("RESTORE TEST PASSED")
