UPDATE public.prompt_templates
SET series_genome = $g${"audit_past_predictions":true,"authority":"high","emotional_curve":"shock_audit","narrative":"collision","night_owl_scope":"month","osint_time_horizon":"48h","pacing":"fast","use_audience_memory":true,"visual_density":"high"}$g$::jsonb
WHERE user_id = 'global' AND series_type = 'FED_NARRATIVE_COLLISION';
