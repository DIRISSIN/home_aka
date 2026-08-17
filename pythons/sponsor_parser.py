import os
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from typing import List, Optional
from openai import AsyncOpenAI

# Inicjalizacja routera i klienta OpenAI
router = APIRouter()
client = AsyncOpenAI(api_key=os.getenv("OPENAI_API_KEY"))

# ---------------------------------------------------------
# 1. MODELE DANYCH (PAYLOADY WEJŚCIA I WYJŚCIA)
# ---------------------------------------------------------

class BriefParseRequest(BaseModel):
    raw_brief: str = Field(..., description="Surowy tekst maila lub notatek od sponsora")

class ExtractedSponsorRules(BaseModel):
    brand_name: str = Field(default="", description="Nazwa marki sponsora (np. Supabase)")
    product_name: str = Field(default="", description="Promowany produkt lub usługa (np. Vector Database)")
    offer_code: str = Field(default="", description="Kod rabatowy, jeśli istnieje (np. AUDIT20)")
    offer_benefit: str = Field(default="", description="Główna korzyść z oferty (np. 20% off for 3 months)")
    target_url: str = Field(default="", description="Główny link docelowy kampanii")
    must_say: List[str] = Field(default_factory=list, description="Kluczowe frazy lub wymagania prawne (max 5)")
    forbidden_claims: List[str] = Field(default_factory=list, description="Czego twórca absolutnie nie może powiedzieć (zakazane obietnice)")
    suggested_flexibility: str = Field(
        default="Guided", 
        description="Wybierz: 'Loose', 'Guided', lub 'Strict Legal' na podstawie ilości restrykcji prawnych w briefie."
    )

# ---------------------------------------------------------
# 2. GŁÓWNA FUNKCJA PARSUJĄCA (SILNIK AI)
# ---------------------------------------------------------

async def extract_rules_via_llm(raw_text: str) -> ExtractedSponsorRules:
    """
    Funkcja wysyła surowy tekst do modelu OpenAI z wymuszeniem zwrotu
    w strukturze Pydantic (ExtractedSponsorRules).
    """
    system_prompt = """
    Jesteś analitykiem kampanii reklamowych dla kanałów YouTube. 
    Twoim zadaniem jest wyciągnięcie twardych danych ustrukturyzowanych z surowego maila/briefu od sponsora.
    
    Zasady ekstrakcji:
    1. Jeśli brakuje jakiejś informacji (np. kodu rabatowego), zostaw pole puste (""). Nie zmyślaj.
    2. 'must_say' powinno zawierać krótkie, konkretne tezy (np. "open-source alternative", "link w opisie").
    3. 'forbidden_claims' wyłapuj z sekcji typu "Don'ts", "Restrictions", "Compliance".
    4. Ustaw 'suggested_flexibility' na 'Strict Legal' jeśli brief zawiera zapisy KNF, SEC, ostrzeżenia o ryzyku giełdowym lub medycznym. W przeciwnym razie ustaw 'Guided' (lub 'Loose' dla prostych apek lifestylowych).
    """

    try:
        response = await client.beta.chat.completions.parse(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": f"Oto brief od sponsora:\n\n{raw_text}"}
            ],
            response_format=ExtractedSponsorRules, # Magia wymuszająca idealnego JSONa
            temperature=0.1 # Niska temperatura = powtarzalność i brak halucynacji
        )
        
        if not response.choices:
            raise HTTPException(status_code=502, detail="Empty response from OpenAI during sponsor parsing.")

        parsed = response.choices[0].message.parsed
        if parsed is None:
            raise HTTPException(
                status_code=502,
                detail="AI response could not be parsed into sponsor rules. Try shortening the brief or retry.",
            )

        return parsed

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Błąd silnika AI podczas parsowania: {str(e)}")

# ---------------------------------------------------------
# 3. ENDPOINT API DLA FRONTENDU
# ---------------------------------------------------------

@router.post("/api/sponsor/auto-extract", response_model=ExtractedSponsorRules)
async def auto_extract_sponsor_brief(request: BriefParseRequest):
    """
    Endpoint, w który uderza przycisk 'Auto-Extract Rules' z interfejsu React.
    """
    if not request.raw_brief or len(request.raw_brief) < 10:
        raise HTTPException(status_code=400, detail="Brief jest za krótki lub pusty.")
        
    extracted_data = await extract_rules_via_llm(request.raw_brief)
    return extracted_data