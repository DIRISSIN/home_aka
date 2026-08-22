import json
import os
from typing import Annotated, Any, Dict, List, Literal, Optional, Union

import requests
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, ConfigDict, Field
from supabase import create_client
from dotenv import load_dotenv

load_dotenv()

import openai

from sponsor_parser import router as sponsor_router
from audio_aligner import get_router as get_aligner_router
from series_creator import (
    apply_blueprint_to_prompts_payload,
    create_custom_series_async,
    sanitize_series_type,
)

# 1. Załadowanie ukrytych kluczy z pliku .env — loaded above before router import

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_KEY = os.getenv("SUPABASE_PUBLISHABLE_KEY")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
RAPIDAPI_KEY = os.getenv("RAPIDAPI_KEY")

if not SUPABASE_URL or not SUPABASE_KEY or not OPENAI_API_KEY or not RAPIDAPI_KEY:
    print("UWAGA: Brak jednego z kluczy w pliku .env!")

# 2. Inicjalizacja klientów bazy i AI
supabase = create_client(SUPABASE_URL, SUPABASE_KEY)
# 90s timeout mirrors series_creator — blueprint + transcript calls can be slow
ai_client = openai.OpenAI(api_key=OPENAI_API_KEY, timeout=90.0)

# 3. Główna instancja aplikacji FastAPI (wymagane przez uvicorn)
app = FastAPI(title="GetAuditScript API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(sponsor_router)
app.include_router(get_aligner_router())


# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------

class SponsorOffer(BaseModel):
    code: str
    discount_detail: str
    cta_target_url: str


class SponsorBlock(BaseModel):
    enabled: bool
    placement: str
    archetype_style: str
    script_flexibility: str
    brand_name: str
    product_name: str
    campaign_goal: str
    compliance_disclosure: str
    must_say: List[str]
    forbidden_claims: List[str]
    offer: SponsorOffer


class OutroAndCTABase(BaseModel):
    secondary_cta: str
    retention_bridge_prompt: str


class WatchNextVideoCTA(OutroAndCTABase):
    primary_cta_type: Literal["watch_next_video"]
    loop_type: Literal["next_step", "missing_foundation"]
    cliffhanger_problem: str


class ExternalLinkCTA(OutroAndCTABase):
    primary_cta_type: Literal["external_link"]
    destination_type: Literal["saas", "lead_magnet", "affiliate", "newsletter"]
    value_proposition: str


class SubscribeCTA(OutroAndCTABase):
    primary_cta_type: Literal["subscribe"]
    injection_anchor: Literal["post_epiphany", "pre_climax"]


OutroAndCTA = Annotated[
    Union[WatchNextVideoCTA, ExternalLinkCTA, SubscribeCTA],
    Field(discriminator="primary_cta_type"),
]


class NegativeHookIntro(BaseModel):
    hook_archetype: Literal["negative_hook"]
    main_pain_point: str = ""
    failing_status_quo: str = ""


class CuriosityGapIntro(BaseModel):
    hook_archetype: Literal["curiosity_gap"]
    desirable_outcome: str = ""
    unconventional_method: str = ""


class AuthorityDropIntro(BaseModel):
    hook_archetype: Literal["authority_drop"]
    hard_metric_result: str = ""
    timeframe: str = ""


IntroStrategy = Annotated[
    Union[NegativeHookIntro, CuriosityGapIntro, AuthorityDropIntro],
    Field(discriminator="hook_archetype"),
]


class CreateSeriesRequest(BaseModel):
    """POST /create-series — blueprint generation only. No episode JSON."""

    model_config = ConfigDict(extra="forbid")

    user_id: str
    series_name: str
    user_description: str
    # Kept optional for frontend backward-compat; Narrative Blueprint ignores length
    duration_minutes: Optional[int] = None


class EpisodeGenerationPayload(BaseModel):
    """
    Episode-level directives for the Make.com generation webhook.
    Not accepted by /create-series — kept here so nested schemas stay unit-tested.
    """

    model_config = ConfigDict(extra="forbid")

    intro_strategy: Optional[IntroStrategy] = None
    sponsor_block: Optional[SponsorBlock] = None
    outro_and_cta: Optional[OutroAndCTA] = None


class IntroPresetRequest(BaseModel):
    """Legacy generator endpoint — retained for API compat; UI uses IntroStrategy instead."""
    hook_style: str = Field(..., min_length=1, description='e.g. "Panic", "Euphoria", "Institutional Conspiracy"')
    fomo_level: int = Field(..., ge=1, le=10, description="Aggressiveness / FOMO intensity 1-10")
    creator_signature: Optional[str] = Field(
        default=None,
        max_length=150,
        description="Optional signature phrase / creator vibe for the cold open",
    )


class OutroPresetRequest(BaseModel):
    """Legacy generator endpoint — retained for API compat; UI uses structured outro_and_cta."""
    cta_type: str = Field(..., min_length=1, description='e.g. "Polarize Audience", "Subscribe to Newsletter"')
    tone: str = Field(..., min_length=1, description='e.g. "Cold & Cynical", "Hype"')
    creator_goodbye: Optional[str] = Field(
        default=None,
        max_length=150,
        description="Optional signature goodbye / episode morale line",
    )
    seo_links: Optional[List[Dict[str, Any]]] = Field(
        default=None,
        description="Optional promo links: [{url, description}, ...]",
    )


class StylePresetRequest(BaseModel):
    creator_vibe: str = Field(
        ...,
        min_length=3,
        description='e.g. "Brutalny analityk on-chain z Wall Street, który nienawidzi krypto guru"',
    )


class YoutubeToneRequest(BaseModel):
    youtube_url: str


# Whitelist for the Make.com routing tag. Module 278 filters
# speech_dna_production by this single word instead of the full style JSON.
# Must match speech_dna_production.tone_class values exactly (Make.com filters on this).
ALLOWED_LEXICON_TAGS = {
    "bullish",
    "sarcastic_ironic",
    "bearish",
    "neutral_cautious",
    "aggressive_urgent",
    "default",
}


class PresetResponse(BaseModel):
    preset_name: str
    directive_content: str
    lexicon_tag: str = "default"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _normalize_lexicon_tag(raw: Any) -> str:
    """Coerce LLM output into a guaranteed-valid routing tag."""
    tag = str(raw or "").strip().lower()
    return tag if tag in ALLOWED_LEXICON_TAGS else "default"

def _chat_json(system: str, user: str, model: str = "gpt-4o-mini") -> dict:
    """Call OpenAI chat completions and parse a JSON object response."""
    ai_response = ai_client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        temperature=0.7,
        response_format={"type": "json_object"},
    )
    raw = ai_response.choices[0].message.content
    if not raw:
        raise RuntimeError("Empty response from OpenAI")
    return json.loads(raw)


