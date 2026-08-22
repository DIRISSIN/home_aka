-- Compact live patch: stop the Oracle from hunting a 40-point script to death.
-- Idempotent: each replace() is a no-op if the old string is already gone
-- or if the new string is already present (unique old anchors).
UPDATE public.prompt_templates
SET prompts_payload = jsonb_set(
  prompts_payload,
  '{m190_quality_oracle,user}',
  to_jsonb(
    replace(
      replace(
        replace(
          replace(
            replace(
              replace(
                replace(
                  replace(
                    prompts_payload->'m190_quality_oracle'->>'user',
                      $o1$# 3. PASS / REJECT MATH (NON-NEGOTIABLE)
status = "PASS" only if ALL are true:$o1$,
                      $n1$# 3. PASS / REJECT MATH (NON-NEGOTIABLE)
You are a GATE, not a hunter. A strong teaching script MUST PASS. Do not invent a flaw because you were asked to evaluate. If you would hesitate, PASS.

status = "PASS" only if ALL are true:$n1$
                    ),
                    $o2$# 3. PASS / REJECT MATH (NON-NEGOTIABLE)
total = max(0,$o2$,
                    $n2$# 3. PASS / REJECT MATH (NON-NEGOTIABLE)
You are a GATE, not a hunter. A strong teaching script MUST PASS. Do not invent a flaw because you were asked to evaluate. If you would hesitate, PASS.

total = max(0,$n2$
                  ),
                  $o3$- every Dark Finance axis >= 5$o3$,
                  $n3$- Do NOT require every axis >= 5 if total is already >= 40. A 9/6/8/9/8 script is a PASS even if one axis is a 6$n3$
                ),
                $o4$- total >= 40
- every axis >= 5$o4$,
                $n4$- total >= 40
- Do NOT require every axis >= 5 if total is already >= 40. A 9/6/8/9/8 script is a PASS even if one axis is a 6$n4$
              ),
              $o5$- human_authenticity >= 6 AND native_fluency >= 6 (good-enough bar, not 10/10 human)$o5$,
              $n5$- human_authenticity >= 6 AND native_fluency >= 6
- no TRUE CRITICAL items (see §4)
If surgical_diff contains ONLY WARNING items, status MUST be "PASS".
If REPAIR_PASS is present and >= 1, PASS unless there is a penalty hit, missing Shorts tags, 3+ subscribe asks, or a banned cliche. Do not keep tightening scores on later passes of an almost-unchanged script.
REJECT only for damage a viewer would feel: wrong facts, CTA spam, missing Shorts, banned cliches, crystal-balling. Repeated chapter-end bridges are not damage.$n5$
            ),
            $o6$a catchphrase repeated 2+ times (not magic / no saints / the next mechanical problem / it gets ugly)$o6$,
            $n6$a catchphrase used 2-4 times is WARNING only, never REJECT by itself$n6$
          ),
          $o7$explanatory: 80/20 analogy/story → mechanism proof. No live-tape kill shots.
documentary:$o7$,
          $n7$explanatory: 80/20 analogy/story → mechanism proof. No live-tape kill shots. A ONE-TIME recap of the layer map in the final Mentor Close is allowed and must NOT lower this axis. Formulaic chapter-end bridges (the same sentence shape reused) lower this axis by at most 1 point — they are not a 4/10 pacing fail.
documentary:$n7$
        ),
        $o8$# 4. SURGICAL DIFF PROTOCOL
- CRITICAL:$o8$,
        $n8$# 4. SURGICAL DIFF PROTOCOL
- If you mention a repeated phrase, list it as WARNING with ONE example quote. Do NOT order the Surgeon to purge the phrase "anywhere else in the script" — the Surgeon can only replace the quoted span.
- WARNING only (never REJECT by themselves): a catchphrase/bridge used 2–4 times; a stiff sentence; a slightly long outro; a final-chapter recap of the layer map (that recap is ALLOWED).
- NEVER CRITICAL: Shorts tags present; phonetic TTS acronyms; "sounds like AI"; Mentor Close restating protocol/unit/network/record once; chapter outros that preview the next idea.
- CRITICAL:$n8$
    )
  )
)
WHERE user_id = 'global';

-- Scriptwriter: vary chapter outros. No-op if already patched.
UPDATE public.prompt_templates
SET prompts_payload = jsonb_set(
  prompts_payload,
  '{m112_scriptwriter,user}',
  to_jsonb(
    replace(
      prompts_payload->'m112_scriptwriter'->>'user',
      $a$6. Outro: one concluding thought that previews the next idea.$a$,
      $b$6. Outro: one concluding thought that previews the NEXT DISTINCT concept in the beats, in NEW wording. Never reuse "the next mechanical problem" or any other stock bridge.$b$
    )
  )
)
WHERE user_id = 'global';
