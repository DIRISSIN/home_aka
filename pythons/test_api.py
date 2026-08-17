import requests

url = "http://127.0.0.1:8000/create-series"

payload = {
    "user_id": "test_backendu_123", 
    "series_name": "MROCZNE_KRYPTO",
    "duration_minutes": 20,
    "user_description": "Chcę mroczny format o rynku krypto, dużo analizy on-chain, wytykanie błędów i cyniczne podejście. Ma budować FOMO u widzów."
}

print("🚀 Wysyłam żądanie do Twojego API...")
print("Poczekaj kilka sekund, OpenAI właśnie generuje strukturę...")

try:
    response = requests.post(url, json=payload)
    print("\n✅ Odpowiedź z serwera:")
    print(response.json())
except Exception as e:
    print(f"\n❌ Błąd połączenia: {e}")