"""
Series Blueprint Architect — Narrative Blueprint + Series Genome →
<PACING_RULES> / <SERIES_GENOME> injection.

ROLE IN THE STACK (read carefully):
  ConfigPanel "Create Series" → POST /create-series (main.py) → THIS MODULE
    → mutates prompts_payload.m16_pacing_architect.user  (PACING_RULES + GENOME)
    → mutates prompts_payload.m243_osint_director.user   (GENOME only)
    → stores genome in prompt_templates.series_genome    (jsonb column)
    → Supabase prompt_templates

  Episode generation (intro_strategy / sponsor_block / outro_and_cta /
  audience_memory / fed_context) does NOT transit this file. Those objects go
  ConfigPanel → Make.com webhook directly. Make loads the saved prompts_payload
  by series_type and injects episode directives at runtime.

  script_id must NEVER be generated here — Make uses the native webhook bundle
  id ({{2.id}}) for ledger writes.

THE SERIES GENOME:
  A compact JSON object that downstream prompts decode to route context.
  The 4 global archetypes are pinned (deterministic, never drift); every
  user-created series gets a genome synthesized by GPT and validated against
  the enum whitelist below — infinite combinations, zero invalid values.
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import re
from typing import Any, Optional, Protocol

from openai import APIError, APITimeoutError, OpenAI, OpenAIError

from dynamic_series_prompts import ARCHETYPE_PACING_BLUEPRINTS

# OpenAI blueprint calls regularly take 20–60s; fail before the UI hangs forever.
DEFAULT_OPENAI_TIMEOUT_S = 90.0
DEFAULT_MODEL = "gpt-4o"

# Prompt keys that must carry <SERIES_GENOME> so live-market infection cannot
# cross series boundaries (Architect + Synthesis + Red Team + Quality Oracle +
# OSINT Director).
GENOME_AWARE_PROMPT_KEYS: tuple[str, ...] = (
    "m16_pacing_architect",
    "m98_data_audit",
    "m110_red_team",
    "m190_quality_oracle",
    "m243_osint_director",
)

PACING_BLOCK_FIND_RE = re.compile(r"<PACING_RULES>.*?</PACING_RULES>", re.DOTALL)
PACING_BLOCK_REPLACE_RE = re.compile(
    r"(<PACING_RULES>)(.*?)(</PACING_RULES>)",
    re.DOTALL,
)
STRAY_PACING_TAG_RE = re.compile(r"</?PACING_RULES>", re.IGNORECASE)

GENOME_BLOCK_FIND_RE = re.compile(r"<SERIES_GENOME>.*?</SERIES_GENOME>", re.DOTALL)
STRAY_GENOME_TAG_RE = re.compile(r"</?SERIES_GENOME>", re.IGNORECASE)

# ---------------------------------------------------------------------------
# SERIES GENOME — schema, archetypes, generation
# ---------------------------------------------------------------------------

# Whitelist. GPT output for custom series is coerced into these values.
GENOME_ENUMS: dict[str, list[str]] = {
    "pacing": ["fast", "methodical", "cinematic"],
    "authority": ["high", "peer", "mentor"],
    "narrative": ["analytical", "explanatory", "documentary", "collision"],
    "visual_density": ["high", "medium", "low"],
    "osint_time_horizon": ["48h", "7d", "30d", "all_time"],
    "emotional_curve": ["tension_release", "slow_burn", "shock_audit"],
}

# Context routing flags: which intelligence layers the Architect may consume.
# night_owl_scope: none | weekly | month
GENOME_DEFAULTS: dict[str, Any] = {
    "pacing": "fast",
    "authority": "high",
    "narrative": "analytical",
    "visual_density": "high",
    "osint_time_horizon": "7d",
    "emotional_curve": "tension_release",
    "night_owl_scope": "weekly",
    "use_audience_memory": True,
    "audit_past_predictions": False,
}

# The 4 Global Archetypes — pinned genomes, never generated, never drift.
ARCHETYPE_GENOMES: dict[str, dict[str, Any]] = {
    "MARKET_WEEKLY": {
        "pacing": "fast",
        "authority": "high",
        "narrative": "analytical",
        "visual_density": "high",
        "osint_time_horizon": "7d",
        "emotional_curve": "tension_release",
        "night_owl_scope": "weekly",
        "use_audience_memory": True,
        "audit_past_predictions": False,
    },
    "CRYPTO_FUNDAMENTALS": {  # Educational (Evergreen)
        "pacing": "methodical",
        "authority": "mentor",
        "narrative": "explanatory",
        "visual_density": "medium",
        "osint_time_horizon": "all_time",
        "emotional_curve": "slow_burn",
        "night_owl_scope": "none",          # evergreen: daily noise is poison
        "use_audience_memory": False,        # playlist entry points stand alone
        "audit_past_predictions": False,
    },
    "ONCHAIN_INVESTIGATION": {  # Documentary (Monthly Thursdays)
        "pacing": "cinematic",
        "authority": "peer",
        "narrative": "documentary",
        "visual_density": "high",
        "osint_time_horizon": "all_time",
        "emotional_curve": "slow_burn",
        "night_owl_scope": "none",
        "use_audience_memory": True,
        "audit_past_predictions": False,
    },
    "FED_NARRATIVE_COLLISION": {  # FED Meeting (Monthly, 24h post-meeting)
        "pacing": "fast",
        "authority": "high",
        "narrative": "collision",
        "visual_density": "high",
        "osint_time_horizon": "48h",
        "emotional_curve": "shock_audit",
        "night_owl_scope": "month",          # 4 weeklies + monthly trajectory
        "use_audience_memory": True,
        "audit_past_predictions": True,      # the public audit IS the format
    },
}

GENOME_SYSTEM_PROMPT = (
    "SYSTEM DIRECTIVE: SERIES GENOME SEQUENCER. You compress a YouTube series "
    "concept into a strict routing genome for an AI script pipeline. "
    "Return ONLY a valid JSON object with EXACTLY these keys:\n"
    f"- pacing: one of {GENOME_ENUMS['pacing']}\n"
    f"- authority: one of {GENOME_ENUMS['authority']}\n"
    f"- narrative: one of {GENOME_ENUMS['narrative']}\n"
    f"- visual_density: one of {GENOME_ENUMS['visual_density']}\n"
    f"- osint_time_horizon: one of {GENOME_ENUMS['osint_time_horizon']}\n"
    f"- emotional_curve: one of {GENOME_ENUMS['emotional_curve']}\n"
    "- night_owl_scope: 'none' | 'weekly' | 'month' — 'none' for evergreen/"
    "educational/historical formats (daily market noise would poison them), "
    "'weekly' for live-market commentary, 'month' ONLY for formats auditing "
    "a full month of data.\n"
    "- use_audience_memory: boolean — false for standalone/playlist formats, "
    "true for serialized formats with returning viewers.\n"
    "- audit_past_predictions: boolean — true ONLY if the format publicly "
    "re-scores its own past calls.\n"
    "DECODE THE INTENT, don't parrot keywords. 'Netflix-style history' → "
    "cinematic/documentary/all_time/none. 'weekly tactical briefing' → "
    "fast/analytical/7d/weekly. No values outside the whitelist. No prose."
)


def sanitize_series_type(series_name: str) -> str:
    """Normalize UI series name to prompt_templates.series_type key."""
    return series_name.strip().upper().replace(" ", "_")


def validate_genome(raw: dict[str, Any]) -> dict[str, Any]:
    """Coerce arbitrary GPT output into a guaranteed-valid genome."""
    genome = dict(GENOME_DEFAULTS)
    if not isinstance(raw, dict):
        return genome

    for key, allowed in GENOME_ENUMS.items():
        value = str(raw.get(key, "")).strip().lower()
        if value in allowed:
            genome[key] = value

    scope = str(raw.get("night_owl_scope", "")).strip().lower()
    if scope in ("none", "weekly", "month"):
        genome["night_owl_scope"] = scope

    for flag in ("use_audience_memory", "audit_past_predictions"):
        if isinstance(raw.get(flag), bool):
            genome[flag] = raw[flag]

    return genome


def generate_series_genome(
    series_name: str,
    user_description: str,
    *,
    client: Optional[OpenAI] = None,
    model: str = DEFAULT_MODEL,
    timeout: float = DEFAULT_OPENAI_TIMEOUT_S,
) -> dict[str, Any]:
    """
    Archetypes get their pinned genome; custom series get a GPT-sequenced one.
    Output is ALWAYS valid — GPT sloppiness is coerced by validate_genome.
    """
    series_type = sanitize_series_type(series_name)
    if series_type in ARCHETYPE_GENOMES:
        return dict(ARCHETYPE_GENOMES[series_type])

    ai = client or get_openai_client(timeout=timeout)
    try:
        response = ai.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": GENOME_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": (
                        f"SERIES NAME: {series_name}\n"
                        f"SERIES CONCEPT: {user_description}\n\n"
                        "Sequence the genome."
                    ),
                },
            ],
            temperature=0.2,
            response_format={"type": "json_object"},
            timeout=timeout,
        )
        raw = json.loads(response.choices[0].message.content or "{}")
    except (APITimeoutError, APIError, OpenAIError, json.JSONDecodeError):
        # A custom series with default genome is degraded, not broken.
        raw = {}

    return validate_genome(raw)


def format_genome_for_make(genome: dict[str, Any]) -> str:
    """Minified, key-sorted JSON — stable payload for Make.com prompt injection."""
    return json.dumps(genome, separators=(",", ":"), sort_keys=True)


def wrap_genome_block(series_name: str, genome: dict[str, Any]) -> str:
    """Human-readable genome block injected into prompt text."""
    scope = genome.get("night_owl_scope", "weekly")
    narrative = genome.get("narrative", "analytical")
    authority = genome.get("authority", "high")
    routing = {
        "none": (
            "NIGHT OWL FEEDS: OFF. You are STRICTLY FORBIDDEN from using daily/"
            "weekly market reports, spot prints, 200 WMA, STH Cost Basis, MVRV,"
            " SOPR, NUPL, ETF tactical flows, or any LIVE_DATABASE metric. "
            "Prioritize Perplexity OSINT (definitions, history, mechanics) "
            "exclusively. Educational/evergreen integrity > tape drama."
        ),
        "weekly": (
            "NIGHT OWL FEEDS: WEEKLY. Aggressively merge the Weekly Night Owl "
            "macro trend with live OSINT. The weekly thesis is your spine."
        ),
        "month": (
            "NIGHT OWL FEEDS: MONTH. Consume the Monthly Collision Report "
            "(4 weekly reports + prediction audit). Contrast the immediate "
            "reaction against the month-long structure."
        ),
    }[scope]
    persona = {
        "mentor": "PERSONA: patient beginner mentor. Warm, unhurried, never condescending.",
        "peer": "PERSONA: investigative peer. Forensic, tense, receipt-driven.",
        "high": "PERSONA: high-authority market veteran. Blunt, evidence-first.",
    }.get(str(authority), "PERSONA: match authority gene.")
    structure = {
        "explanatory": (
            "STRUCTURE LOCK: Curiosity Hook → Scaffold → Mechanism → Supportive "
            "Boundaries → Mentor Close. FORBIDDEN: Blind Hook, Aggressive "
            "Disclaimer, Cold Goodbye."
        ),
        "analytical": (
            "STRUCTURE LOCK: Blind Hook → tactical protocols → Aggressive "
            "Disclaimer → Cold Goodbye (market weekly)."
        ),
        "documentary": "STRUCTURE LOCK: cold open → chronology → money trail → reveal.",
        "collision": "STRUCTURE LOCK: shock open → expectation audit → HIT/MISS/PARTIAL.",
    }.get(str(narrative), "STRUCTURE LOCK: honor PACING_RULES for this series.")
    return (
        f"<SERIES_GENOME>\n"
        f"SERIES: {sanitize_series_type(series_name)}\n"
        f"GENOME: {format_genome_for_make(genome)}\n"
        f"CONTEXT ROUTING DIRECTIVE: {routing}\n"
        f"{persona}\n"
        f"{structure}\n"
        f"</SERIES_GENOME>"
    )


# ---------------------------------------------------------------------------
# OpenAI plumbing + Narrative Blueprint (unchanged contract)
# ---------------------------------------------------------------------------

ARCHITECT_SYSTEM_PROMPT = (
    "SYSTEM DIRECTIVE: SERIES BLUEPRINT ARCHITECT. You are creating a custom "
    "<PACING_RULES> blueprint for an AI Scriptwriter. The Scriptwriter operates in a "
    "7, 14, or 21-chapter format depending on the user's choice. Your job is to define "
    "the logical progression arc that the Scriptwriter MUST follow, REGARDLESS of the "
    "chapter count. RULES: 1. Do not define specific chapter numbers. Define 'Phases' "
    "named for THIS series (educational series must NOT reuse Blind Hook / Aggressive "
    "Disclaimer / Cold Goodbye). 2. For each Phase, define the emotional tension, the "
    "data classes allowed, and the progression of the argument. 3. Provide strict "
    "negative constraints (The 'Anti-Pattern') for this specific series — if the "
    "genome says night_owl_scope=none, ban live market metrics explicitly. "
    "4. Output a raw text string formatted with clear Markdown headers. DO NOT output JSON."
)


class SeriesBlueprintInput(Protocol):
    """Minimal contract from ConfigPanel / CreateSeriesRequest for blueprint generation."""

    series_name: str
    user_description: str


def get_openai_client(
    *,
    api_key: Optional[str] = None,
    timeout: float = DEFAULT_OPENAI_TIMEOUT_S,
) -> OpenAI:
    key = api_key or os.environ.get("OPENAI_API_KEY")
    if not key:
        raise RuntimeError("OPENAI_API_KEY is not set")
    return OpenAI(api_key=key, timeout=timeout)


def build_architect_user_prompt(
    series_name: str,
    user_description: str,
    genome: Optional[dict[str, Any]] = None,
) -> str:
    genome_hint = ""
    if genome:
        genome_hint = (
            f"\n\nSERIES GENOME (the blueprint MUST honor these traits): "
            f"{format_genome_for_make(genome)}\n"
            f"- pacing '{genome['pacing']}' dictates phase rhythm.\n"
            f"- narrative '{genome['narrative']}' dictates argument style.\n"
            f"- emotional_curve '{genome['emotional_curve']}' dictates tension arc."
        )
    closing_hint = (
        "For analytical/market series, you may use Blind Hook / Cold Goodbye. "
        "For explanatory/mentor/evergreen series, you MUST use Curiosity Hook, "
        "Supportive Boundaries, and Mentor Close instead — never Cold Goodbye or "
        "Aggressive Disclaimer. For documentary series use cold open / reveal / "
        "epilogue. Match the genome."
    )
    return (
        f"Generate the NARRATIVE BLUEPRINT for the following series:\n"
        f"SERIES NAME: {series_name}\n"
        f"CORE THESIS / BRIEF: {user_description}{genome_hint}\n\n"
        f"Frame this blueprint as strict instructions for a downstream AI. Define "
        f"phase names that match the series vibe. {closing_hint}"
    )


def generate_narrative_blueprint(
    series_name: str,
    user_description: str,
    *,
    genome: Optional[dict[str, Any]] = None,
    client: Optional[OpenAI] = None,
    model: str = DEFAULT_MODEL,
    timeout: float = DEFAULT_OPENAI_TIMEOUT_S,
) -> str:
    """
    Call GPT for a Markdown narrative blueprint (plain text — no JSON mode).
    Returns sanitized Markdown WITHOUT <PACING_RULES> wrappers.
    """
    ai = client or get_openai_client(timeout=timeout)

    try:
        ai_response = ai.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": ARCHITECT_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": build_architect_user_prompt(
                        series_name, user_description, genome
                    ),
                },
            ],
            temperature=0.7,
            # Explicit request timeout (seconds) in addition to client default.
            timeout=timeout,
        )
    except APITimeoutError as e:
        raise RuntimeError(
            f"OpenAI blueprint generation timed out after {timeout:.0f}s: {e}"
        ) from e
    except (APIError, OpenAIError) as e:
        raise RuntimeError(f"OpenAI API call failed: {e}") from e

    raw_content = ai_response.choices[0].message.content
    if not raw_content or not str(raw_content).strip():
        raise RuntimeError(
            "Empty response from OpenAI — expected a Markdown narrative blueprint"
        )

    # Strip any stray <PACING_RULES> tags the LLM may have hallucinated.
    # If they survived into the wrapped block, findall would see >1 match → 500.
    sanitized = STRAY_PACING_TAG_RE.sub("", str(raw_content)).strip()
    sanitized = STRAY_GENOME_TAG_RE.sub("", sanitized).strip()
    if not sanitized:
        raise RuntimeError(
            "Blueprint content was empty after stripping stray PACING_RULES tags"
        )
    return sanitized


def wrap_pacing_rules_block(series_name: str, blueprint_markdown: str) -> str:
    """Build the full <PACING_RULES>…</PACING_RULES> block stored in prompts_payload."""
    return (
        f"<PACING_RULES>\n"
        f"SYSTEM OVERRIDE: USER HAS REQUESTED A CUSTOM SERIES ARCHITECTURE. "
        f"SERIES: {series_name}\n\n"
        f"{blueprint_markdown}\n"
        f"</PACING_RULES>"
    )


def inject_pacing_rules(
    architect_user_prompt: str,
    series_name: str,
    blueprint_markdown: str,
) -> str:
    """
    Replace the single <PACING_RULES> block in the global m16_pacing_architect.user
    prompt with a new SYSTEM OVERRIDE blueprint (aligned with Prompts_Payload).
    """
    matches = PACING_BLOCK_FIND_RE.findall(architect_user_prompt)
    if len(matches) != 1:
        raise RuntimeError(
            f"Expected exactly one <PACING_RULES> block in Global prompt, "
            f"found {len(matches)}"
        )

    custom_pacing_rules = wrap_pacing_rules_block(series_name, blueprint_markdown)

    # Replace the entire tagged block (not just the inner text) so the SYSTEM
    # OVERRIDE header matches the MARKET_WEEKLY shape in Prompts_Payload.
    new_prompt = PACING_BLOCK_REPLACE_RE.sub(
        lambda _m: custom_pacing_rules,
        architect_user_prompt,
        count=1,
    )

    if custom_pacing_rules not in new_prompt:
        raise RuntimeError(
            "Narrative blueprint was not successfully injected into PACING_RULES"
        )
    if new_prompt.count("<PACING_RULES>") != 1 or new_prompt.count("</PACING_RULES>") != 1:
        raise RuntimeError("PACING_RULES tag count corrupted after injection")

    return new_prompt


def inject_genome_block(prompt_text: str, series_name: str, genome: dict[str, Any]) -> str:
    """
    Insert or replace the <SERIES_GENOME> block in a prompt.
    - If the template already has a block (new sentient templates), replace it.
    - If not (legacy templates), prepend the block after the first line so the
      genome is decoded before any other directive.
    """
    genome_block = wrap_genome_block(series_name, genome)

    if GENOME_BLOCK_FIND_RE.search(prompt_text):
        new_text = GENOME_BLOCK_FIND_RE.sub(
            lambda _m: genome_block, prompt_text, count=1
        )
    else:
        lines = prompt_text.split("\n", 1)
        if len(lines) == 2:
            new_text = f"{lines[0]}\n\n{genome_block}\n\n{lines[1]}"
        else:
            new_text = f"{genome_block}\n\n{prompt_text}"

    if new_text.count("<SERIES_GENOME>") != 1 or new_text.count("</SERIES_GENOME>") != 1:
        raise RuntimeError("SERIES_GENOME tag count corrupted after injection")
    return new_text


def create_custom_series(
    payload: SeriesBlueprintInput,
    architect_user_prompt: str,
    *,
    client: Optional[OpenAI] = None,
    model: str = DEFAULT_MODEL,
    timeout: float = DEFAULT_OPENAI_TIMEOUT_S,
) -> tuple[str, dict[str, Any]]:
    """
    Generate (Series Genome, Narrative Blueprint) and inject both into
    architect_user_prompt. Returns (new_prompt, genome).

    Ignores any episode-level fields that may exist on `payload` (intro_strategy,
    sponsor_block, outro_and_cta, script_id, etc.) — those are Make.com concerns.
    """
    series_name = getattr(payload, "series_name", None) or ""
    user_description = getattr(payload, "user_description", None) or ""
    if not str(series_name).strip():
        raise RuntimeError("series_name is required")
    if not str(user_description).strip():
        raise RuntimeError("user_description is required")

    # Defense-in-depth: never invent or forward a script_id from this path.
    if getattr(payload, "script_id", None):
        raise RuntimeError(
            "script_id must not be supplied to series creation — "
            "Make.com owns bundle identity via webhook {{2.id}}"
        )

    series_name = str(series_name).strip()
    user_description = str(user_description).strip()

    genome = generate_series_genome(
        series_name,
        user_description,
        client=client,
        model=model,
        timeout=timeout,
    )

    series_type = sanitize_series_type(series_name)
    # Global archetypes get pinned blueprints so educational series cannot
    # drift back into Cold Goodbye / live-metric pacing via GPT.
    if series_type in ARCHETYPE_PACING_BLUEPRINTS:
        blueprint = ARCHETYPE_PACING_BLUEPRINTS[series_type]
    else:
        blueprint = generate_narrative_blueprint(
            series_name,
            user_description,
            genome=genome,
            client=client,
            model=model,
            timeout=timeout,
        )

    new_prompt = inject_pacing_rules(architect_user_prompt, series_name, blueprint)
    new_prompt = inject_genome_block(new_prompt, series_name, genome)
    return new_prompt, genome


async def create_custom_series_async(
    payload: SeriesBlueprintInput,
    architect_user_prompt: str,
    *,
    client: Optional[OpenAI] = None,
    model: str = DEFAULT_MODEL,
    timeout: float = DEFAULT_OPENAI_TIMEOUT_S,
) -> tuple[str, dict[str, Any]]:
    """Non-blocking wrapper for FastAPI handlers (OpenAI SDK is sync)."""
    return await asyncio.to_thread(
        create_custom_series,
        payload,
        architect_user_prompt,
        client=client,
        model=model,
        timeout=timeout,
    )


def apply_blueprint_to_prompts_payload(
    prompts_payload: dict[str, Any],
    new_architect_user_prompt: str,
    genome: Optional[dict[str, Any]] = None,
    series_name: str = "",
) -> dict[str, Any]:
    """
    Mutate a deep-copied payload:
      - m16_pacing_architect.user  ← genome + pacing blueprint
      - m98_data_audit.user        ← genome (blocks live-metric synthesis when off)
      - m110_red_team.user         ← genome (mythbuster vs trading red team)
      - m190_quality_oracle.user   ← genome (Dark Finance axes remap by narrative)
      - m243_osint_director.user   ← genome (search doctrine)
    """
    if "m16_pacing_architect" not in prompts_payload:
        raise RuntimeError("prompts_payload missing m16_pacing_architect")
    if not isinstance(prompts_payload["m16_pacing_architect"], dict):
        raise RuntimeError("m16_pacing_architect must be an object")

    payload = copy.deepcopy(prompts_payload)
    payload["m16_pacing_architect"]["user"] = new_architect_user_prompt

    if genome:
        for key in GENOME_AWARE_PROMPT_KEYS:
            if key == "m16_pacing_architect":
                continue  # already injected above
            node = payload.get(key)
            if isinstance(node, dict) and isinstance(node.get("user"), str):
                node["user"] = inject_genome_block(
                    node.get("user", ""), series_name, genome
                )

    return payload