def _require_preset_fields(data: dict) -> PresetResponse:
    preset_name = str(data.get("preset_name", "")).strip()
    directive_content = data.get("directive_content", "")

    # Tag may arrive top-level or nested inside directive_content — accept both.
    nested_tag = (
        directive_content.get("lexicon_tag")
        if isinstance(directive_content, dict)
        else None
    )
    lexicon_tag = _normalize_lexicon_tag(data.get("lexicon_tag") or nested_tag)

    if isinstance(directive_content, (dict, list)):
        # Embed the tag INSIDE the directive JSON so it rides along in
        # style_sample automatically, even before the frontend maps the
        # dedicated webhook field.
        if isinstance(directive_content, dict):
            directive_content["lexicon_tag"] = lexicon_tag
        directive_content = json.dumps(directive_content, ensure_ascii=False, indent=2)
    else:
        directive_content = str(directive_content).strip()

    if not preset_name or not directive_content:
        raise RuntimeError("AI response missing preset_name or directive_content")

    return PresetResponse(
        preset_name=preset_name,
        directive_content=directive_content,
        lexicon_tag=lexicon_tag,
    )


# ---------------------------------------------------------------------------
# Health + Series Creator
# ---------------------------------------------------------------------------

@app.get("/")
async def root():
    return {"status": "online", "message": "Serwer GetAuditScript API działa poprawnie!"}


