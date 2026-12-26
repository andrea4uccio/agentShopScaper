"""Ricerca di accessori e materiali per realizzare abiti del Settecento veneziano."""
import logging
from typing import Dict, List, Optional

from llm_ollama import NUMERO_QUERY, chiedi_json, separa_voci, unisci_query

logger = logging.getLogger(__name__)

RICHIESTA_GENERICA = "accessori abiti del 700"

# Cosa cercare: aggiungi o togli voci liberamente
ACCESSORI = [
    "velluto a metraggio",
    "broccato damasco tessuto",
    "jabot in pizzo",
    "pizzo e merletti antichi",
    "passamaneria galloni frange",
    "bottoni gioiello d'epoca",
    "nastri di raso e fiocchi",
    "fibbie per scarpe d'epoca",
    "tricorno",
    "parrucca settecentesca",
    "ventaglio d'epoca",
    "maschera veneziana bauta",
    "panier e corsetto stecche",
    "piume decorative per cappelli",
]


def genera_query_accessori(richiesta: str, numero_query: int = NUMERO_QUERY) -> List[str]:
    generica = richiesta == RICHIESTA_GENERICA
    # La richiesta generica non è un buon termine di ricerca
    voci = [] if generica else separa_voci(richiesta)
    prompt = f"""
Sei un sarto esperto di abiti del Settecento veneziano.
Ricerche indicate dall'utente: {voci or richiesta!r}

Genera {numero_query} query in italiano per marketplace, per trovare ACCESSORI, TESSUTI
e ORNAMENTI utili a realizzare abiti del 700 (non abiti completi).
Esempi di categorie: {", ".join(ACCESSORI)}.

Regole:
- Se l'utente nomina oggetti precisi, cerca solo quelli e le loro varianti, coprendoli tutti.
- Massimo 5 parole per query, diverse tra loro, come le scriverebbe un venditore.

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
        logger.exception("Errore Ollama nella generazione delle query accessori")
        generate = ACCESSORI if generica else [f"{v} d'epoca" for v in voci]

    return unisci_query(voci, generate, numero_query)


def verifica_accessorio(annuncio: Dict, richiesta: str) -> Optional[bool]:
    """True = approvato, False = scartato, None = verifica non riuscita."""
    titolo = annuncio.get("title") or annuncio.get("titolo") or ""
    descrizione = str(annuncio.get("description") or annuncio.get("descrizione") or "")[:1000]

    prompt = f"""
Filtri annunci per un sarto che realizza abiti del Settecento veneziano.
Richiesta dell'utente: {richiesta!r}

Titolo: {titolo}
Descrizione: {descrizione}

Rispondi SI se è un accessorio, un tessuto o un ornamento adatto a un abito in stile 700:
velluti, broccati, damaschi, pizzi, jabot, passamanerie, bottoni, nastri, fibbie,
tricorni, parrucche, ventagli, maschere veneziane, piume, gioielli in stile, panier.
Se l'utente nomina oggetti precisi (anche più di uno, separati da virgola),
accetta solo quelli.

Rispondi NO a: abiti completi, oggetti per la casa, quadri, libri, bambole,
articoli chiaramente moderni o di Halloween.

Rispondi in JSON: {{"risposta": "SI"}} oppure {{"risposta": "NO"}}
"""
    schema = {
        "type": "object",
        "properties": {"risposta": {"type": "string", "enum": ["SI", "NO"]}},
        "required": ["risposta"],
    }
    try:
        return {"SI": True, "NO": False}.get(chiedi_json(prompt, schema, 0)["risposta"])
    except Exception as e:
        logger.error("Errore Ollama durante la verifica accessorio: %s", e)
        return None
