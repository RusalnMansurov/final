# Слайды (10–12) — порядок по ТЗ
1. Problem, scope, RUN_ID, цель
2. Архитектура: API, YugabyteDB(3), MinIO, 2 воркера, Compose (диаграмма)
3. Endterm: каталог файлов, checksum backup, restore (скрин RESTORE TEST PASSED)
4. Атомарный перевод + double-entry (SQL транзакции, 2 ledger-записи)
5. Идемпотентность + гонка за последние 100 (201 + 409, баланс 20)
6. Детерминированный чек, original/backup, совпадающие хэши
7. Lease recovery: RUNNING/worker-1 → stop → VERIFIED/worker-2, attempts=2
8. 3 ноды, Raft per tablet, результаты отказа 1 и 2 нод (таблица + скрин Tablets UI)
9. Деплой: Compose, volumes, секреты в .env, redeploy
10. Тесты + нагрузка 1/5/10 (один график)
11. Ограничения: один хост, DB↔S3 не атомарны, gaps
12. Вклад и выводы
