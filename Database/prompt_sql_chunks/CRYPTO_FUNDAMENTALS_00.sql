UPDATE public.prompt_templates
SET series_genome = $g${"audit_past_predictions":false,"authority":"mentor","emotional_curve":"slow_burn","narrative":"explanatory","night_owl_scope":"none","osint_time_horizon":"all_time","pacing":"methodical","use_audience_memory":false,"visual_density":"medium"}$g$::jsonb
WHERE user_id = 'global' AND series_type = 'CRYPTO_FUNDAMENTALS';
