# [Beta]3.0_GetAuditScript — End-to-End Module Roadmap

Cleaned blueprint map: Make/Integromat formula wrappers like `{{...}}` are shown as `[...]`. Connection IDs and designer coordinates are omitted.

**Scenario:** `[Beta]3.0_GetAuditScript`  
**Scale:** 97 modules total (48 on the happy path; 49 are Slack alert → Supabase Failed upsert → Break error handlers)

---

## Flow at a glance

```
Webhook → instant ACK
→ load prompt templates (user override / global MARKET_WEEKLY fallback)
→ OSINT Director (GPT) → 3× Perplexity research agents + 1× sponsor Perplexity
→ Content Curator (GPT) → unique sources
→ for each source: Jina scrape → extract insights → (A) ledger upsert | (B) continue pipeline
→ ticker extract → CoinPaprika prices
→ load market_stats + latest_weekly_report
→ Data Audit → Red Team → Speech DNA lexicon
→ Pacing Architect (outline) → per-chapter Scriptwriter → assemble script
→ Data Integrity fix → QA loop (up to 3× Quality Oracle + Script Surgeon)
→ SEO Expert → PATCH autotube_scripts as ready
```

---

## PHASE 0 — Intake & immediate response

### Module 2 — `gateway:CustomWebHook`
**Role:** Entry point (Cursor gateway webhook).  
**Settings:** hook `4263648`, maxResults `1`.

**Incoming payload fields:**
| Field | Type | Nested |
|---|---|---|
| id | text | |
| script_id | text | |
| series_type | text | |
| runId | text | |
| topic | text | |
| language | text | |
| tone | text | |
| intro_strategy | collection | hook_archetype, desirable_outcome, unconventional_method |
| sponsor | text | |
| sponsor_block | collection | enabled, placement, archetype_style, script_flexibility, brand_name, product_name, campaign_goal, compliance_disclosure, must_say[], forbidden_claims[], offer{code, discount_detail, cta_target_url} |
| outro_and_cta | collection | secondary_cta, retention_bridge_prompt, primary_cta_type, loop_type, cliffhanger_problem |
| style_sample | text | |
| user_id | text | |
| b_roll_language | text | |
| script_length | text | |
| target_languages | text | |
| disable_sponsor_research | boolean | |
| osint_depth | number | |

---

### Module 169 — `gateway:WebhookRespond`
**Filter:** `Empty aggregation blockade` — only if `[2.topic]` exists.  
**Response:** HTTP `200`  
**Body:** `{"status":"received","message":"Zlecenie przyjęte, AI zaczyna pracę"}`  
**Purpose:** Acknowledge the job immediately so the caller does not wait for the long AI pipeline.

---

## PHASE 1 — Prompt template resolution

### Module 291 — `supabase:searchRows`
**Table:** `prompt_templates`  
**Limit:** 1  
**Search:** `user_id = global` AND `series_type = MARKET_WEEKLY`  
**Purpose:** Global fallback prompt pack.

### Module 292 — `supabase:searchRows`
**Table:** `prompt_templates`  
**Limit:** 1  
**Search:** `user_id = [2.user_id]` AND `series_type = [2.series_type]`  
**Purpose:** User/series-specific prompt pack (wins if found).

### Module 293 — `util:SetVariables`
**Scope:** roundtrip  
**Variable:**
- `Master_Prompts` = if user template exists (`length(292.id) > 0`) use `292.prompts_payload`, else `291.prompts_payload`

### Module 295 — `json:ParseJSON`
**Input:** `[293.Master_Prompts]`  
**Purpose:** Expose named prompt blocks used later, including:
- `m243_osint_director`
- `m46_content_curator`
- `m269_osint_extraction`
- `m25_ticker_extractor`
- `m98_data_audit`
- `m110_red_team`
- `m16_pacing_architect`
- `m112_scriptwriter`
- `m122_data_integrity`
- `m190_quality_oracle`
- `m284_script_surgeon`
- `m183_seo_expert`

