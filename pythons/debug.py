import os
from supabase import create_client
from dotenv import load_dotenv

# 1. Wymuszenie załadowania .env
load_dotenv(override=True)

url = os.getenv("SUPABASE_URL")
key = os.getenv("SUPABASE_PUBLISHABLE_KEY")

print("\n--- DIAGNOSTYKA POŁĄCZENIA ---")
print(f"🔗 Łączę z adresem: {url}")
print(f"🔑 Używam klucza: {str(key)[:15]}... (ukryte reszta)")

try:
    # 2. Bezpośrednie połączenie z pominięciem serwera
    supabase = create_client(url, key)
    res = supabase.table("prompt_templates").select("*").limit(1).execute()
    print("\n✅ SUKCES! Python połączył się z bazą i widzi tabelę prompt_templates.")
    print("Zwrócone dane:", res.data)
except Exception as e:
    print("\n❌ BŁĄD SUPABASE:")
    print(e)
print("------------------------------\n")