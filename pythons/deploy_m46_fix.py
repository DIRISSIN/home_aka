"""Deploy fixed m46 curator system prompt to all global series."""

from __future__ import annotations

from pathlib import Path

from m46_curator_prompt import M46_CONTENT_CURATOR_SYSTEM

OUT = Path(__file__).resolve().parent.parent / "Database" / "apply_m46_curator_fix.sql"


def dollar_quote(body: str, tag: str = "m46") -> str:
    i = 0
    while True:
        t = f"{tag}{i}" if i else tag
        token = f"${t}$"
        if token not in body:
            return f"{token}{body}{token}"
        i += 1


def main() -> None:
    body = dollar_quote(M46_CONTENT_CURATOR_SYSTEM)
    sql = f"""
-- Fix Module 46 capacity bug: remove baked 2.osintDepth / hardcoded 15,
-- read TARGET_COUNT from Make user MAXIMUM CAPACITY line, soften path filters.
UPDATE public.prompt_templates
SET prompts_payload = jsonb_set(
  coalesce(prompts_payload, '{{}}'::jsonb),
  '{{m46_content_curator}}',
  coalesce(prompts_payload->'m46_content_curator', '{{}}'::jsonb)
    || jsonb_build_object('system', {body}),
  true
)
WHERE user_id = 'global';

SELECT series_type,
  (prompts_payload->'m46_content_curator'->>'system') LIKE '%TARGET_COUNT%' AS has_target,
  (prompts_payload->'m46_content_curator'->>'system') LIKE '%2.osintDepth%' AS has_broken_var,
  (prompts_payload->'m46_content_curator'->>'system') LIKE '%MUST NEVER exceed 15%' AS has_hard_15,
  (prompts_payload->'m46_content_curator'->>'system') LIKE '%Do NOT block /research/%' AS allows_research
FROM prompt_templates
WHERE user_id = 'global'
ORDER BY series_type;
"""
    OUT.write_text(sql.strip() + "\n", encoding="utf-8")
    print(f"WROTE {OUT} ({OUT.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