---

## PHASE 2 — OSINT planning & multi-agent research

### Module 243 — `openai-gpt-3:CreateCompletion` (OSINT Director)
**Model:** `gpt-5.4-mini`  
**Mode:** chat · `response_format: json_object` · `reasoning_effort: medium` · parse JSON  
**Prompt key:** `295.m243_osint_director.user`  
**Extra user context:**
- USER BRIEF: `[2.topic]`
- CAPACITY LIMIT (OVERSAMPLE): final curated target = `[2.osint_depth]` (6/15/30).  
  Each agent asks for up to `round(osint_depth/3)+3` so Module 46 still has enough after dedupe/path filters.
**Expected output shape:** `result.agent_1|agent_2|agent_3` each with `system_role` + `query`

**On error (245 → 246 → 258):** Slack `#C0APPCMTA0M` as `AuditScript System` → upsert `autotube_scripts` status `Failed` → Break (no retry).

---

### Module 4 — Perplexity Agent 1
**App:** `perplexity-ai:createAChatCompletion`  
**Model:** `sonar-pro` · temp `0.1` · top_p `0.9` · max_tokens `2000` · search_context_size `high`  
**System:** `[243.result.agent_1.system_role]` + current date  
**User:** `[243.result.agent_1.query]`  
**On error:** 205 Slack → 206 Failed upsert → 257 Break

### Module 60 — Perplexity Agent 2
Same config as #4, using `agent_2`.  
**On error:** 207 → 208 → 256

### Module 61 — Perplexity Agent 3
Same config as #4, using `agent_3`.  
**On error:** 209 → 210 → 255

---

### Module 186 — Perplexity Sponsor / Ad Architect
**Model:** `sonar-pro` (same sampling settings as research agents)  
**System (hard-coded TCR brief):** High-level Marketing Strategist & Ad Copy Architect for a B2B Crypto Channel. Modes:
1. SEARCH MODE — brand name/URL, web research allowed  
2. EXTRACTION MODE — confidential brief only, no web search  
3. NO_SPONSOR — return `NONE` for all fields  

**User mode selection:**
- if `sponsor_block.enabled = false` → NO_SPONSOR  
- else if `disable_sponsor_research = true` → EXTRACTION MODE  
- else → SEARCH MODE  

**Sponsor inputs passed:** brand, product, creator note (`sponsor`), must_say, offer code/discount/url, audience persona (hard-coded crypto channel), today's date.  
**On error:** 211 → 212 → 254

---

## PHASE 3 — Source curation & article extraction

### Module 46 — `openai-gpt-3:CreateCompletion` (Content Curator)
**Model:** `gpt-4.1-mini` · json_object  
**Prompt:** system `295.m46_content_curator.system`  
**User:**
- MAXIMUM CAPACITY: exactly `[2.osint_depth]` sources  
- BRIEF: `[2.topic]`  
- RAW OSINT: concatenated contents from Perplexity agents 4, 60, 61  
**Output used next:** `46.result.sources_unique` (with `canonical_url`)  
**On error:** 213 → 214 → 253

### Module 80 — `util:SetVariable2`
**Name:** `Sources_raw`  
**Value:** join of `46.result.sources_unique.canonical_url` separated by newlines  
**Purpose:** citation allow-list for later audit/SEO.

### Module 266 — `builtin:BasicFeeder`
**Array:** `slice(46.result.sources_unique; 0; 2.osintDepth)`  
**Purpose:** iterate each selected source (one bundle per URL).

### Module 267 — `http:MakeRequest`
**Method:** GET  
**URL:** `https://r.jina.ai/[266.url]`  
**Purpose:** Jina reader scrape of the source article.  
**On error:** 268 `builtin:Ignore` (skip failed scrapes, continue).

