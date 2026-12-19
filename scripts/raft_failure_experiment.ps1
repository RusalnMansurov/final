# B6: stop one DB node under continuous load; snapshot cluster state before / during / after.
# Usage (from the project folder):
#   powershell -ExecutionPolicy Bypass -File .\scripts\raft_failure_experiment.ps1 -Sender <uuid> -Receiver <uuid> [-Node yb2]
# Do NOT type or paste anything into the console while it runs (about 4 minutes).
# Do not use -Node yb1: yb-admin and the UI run through yb1.
param(
  [Parameter(Mandatory)][string]$Sender,
  [Parameter(Mandatory)][string]$Receiver,
  [string]$Node = "yb2",
  [int]$Duration = 150,   # workload length, seconds
  [int]$StopAt = 10,      # stop the node this many seconds after the workload starts
  [int]$Down = 80         # keep the node down this long (heartbeat timeout is about 60 s)
)

Set-Location (Split-Path $PSScriptRoot -Parent)
New-Item -ItemType Directory -Force evidence | Out-Null
$log = "evidence\raft_failure_log.txt"
function Log($m) { "$(Get-Date -Format o)  $m" | Tee-Object -FilePath $log -Append }

function Admin([string[]]$a) {
  docker compose exec -T yb1 bin/yb-admin --master_addresses yb1:7100 @a 2>&1
}

function Snapshot([string]$label, [bool]$withReconcile) {
  Log "===== $label ====="
  Log "-- yb_servers() --"
  docker compose exec -T yb1 bin/ysqlsh -h yb1 -U yugabyte -d yugabyte -c "SELECT host,node_type,zone FROM yb_servers() ORDER BY host;" 2>&1 | Tee-Object -FilePath $log -Append
  Log "-- yb-admin list_all_tablet_servers (State ALIVE/DEAD) --"
  Admin @("list_all_tablet_servers") | Tee-Object -FilePath $log -Append
  foreach ($t in "accounts", "ledger_entries", "transfers") {
    Log "-- tablets and leaders of table $t --"
    Admin @("list_tablets", "ysql.yugabyte", $t) | Tee-Object -FilePath $log -Append
  }
  if ($withReconcile) {
    Log "-- reconcile --"
    curl.exe -s -m 30 http://localhost:8000/reconcile | Tee-Object -FilePath $log -Append
  }
}

Log "######## RAFT FAILURE EXPERIMENT node=$Node RUN_ID=$($env:RUN_ID) ########"
Snapshot "BEFORE" $true

Log "workload start: duration=${Duration}s concurrency=5 (offsets +Ns below are relative to this moment)"
$dir = (Get-Location).Path
$job = Start-Job -ArgumentList $dir, $Sender, $Receiver, $Duration {
  param($d, $s, $r, $dur)
  Set-Location $d
  docker compose exec -T -e SENDER_ID=$s -e RECEIVER_ID=$r -e DURATION_SECONDS=$dur -e CONCURRENCY=5 -e PRINT_TIMELINE=1 api python scripts/load_transfers.py 2>&1
}
$t0 = Get-Date
Start-Sleep -Seconds $StopAt

Log "ACTION: docker compose stop $Node  (workload offset +$([int]((Get-Date) - $t0).TotalSeconds)s)"
docker compose stop $Node | Out-Null
$stopTime = Get-Date

Start-Sleep -Seconds 15
Snapshot "DURING outage, about 15 s after stop" $false

$left = $Down - ((Get-Date) - $stopTime).TotalSeconds
if ($left -gt 0) { Start-Sleep -Seconds ([int]$left) }
Snapshot "DURING outage, about $Down s after stop (heartbeat timeout passed)" $false

Log "ACTION: docker compose start $Node  (workload offset +$([int]((Get-Date) - $t0).TotalSeconds)s)"
docker compose start $Node | Out-Null

Log "waiting for the workload to finish..."
$out = Receive-Job -Job $job -Wait -AutoRemoveJob
Log "===== WORKLOAD RESULT (TL lines = requests slower than 1 s or failed) ====="
$out | ForEach-Object { Log $_ }

Start-Sleep -Seconds 45
Snapshot "AFTER RECOVERY" $true
Log "Also take browser screenshots of http://localhost:15433 (Overview and Nodes/Tablets) during and after."
