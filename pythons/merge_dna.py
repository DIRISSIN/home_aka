import os

def znajdz_winowajce():
    base_dir = os.path.dirname(os.path.abspath(__file__))
    file_path = os.path.join(base_dir, "merged_lexicon_raw.csv")
    
    print("\n--- SZUKAM ZEPSUTEJ LINIJKI (BŁĄD VARCHAR 10) ---")
    
    try:
        with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
            lines = f.readlines()
    except FileNotFoundError:
        print("Nie znaleziono pliku merged_lexicon_raw.csv")
        return
        
    for i, line in enumerate(lines):
        if i == 0: continue # Pomijamy nagłówek
        
        line_clean = line.strip()
        if not line_clean: continue # Pomijamy puste linie
        
        parts = line_clean.split('|')
        
        # Sprawdzamy czy w kolumnach 2 i 3 są teksty dłuższe niż 10 znaków
        if len(parts) >= 3:
            lang = parts[1]
            src_lang = parts[2]
            
            if len(lang) > 10 or len(src_lang) > 10:
                print(f"❌ BŁĄD W LINII {i+1}!")
                print(f"Kolumna języka jest za długa: '{lang}' lub '{src_lang}'")
                print(f"Treść linii: {line_clean}")
                print("-" * 60)
                
        # Dodatkowo wyłapujemy linie, które nie mają dokładnie 5 kolumn
        if len(parts) != 5:
            print(f"⚠️ UWAGA: Linia {i+1} ma złą liczbę kresek (wykryto {len(parts)} kolumn zamiast 5)!")
            print(f"Treść linii: {line_clean}")
            print("-" * 60)

if __name__ == "__main__":
    znajdz_winowajce()