### Module 269 — `openai-gpt-3:CreateCompletion` (OSINT Extraction)
**Model:** `gpt-4o-mini` · text  
**Prompt:** system `295.m269_osint_extraction.system`  
**User:**
- EPISODE THESIS: `[2.topic]`  
- RAW SCRAPED ARTICLE: first 100000 chars of `[267.data]`  
**On error:** 270 → 271 → 272

---

## PHASE 4 — Router: ledger write vs main script pipeline

### Module 308 — `builtin:BasicRouter`
Two parallel-style branches after each source extraction:

#### Branch 1 — Source ledger (module 306)
### Module 306 — `supabase:upsertARecord`
**Table:** `osint_sources_ledger`  
**Fields:**
| Field | Value |
|---|---|
| user_id | [2.user_id] |
| script_id | [2.id] |
| source_url | [266.url] |
| jina_raw_content | first 100000 chars of [267.data] |
| ai_extracted_insights | [269 message content] |

#### Branch 2 — Continue generation (starts at 273)
All remaining modules below are on this branch.

---

## PHASE 5 — Aggregate research + market data

### Module 273 — `util:TextAggregator`
**Value per row:** `[269 message content] ---`  
**Purpose:** stitch per-source extractions into one research synthesis blob (`273.text`).

### Module 25 — `openai-gpt-3:CreateCompletion` (Ticker Extractor)
**Model:** `gpt-4o-mini` · json_object  
**Prompt:** system `295.m25_ticker_extractor.system`  
**User:** `[2.topic]`  
**Output:** ticker list in `25.result`  
**On error:** 215 → 216 → 252

### Module 26 — `builtin:BasicFeeder`
**Array:** `[25.result]` — one item per ticker.

### Module 23 — `http:MakeRequest`
**Method:** GET  
**URL:** `https://api.coinpaprika.com/v1/tickers/[26.value]`  
**Purpose:** live price / ATH / market cap / volume.

### Module 31 — `util:TextAggregator`
**Template per coin:**
```
Coin: [name] ([symbol])
Price: $ [USD.price]
ATH Price: $ [formatted ath_price date]
ATH Date: [ath_date]
Market Cap: [market_cap]
24h Vol: $ [volume_24h]
```
**Output:** `31.text` (MARKET_DATA_COINOPRIKA block).

### Module 238 — `supabase:searchRows`
**Table:** `market_stats`  
**Limit:** 1  
**Search:** `date = today (YYYY-MM-DD)`  
**Used fields later:** date, fear_greed_score, mvrv_ratio, yield_curve, confidence_ledger

### Module 276 — `supabase:searchRows`
**Table:** `latest_weekly_report`  
**Limit:** 1  
**Used fields later:** created_at, weekly_context

---

## PHASE 6 — Audit & red team

### Module 98 — `openai-gpt-3:CreateCompletion` (Data Audit)
**Model:** `gpt-5.4-mini` · json_object · reasoning_effort `high`  
**Prompt key:** `295.m98_data_audit.user`  
**Context packed in:**
- BRIEF `[2.topic]`
- RESEARCH_RAW `[273.text]`
- MARKET_DATA_COINOPRIKA `[31.text]`
- WEEKLY MACRO REPORT from `276`
- DAILY TACTICAL REPORT / confidence_ledger from `238`
- SOURCES_RAW URLs only from `80.Sources_raw`
**On error:** 217 → 218 → 251

### Module 110 — `openai-gpt-3:CreateCompletion` (Red Team)
**Model:** `gpt-5.4-mini` · json_object · reasoning_effort `high`  
**Prompt key:** `295.m110_red_team.user`  
**Attacks:**
- BRIEF, OSINT synthesis `273.text`
- Confidence ledger from audit `98`
- Live on-chain/macro weapons from `238` (Fear & Greed, MVRV, yield curve, confidence_ledger)
**On error:** 219 → 220 → 250

