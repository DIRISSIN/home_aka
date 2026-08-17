import json
import os

from dotenv import load_dotenv
from openai import OpenAI
from supabase import Client, create_client

# ================= KONFIGURACJA =================
load_dotenv()
load_dotenv(".env.local", override=True)

SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or os.environ.get(
    "SUPABASE_SECRET_KEY"
) or os.environ["SUPABASE_PUBLISHABLE_KEY"]
OPENAI_API_KEY = os.environ["OPENAI_API_KEY"]

supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)
client = OpenAI(api_key=OPENAI_API_KEY)

SYSTEM_PROMPT = """
You are a master financial linguist and crypto market analyst. Your task is to analyze a short market-related phrase and classify it into three specific categories: context_intent, tone_class, and sentence_shape.

You MUST choose ONLY from the allowed values below. Do not invent new categories.

1. allowed_context_intent: market_analysis, risk_warning, prediction, emotional_observation, strategic_advice, macro_commentary
2. allowed_tone_class: bullish, bearish, neutral_cautious, aggressive_urgent, sarcastic_ironic
3. allowed_sentence_shape: declarative, conditional, rhetorical_question, imperative

Respond ONLY with a valid JSON object matching this structure:
{
  "context_intent": "chosen_value",
  "tone_class": "chosen_value",
  "sentence_shape": "chosen_value"
}
"""

def process_batch():
    print("Szukam nieprzetworzonych wierszy w bazie...")
    
    # Pobieramy np. 50 wierszy na raz (możesz zwiększyć do 200 jak zadziała)
    response = supabase.table("lexicon_v2_raw").select("*").eq("is_audited", False).limit(50).execute()
    rows = response.data
    
    if not rows:
        print("Wszystko przetworzone! Brak nowych wierszy.")
        return False

    print(f"Pobrano {len(rows)} wierszy. Rozpoczynam klasyfikację AI...\n")

    for row in rows:
        phrase = row.get("phrase")
        translation = row.get("english_translation")
        row_id = row.get("id")
        language = row.get("language")

        user_prompt = f'Phrase to analyze: "{phrase}"\nEnglish translation: "{translation}"\n\nAnalyze the phrase and return the JSON.'

        try:
            # Odpytanie gpt-4o-mini z wymuszeniem JSON
            ai_response = client.chat.completions.create(
                model="gpt-4o-mini",
                response_format={ "type": "json_object" },
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt}
                ]
            )
            
            result_json = json.loads(ai_response.choices[0].message.content)
            
            print(f"✅ Skasyfikowano: {phrase[:30]}... -> {result_json['context_intent']}")

            # Wrzucenie do tabeli produkcyjnej
            production_data = {
                "phrase": phrase,
                "language": language,
                "context_intent": result_json.get("context_intent"),
                "tone_class": result_json.get("tone_class"),
                "sentence_shape": result_json.get("sentence_shape")
            }
            supabase.table("speech_dna_production").insert(production_data).execute()

            # Zaznaczenie wiersza jako 'przetworzony' w tabeli raw
            supabase.table("lexicon_v2_raw").update({"is_audited": True}).eq("id", row_id).execute()

        except Exception as e:
            print(f"❌ Błąd przy wierszu ID {row_id}: {e}")

    return True

if __name__ == "__main__":
    # Pętla uruchamiająca paczki jedna po drugiej
    has_more = True
    while has_more:
        has_more = process_batch()