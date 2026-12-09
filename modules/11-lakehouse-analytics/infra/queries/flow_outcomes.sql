-- Flow outcomes: how each flow ended (exit reason and transfer type), last 7 days.
SELECT
  f.name                                           AS flow,
  coalesce(f.type, '(unknown)')                    AS flow_type,
  coalesce(f.exit_reason, '(unknown)')             AS exit_reason,
  coalesce(f.transfer_type, '(none)')              AS transfer_type,
  count(*)                                         AS times,
  count(DISTINCT conversation_id)                  AS conversations
FROM "${database}"."${table}"
CROSS JOIN UNNEST(flows) AS t (f)
WHERE dt >= date_format(current_date - INTERVAL '7' DAY, '%Y-%m-%d')
GROUP BY 1, 2, 3, 4
ORDER BY 5 DESC
