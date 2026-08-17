"""
Deploy Dynamic Series Routing prompts (m16 / m98 / m110 / m243) into Supabase
prompt_templates for all global archetypes.

- MARKET_WEEKLY keeps the market-weekly PACING_RULES (base template).
- CRYPTO_FUNDAMENTALS / ONCHAIN_INVESTIGATION / FED_NARRATIVE_COLLISION get
  pinned educational/documentary/collision PACING_RULES + their genomes.
- m98 and m110 now carry <SERIES_GENOME> so live tape cannot infect evergreen.

Run:
    python apply_sentient_prompts.py
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from dotenv import load_dotenv
from supabase import create_client

from dynamic_series_prompts import ARCHETYPE_PACING_BLUEPRINTS, PROMPT_PACK
from series_creator import (
    ARCHETYPE_GENOMES,
    GENOME_AWARE_PROMPT_KEYS,
    inject_genome_block,
    inject_pacing_rules,
)

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

SUPABASE_URL = os.getenv("SUPABASE_URL")
# Prefer service role for writes; fall back to publishable if that is what local .env has.
SUPABASE_KEY = (
    os.getenv("SUPABASE_SERVICE_ROLE_KEY")
    or os.getenv("SUPABASE_SECRET_KEY")
    or os.getenv("SUPABASE_PUBLISHABLE_KEY")
    or os.getenv("SUPABASE_KEY")
)
if not SUPABASE_URL or not SUPABASE_KEY:
    raise SystemExit("Set SUPABASE_URL and a Supabase key in .env")

PROMPTS_OUT = (
    Path(__file__).resolve().parent.parent
    / "Prompts_Payload"
    / "3_dynamic_series_routing_prompts.json"
)

supabase = create_client(SUPABASE_URL, SUPABASE_KEY)


def write_local_payload_snapshot() -> None:
    """Keep a JSON snapshot for git / Make.com audits."""
    snapshot = {
        key: {"system": body["system"], "user": body["user"]}
        for key, body in PROMPT_PACK.items()
    }
    PROMPTS_OUT.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"WROTE {PROMPTS_OUT}")


def build_series_prompt_user(series_type: str, prompt_key: str) -> str:
    genome = ARCHETYPE_GENOMES[series_type]
    base_user = PROMPT_PACK[prompt_key]["user"]
    text = inject_genome_block(base_user, series_type, genome)
    if prompt_key == "m16_pacing_architect":
        blueprint = ARCHETYPE_PACING_BLUEPRINTS[series_type]
        text = inject_pacing_rules(text, series_type, blueprint)
    return text


def patch_series(series_type: str) -> None:
    rows = (
        supabase.table("prompt_templates")
        .select("id, prompts_payload")
        .eq("user_id", "global")
        .eq("series_type", series_type)
        .limit(1)
        .execute()
    )
    if not rows.data:
        print(f"SKIP {series_type}: no global row found")
        return

    payload = rows.data[0]["prompts_payload"] or {}
    genome = ARCHETYPE_GENOMES[series_type]

    for key in GENOME_AWARE_PROMPT_KEYS:
        payload.setdefault(key, {})
        payload[key]["system"] = PROMPT_PACK[key].get("system", "")
        payload[key]["user"] = build_series_prompt_user(series_type, key)

    row_id = rows.data[0]["id"]
    supabase.table("prompt_templates").update(
        {"prompts_payload": payload, "series_genome": genome}
    ).eq("id", row_id).execute()

    verify = (
        supabase.table("prompt_templates")
        .select("series_genome, prompts_payload")
        .eq("id", row_id)
        .limit(1)
        .execute()
    )
    stored = verify.data[0] if verify.data else {}
    stored_genome = stored.get("series_genome") or {}
    stored_m16 = (
        (stored.get("prompts_payload") or {})
        .get("m16_pacing_architect", {})
        .get("user", "")
    )
    wrote = (
        stored_genome.get("narrative") == genome.get("narrative")
        and "<SERIES_GENOME>" in stored_m16
    )

    m16 = payload["m16_pacing_architect"]["user"]
    m98 = payload["m98_data_audit"]["user"]
    flags = {
        "genome": "<SERIES_GENOME>" in m16 and "<SERIES_GENOME>" in m98,
        "mentor_pacing": (
            series_type != "CRYPTO_FUNDAMENTALS"
            or ("Mentor Close" in m16 and "Supportive Boundaries" in m16)
        ),
        "evergreen_firewall": (
            series_type != "CRYPTO_FUNDAMENTALS" or "MODE EVERGREEN" in m98
        ),
        "mentor_close_lock": (
            series_type != "CRYPTO_FUNDAMENTALS" or "Mentor Close" in m16
        ),
        "db_persisted": wrote,
    }
    status = "OK  " if wrote else "FAIL"
    print(
        f"{status} {series_type}: genome={genome.get('narrative')}/"
        f"{genome.get('night_owl_scope')} flags={flags}"
    )
    if not wrote:
        print(
            "  -> Write did not persist. Use a service_role key in .env, or apply "
            "Database/apply_<series>.sql via Supabase SQL editor / MCP execute_sql."
        )


if __name__ == "__main__":
    write_local_payload_snapshot()
    for series in (
        "MARKET_WEEKLY",
        "CRYPTO_FUNDAMENTALS",
        "ONCHAIN_INVESTIGATION",
        "FED_NARRATIVE_COLLISION",
    ):
        patch_series(series)
    print("Done. Re-run episode generation for CRYPTO_FUNDAMENTALS to validate clean synthesis.")