### Module 150 — `json:ParseJSON`
**Input:** Red Team message content from `110`  
**Purpose:** expose `counterarguments[]` with mitigation pairs.

### Module 152 — `builtin:BasicFeeder`
**Array:** `[150.counterarguments]`

### Module 154 — `util:TextAggregator`
**Template:** `Risk [counterargument] / Mitigation [mitigation]`  
**Output:** `154.text` → later stored as `red_team_report`.

---

## PHASE 7 — Lexicon + pacing architecture

### Module 278 — `supabase:makeAnApiCall`
**Method:** GET  
**Path:**  
`/rest/v1/speech_dna_production?select=phrase,context_intent&language=eq.[2.language]&tone_class=eq.[ifempty(2.lexicon_tag; "default")]&limit=60`  
**Purpose:** pull speech DNA / lexicon lines for the writer.

### Module 16 — `openai-gpt-3:CreateCompletion` (Pacing Architect)
**Model:** `gpt-5.4-mini` · json_object · reasoning_effort `high`  
**Prompt key:** `295.m16_pacing_architect.user`  
**Inputs:**
- BRIEF, SCRIPT_LENGTH (default `standard`), TARGET LANGUAGE  
- OSINT meta-narratives from audit `98`  
- Red team report `110`  
- FILTERED_LEXICON from `278`  
- Full sponsor package (enabled, placement, archetype, flexibility, brand/product, must_say, forbidden claims, offer, compliance)  
**Output used next:** `16.result.outline_points` (chapters/beats)  
**On error:** 203 → 204 → 248

---

## PHASE 8 — Chapter writing & assembly

### Module 118 — `builtin:BasicFeeder`
**Array:** `[16.result.outline_points]` — one chapter per iteration.

### Module 112 — `openai-gpt-3:CreateCompletion` (Scriptwriter)
**Model:** `gpt-5.4-mini` · json_object · reasoning_effort `medium`  
**Prompt key:** `295.m112_scriptwriter.user`  
**Per-chapter inputs from feeder 118:**
- narrative_beats, estimated_word_count  
- chapter_style_package.vibe_override, lexicon_seeds  
- shorts_transition_hook, tts_friendly_data  
- sponsor_integration flag  
**Plus:**
- TARGET LANGUAGE `[2.language]`  
- SPONSOR RESEARCH from `186` only if chapter has sponsor flag  
- must_say / forbidden_claims from webhook when sponsor chapter  
**On error:** 223 → 224 → 247

### Module 175 — `builtin:BasicAggregator`
**Feeder:** 118  
**Collects:** `112.result` into `175.array`

### Module 192 — `util:SetVariable2`
**Name:** `Fixed_Script`  
**Value:** join `175.array[].Formatted_Script` with newlines

---

## PHASE 9 — Data integrity + QA revision loop

### Module 122 — `openai-gpt-3:CreateCompletion` (Data Integrity)
**Model:** `gpt-5.4-mini` · json_object · reasoning_effort `low`  
**Prompt key:** `295.m122_data_integrity.user`  
**Checks script against:**
- live prices `31.text`  
- audit narratives `98`  
- weekly + daily quant reports `276` / `238`  
- script `192.Fixed_Script`  
**Output used:** optional `original_violating_quote` → `corrected_quote`  
**On error:** 227 → 228 → 260

### Module 279 — `util:SetVariables`
Initializes loop state:
| Variable | Value |
|---|---|
| Current_Script | Fixed_Script with integrity quote replace if needed |
| Script_Status | `IN_PROGRESS` |
| Revision_Count | `0` |
| Final_Audit_Metrics | empty |

### Module 280 — `builtin:BasicRepeater`
**Start:** 1 · **Step:** 1 · **Repeats:** 3  
**Purpose:** up to 3 QA/repair cycles.

### Module 281 — `util:GetVariables`
Reads: `Current_Script`, `Script_Status`, `Revision_Count`, `Final_Audit_Metrics`

