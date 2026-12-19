import hashlib
import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import boto3
import httpx
import pytest

BASE = os.getenv("API_URL", "http://localhost:8000")
TOKEN = os.environ["ADMIN_TOKEN"]
RUN_ID = os.environ["RUN_ID"]
BUCKET = os.environ["S3_BUCKET"]
HEADERS = {"X-Admin-Token": TOKEN}
client = httpx.Client(base_url=BASE, timeout=30)
s3 = boto3.client("s3", region_name="us-east-1",
                  endpoint_url=os.getenv("S3_ENDPOINT_URL") or "http://localhost:9000")

def account(name, balance):
    response = client.post("/accounts", json={"owner_name": f"{name}-{uuid.uuid4()}",
        "initial_balance": str(balance)}, headers=HEADERS)
    assert response.status_code == 201, response.text
    return response.json()["account_id"]

def balance_of(account_id):
    rows = client.get("/accounts").json()
    return next(r["balance"] for r in rows if r["account_id"] == account_id)

def transfer(sender, receiver, amount, key=None):
    return client.post("/transfers", json={"from_account": sender, "to_account": receiver,
        "amount": str(amount)}, headers={**HEADERS, "Idempotency-Key": key or str(uuid.uuid4())})

def wait_file(file_id, wanted, seconds=45):
    deadline = time.time() + seconds
    while time.time() < deadline:
        response = client.get(f"/files/{file_id}")
        if response.status_code == 200 and response.json()["file"]["status"] in wanted:
            return response.json()
        time.sleep(1)
    pytest.fail(f"File {file_id} did not reach {wanted}")

@pytest.fixture(scope="module")
def wallet():
    return account("sender", 1000), account("receiver", 50)

def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["run_id"] == RUN_ID

def test_wallet_transfer_and_idempotency(wallet):
    sender, receiver = wallet
    key = f"test-{uuid.uuid4()}"
    before = balance_of(sender)
    first = transfer(sender, receiver, 25, key)
    second = transfer(sender, receiver, 25, key)
    assert first.status_code == 201 and second.status_code == 200
    assert first.json()["transfer_id"] == second.json()["transfer_id"]
    assert float(balance_of(sender)) == float(before) - 25  # debited once only

def test_idempotency_key_reuse_with_other_body_is_rejected(wallet):
    sender, receiver = wallet
    key = f"test-{uuid.uuid4()}"
    assert transfer(sender, receiver, 1, key).status_code == 201
    assert transfer(sender, receiver, 2, key).status_code == 422

def test_two_ledger_entries(wallet):
    sender, receiver = wallet
    result = transfer(sender, receiver, 5).json()
    entries = client.get(f"/ledger/{result['transfer_id']}").json()
    assert len(entries) == 2
    assert {e["direction"] for e in entries} == {"DEBIT", "CREDIT"}

def test_insufficient_balance(wallet):
    sender, receiver = wallet
    poor = account("poor", 10)
    response = transfer(poor, receiver, 11)
    assert response.status_code == 409

def test_last_balance_race_cannot_overdraw():
    poor = account("race-poor", 100)
    r1, r2 = account("race-r1", 0), account("race-r2", 0)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(transfer, poor, r1, 80, f"race-A-{uuid.uuid4()}"),
                   pool.submit(transfer, poor, r2, 80, f"race-B-{uuid.uuid4()}")]
        codes = sorted(f.result().status_code for f in futures)
    assert codes == [201, 409]
    assert float(balance_of(poor)) == 20.0

def test_receipt_is_backed_up(wallet):
    sender, receiver = wallet
    result = transfer(sender, receiver, 3).json()
    file_id = result["receipt"]["file_id"]
    details = wait_file(file_id, {"BACKED_UP"})
    assert details["file"]["file_kind"] == "RECEIPT"
    assert details["backup_job"]["status"] == "VERIFIED"

def test_reconciliation_is_clean():
    body = client.get("/reconcile").json()
    assert body["ok"] is True, body

def test_upload_backup_loss_and_restore():
    content = f"original evidence for {RUN_ID} {uuid.uuid4()}".encode()
    response = client.post("/files?owner_name=pytest", files={"file": ("evidence.txt", content)},
                           headers=HEADERS)
    assert response.status_code == 201, response.text
    file_id = response.json()["file_id"]
    wait_file(file_id, {"BACKED_UP"})
    listing = s3.list_objects_v2(Bucket=BUCKET, Prefix=f"originals/{RUN_ID}/{file_id}/")
    original_key = listing["Contents"][0]["Key"]
    s3.delete_object(Bucket=BUCKET, Key=original_key)
    restored = client.post(f"/files/{file_id}/restore", headers=HEADERS)
    assert restored.status_code == 200, restored.text
    downloaded = client.get(f"/files/{file_id}/download/restored")
    assert downloaded.content == content
    assert hashlib.sha256(downloaded.content).hexdigest() == response.json()["sha256"]
