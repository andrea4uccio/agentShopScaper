import asyncio
import logging
import os
from html import escape
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse, urlunparse

from dotenv import load_dotenv
from telegram import InputMediaPhoto, Update
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

from accessori import genera_query_accessori, verifica_accessorio
from llm_ollama import genera_query, verifica_pertinenza
from searchScrape import cerca_multipla

# ============================================================
# CONFIGURAZIONE
# ============================================================

load_dotenv()

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
if not TELEGRAM_TOKEN:
    raise ValueError("Manca TELEGRAM_TOKEN nel file .env")

VERIFICA_IA = True      # False = invia i risultati senza verifica IA
MOSTRA_SCARTATI = False  # True = invia alla fine anche gli annunci scartati dall'IA

ETICHETTA_OK = "✅ <b>APPROVATO dall'IA</b>"
ETICHETTA_SCARTATO = "❌ <b>SCARTATO dall'IA</b> (da controllare)"
ETICHETTA_ERRORE = "⚠️ <b>NON VERIFICATO</b> (errore o IA non disponibile)"
ETICHETTA_NO_IA = "🧪 <b>Filtro IA disattivato</b>"

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)


# ============================================================
# ANNUNCI
# ============================================================

def primo_valore(annuncio: Dict, *campi: str, default: str = "") -> str:
    """Restituisce il primo campo non vuoto tra quelli indicati."""
    for campo in campi:
        if annuncio.get(campo):
            return str(annuncio[campo])
    return default


def titolo_di(annuncio: Dict) -> str:
    return primo_valore(annuncio, "title", "titolo", "marketplace_listing_title")


def url_di(annuncio: Dict) -> str:
    return primo_valore(
        annuncio, "url", "link", "itemUrl", "listingUrl", "marketplaceListingUrl"
    ).strip()


def prezzo_di(annuncio: Dict) -> str:
    return primo_valore(annuncio, "price", "prezzo", "priceText", "listing_price")


def normalizza_url(url: str) -> str:
    try:
        p = urlparse(url.strip())
        return urlunparse(
            (p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/"), "", "", "")
        )
    except ValueError:
        return url.strip().lower()


def rimuovi_duplicati(risultati: List[Tuple[Dict, str]]) -> List[Tuple[Dict, str]]:
    unici = {}
    for annuncio, sito in risultati:
        ident = url_di(annuncio) or primo_valore(annuncio, "id", "listingId")
        if ident:
            ident = normalizza_url(ident)
        else:
            ident = (titolo_di(annuncio) + prezzo_di(annuncio)).lower().strip()
        if ident:
            unici.setdefault((sito, ident), (annuncio, sito))
    return list(unici.values())


def estrai_foto(annuncio: Dict) -> List[str]:
    campi = (
        "images", "photos", "imageUrls", "image", "pictureUrls",
        "listingPhotos", "photoUrls", "imageUrl", "primary_listing_photo", "photo",
    )
    foto = []
    for campo in campi:
        valore = annuncio.get(campo)
        for elemento in valore if isinstance(valore, list) else [valore]:
            if isinstance(elemento, dict):
                elemento = elemento.get("url") or elemento.get("src")
            if isinstance(elemento, str) and elemento.startswith(("http://", "https://")):
                foto.append(elemento)
    return list(dict.fromkeys(foto))[:8]


async def invia_annuncio(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    annuncio: Dict,
    sito: str,
    etichetta: str,
):
    caption = (
        f"{etichetta}\n\n"
        f"<b>{escape((titolo_di(annuncio) or 'Senza titolo')[:300])}</b>\n\n"
        f"💰 <b>{escape(prezzo_di(annuncio)[:100] or 'Non specificato')}</b>\n"
        f"📍 {escape(sito)}"
    )

    url = url_di(annuncio)
    parsed = urlparse(url)
    if parsed.scheme in ("http", "https") and parsed.netloc:
        caption += f"\n<a href='{escape(url, quote=True)}'>Apri annuncio</a>"

    foto = estrai_foto(annuncio)
    try:
        if foto:
            media = [
                InputMediaPhoto(
                    media=f,
                    caption=caption if i == 0 else None,
                    parse_mode=ParseMode.HTML if i == 0 else None,
                )
                for i, f in enumerate(foto)
            ]
            await context.bot.send_media_group(chat_id=chat_id, media=media)
        else:
            await context.bot.send_message(chat_id, caption, parse_mode=ParseMode.HTML)
    except Exception as e:
        logger.error("Errore invio annuncio Telegram: %s", e)
        # Se le foto danno problemi, invia almeno il testo
        try:
            await context.bot.send_message(chat_id, caption, parse_mode=ParseMode.HTML)
        except Exception as errore:
            logger.error("Errore invio testo Telegram: %s", errore)

    await asyncio.sleep(1.1)


# ============================================================
# COMANDI
# ============================================================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Ciao! Sono il tuo cercatore di abiti storici del Settecento veneziano.\n\n"
        "Uso l'intelligenza artificiale per generare più ricerche e trovare annunci su:\n\n"
        "• Subito.it\n• eBay\n• Vinted\n• Wallapop\n• Etsy\n• Facebook Marketplace\n\n"
        "Comandi:\n/cercaabito\n/cercaaccessorio\n\n"
        "Scegli un comando e poi scrivi cosa cerchi."
    )


ATTESA_ABITO, ATTESA_ACCESSORIO = range(2)