### Module 190 — `openai-gpt-3:CreateCompletion` (Quality Oracle)
**Filter:** `Repair needed?` — run only if `Script_Status != PASS`  
**Model:** `gpt-5.4-mini` · json_object · reasoning_effort `high`  
**Prompt key:** `295.m190_quality_oracle.user`  
**Inputs:** TARGET LANGUAGE, CREATOR VOICE DNA (`style_sample`), SCRIPT TO EVALUATE (`Current_Script`)  
**Output:** status PASS/FAIL + scores + surgical diff instructions  
**On error:** 225 → 226 → 259

### Module 284 — `openai-gpt-3:CreateCompletion` (Script Surgeon)
**Model:** `gpt-5.4-mini` · json_object · reasoning_effort `medium`  
**Prompt key:** `295.m284_script_surgeon.user`  
**Override:** if Oracle status is PASS → return only `{"fixed_script":"OK"}`  
**Else:** apply surgical diff from Oracle onto `Current_Script`  
**On error:** 296 → 297 → 298

### Module 285 — `util:SetVariables`
Updates after each loop iteration:
| Variable | Logic |
|---|---|
| Current_Script | keep if already PASS; else if Oracle PASS keep; else use Surgeon `fixed_script` |
| Script_Status | keep PASS or take Oracle status |
| Revision_Count | previous + 1 |
| Final_Audit_Metrics | keep if PASS else Oracle scores |

### Module 287 — `builtin:BasicAggregator`
**Feeder:** 280  
**Aggregates last loop values:** Script_Status, Current_Script, Revision_Count, Final_Audit_Metrics

### Module 290 — `util:GetVariables`
Final read: `Current_Script`, `Script_Status`, `Final_Audit_Metrics`

---

## PHASE 10 — SEO packaging & save to database

### Module 183 — `openai-gpt-3:CreateCompletion` (SEO Expert)
**Model:** `gpt-5.4-mini` · json_object · reasoning_effort `high`  
**Prompt key:** `295.m183_seo_expert.user`  
**Inputs:**
- language, topic, hook archetype, cliffhanger  
- sponsor enabled/brand/product/offer/forbidden claims  
- official chapter titles from pacing architect `16`  
- final script `290.Current_Script`  
**Outputs used in save:** suggested_titles, video_description, seo_tags, pinned_comment  
**On error:** 233 → 234 → 261

### Module 184 — `json:CreateJSON`
Final payload mapped to DB columns:
| Key | Value |
|---|---|
| status | `ready` |
| sources | [80.Sources_raw] |
| user_id | [2.user_id] |
| seo_tags | [183.result.seo_tags] |
| audit_metrics | [[290.Final_Audit_Metrics]] |
| b_roll_content | empty string |
| pinned_comment | [183.result.pinned_comment] |
| script_content | [290.Current_Script] |
| red_team_report | [154.text] |
| suggested_titles | join(183.result.suggested_titles) |
| target_languages | [2.target_languages] |
| localized_scripts | empty string |
| video_description | [183.result.video_description] |
| cinematic_blueprint | empty string |

### Module 185 — `supabase:makeAnApiCall`
**Method:** PATCH  
**Path:** `/rest/v1/autotube_scripts?id=eq.[2.id]`  
**Body:** `[184.json]`  
**Purpose:** mark the script record ready with full generation artifacts.

---

## Standard error handler pattern (repeated 16×)

Attached to every critical AI/API module:

1. **`slack:CreateMessage`** → channel `C0APPCMTA0M`, username `AuditScript System`  
   Text pattern: critical API error, module name/id, Lovable `runId`, server error message  
2. **`supabase:upsertARecord`** → table `autotube_scripts`  
   Fields: `id=[2.id]`, `topic`, `status=Failed`, `user_id`, `language`, `style_sample`  
3. **`builtin:Break`** → `retry: false` (stop that branch)

