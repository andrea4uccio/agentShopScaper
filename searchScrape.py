import asyncio
import logging
import os
from datetime import timedelta
from typing import Dict, List, Tuple

from apify_client import ApifyClient
from dotenv import load_dotenv

import filtri
from filtri import MAX_ITEM

load_dotenv()

APIFY_TOKEN = os.getenv("APIFY_TOKEN")
if not APIFY_TOKEN:
    raise ValueError("Manca APIFY_TOKEN nel file .env")

FACEBOOK_LOCATION = os.getenv("FACEBOOK_LOCATION", "Mirano")
FACEBOOK_ACTOR = os.getenv("FACEBOOK_ACTOR", "").strip()  # ID Actor Apify, facoltativo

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


def filtri_prezzo() -> Dict:
    parametri = {}
    if filtri.PREZZO_MIN:
        parametri["minPrice"] = filtri.PREZZO_MIN
    if filtri.PREZZO_MAX is not None:
        parametri["maxPrice"] = filtri.PREZZO_MAX
    return parametri


def cerca_subito(query: str) -> List[Dict]:
    annunci = []
    for regione in filtri.REGIONI_SUBITO or [None]:
        parametri = {"keywords": [query], "maxItems": MAX_ITEM, **filtri_prezzo()}
        if regione:
            parametri["region"] = regione
        annunci += esegui_actor("adrisin/subito-scraper", parametri, f"Subito ({query})")
    # La distanza da Mirano si controlla qui: l'actor non ha il raggio in km
    return [a for a in annunci if filtri.zona_ok(a)]


def cerca_ebay(query: str) -> List[Dict]:
    annunci = esegui_actor(
        "dami_studio/ebay-scraper",
        {
            "searchQueries": [query],
            "marketplace": "ebay.it",
            "maxItems": MAX_ITEM,
            **filtri_prezzo(),
        },
        f"eBay ({query})",
    )
    # Scarta le righe di servizio dell'actor (nessun risultato, errori)
    return [a for a in annunci if a.get("recordType") != "note"]


def cerca_facebook(queries: List[str]) -> List[Dict]:
    """Facebook: tutte le query in una sola esecuzione."""
    return esegui_actor(
        FACEBOOK_ACTOR,
        {
            "queries": queries,
            "location": FACEBOOK_LOCATION,
            "maxItemsPerQuery": MAX_ITEM,
            "includeListingDetails": True,
            "sortBy": "best_match",
            "availability": "in_stock",
        },
        "Facebook Marketplace",
    )


def cerca_vinted(queries: List[str]) -> List[Dict]:
    """Vinted: tutte le query in una sola esecuzione."""
    parametri = {
        "searchQueries": queries,
        "country": "it",
        "order": "relevance",
        "maxItems": MAX_ITEM * len(queries),  # totale, diviso tra le query
        "includeItemDetails": filtri.VINTED_DETTAGLI,
    }
    if filtri.PREZZO_MIN:
        parametri["priceFrom"] = filtri.PREZZO_MIN
    if filtri.PREZZO_MAX is not None:
        parametri["priceTo"] = filtri.PREZZO_MAX
    annunci = esegui_actor("scrapesage/vinted-scraper", parametri, "Vinted")
    return [a for a in annunci if a.get("type", "item") == "item"]


def cerca_wallapop(query: str) -> List[Dict]:
    parametri = {"keyword": query, "country": "IT", "maxItems": MAX_ITEM}
    if filtri.PREZZO_MIN:
        parametri["minPrice"] = int(filtri.PREZZO_MIN)
    if filtri.PREZZO_MAX is not None:
        parametri["maxPrice"] = int(filtri.PREZZO_MAX)
    if filtri.RAGGIO_KM is not None:
        parametri["latitude"], parametri["longitude"] = filtri.CENTRO
        parametri["distanceKm"] = filtri.RAGGIO_KM
    return esegui_actor("nogards95/wallapop-scraper", parametri, f"Wallapop ({query})")


def cerca_etsy(queries: List[str]) -> List[Dict]:
    """Etsy: tutte le query in una sola esecuzione, prezzi convertiti in euro."""
    parametri = {
        "searchQueries": queries,
        "maxItemsPerQuery": MAX_ITEM,
        "maxItems": MAX_ITEM * len(queries),
        "shipsTo": "IT",
    }
    if filtri.PREZZO_MIN:
        parametri["minPrice"] = int(filtri.PREZZO_MIN / filtri.CAMBIO_USD_EUR)
    if filtri.PREZZO_MAX is not None:
        parametri["maxPrice"] = int(filtri.PREZZO_MAX / filtri.CAMBIO_USD_EUR)

    annunci = []
    for a in esegui_actor("dami_studio/etsy-scraper", parametri, "Etsy"):
        if a.get("recordType") != "listing":
            continue
        dollari = a.get("price")
        if a.get("currency") == "USD" and isinstance(dollari, (int, float)):
            a["price"] = f"€ {dollari * filtri.CAMBIO_USD_EUR:.2f} circa (${dollari})"
        annunci.append(a)
    return annunci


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
        "wallapop": (cerca_wallapop, "Wallapop"),
    }
    multiple = {
        "vinted": (cerca_vinted, "Vinted"),
        "etsy": (cerca_etsy, "Etsy"),
    }

    tasks = [
        ricerca(funzione, query, sito)
        for chiave, (funzione, sito) in singole.items()
        if filtri.SITI.get(chiave)
        for query in queries
    ]
    tasks += [
        ricerca(funzione, queries, sito)
        for chiave, (funzione, sito) in multiple.items()
        if filtri.SITI.get(chiave)
    ]
    if FACEBOOK_ACTOR:
        tasks.append(ricerca(cerca_facebook, queries, "Facebook Marketplace"))

    gruppi = await asyncio.gather(*tasks)
    # Controllo finale del prezzo su tutte le piattaforme
    return [
        (annuncio, sito)
        for gruppo in gruppi
        for annuncio, sito in gruppo
        if filtri.prezzo_ok(annuncio)
    ]