async def cerca_abito(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.args:  # testo scritto insieme al comando
        richiesta = " ".join(context.args)
        await esegui_ricerca(update, context, richiesta, genera_query, verifica_pertinenza)
        return ConversationHandler.END
    await update.message.reply_text("Che abito cerchi? (/annulla per uscire)")
    return ATTESA_ABITO


async def ricevi_abito(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await esegui_ricerca(update, context, update.message.text, genera_query, verifica_pertinenza)
    return ConversationHandler.END


async def cerca_accessorio(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.args:
        richiesta = " ".join(context.args)
        await esegui_ricerca(
            update, context, richiesta, genera_query_accessori, verifica_accessorio
        )
        return ConversationHandler.END
    await update.message.reply_text("Che accessorio cerchi? (/annulla per uscire)")
    return ATTESA_ACCESSORIO


async def ricevi_accessorio(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await esegui_ricerca(
        update, context, update.message.text, genera_query_accessori, verifica_accessorio
    )
    return ConversationHandler.END


async def annulla(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Ricerca annullata.")
    return ConversationHandler.END


async def esegui_ricerca(update, context, richiesta, genera, verifica):
    chat_id = update.effective_chat.id

    try:
        await update.message.reply_text(f"🧠 Sto elaborando la ricerca:\n\n{richiesta}")

        queries = await asyncio.to_thread(genera, richiesta)
        if not queries:
            await context.bot.send_message(chat_id, "Non sono riuscito a generare le query.")
            return

        elenco = "\n".join(f"• {escape(q)}" for q in queries)
        await context.bot.send_message(
            chat_id,
            f"🔎 <b>Query generate:</b>\n\n{elenco}\n\nAvvio le ricerche...",
            parse_mode=ParseMode.HTML,
        )

        trovati = await cerca_multipla(queries)
        if not trovati:
            await context.bot.send_message(chat_id, "Nessun risultato trovato.")
            return

        risultati = rimuovi_duplicati(trovati)
        duplicati = len(trovati) - len(risultati)
        stato = "attivo" if VERIFICA_IA else "disattivato"
        await context.bot.send_message(
            chat_id,
            f"📦 Annunci trovati: {len(risultati)}\n"
            f"🔄 Duplicati rimossi: {duplicati}\n"
            f"🤖 Filtro IA {stato}",
        )

        approvati = 0
        non_verificati = 0
        scartati = []

        for indice, (annuncio, sito) in enumerate(risultati, start=1):
            logger.info("Annuncio %d/%d - %s", indice, len(risultati), sito)

            if not VERIFICA_IA:
                await invia_annuncio(context, chat_id, annuncio, sito, ETICHETTA_NO_IA)
                continue

            esito = await asyncio.to_thread(verifica, annuncio, richiesta)
            if esito is True:
                approvati += 1
                await invia_annuncio(context, chat_id, annuncio, sito, ETICHETTA_OK)
            elif esito is None:
                non_verificati += 1
                await invia_annuncio(context, chat_id, annuncio, sito, ETICHETTA_ERRORE)
            else:
                scartati.append((annuncio, sito))

        # Gli scartati arrivano per ultimi
        if MOSTRA_SCARTATI and scartati:
            await context.bot.send_message(
                chat_id,
                f"⚠️ <b>ANNUNCI SCARTATI DALL'IA ({len(scartati)})</b>\n\n"
                f"Controlla se l'IA ne ha scartato qualcuno per errore:",
                parse_mode=ParseMode.HTML,
            )
            for annuncio, sito in scartati:
                await invia_annuncio(context, chat_id, annuncio, sito, ETICHETTA_SCARTATO)

        riepilogo = (
            f"✅ <b>RICERCA COMPLETATA</b>\n\n"
            f"🧠 Query generate: {len(queries)}\n"
            f"📦 Annunci iniziali: {len(trovati)}\n"
            f"🔄 Duplicati rimossi: {duplicati}\n"
            f"🔎 Annunci esaminati: {len(risultati)}"
        )
        if VERIFICA_IA:
            riepilogo += (
                f"\n✅ Approvati: {approvati}"
                f"\n❌ Scartati: {len(scartati)}"
                f"\n⚠️ Non verificati: {non_verificati}"
            )
        await context.bot.send_message(chat_id, riepilogo, parse_mode=ParseMode.HTML)

    except Exception:
        logger.exception("Errore generale durante la ricerca")
        await context.bot.send_message(
            chat_id,
            "Si è verificato un errore durante la ricerca. Controlla i log del programma.",
        )


# ============================================================
# AVVIO BOT
# ============================================================

def main():
    application = Application.builder().token(TELEGRAM_TOKEN).build()
    application.add_handler(CommandHandler("start", start))
    testo = filters.TEXT & ~filters.COMMAND
    application.add_handler(
        ConversationHandler(
            entry_points=[
                CommandHandler("cercaabito", cerca_abito),
                CommandHandler("cercaaccessorio", cerca_accessorio),
            ],
            states={
                ATTESA_ABITO: [MessageHandler(testo, ricevi_abito)],
                ATTESA_ACCESSORIO: [MessageHandler(testo, ricevi_accessorio)],
            },
            fallbacks=[CommandHandler("annulla", annulla)],
            allow_reentry=True,
        )
    )
    logger.info("Bot avviato. Premi Ctrl+C per fermarlo.")
    application.run_polling()


if __name__ == "__main__":
    main()
