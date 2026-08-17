UPDATE public.prompt_templates
SET series_genome = $g${"audit_past_predictions":false,"authority":"high","emotional_curve":"tension_release","narrative":"analytical","night_owl_scope":"weekly","osint_time_horizon":"7d","pacing":"fast","use_audience_memory":true,"visual_density":"high"}$g$::jsonb
WHERE user_id = 'global' AND series_type = 'MARKET_WEEKLY';
