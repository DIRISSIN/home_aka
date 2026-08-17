UPDATE public.prompt_templates
SET series_genome = $g${"audit_past_predictions":false,"authority":"peer","emotional_curve":"slow_burn","narrative":"documentary","night_owl_scope":"none","osint_time_horizon":"all_time","pacing":"cinematic","use_audience_memory":true,"visual_density":"high"}$g$::jsonb
WHERE user_id = 'global' AND series_type = 'ONCHAIN_INVESTIGATION';
