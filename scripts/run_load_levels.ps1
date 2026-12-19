# B9: 1 / 5 / 10 clients x 50 requests. Usage:  .\scripts\run_load_levels.ps1 -Sender <uuid> -Receiver <uuid>
param([Parameter(Mandatory)][string]$Sender, [Parameter(Mandatory)][string]$Receiver)
New-Item -ItemType Directory -Force evidence | Out-Null
$out = "evidence/load_results.txt"
"# env: $(Get-Date -Format o) commit=$(git rev-parse --short HEAD)" | Tee-Object $out -Append
foreach ($c in 1,5,10) {
  $r = docker compose exec -T -e SENDER_ID=$Sender -e RECEIVER_ID=$Receiver -e REQUEST_COUNT=50 -e CONCURRENCY=$c api python scripts/load_transfers.py
  "concurrency=$c  $r" | Tee-Object $out -Append
}
