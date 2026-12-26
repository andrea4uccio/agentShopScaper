import asyncio
import logging
import os
from datetime import timedelta
from typing import Dict, List, Tuple

from apify_client import ApifyClient
from dotenv import load_dotenv

import filtri

load_dotenv()

APIFY_TOKEN = os.getenv("APIFY_TOKEN")
if not APIFY_TOKEN:
    raise ValueError("Manca APIFY_TOKEN nel file .env")

# ID degli actor, letti dal file .env (vuoto = sito non usato)
ACTOR = {
    sito: os.getenv(f"{sito.upper()}_ACTOR", "").strip()
    for sito in ("subito", "ebay", "vinted", "wallapop", "etsy", "facebook")
}

MAX_CONCURRENT_SEARCHES = 3

apify = ApifyClient(APIFY_TOKEN)
logger = logging.getLogger(__name__)


def esegui_actor(actor_id: str, run_input: Dict, nome: str) -> List[Dict]:
    """Avvia un Actor Apify e restituisce gli annunci (lista vuota se fallisce)."""
    try:
        run = apify.actor(actor_id).call(
            run_input=run_input,
            timeout=timedelta(seconds=180),
        )
        return list(apify.dataset(run.default_dataset_id).iterate_items())
    except Exception as e:
        logger.error("Errore %s: %s", nome, e)
        return []


def cerca_subito(query: str) -> List[Dict]:
    annunci = []
    for regione in filtri.REGIONI_SUBITO or [None]:
        parametri = filtri.parametri_subito(query, regione)
        annunci += esegui_actor(ACTOR["subito"], parametri, f"Subito ({query})")
    # La distanza si controlla qui: l'actor non ha il raggio in km
    return [a for a in annunci if filtri.zona_ok(a)]


def cerca_ebay(query: str) -> List[Dict]:
    annunci = esegui_actor(ACTOR["ebay"], filtri.parametri_ebay(query), f"eBay ({query})")
    # Scarta le righe di servizio dell'actor (nessun risultato, errori)
    return [a for a in annunci if a.get("recordType") != "note"]


def cerca_vinted(query: str) -> List[Dict]:
    annunci = []
    parametri = filtri.parametri_vinted(query)
    for a in esegui_actor(ACTOR["vinted"], parametri, f"Vinted ({query})"):
        if not a.get("url"):  # riga "nessun risultato"
            continue
        a["price"] = a.get("price_amount")
        a["photo"] = a.get("photo_url")
        annunci.append(a)
    return annunci


def cerca_wallapop(query: str) -> List[Dict]:
    parametri = filtri.parametri_wallapop(query)
    return esegui_actor(ACTOR["wallapop"], parametri, f"Wallapop ({query})")


def cerca_etsy(queries: List[str]) -> List[Dict]:
    """Tutte le query in una sola esecuzione, prezzi convertiti in euro."""
    annunci = []
    for a in esegui_actor(ACTOR["etsy"], filtri.parametri_etsy(queries), "Etsy"):
        if a.get("recordType") != "listing":
            continue
        dollari = a.get("price")
        if a.get("currency") == "USD" and isinstance(dollari, (int, float)):
            a["price"] = f"€ {dollari * filtri.CAMBIO_USD_EUR:.2f} circa (${dollari})"
        annunci.append(a)
    return annunci


def cerca_facebook(queries: List[str]) -> List[Dict]:
    return esegui_actor(ACTOR["facebook"], filtri.parametri_facebook(queries), "Facebook")


async def cerca_multipla(queries: List[str]) -> List[Tuple[Dict, str]]:
    """Cerca su tutte le piattaforme e restituisce coppie (annuncio, sito)."""
    semaforo = asyncio.Semaphore(MAX_CONCURRENT_SEARCHES)

    async def ricerca(funzione, argomento, sito):
        async with semaforo:
            annunci = await asyncio.to_thread(funzione, argomento)
        return [(annuncio, sito) for annuncio in annunci]

    # Siti che cercano una query alla volta / tutte le query insieme
    singole = {
        "subito": (cerca_subito, "Subito.it"),
        "ebay": (cerca_ebay, "eBay"),
        "vinted": (cerca_vinted, "Vinted"),
        "wallapop": (cerca_wallapop, "Wallapop"),
    }
    multiple = {
        "etsy": (cerca_etsy, "Etsy"),
        "facebook": (cerca_facebook, "Facebook Marketplace"),
    }

    def attivo(sito: str) -> bool:
        if not filtri.SITI.get(sito):
            return False
        if not ACTOR[sito]:
            logger.warning("%s saltato: manca %s_ACTOR nel file .env", sito, sito.upper())
            return False
        return True

    tasks = []
    for chiave, (funzione, sito) in singole.items():
        if attivo(chiave):
            tasks += [ricerca(funzione, query, sito) for query in queries]
    for chiave, (funzione, sito) in multiple.items():
        if attivo(chiave):
            tasks.append(ricerca(funzione, queries, sito))

    gruppi = await asyncio.gather(*tasks)
    # Controllo finale del prezzo su tutte le piattaforme
    return [
        (annuncio, sito)
        for gruppo in gruppi
        for annuncio, sito in gruppo
        if filtri.prezzo_ok(annuncio)
    ]