@app.post("/create-series")
async def create_series_endpoint(request: CreateSeriesRequest):
    """
    Generate a Narrative Blueprint, inject into <PACING_RULES>, upsert prompt_templates.

    Episode JSON (intro_strategy / sponsor_block / outro_and_cta) is rejected by
    CreateSeriesRequest — those travel ConfigPanel → Make.com at generation time.
    """
    try:
        sanitized_series_name = sanitize_series_type(request.series_name)
        if not sanitized_series_name:
            raise HTTPException(status_code=400, detail="series_name is required")
        if sanitized_series_name == "GLOBAL":
            raise HTTPException(
                status_code=403,
                detail="Forbidden: You cannot create or overwrite a series named 'GLOBAL'.",
            )

        global_template = (
            supabase.table("prompt_templates")
            .select("prompts_payload")
            .eq("user_id", "global")
            .eq("series_type", "MARKET_WEEKLY")
            .execute()
        )

        if not global_template.data:
            raise HTTPException(
                status_code=404,
                detail="Brak globalnego szablonu 'MARKET_WEEKLY' w bazie Supabase!",
            )

        architect_user_prompt = global_template.data[0]["prompts_payload"][
            "m16_pacing_architect"
        ]["user"]

        # Offload sync OpenAI SDK to a worker thread so the event loop stays alive.
        # Returns (prompt with PACING_RULES + SERIES_GENOME injected, genome dict).
        new_architect_user_prompt, series_genome = await create_custom_series_async(
            request,
            architect_user_prompt,
            client=ai_client,
        )

        full_payload = apply_blueprint_to_prompts_payload(
            global_template.data[0]["prompts_payload"],
            new_architect_user_prompt,
            genome=series_genome,
            series_name=request.series_name,
        )

        # Genome rides in BOTH places: inside prompts (for the LLMs) and as a
        # dedicated jsonb column (for Make.com routing + ConfigPanel display).
        row_data = {
            "prompts_payload": full_payload,
            "series_genome": series_genome,
        }

        # Overwrite existing row for this user + series; insert if first time
        existing = (
            supabase.table("prompt_templates")
            .select("id")
            .eq("user_id", request.user_id)
            .eq("series_type", sanitized_series_name)
            .limit(1)
            .execute()
        )

        if existing.data:
            supabase.table("prompt_templates").update(row_data).eq(
                "user_id", request.user_id
            ).eq("series_type", sanitized_series_name).execute()
        else:
            supabase.table("prompt_templates").insert(
                {
                    "user_id": request.user_id,
                    "series_type": sanitized_series_name,
                    **row_data,
                }
            ).execute()

        return {
            "status": "success",
            "series_name": request.series_name,
            "message": "Blueprint successfully updated",
            # Frontend still reads generated_series_type when present
            "generated_series_type": sanitized_series_name,
            "series_genome": series_genome,
        }

    except HTTPException:
        raise
    except RuntimeError as e:
        # Map known architect failures to stable HTTP codes for the React toast path.
        msg = str(e)
        if "timed out" in msg.lower():
            raise HTTPException(status_code=504, detail=msg) from e
        if "Empty response" in msg or "empty after stripping" in msg.lower():
            raise HTTPException(status_code=502, detail=msg) from e
        if "Expected exactly one <PACING_RULES>" in msg:
            raise HTTPException(status_code=500, detail=msg) from e
        if "OPENAI_API_KEY" in msg:
            raise HTTPException(status_code=500, detail=msg) from e
        raise HTTPException(status_code=500, detail=msg) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


# ---------------------------------------------------------------------------
# Preset Generators
# ---------------------------------------------------------------------------

