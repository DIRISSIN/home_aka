"""Export Dynamic Series Routing prompts as a dollar-quoted SQL migration."""

from __future__ import annotations

import json
from pathlib import Path

from dynamic_series_prompts import ARCHETYPE_PACING_BLUEPRINTS, PROMPT_PACK
from series_creator import ARCHETYPE_GENOMES, inject_genome_block, inject_pacing_rules
from shared_pipeline_prompts import SHARED_PROMPT_PACK

OUT = Path(__file__).resolve().parent.parent / "Database" / "dynamic_series_routing_prompts.sql"


def dollar_quote(body: str, tag: str) -> str:
    i = 0
    while True:
        t = f"{tag}{i}" if i else tag
        token = f"${t}$"
        if token not in body:
            return f"{token}{body}{token}"
        i += 1


def main() -> None:
    parts = [
        "-- Dynamic Series Routing v3 — Modules 16 / 98 / 110 / 112 / 183 / 190 / 243 / 284",
        "-- Prefer: python pythons/apply_sentient_prompts.py",
        "-- This SQL is a portable snapshot of the same payload.",
        "",
        "begin;",
        "",
    ]
    for series in (
        "MARKET_WEEKLY",
        "CRYPTO_FUNDAMENTALS",
        "ONCHAIN_INVESTIGATION",
        "FED_NARRATIVE_COLLISION",
    ):
        genome = ARCHETYPE_GENOMES[series]
        genome_sql = dollar_quote(
            json.dumps(genome, separators=(",", ":"), sort_keys=True), "g"
        )
        parts.append(f"-- ===== {series} =====")
        for key, body in PROMPT_PACK.items():
            text = inject_genome_block(body["user"], series, genome)
            if key == "m16_pacing_architect":
                text = inject_pacing_rules(
                    text, series, ARCHETYPE_PACING_BLUEPRINTS[series]
                )
            node = {"system": body.get("system", ""), "user": text}
            node_sql = dollar_quote(json.dumps(node, ensure_ascii=False), "p")
            parts.append(
                "UPDATE public.prompt_templates\n"
                "SET prompts_payload = jsonb_set(\n"
                "  coalesce(prompts_payload, '{}'::jsonb),\n"
                f"  '{{{key}}}',\n"
                f"  {node_sql}::jsonb,\n"
                "  true\n"
                "),\n"
                f"series_genome = {genome_sql}::jsonb\n"
                f"WHERE user_id = 'global' AND series_type = '{series}';\n"
            )
        parts.append("")
    parts.append("-- ===== SHARED (all global series) =====")
    for key, body in SHARED_PROMPT_PACK.items():
        node = {"system": body.get("system", ""), "user": body["user"]}
        node_sql = dollar_quote(json.dumps(node, ensure_ascii=False), "p")
        parts.append(
            "UPDATE public.prompt_templates\n"
            "SET prompts_payload = jsonb_set(\n"
            "  coalesce(prompts_payload, '{}'::jsonb),\n"
            f"  '{{{key}}}',\n"
            f"  {node_sql}::jsonb,\n"
            "  true\n"
            ")\n"
            "WHERE user_id = 'global';\n"
        )
    parts.append("")
    parts.extend(["commit;", ""])
    OUT.write_text("\n".join(parts), encoding="utf-8")
    print(f"WROTE {OUT} ({OUT.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