**Exception:** Jina scrape (#267) uses **`builtin:Ignore`** (#268) instead of failing the whole run.

Error handler module IDs (Slack / Upsert / Break):
| Protected module | Slack | Failed upsert | Break |
|---|---|---|---|
| 243 OpenAI OSINT Director | 245 | 246 | 258 |
| 4 Perplexity agent 1 | 205 | 206 | 257 |
| 60 Perplexity agent 2 | 207 | 208 | 256 |
| 61 Perplexity agent 3 | 209 | 210 | 255 |
| 186 Perplexity sponsor | 211 | 212 | 254 |
| 46 Content Curator | 213 | 214 | 253 |
| 269 OSINT Extraction | 270 | 271 | 272 |
| 25 Ticker Extractor | 215 | 216 | 252 |
| 98 Data Audit | 217 | 218 | 251 |
| 110 Red Team | 219 | 220 | 250 |
| 16 Pacing Architect | 203 | 204 | 248 |
| 112 Scriptwriter | 223 | 224 | 247 |
| 122 Data Integrity | 227 | 228 | 260 |
| 190 Quality Oracle | 225 | 226 | 259 |
| 284 Script Surgeon | 296 | 297 | 298 |
| 183 SEO Expert | 233 | 234 | 261 |

---

## Module inventory by type

| Module type | Count | Role in scenario |
|---|---|---|
| openai-gpt-3:CreateCompletion | 12 | Director, curator, extractors, audit, red team, pacing, writer, integrity, QA, surgeon, SEO |
| perplexity-ai:createAChatCompletion | 4 | 3 research agents + sponsor architect |
| supabase:upsertARecord | 17 | 1 ledger + 16 Failed status writes |
| slack:CreateMessage | 16 | Critical error alerts |
| builtin:Break | 16 | Stop after failure |
| supabase:searchRows | 4 | prompts ×2, market_stats, weekly report |
| util:SetVariables / SetVariable2 | 5 | Master prompts, sources, script state |
| util:GetVariables | 2 | QA loop state reads |
| util:TextAggregator | 3 | research stitch, market text, red-team text |
| builtin:BasicFeeder | 4 | sources, tickers, counterarguments, chapters |
| builtin:BasicAggregator | 2 | chapter results, QA loop results |
| builtin:BasicRepeater | 1 | QA cycles (3) |
| http:MakeRequest | 2 | Jina reader, CoinPaprika |
| supabase:makeAnApiCall | 2 | speech_dna GET, autotube_scripts PATCH |
| json:ParseJSON / CreateJSON | 3 | prompts, red team, final payload |
| gateway webhook + respond | 2 | intake + ACK |
| builtin:BasicRouter | 1 | ledger vs continue |
| builtin:Ignore | 1 | tolerate scrape failures |

---

## Data stores touched

| Table / endpoint | Operation | When |
|---|---|---|
| prompt_templates | SELECT | start — global + user prompts |
| osint_sources_ledger | UPSERT | per scraped source |
| market_stats | SELECT | today's quant pulse |
| latest_weekly_report | SELECT | weekly macro thesis |
| speech_dna_production | GET API | lexicon phrases by language/tone |
| autotube_scripts | UPSERT Failed / PATCH ready | errors or successful finish |

---

## External services

| Service | Modules | What for |
|---|---|---|
| Custom webhook (Cursor gateway) | 2, 169 | job intake + ACK |
| OpenAI | 243,46,269,25,98,110,16,112,122,190,284,183 | planning, writing, QA, SEO |
| Perplexity Sonar Pro | 4,60,61,186 | web OSINT + sponsor research |
| Jina Reader `r.jina.ai` | 267 | full-page article text |
| CoinPaprika API | 23 | live ticker metrics |
| Slack | error handlers | ops alerts |
| Supabase | many | prompts, quants, lexicon, scripts, ledger |