@app.post("/generate-intro-preset", response_model=PresetResponse)
async def generate_intro_preset(request: IntroPresetRequest):
    """Generate a professional Intro directive for the Pacing Architect."""
    try:
        core_directive = (
            f"Stwórz Intro, które zarysowuje 3 zwiastuny (teasers) na podstawie danych z OSINT "
            f"(np. wojna, ETF, krach), zanim przejdziesz do głównego tematu. "
            f"Użyj stylu {request.hook_style} i poziomu agresji/fomo: {request.fomo_level}/10."
        )

        signature = (request.creator_signature or "").strip()
        if signature:
            core_directive += (
                f" CRITICAL OVERRIDE: The creator has a signature phrase/vibe: '{signature}'. "
                f"You MUST explicitly instruct the Script Architect to weave this specific phrasing "
                f"or gesture naturally into the first 30 seconds of the intro."
            )

        system = """You are a senior YouTube showrunner writing directives for an AI Pacing Architect.
Return ONLY a valid JSON object with exactly these keys:
- "preset_name": short, punchy English name for this intro preset (max 6 words)
- "directive_content": a polished, professional English instruction (2-5 sentences) that an Architect AI will follow

The directive_content MUST embed and expand the user's core mandate. Make it actionable, specific, and ruthless about pacing. No markdown.
Honor any CRITICAL OVERRIDE blocks verbatim in intent — they are non-negotiable creator DNA."""

        user = f"""CORE MANDATE (must be preserved and professionalized):
{core_directive}

hook_style: {request.hook_style}
fomo_level: {request.fomo_level}/10
creator_signature: {signature if signature else "(none)"}

Write directive_content so the Architect opens with three OSINT-based teasers before the core thesis, matching the hook style and FOMO aggression. Return valid JSON only."""

        data = _chat_json(system, user)
        return _require_preset_fields(data)

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Intro preset generation failed: {e}")


@app.post("/generate-outro-preset", response_model=PresetResponse)
async def generate_outro_preset(request: OutroPresetRequest):
    """Generate a professional Outro / CTA directive for the Pacing Architect."""
    try:
        core_directive = (
            f"Zakończ odcinek w tonie {request.tone}. Nie błagaj o lajki. "
            f"Wdróż następujące Call to Action: {request.cta_type}."
        )

        goodbye = (request.creator_goodbye or "").strip()
        if goodbye:
            core_directive += (
                f" CRITICAL OVERRIDE: The creator always ends the video with this exact "
                f"sign-off/morale: '{goodbye}'. Instruct the Script Architect to use this "
                f"exact sentiment as the final sentence."
            )

        raw_links = request.seo_links or []
        links: List[Dict[str, str]] = []
        for item in raw_links:
            if not isinstance(item, dict):
                continue
            url = str(item.get("url", "")).strip()
            if not url:
                continue
            description = str(item.get("description", "")).strip()
            links.append({"url": url, "description": description})

        if links:
            formatted_links = "; ".join(
                f"[{l['description'] or 'Link'}]: [{l['url']}]" for l in links
            )
            core_directive += (
                f" The creator wants to promote these specific links in the description: "
                f"{formatted_links}. Instruct the Script Architect to formulate a Call to Action "
                f"(CTA) that naturally points the audience to these exact resources without "
                f"sounding desperate."
            )

        system = """You are a senior YouTube showrunner writing outro directives for an AI Pacing Architect.
Return ONLY a valid JSON object with exactly these keys:
- "preset_name": short, punchy English name for this outro preset (max 6 words)
- "directive_content": a polished, professional English instruction (2-6 sentences) that an Architect AI will follow

The directive_content MUST embed and expand the user's core mandate. Ban begging for likes. Make the CTA precise and on-brand. No markdown.
Honor any CRITICAL OVERRIDE blocks and promo-link instructions verbatim in intent — they are non-negotiable creator DNA."""

        user = f"""CORE MANDATE (must be preserved and professionalized):
{core_directive}

cta_type: {request.cta_type}
tone: {request.tone}
creator_goodbye: {goodbye if goodbye else "(none)"}
seo_links: {json.dumps(links, ensure_ascii=False) if links else "[]"}

Write directive_content so the Architect closes cold, lands the CTA cleanly, never sounds desperate, and routes promo links into the SEO description when provided. Return valid JSON only."""

        data = _chat_json(system, user)
        return _require_preset_fields(data)

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Outro preset generation failed: {e}")


