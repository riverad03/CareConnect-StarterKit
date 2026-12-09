-- Escalation reasons by day: why conversations went to a person.
-- The AVA's handoff category when there is one, else the front door's reason code.
SELECT
  dt                                                                     AS day,
  coalesce(handoff_category, reason_code, '(no reason recorded)')        AS reason,
  coalesce(handoff_route, '(default)')                                   AS route,
  count(*)                                                               AS conversations,
  count_if(reached_agent)                                                AS reached_an_agent,
  round(avg(queue_seconds), 1)                                           AS avg_queue_seconds
FROM "${database}"."${table}"
WHERE dt >= date_format(current_date - INTERVAL '7' DAY, '%Y-%m-%d')
  AND reached_queue = true
GROUP BY 1, 2, 3
ORDER BY 1 DESC, 4 DESC
