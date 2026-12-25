import json
import logging
import os
import re
from typing import Dict, List, Optional

from dotenv import load_dotenv
from google import genai

# Va chiamato PRIMA di leggere le variabili d'ambiente
load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")

gemini_client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None
logger = logging.getLogger(__name__)


# ====================== GENERAZIONE QUERY ======================

def genera_query(ricerca_utente: str, numero_query: int) -> List[str]:
    """Trasforma la richiesta dell'utente in query mirate per i marketplace."""
    if gemini_client is None:
        return genera_query_fallback(ricerca_utente, numero_query)

    prompt = f"""
Sei un esperto di ricerca online specializzato in abiti e accessori storici del Settecento veneziano (XVIII secolo / 1700).

La richiesta dell'utente è: {ricerca_utente!r}

Il tuo compito è generare esattamente {numero_query} query di ricerca brevi, concrete e molto diverse tra loro, ottimizzate per marketplace italiani come Subito.it e eBay Italia.

Regole obbligatorie:
1. Analizza attentamente la richiesta dell'utente e resta fedele a ciò che ha chiesto (genere, tipo di capo, stile, periodo). Non inventare dettagli non presenti.
2. Usa un mix di:
   - Termini storici precisi (es. robe à la française, robe à l'anglaise, justaucorps, redingote, frac, gilet, corsetto, panier, sottogonna, fichu, tricorno, scarpe con fibbie)
   - Termini che i venditori usano nei titoli (abito storico, costume d'epoca, abito settecentesco, abito 1700, abito XVIII secolo, costume teatrale, abito veneziano)
   - Sinonimi e varianti (rococò, barocco, Settecento, 700)
3. Genera query diverse: alcune generiche, alcune più specifiche, alcune focalizzate su accessori o pezzi singoli, alcune su capi maschili o femminili (solo se pertinenti alla richiesta).
4. Ogni query deve essere breve (massimo 5-7 parole) e pronta per essere usata così com'è in un campo di ricerca.
5. Non includere mai termini moderni, costumi di Carnevale contemporanei, Halloween, o abiti del XX/XXI secolo.
6. Non aggiungere colori, materiali o caratteristiche non richieste dall'utente.

Restituisci ESCLUSIVAMENTE un oggetto JSON valido con questa struttura:
{{"queries": ["query 1", "query 2", "..."]}}
"""

    try:
        response = gemini_client.models.generate_content(
            model=GEMINI_MODEL,
            contents=prompt,
            config={
                "temperature": 0.4,
                "response_mime_type": "application/json",
                "response_schema": {
                    "type": "OBJECT",
                    "properties": {
                        "queries": {"type": "ARRAY", "items": {"type": "STRING"}}
                    },
                    "required": ["queries"],
                },
            },
        )
        generate = json.loads(response.text or "{}").get("queries", [])

        # La richiesta originale è sempre la prima; poi le query senza doppioni
        uniche = {}
        for q in [ricerca_utente, *generate]:
            if isinstance(q, str):
                q = re.sub(r"\s+", " ", q).strip()
                if q:
                    uniche.setdefault(q.casefold(), q)
        return list(uniche.values())[:numero_query]

    except Exception:
        logger.exception("Errore nella generazione delle query con Gemini")
        return genera_query_fallback(ricerca_utente, numero_query)


def genera_query_fallback(ricerca_utente: str, numero_query: int) -> List[str]:
    """Genera varianti utili senza usare l'IA."""
    base = ricerca_utente.strip()
    termini = [
        base,
        f"{base} XVIII secolo",
        f"{base} settecentesco",
        f"{base} 1700 rococò",
        f"{base} costume storico",
        f"{base} abito d'epoca",
        "abito settecentesco XVIII secolo rococò",
        "robe à la française abito 1700",
        "robe à l'anglaise abito storico",
        "redingote frac justaucorps gilet 1700",
        "corsetto panier sottogonna fichu settecento",
        "tricorno scarpe con fibbie accessori 1700",
    ]
    return list(dict.fromkeys(termini))[:numero_query]


# ====================== VERIFICA PERTINENZA ======================

def verifica_pertinenza(annuncio: Dict, query_originale: str) -> Optional[bool]:
    """True = approvato, False = scartato, None = verifica non riuscita."""
    if gemini_client is None:
        return None

    titolo = (
        annuncio.get("title")
        or annuncio.get("titolo")
        or annuncio.get("marketplace_listing_title")
        or ""
    )
    descrizione = str(
        annuncio.get("description")
        or annuncio.get("descrizione")
        or annuncio.get("descriptionText")
        or ""
    )[:1000]

    prompt = f"""
Sei un filtro rigoroso per un bot che cerca SOLO ABBIGLIAMENTO.

Richiesta dell'utente: {query_originale!r}

Annuncio:
Titolo: {titolo}
Descrizione: {descrizione}

REGOLA FONDAMENTALE:
Devi rispondere SI SOLO se l'oggetto venduto è un VESTITO o CAPO D'ABBIGLIAMENTO indossabile
(abito, vestito, giacca, frac, redingote, gilet, corsetto, gonna, sottogonna, mantello,
costume teatrale, abito storico o riproduzione sartoriale/carnevalesca ben fatta).

Rispondi OBBLIGATORIAMENTE NO per tutto ciò che NON è un capo di abbigliamento:
- orologi, pendole, orologi da tasca
- gioielli, spille, orecchini, collane, anelli
- borse, ventagli, parrucche, maschere vendute da sole, scarpe vendute da sole
- quadri, dipinti, stampe, libri, cartoline, fotografie
- statue, porcellane, ceramiche, vasi, candelieri, mobili, tessuti/stoffe al metro
- accessori per la casa, bomboniere, pupazzi, bambole

Rispondi esclusivamente con una parola: SI oppure NO.
"""

    try:
        response = gemini_client.models.generate_content(
            model=GEMINI_MODEL,
            contents=prompt,
            config={"max_output_tokens": 10, "temperature": 0},
        )
        risposta = (response.text or "").strip().upper()
        if not risposta:
            return None
        return risposta.startswith(("SI", "SÌ"))
    except Exception as e:
        logger.error("Errore Gemini durante la verifica: %s", e)
        return None