@app.post("/generate-style-preset", response_model=PresetResponse)
async def generate_style_preset(request: StylePresetRequest):
    """Expand a short creator vibe into a Linguistic Cloning JSON directive."""
    try:
        system = """SYSTEM DIRECTIVE: ELITE LINGUISTIC ARCHITECT & BEHAVIORAL PROFILER.
Your objective is to expand a user's brief into a massive, highly detailed, and deeply psychological Tone of Voice DNA matrix. Do not output generic, short summaries. You must write rich, nuanced paragraphs for posture and energy, and provide highly specific, actionable constraints.

Return ONLY a valid JSON object with exactly these keys:
- "preset_name": short, punchy English name for this style preset (max 6 words)
- "lexicon_tag": AFTER composing directive_content, step back and classify the ENTIRE generated style profile as a single, lowercase routing keyword that matches speech_dna_production.tone_class. You MUST choose STRICTLY one of: "bullish" | "bearish" | "neutral_cautious" | "aggressive_urgent" | "sarcastic_ironic" | "default". Mapping: optimistic/hype/accumulation energy -> "bullish"; doom/collapse/distribution energy -> "bearish"; measured, hedging, risk-first voices -> "neutral_cautious"; high-FOMO, urgent, command-tone voices -> "aggressive_urgent"; dry wit, mockery of the herd, ironic detachment -> "sarcastic_ironic"; anything ambiguous -> "default". Output ONLY the bare word. Any value outside this list is a contract violation.
- "directive_content": a JSON OBJECT (not a string) with EXACTLY these fields:
  {
    "audience_posture": "<Deep psychological profile. How do they view the audience? Are they a cynical mentor, a paranoid whistleblower, a cold academic? Min 2-3 sentences.>",
    "energy_and_cadence": "<Detailed description of pacing, rhythm, pause patterns, and structural momentum. Min 2 sentences.>",
    "cynicism_vs_hype_index": <integer 1-10>,
    "syntactical_quirks": [
      "<Highly specific grammatical habit, structural logic, or transition style 1>",
      "<Habit 2>",
      "<Habit 3>"
    ],
    "slang_and_idioms": [
      "<niche industry term 1>",
      "<term 2>",
      "<term 3>",
      "<term 4>"
    ],
    "the_anti_pattern": [
      "NEVER <specific behavior/word/fluff to avoid 1>",
      "NEVER <specific behavior/word/fluff to avoid 2>",
      "NEVER <specific behavior/word/fluff to avoid 3>"
    ],
    "master_replication_prompt": "<Write a brutally direct, 3-sentence instruction command that another AI can use to perfectly clone this exact voice. Start with 'Write as...'>"
  }

Rules:
- High-level, actionable English.
- BE RUTHLESS AND HYPER-SPECIFIC based on the brief. Ban all corporate/AI fluff ('delve', 'tapestry').
- No markdown, no prefaces."""

        user = f"""CREATOR VIBE INPUT:
{request.creator_vibe}

Deconstruct this into full Linguistic Cloning DNA under directive_content."""

        data = _chat_json(system, user)

        # Normalize: if model nested cloning fields at top level, coerce them
        if not data.get("directive_content") and "audience_posture" in data:
            data["directive_content"] = {
                "audience_posture": data.get("audience_posture"),
                "energy_and_cadence": data.get("energy_and_cadence"),
                "cynicism_vs_hype_index": data.get("cynicism_vs_hype_index"),
                "syntactical_quirks": data.get("syntactical_quirks", []),
                "slang_and_idioms": data.get("slang_and_idioms", []),
                "the_anti_pattern": data.get("the_anti_pattern", []),
                "master_replication_prompt": data.get("master_replication_prompt"),
            }

        cloning = data.get("directive_content")
        if isinstance(cloning, dict):
            required = [
                "audience_posture",
                "energy_and_cadence",
                "cynicism_vs_hype_index",
                "syntactical_quirks",
                "slang_and_idioms",
                "the_anti_pattern",
                "master_replication_prompt"
            ]
            missing = [k for k in required if k not in cloning]
            if missing:
                raise RuntimeError(f"Linguistic Cloning missing fields: {', '.join(missing)}")

        return _require_preset_fields(data)

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Style preset generation failed: {e}")


