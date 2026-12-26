import json
import logging
import os
import re
from typing import Dict, List, Optional

from dotenv import load_dotenv
from ollama import Client

load_dotenv()

OLLAMA_HOST = os.getenv("OLLAMA_HOST", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:7b")
NUMERO_QUERY = int(os.getenv("NUMERO_QUERY", 10))  # query totali, compresa la tua

client = Client(host=OLLAMA_HOST, timeout=300)
logger = logging.getLogger(__name__)


def chiedi_json(prompt: str, schema: Dict, temperatura: float) -> Dict:
    """Interroga il modello locale e restituisce la risposta come dizionario."""
    response = client.chat(
        model=OLLAMA_MODEL,
        messages=[{"role": "user", "content": prompt}],
        format=schema,
        think=False,
        options={"temperature": temperatura, "num_ctx": 8192},
    )
    return json.loads(response.message.content)


# ====================== GENERAZIONE QUERY ======================

def separa_voci(testo: str) -> List[str]:
    """'jabot, velluto rosso' -> ['jabot', 'velluto rosso']"""
    return [v.strip() for v in testo.split(",") if v.strip()]


def unisci_query(voci: List[str], generate: List[str], numero_query: int) -> List[str]:
    """Prima le voci dell'utente (tutte), poi quelle dell'IA, senza doppioni."""
    uniche = {}
    for q in [*voci, *generate]:
        if isinstance(q, str):
            q = re.sub(r"\s+", " ", q).strip()
            if q:
                uniche.setdefault(q.casefold(), q)
    return list(uniche.values())[:max(numero_query, len(voci))]

def genera_query(ricerca_utente: str, numero_query: int = NUMERO_QUERY) -> List[str]:
    """Trasforma la richiesta dell'utente in query mirate per i marketplace."""
    voci = separa_voci(ricerca_utente)
    prompt = f"""
Sei un esperto di abiti storici del Settecento veneziano.
Ricerche indicate dall'utente: {voci!r}
Usale tutte come punto di partenza e distribuisci le varianti tra loro.

Genera esattamente {numero_query} query di ricerca in italiano per Subito.it ed eBay Italia, comprese quelle indicate dall'utente.

Regole:
- Resta fedele alle ricerche indicate (genere, tipo di capo, stile). Non aggiungere colori o materiali non richiesti.
- Massimo 5-7 parole per query, diverse tra loro.
- Usa termini storici (robe à la française, robe à l'anglaise, justaucorps, redingote, frac, gilet, corsetto, panier, fichu, tricorno) solo se pertinenti.
- Usa anche termini da venditore (abito storico, costume d'epoca, abito settecentesco, abito 1700, costume teatrale).
- Niente termini moderni o Halloween.

Rispondi in JSON: {{"queries": ["...", "..."]}}
"""
    schema = {
        "type": "object",
        "properties": {"queries": {"type": "array", "items": {"type": "string"}}},
        "required": ["queries"],
    }

    try:
        generate = chiedi_json(prompt, schema, 0.4)["queries"]
    except Exception:
        logger.exception("Errore Ollama nella generazione delle query")
        generate = [f"{v} {extra}" for extra in ("settecentesco", "XVIII secolo") for v in voci]

    return unisci_query(voci, generate, numero_query)


# ====================== VERIFICA PERTINENZA ======================

def verifica_pertinenza(annuncio: Dict, query_originale: str) -> Optional[bool]:
    """True = approvato, False = scartato, None = verifica non riuscita."""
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

Richiesta dell'utente (più voci sono separate da virgola): {query_originale!r}

Annuncio:
Titolo: {titolo}
Descrizione: {descrizione}

Rispondi SI solo se l'oggetto venduto è un capo di abbigliamento o un costume indossabile
(abito, giacca, frac, redingote, gilet, corsetto, gonna, sottogonna, mantello,
costume teatrale, abito storico o buona riproduzione).

Rispondi NO per tutto il resto: orologi, gioielli, borse, ventagli, parrucche, maschere
o scarpe vendute da sole, quadri, stampe, libri, foto, statue, porcellane, mobili,
stoffe al metro, oggetti per la casa, pupazzi e bambole.

Rispondi in JSON: {{"risposta": "SI"}} oppure {{"risposta": "NO"}}
"""
    schema = {
        "type": "object",
        "properties": {"risposta": {"type": "string", "enum": ["SI", "NO"]}},
        "required": ["risposta"],
    }

    try:
        risposta = chiedi_json(prompt, schema, 0)["risposta"]
        return {"SI": True, "NO": False}.get(risposta)
    except Exception as e:
        logger.error("Errore Ollama durante la verifica: %s", e)
        return None
