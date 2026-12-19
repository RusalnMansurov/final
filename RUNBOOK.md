# RUNBOOK (Windows / PowerShell) — от нуля до сдачи

> ⚠ Папка проекта лежит в OneDrive ("Рабочий стол", кириллица в пути). Лучше перенести в `C:\dev\campus-wallet-backup`: OneDrive-синхронизация и кириллица ломают Docker/Git.

## 0. Применить комплект к вашему репозиторию
```powershell
cd C:\dev\campus-wallet-backup           # ваш клон RusalnMansurov/final
# скопируйте файлы из этого архива поверх (app, scripts, tests, README, docker-compose.yml, RUNBOOK.md, report, evidence)
git checkout -b final-work
git add app/ tests/ ;                    git commit -m "Wallet: idempotent atomic transfers, retries, /reconcile"
git add scripts/ ;                       git commit -m "Add load, failure-experiment and reconcile scripts"
git add docker-compose.yml .env.example; git commit -m "Compose: cluster profile, final topology"
git add README.md RUNBOOK.md report/ evidence/run_manifest.txt; git commit -m "Docs: README, runbook, report skeleton"
```
Делайте коммиты **по мере работы** (разные дни) — оценивается история (B3, 5 баллов).
Перед этим убедитесь, что тег endterm есть: `git tag endterm-pre-defense <старый-коммит>`.

## 1. Настройка
```powershell
copy .env.example .env
# отредактируйте: RUN_ID=CWFB-RUSLAN-RUN01, ADMIN_TOKEN=<длинный>, S3_BUCKET=<уникальный>, AWS_* (пароль >= 8 символов)
Get-Content .env | ForEach-Object { if ($_ -match '^\s*([^#=]+)=(.*)$') { Set-Item "env:$($Matches[1].Trim())" $Matches[2].Trim() } }
```
Для DATABASE_URL в `.env` сразу поставьте multi-host строку (раскомментируйте).

## 2. B1 — кластер из 3 нод (≥ 8 GB RAM свободно)
```powershell
docker compose up -d yb1
docker compose --profile cluster up -d yb2 yb3
docker compose exec yb1 bin/ysqlsh -h yb1 -U yugabyte -d yugabyte -c "SELECT host,port,node_type,zone FROM yb_servers() ORDER BY host;"
docker compose --profile cluster up -d --build
curl.exe http://localhost:8000/health
```
Ожидание: 3 строки в yb_servers(), `status=ok` и ваш RUN_ID. Скриншот → evidence/.

## 3. B2 — счета и перевод
```powershell
$H = @{ "X-Admin-Token" = $env:ADMIN_TOKEN }
$a = Invoke-RestMethod -Method Post http://localhost:8000/accounts -Headers $H -ContentType application/json -Body (@{owner_name="Alice-$env:RUN_ID";initial_balance="1000.00"}|ConvertTo-Json)
$b = Invoke-RestMethod -Method Post http://localhost:8000/accounts -Headers $H -ContentType application/json -Body (@{owner_name="Bob-$env:RUN_ID";initial_balance="100.00"}|ConvertTo-Json)
$body = @{from_account=$a.account_id;to_account=$b.account_id;amount="25.00"}|ConvertTo-Json
$H2 = @{ "X-Admin-Token"=$env:ADMIN_TOKEN; "Idempotency-Key"="pay-$env:RUN_ID-001" }
$t = Invoke-RestMethod -Method Post http://localhost:8000/transfers -Headers $H2 -ContentType application/json -Body $body
$t | ConvertTo-Json
Invoke-RestMethod http://localhost:8000/ledger/$($t.transfer_id)      # DEBIT + CREDIT
Invoke-RestMethod http://localhost:8000/accounts                      # 975.00 / 125.00
```
## 4. B3 — идемпотентность и гонка
Повторите тот же `Invoke-RestMethod` с тем же ключом → тот же `transfer_id` (HTTP 200), балансы не изменились.
Гонка за последние 100: проще всего pytest — `docker compose exec api pytest -q tests/test_integration.py::test_last_balance_race_cannot_overdraw` (ожидание 201+409, баланс 20). Для демо — два окна PowerShell с `curl.exe` одновременно (80 → два разных получателя, ключи race-A / race-B).