@app.post("/extract-youtube-tone")
async def extract_youtube_tone(request: YoutubeToneRequest):
    """Extract transcript from YouTube via RapidAPI and reverse-engineer the creator's tone via OpenAI."""
    try:
        if not RAPIDAPI_KEY:
            raise HTTPException(status_code=500, detail="Server configuration error: RAPIDAPI_KEY is missing.")

        # 1. Fetch transcript from RapidAPI
        rapidapi_url = "https://youtube-transcript3.p.rapidapi.com/api/transcript-with-url"
        querystring = {"url": request.youtube_url}
        headers = {
            "x-rapidapi-key": RAPIDAPI_KEY,
            "x-rapidapi-host": "youtube-transcript3.p.rapidapi.com"
        }

        api_response = requests.get(rapidapi_url, headers=headers, params=querystring, timeout=60)

        if api_response.status_code != 200:
            raise HTTPException(status_code=400, detail=f"RapidAPI Error: {api_response.text}")

        data = api_response.json()

        # Assuming the standard youtube-transcript-api format: {"transcript": [{"text": "...", ...}]}
        # Fallback to checking if the data itself is a list
        transcript_items = data.get("transcript", []) if isinstance(data, dict) else data

        if not isinstance(transcript_items, list) or len(transcript_items) == 0:
            raise HTTPException(
                status_code=400,
                detail="Could not extract transcript. Video might not have captions.",
            )

        # Join all text pieces into one large transcript block
        full_transcript = " ".join(
            [
                item.get("text", "")
                for item in transcript_items
                if isinstance(item, dict) and "text" in item
            ]
        )

        if not full_transcript.strip():
            raise HTTPException(status_code=400, detail="Extracted transcript is empty.")

        # Cap transcript size to keep OpenAI costs / context sane
        if len(full_transcript) > 60000:
            full_transcript = full_transcript[:60000]

        # 2. Process via OpenAI Linguistic Profiler
        system_prompt = """# SYSTEM DIRECTIVE: MASTER DUAL EXTRACTION ENGINE & LINGUISTIC CLONING
You are an elite linguistic architect and behavioral profiler. Your objective is to deconstruct transcripts to extract the pure stylistic DNA and narrative framework, completely detached from the specific topic.

# 1. CONTENT QUARANTINE (STRICT FIREWALL)
- ZERO ASSET NAMES: You are CATEGORICALLY FORBIDDEN from including specific asset names (e.g., BTC, ETH), institutions (e.g., SEC, Fed), or dates/events in the output.
- ABSTRACT PLACEHOLDERS: Replace all topical nouns with functional descriptors (e.g., instead of "Ethereum outflows," use "[Specific Asset Data]").
- IDENTITY OBFUSCATION: Strip all names and personal channel references. Focus EXCLUSIVELY on communication mechanics.

# 2. LINGUISTIC DNA EXTRACTION (ton_of_voice_from_creator)
Do not just summarize the tone. Deconstruct the mechanical engineering of the creator's voice:
- AUDIENCE POSTURE: How does the creator relate to the viewer? (e.g., The Cynical Veteran, The Conspiratorial Peer, The Urgent Whistleblower, The Academic Mentor).
- SYNTACTICAL QUIRKS: Look for sentence mechanics (e.g., "Uses rule of three", "Starts sentences with 'Look,'", "Answers own rhetorical questions abruptly", "Uses staccato fragments for emphasis").
- THE ANTI-PATTERN: What does this creator NEVER do? (e.g., "Never uses formal greetings", "Never uses corporate jargon", "Never sugarcoats risks").

# 3. NARRATIVE ARCHITECTURE EXTRACTION (architecture_from_url)
- FUNCTIONAL ABSTRACTION: Generalize specific sections into universal narrative blocks.
- PSYCHOLOGICAL PURPOSE: Why does this block exist? (e.g., "To establish authority", "To trigger FOMO", "To provide cognitive relief").

# 4. OUTPUT CONSTRAINTS
- Return EXCLUSIVELY a raw, minified JSON object. No markdown, no prefaces.
- The output MUST be in high-level, actionable English.

# 5. LEXICON ROUTING TAG (MANDATORY)
After extracting the full DNA, classify the creator's overall voice as ONE single lowercase routing keyword in the top-level "lexicon_tag" field. Choose STRICTLY from: "bullish" | "bearish" | "neutral_cautious" | "aggressive_urgent" | "sarcastic_ironic" | "default". Mapping: optimistic/hype/accumulation energy -> "bullish"; doom/collapse/distribution energy -> "bearish"; measured, hedging, risk-first voices -> "neutral_cautious"; high-FOMO, urgent, command-tone voices -> "aggressive_urgent"; dry wit, mockery of the herd, ironic detachment -> "sarcastic_ironic"; ambiguous -> "default". No other value is permitted.

# 6. REQUIRED JSON SCHEMA
{
  "lexicon_tag": "<bullish | bearish | neutral_cautious | aggressive_urgent | sarcastic_ironic | default>",
  "ton_of_voice_from_creator": {
    "audience_posture": "<e.g., Cynical Insider to Retail Peer>",
    "energy_and_cadence": "<e.g., Rapid-fire staccato bursts followed by slow, methodical pauses>",
    "cynicism_vs_hype_index": "<integer 1-10>",
    "syntactical_quirks": [
      "<exact grammatical habit 1>",
      "<exact grammatical habit 2>"
    ],
    "slang_and_idioms": [
      "<insider term or stylistic phrase 1>",
      "<phrase 2>"
    ],
    "the_anti_pattern": [
      "<what the AI MUST NEVER DO to sound like this creator>",
      "<behavior to avoid>"
    ],
    "master_replication_prompt": "<Write a brutally direct, 3-sentence instruction command that another AI can use to perfectly clone this exact voice. Start with 'Write as...'>"
  },
  "architecture_from_url": [
    {
      "block_name": "<Functional Name, e.g., The Alarmist Hook>",
      "pacing": "<Fast | Moderate | Slow-Burn>",
      "purpose": "<Psychological objective of this block>",
      "content_abstraction": "<Abstract summary using functional descriptors only>"
    }
  ]
}"""

        ai_response = ai_client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": f"TRANSCRIPT:\n{full_transcript}"},
            ],
            temperature=0.7,
            response_format={"type": "json_object"},
        )

        raw = ai_response.choices[0].message.content
        if not raw:
            raise RuntimeError("Empty response from OpenAI Tone Extraction")

        parsed_json = json.loads(raw)

        # Coerce the routing tag: whitelist-enforced, never trusts raw LLM output.
        lexicon_tag = _normalize_lexicon_tag(parsed_json.get("lexicon_tag"))
        parsed_json["lexicon_tag"] = lexicon_tag

        # Return the raw JSON block directly to the frontend.
        # lexicon_tag is exposed BOTH inside extracted_tone and top-level so the
        # frontend can map it 1:1 onto the Make.com webhook payload.
        return {
            "status": "success",
            "extracted_tone": parsed_json,
            "lexicon_tag": lexicon_tag,
        }

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Tone extraction failed: {str(e)}")