"""Filtri di ricerca: modifica solo la sezione IMPOSTAZIONI."""
import logging
import re
from functools import lru_cache
from math import asin, cos, radians, sin, sqrt
from typing import Dict, Optional

# ====================== IMPOSTAZIONI ======================

PREZZO_MIN = 0            # euro
PREZZO_MAX = 700          # euro (None = nessun limite)

# Regioni cercate su Subito. Ogni regione in più moltiplica le ricerche (e i costi).
# Es: ["Veneto", "Friuli-Venezia Giulia", "Emilia-Romagna"]   [] = tutta Italia
REGIONI_SUBITO = ["Veneto"]

CENTRO = (45.4934, 12.1087)   # Mirano (latitudine, longitudine)
RAGGIO_KM = 100               # None = nessun limite di distanza

MAX_ITEM = 25                 # annunci per query e per sito

# True = sito attivo, False = spento
SITI = {
    "subito": True,
    "ebay": True,
    "vinted": True,
    "wallapop": True,
    "etsy": True,
}
CAMBIO_USD_EUR = 0.86         # Etsy è in dollari: aggiorna il cambio (1 $ = x €)
VINTED_DETTAGLI = False       # True = scarica le descrizioni (più costoso e lento)

# ==========================================================

logger = logging.getLogger(__name__)


def leggi_prezzo(annuncio: Dict) -> Optional[float]:
    """Estrae il prezzo come numero; None se non si capisce."""
    for campo in ("price", "prezzo", "priceText", "listing_price"):
        valore = annuncio.get(campo)
        if isinstance(valore, dict):
            valore = valore.get("amount") or valore.get("value")
        if isinstance(valore, (int, float)):
            return float(valore)
        if isinstance(valore, str):
            trovato = re.search(r"\d[\d.,]*", valore)
            if not trovato:
                continue
            testo = trovato.group().rstrip(".,")
            # Formato italiano: 1.200,50
            if "," in testo or re.fullmatch(r"\d{1,3}(\.\d{3})+", testo):
                testo = testo.replace(".", "").replace(",", ".")
            try:
                return float(testo)
            except ValueError:
                continue
    return None


def prezzo_ok(annuncio: Dict) -> bool:
    prezzo = leggi_prezzo(annuncio)
    if prezzo is None:
        return True  # prezzo sconosciuto: meglio tenerlo
    return prezzo >= PREZZO_MIN and (PREZZO_MAX is None or prezzo <= PREZZO_MAX)


def distanza_km(a, b) -> float:
    """Distanza in linea d'aria tra due coordinate."""
    lat1, lon1, lat2, lon2 = map(radians, (*a, *b))
    h = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371 * asin(sqrt(h))


@lru_cache(maxsize=1)
def _geocoder():
    from geopy.extra.rate_limiter import RateLimiter
    from geopy.geocoders import Nominatim

    servizio = Nominatim(user_agent="bot-abiti-settecento", timeout=10)
    # Il servizio gratuito ammette al massimo una richiesta al secondo
    return RateLimiter(servizio.geocode, min_delay_seconds=1.1, swallow_exceptions=False)


@lru_cache(maxsize=2000)
def coordinate(luogo: str):
    posizione = _geocoder()(f"{luogo}, Italia")
    return (posizione.latitude, posizione.longitude) if posizione else None


def zona_ok(annuncio: Dict) -> bool:
    comune = annuncio.get("town")
    if RAGGIO_KM is None or not comune:
        return True
    luogo = ", ".join(filter(None, [comune, annuncio.get("province")]))
    try:
        punto = coordinate(luogo)
    except Exception as e:
        logger.warning("Posizione non verificata (%s): %s", luogo, e)
        return True
    return punto is None or distanza_km(CENTRO, punto) <= RAGGIO_KM
