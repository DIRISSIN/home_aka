SELECT series_type,
  series_genome->>'narrative' AS narrative,
  series_genome->>'night_owl_scope' AS scope,
  (prompts_payload->'m16_pacing_architect'->>'user') LIKE '%SERIES: CRYPTO_FUNDAMENTALS%' AS m16_is_cf,
  (prompts_payload->'m16_pacing_architect'->>'user') LIKE '%SERIES: MARKET_WEEKLY%' AS m16_is_mw,
  (prompts_payload->'m16_pacing_architect'->>'user') LIKE '%Supportive Boundaries%' AS supportive,
  (prompts_payload->'m98_data_audit'->>'user') LIKE '%LIVE MARKET DATA IS CONTAMINATION%' AS m98_firewall,
  (prompts_payload->'m110_red_team'->>'user') LIKE '%Mythbuster Pedagogical Red Team%' AS m110_myth
FROM prompt_templates
WHERE user_id = 'global'
ORDER BY series_type;