## 5. B4 — чек и бэкап
```powershell
curl.exe -L http://localhost:8000/files/$($t.receipt.file_id)/download/original -o receipt-original.json
curl.exe -L http://localhost:8000/files/$($t.receipt.file_id)/download/backup   -o receipt-backup.json
Get-FileHash receipt-original.json, receipt-backup.json -Algorithm SHA256
```
Хэши совпадают, в JSON есть RUN_ID, transfer_id, ledger из 2 записей.

## 6. B5 — lease recovery
В `.env`: `WORKER_DELAY_SECONDS=10`, `LEASE_SECONDS=15`.
```powershell
docker compose --profile cluster up -d --force-recreate backup-worker-1 backup-worker-2
# загрузите файл:
"evidence $env:RUN_ID" | Out-File sample.txt -Encoding ascii
curl.exe -X POST "http://localhost:8000/files?owner_name=lease-test" -H "X-Admin-Token: $env:ADMIN_TOKEN" -F "file=@sample.txt"
$q="SELECT job_id,status,worker_id,attempts,lease_until FROM backup_jobs ORDER BY created_at DESC LIMIT 3;"
docker compose exec yb1 bin/ysqlsh -h yb1 -U yugabyte -d yugabyte -c $q
# когда RUNNING у worker-1 (может быть и worker-2 — тогда останавливайте того, кто взял):
docker compose stop backup-worker-1
Start-Sleep 20; docker compose exec yb1 bin/ysqlsh -h yb1 -U yugabyte -d yugabyte -c $q
docker compose logs --tail=80 backup-worker-2; docker compose start backup-worker-1
```
Нужно показать: RUNNING/worker-1 → остановка → VERIFIED/worker-2, attempts = 2. Потом верните `WORKER_DELAY_SECONDS=0` и пересоздайте воркеры.

## 7. B6 — Raft-эксперимент
Создайте счёт-отправитель с большим балансом (например 10000) и получателя.
```powershell
.\scripts\raft_failure_experiment.ps1 -Sender $a.account_id -Receiver $b.account_id
.\scripts\two_node_failure.ps1        -Sender $a.account_id -Receiver $b.account_id   # только после полного восстановления
```
Руками: http://localhost:15433 → Tablets: скриншоты лидеров **до** и **после** остановки yb2. Заполните таблицу в report/report.md фактическими значениями (время простоя, число ошибок/503, p95).
Если остановите yb1 — UI :15433 пропадёт (он на yb1); API продолжит работать через yb2/yb3 благодаря multi-host DATABASE_URL.

## 8. B7 — сверка и тесты
```powershell
Get-Content scripts\reconcile.sql | docker compose exec -T yb1 bin/ysqlsh -h yb1 -U yugabyte -d yugabyte
curl.exe http://localhost:8000/reconcile
docker compose exec api pytest -q tests/test_integration.py 2>&1 | Tee-Object evidence/pytest_output.txt
```
## 9. B8 — деплой с чистого тега
```powershell
git tag final-release; git push origin master --tags
cd $env:TEMP; git clone https://github.com/RusalnMansurov/final; cd final; git checkout final-release
copy <путь>\.env .env
docker compose --profile cluster up -d --build; docker compose ps          # 7 сервисов
docker compose --profile cluster down; docker compose --profile cluster up -d   # данные должны сохраниться
curl.exe http://localhost:8000/accounts
```
Не используйте `down -v` — это удалит volumes.

## 10. B9 — нагрузка
```powershell
.\scripts\run_load_levels.ps1 -Sender $a.account_id -Receiver $b.account_id
```
Постройте один график (rps и p95 по 1/5/10) из evidence/load_results.txt.

## 11. Сдача
Заполнить evidence/run_manifest.txt, report/report.md (5–7 стр., только свои числа), слайды из report/slides/slides.md (10–12), тег `final-release`, сертификат AWS Academy Cloud Foundations, раскрытие использования ИИ.
