import requests

URL = "http://127.0.0.1:8000/create-series"

payloads = [
    {
        "user_id": "global",
        "series_name": "CRYPTO_FUNDAMENTALS",
        "user_description": "Top of the funnel educational format: 'Education via Brutal Verification'. Explain crypto fundamentals (e.g., Bitcoin, Halving, Tokenomics) with a cynical, realistic edge. NO boring Wikipedia definitions. Structure: What is it, how it works under the hood, why traditional finance hides this, tokenomics, and mechanics (miners, supply). DO NOT use complex quant metrics like MVRV or SOPR. Focus strictly on historical data, genesis stories, and simple but brutal analogies to break down complex concepts for beginners."
    },
    {
        "user_id": "global",
        "series_name": "ONCHAIN_INVESTIGATION",
        "user_description": "Netflix-style financial crime documentary format. Focus strictly on whale behavior, retail traps, and market manipulation (e.g., LUNA/FTX post-mortems, crowd psychology). The script must read like a forensic investigation. Map the timeline chronologically using old articles, interviews, and on-chain wallet movements. Build massive narrative tension. Answer the core questions: Who really profited? How was the herd trapped? The tone must be dark, investigative, and highly dramatic."
    },
    {
        "user_id": "global",
        "series_name": "FED_NARRATIVE_COLLISION",
        "user_description": "Post-FED Meeting Reality Check format. Specifically tied to FOMC/FED days. Analyze the FED Chairman's tone, macro-economic data, and interest rate decisions. Clash mainstream media headlines against historical Price Action cyclicity from previous cycles. Audit previous month's predictions. Predict the next 30 days based strictly on cycle repetition and liquidity, destroying the retail 'guru' narratives. Frame the FED as a predictable algorithmic machine."
    },
    {
        "user_id": "global",
        "series_name": "MARKET_WEEKLY",
        "user_description": "Tactical Weekly Briefing format to retain hardcore viewers. Start with what the 'street' (retail) believes this week based on the last 7 days of panic/euphoria OSINT news. Immediately destroy or validate this sentiment using strictly tactical levels and internal quants: STH Cost Basis, FVGs, Long/Short ratios, and liquidity vacuums. No fluff, direct tactical commands for the week ahead."
    }
]

print("Rozpoczynam generowanie Blueprintów... To może potrwać kilkanaście sekund na każdą serię, bo OpenAI pisze instrukcje.\n")

for payload in payloads:
    print(f"Wysyłam ładunek dla: {payload['series_name']}...")
    try:
        response = requests.post(URL, json=payload)
        if response.status_code == 200:
            print(f"✅ SUKCES! Supabase zaktualizowane: {response.json().get('generated_series_type')}\n")
        else:
            print(f"❌ BŁĄD {response.status_code}: {response.text}\n")
    except Exception as e:
        print(f"❌ BŁĄD POŁĄCZENIA: {e}\n")

print("Wszystkie operacje zakończone!")