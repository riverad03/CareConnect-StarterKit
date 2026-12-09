-- AVA containment by day and intent: of the verified conversations that reached
-- self-service, how many ended without a queue or an agent.
-- Module 01 sets journey_step to '2' when it hands a verified patient to the AVA
-- (module 03). "Contained" also counts a patient who simply left (see the README).
SELECT
  dt                                                        AS day,
  coalesce(intent, '(none)')                                AS intent,
  count(*)                                                  AS conversations,
  count_if(contained)                                       AS contained,
  count_if(NOT contained)                                   AS handed_off,
  round(100.0 * count_if(contained) / count(*), 1)          AS containment_pct
FROM "${database}"."${table}"
WHERE dt >= date_format(current_date - INTERVAL '7' DAY, '%Y-%m-%d')
  AND verified = true
  AND journey_step = '2'
GROUP BY 1, 2
ORDER BY 1 DESC, 3 DESC
