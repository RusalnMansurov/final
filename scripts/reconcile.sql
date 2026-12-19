-- B7 reconciliation. Run before and after every failure experiment.
SELECT run_id, sum(balance) AS total_balance FROM accounts GROUP BY run_id;

-- must return ZERO rows
SELECT t.transfer_id, count(*) AS entries,
  count(*) FILTER (WHERE l.direction='DEBIT')  AS debits,
  count(*) FILTER (WHERE l.direction='CREDIT') AS credits,
  sum(CASE WHEN l.direction='DEBIT' THEN l.amount ELSE -l.amount END) AS net
FROM transfers t JOIN ledger_entries l USING(transfer_id)
GROUP BY t.transfer_id
HAVING count(*)<>2
  OR count(*) FILTER (WHERE l.direction='DEBIT')<>1
  OR count(*) FILTER (WHERE l.direction='CREDIT')<>1
  OR sum(CASE WHEN l.direction='DEBIT' THEN l.amount ELSE -l.amount END)<>0;
