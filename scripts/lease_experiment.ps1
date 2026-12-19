# B5: backup-worker lease recovery experiment.
# Run from anywhere:  powershell -ExecutionPolicy Bypass -File .\scripts\lease_experiment.ps1
# After the experiment: ... -File .\scripts\lease_experiment.ps1 -Restore
param([switch]$Restore)

Set-Location (Split-Path $PSScriptRoot -Parent)

function Load-Env {
  Get-Content .env | ForEach-Object {
    if ($_ -match '^\s*([^#=]+)=(.*)$') { Set-Item "env:$($Matches[1].Trim())" $Matches[2].Trim() }
  }
}

if ($Restore) {
  (Get-Content .env) -replace '^WORKER_DELAY_SECONDS=.*', 'WORKER_DELAY_SECONDS=0' | Set-Content .env -Encoding ascii
  Load-Env
  docker compose --profile cluster up -d --force-recreate backup-worker-1 backup-worker-2
  Start-Sleep 8
  "delay now: " + (docker compose exec -T backup-worker-1 printenv WORKER_DELAY_SECONDS)
  exit 0
}

Load-Env
New-Item -ItemType Directory -Force evidence | Out-Null
$log = "evidence\lease_recovery.txt"
function Log($m) { "$(Get-Date -Format o)  $m" | Tee-Object -FilePath $log -Append }
function Sql($q) {
  (docker compose exec -T yb1 bin/ysqlsh -h yb1 -U yugabyte -d yugabyte -t -A -F ' | ' -c $q) -join ""
}

Log "===== lease recovery experiment, RUN_ID=$($env:RUN_ID) ====="

# 0. both workers must be running
docker compose --profile cluster start backup-worker-1 backup-worker-2 | Out-Null
Start-Sleep 5

# 1. pre-flight: values INSIDE the containers
$ok = $true
foreach ($svc in "backup-worker-1", "backup-worker-2") {
  $lease = (docker compose exec -T $svc printenv LEASE_SECONDS) -join ""
  $delay = (docker compose exec -T $svc printenv WORKER_DELAY_SECONDS) -join ""
  $lease = $lease.Trim(); $delay = $delay.Trim()
  Log "$svc  LEASE_SECONDS=$lease  WORKER_DELAY_SECONDS=$delay"
  if (-not ($lease -match '^\d+$') -or -not ($delay -match '^\d+$')) { $ok = $false; continue }
  if ([int]$delay -lt 5 -or [int]$lease -le [int]$delay) { $ok = $false }
}
if (-not $ok) {
  Log "ABORT: need WORKER_DELAY_SECONDS >= 5 and LEASE_SECONDS > WORKER_DELAY_SECONDS in BOTH containers."
  Log "Fix .env (delay=10, lease=15), reload env in this window, recreate the workers, run again."
  exit 1
}

# 2. upload a fresh file
"lease test $($env:RUN_ID) $(Get-Date -Format o)" | Out-File lease.txt -Encoding ascii
$up = curl.exe -s -X POST "http://localhost:8000/files?owner_name=lease-test" -H "X-Admin-Token: $($env:ADMIN_TOKEN)" -F "file=@lease.txt" | ConvertFrom-Json
$fid = $up.file_id
if (-not $fid) { Log "ABORT: upload failed"; exit 1 }
Log "uploaded file_id=$fid"
$q = "SELECT status, worker_id, attempts, lease_until FROM backup_jobs WHERE file_id='$fid';"

# 3. wait until some worker has the job in RUNNING
$owner = ""
$deadline = (Get-Date).AddSeconds(30)
while (-not $owner -and (Get-Date) -lt $deadline) {
  $owner = (Sql "SELECT worker_id FROM backup_jobs WHERE file_id='$fid' AND status='RUNNING';").Trim()
  if (-not $owner) { Start-Sleep -Milliseconds 300 }
}
if (-not $owner) {
  Log "ABORT: job never reached RUNNING. State now: $(Sql $q)"
  exit 1
}
Log "STATE BEFORE KILL : $(Sql $q)"
Log "KILL container backup-$owner (simulated crash)"
docker compose kill "backup-$owner" | Out-Null

# 4. watch the other worker take over after the lease expires
$end = (Get-Date).AddSeconds(75)
$state = ""
while ((Get-Date) -lt $end) {
  Start-Sleep -Seconds 3
  $state = Sql $q
  Log "state: $state"
  if ($state -match '^VERIFIED') { break }
}

# 5. evidence from the logs
Log "----- worker log lines (claimed / verified / ignored) -----"
foreach ($svc in "backup-worker-1", "backup-worker-2") {
  Log "[$svc]"
  docker compose logs --since 5m $svc 2>&1 | Select-String "claimed job|backup verified|completion ignored" | ForEach-Object { Log $_.Line }
}
Log "FINAL: $(Sql $q)"
Log "file API: $(curl.exe -s "http://localhost:8000/files/$fid")"

# 6. bring the killed worker back
docker compose --profile cluster start "backup-$owner" | Out-Null
Log "restarted backup-$owner. Expected: VERIFIED, worker_id = the OTHER worker, attempts = 2."
Log "Now run this script with -Restore to set WORKER_DELAY_SECONDS=0."
