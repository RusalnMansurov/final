# B6 row 2: stop yb2 AND yb3 (RF3 majority lost). Writes must fail honestly, no fake success.
# Run ONLY when all three nodes are ALIVE.
# Usage: powershell -ExecutionPolicy Bypass -File .\scripts\two_node_failure.ps1 -Sender <uuid> -Receiver <uuid>
# Takes about 6-9 minutes. Do not type anything into the console while it runs.
param(
  [Parameter(Mandatory)][string]$Sender,
  [Parameter(Mandatory)][string]$Receiver,
  [int]$Attempts = 3
)

Set-Location (Split-Path $PSScriptRoot -Parent)
New-Item -ItemType Directory -Force evidence | Out-Null
$log = "evidence\raft_two_nodes_log.txt"
function Log($m) { "$(Get-Date -Format o)  $m" | Tee-Object -FilePath $log -Append }
function Admin([string[]]$a) { docker compose exec -T yb1 bin/yb-admin --master_addresses yb1:7100 @a 2>&1 }
function Member {
  docker compose exec -T yb1 bin/ysqlsh -h yb1 -U yugabyte -d yugabyte -c "SELECT host,node_type,zone FROM yb_servers() ORDER BY host;" 2>&1 | Tee-Object -FilePath $log -Append
}
function Post-Transfer([string]$key) {
  $tmp = Join-Path $env:TEMP "cw_body.json"
  $json = '{"from_account":"' + $Sender + '","to_account":"' + $Receiver + '","amount":"1.00"}'
  [IO.File]::WriteAllText($tmp, $json)
  curl.exe -s -m 150 -w "`nHTTP %{http_code}" -X POST http://localhost:8000/transfers `
    -H "X-Admin-Token: $($env:ADMIN_TOKEN)" -H "Idempotency-Key: $key" `
    -H "Content-Type: application/json" --data-binary "@$tmp"
}

Log "######## TWO NODES DOWN EXPERIMENT RUN_ID=$($env:RUN_ID) ########"
Log "===== BEFORE ====="
Member
Admin @("list_all_tablet_servers") | Tee-Object -FilePath $log -Append
Log "reconcile: $(curl.exe -s -m 30 http://localhost:8000/reconcile)"

Log "ACTION: docker compose stop yb2 yb3"
docker compose stop yb2 yb3 | Out-Null
$stopTime = Get-Date
Start-Sleep -Seconds 20

$stamp = Get-Date -Format yyyyMMddHHmmss
for ($i = 1; $i -le $Attempts; $i++) {
  $key = "quorum-$stamp-$i"
  Log "write attempt $i with quorum lost, Idempotency-Key=$key"
  $sw = [Diagnostics.Stopwatch]::StartNew()
  $res = Post-Transfer $key
  $sw.Stop()
  Log "write attempt $i answered after $([int]$sw.Elapsed.TotalSeconds) s: $res"
}

Log "read /accounts with quorum lost:"
$sw = [Diagnostics.Stopwatch]::StartNew()
$r = curl.exe -s -m 60 -o NUL -w "HTTP %{http_code}" http://localhost:8000/accounts
Log "  /accounts -> $r after $([int]$sw.Elapsed.TotalSeconds) s"
$r = curl.exe -s -m 60 -w "`nHTTP %{http_code}" http://localhost:8000/health
Log "  /health -> $r"
Log "master/tablet-server view with quorum lost (errors here are expected):"
Admin @("list_all_tablet_servers") | Tee-Object -FilePath $log -Append

Log "ACTION: docker compose start yb2 yb3  (outage lasted $([int]((Get-Date) - $stopTime).TotalSeconds) s)"
docker compose start yb2 yb3 | Out-Null
$startTime = Get-Date

$alive = 0
$deadline = (Get-Date).AddSeconds(240)
while ($alive -lt 3 -and (Get-Date) -lt $deadline) {
  Start-Sleep -Seconds 5
  $t = (Admin @("list_all_tablet_servers")) -join "`n"
  $alive = ([regex]::Matches($t, "ALIVE")).Count
}
Log "recovery: $alive tablet servers ALIVE after $([int]((Get-Date) - $startTime).TotalSeconds) s"
Start-Sleep -Seconds 30

Log "===== AFTER RECOVERY ====="
Member
Admin @("list_all_tablet_servers") | Tee-Object -FilePath $log -Append
foreach ($t in "accounts", "ledger_entries", "transfers") {
  Log "-- leaders of $t --"
  Admin @("list_tablets", "ysql.yugabyte", $t) | Tee-Object -FilePath $log -Append
}
Log "reconcile: $(curl.exe -s -m 30 http://localhost:8000/reconcile)"
Log "health: $(curl.exe -s -m 30 http://localhost:8000/health)"

Log "did any outage-time write commit? (retries may finish after nodes return; idempotency keys prove it)"
docker compose exec -T yb1 bin/ysqlsh -h yb1 -U yugabyte -d yugabyte -c "SELECT idempotency_key, status, created_at FROM transfers WHERE idempotency_key LIKE 'quorum-$stamp-%' ORDER BY idempotency_key;" 2>&1 | Tee-Object -FilePath $log -Append

Log "recovery write test:"
Log (Post-Transfer "recovery-$stamp")
Log "reconcile final: $(curl.exe -s -m 30 http://localhost:8000/reconcile)"