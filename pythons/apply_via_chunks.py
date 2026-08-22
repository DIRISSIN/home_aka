"""Apply Dynamic Series Routing prompts one statement at a time via printed SQL.

Usage:
  python apply_via_chunks.py              # write SQL chunk files
  python apply_via_chunks.py --series CRYPTO_FUNDAMENTALS
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from dynamic_series_prompts import ARCHETYPE_PACING_BLUEPRINTS, PROMPT_PACK
from series_creator import ARCHETYPE_GENOMES, inject_genome_block, inject_pacing_rules
from shared_pipeline_prompts import SHARED_PROMPT_PACK

CHUNK_DIR = Path(__file__).resolve().parent.parent / "Database" / "prompt_sql_chunks"


def dollar_quote(body: str, tag: str) -> str:
    i = 0
    while True:
        t = f"{tag}{i}" if i else tag
        token = f"${t}$"
        if token not in body:
            return f"{token}{body}{token}"
        i += 1


def build_statements(series: str) -> list[str]:
    genome = ARCHETYPE_GENOMES[series]
    stmts: list[str] = [
        (
            "UPDATE public.prompt_templates\n"
            f"SET series_genome = {dollar_quote(json.dumps(genome, separators=(',', ':'), sort_keys=True), 'g')}::jsonb\n"
            f"WHERE user_id = 'global' AND series_type = '{series}';"
        )
    ]
    for key, body in PROMPT_PACK.items():
        text = inject_genome_block(body["user"], series, genome)
        if key == "m16_pacing_architect":
            text = inject_pacing_rules(
                text, series, ARCHETYPE_PACING_BLUEPRINTS[series]
            )
        node = json.dumps(
            {"system": body.get("system", ""), "user": text},
            ensure_ascii=False,
        )
        stmts.append(
            "UPDATE public.prompt_templates\n"
            "SET prompts_payload = jsonb_set(\n"
            "  coalesce(prompts_payload, '{}'::jsonb),\n"
            f"  '{{{key}}}',\n"
            f"  {dollar_quote(node, 'p')}::jsonb,\n"
            "  true\n"
            ")\n"
            f"WHERE user_id = 'global' AND series_type = '{series}';"
        )
    return stmts


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--series", default=None)
    args = parser.parse_args()
    CHUNK_DIR.mkdir(parents=True, exist_ok=True)

    series_list = (
        [args.series]
        if args.series
        else list(ARCHETYPE_GENOMES.keys())
    )
    for series in series_list:
        stmts = build_statements(series)
        for idx, sql in enumerate(stmts):
            path = CHUNK_DIR / f"{series}_{idx:02d}.sql"
            path.write_text(sql + "\n", encoding="utf-8")
            print(f"WROTE {path.name} ({len(sql)} chars)")

    for key, body in SHARED_PROMPT_PACK.items():
        node = json.dumps(
            {"system": body.get("system", ""), "user": body["user"]},
            ensure_ascii=False,
        )
        sql = (
            "UPDATE public.prompt_templates\n"
            "SET prompts_payload = jsonb_set(\n"
            "  coalesce(prompts_payload, '{}'::jsonb),\n"
            f"  '{{{key}}}',\n"
            f"  {dollar_quote(node, 'p')}::jsonb,\n"
            "  true\n"
            ")\n"
            "WHERE user_id = 'global';"
        )
        path = CHUNK_DIR / f"SHARED_{key}.sql"
        path.write_text(sql + "\n", encoding="utf-8")
        print(f"WROTE {path.name} ({len(sql)} chars)")


if __name__ == "__main__":
    main()
