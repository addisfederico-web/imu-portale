"""Lettura delle aliquote IMU dalle delibere in testo libero (anni prima del prospetto ministeriale del 2025,
IMIS/GIS del Trentino-Alto Adige).

Le delibere di quegli anni mescolano IMU, TASI e TARI (IUC), riportano limiti di legge, aliquote dello
Stato, riduzioni della base imponibile e aliquote degli anni precedenti. Il lettore:

1. riconosce le aliquote: numero seguito da %, ‰, "per mille", "per cento" (anche "1,80 (uno/otto) per
   mille"), oppure numero a fine riga in una tabella la cui intestazione indica l'unità ("Aliquote IMU ‰");
2. scarta quelle della TASI/TARI (l'ultimo tributo nominato prima del numero non è l'IMU), i limiti di
   legge, le quote dello Stato, le riduzioni ("ridotta del 25%", "base imponibile al 50%"), i valori fuori
   scala (oltre 1,2% / 12‰);
3. assegna la fattispecie dal testo che descrive il numero: quello che lo precede dall'ultimo numero o
   punto elenco, oppure, se lì non c'è descrizione, quello che lo segue ("0,86% per tutte le categorie...");
   le parti dopo "esclusi", "ad eccezione" non contano;
4. se il dispositivo (dopo l'ultimo "DELIBERA") contiene aliquote IMU usa solo quelle, altrimenti il testo
   intero (delibere che approvano "la proposta sopra riportata" o confermano le aliquote elencate in premessa).
"""

import re
from typing import Any, Dict, List

ALIQUOTA = re.compile(
    r"(?<![\d.,/])(\d{1,2}(?:[.,]\d{1,4})?)\s*(?:\([^)\d]{1,30}\)\s*)?(%|‰|per\s*mille|per\s*cento|x\s*mille)",
    flags=re.IGNORECASE,
)
# riga di tabella senza unità: "... Aree fabbricabili 9,60" (l'unità è nell'intestazione)
NUMERO_FINE_RIGA = re.compile(r"(?<![\d.,/€])(\d{1,2},\d{1,2})\s*$", flags=re.MULTILINE)
INTESTAZIONE_UNITA = re.compile(r"aliquot\w*[^\n]{0,60}?(‰|per\s*mille|%)", flags=re.IGNORECASE)

# ILIA: imposta locale immobiliare autonoma del Friuli Venezia Giulia (L.R. 17/2022), al posto dell'IMU dal 2023
TRIBUTO_IMU = re.compile(r"\bI\.?M\.?U\b|imposta\s+municipale|\bIMIS\b|\bIMI\b|\bGIS\b|\bILIA\b|"
                         r"imposta\s+locale\s+immobiliare", flags=re.IGNORECASE)
TRIBUTO_ALTRO = re.compile(r"\bTASI\b|servizi\s+indivisibili|\bTARI\b|\bTARES\b|tassa\s+(?:sui\s+)?rifiuti", flags=re.IGNORECASE)

LIMITE = re.compile(
    r"sino\s+a|fino\s+a|non\s+pu[oò]\s+(?:eccedere|superare)|non\s+superiore|massim[ao]|minim[ao]|range|"
    r"incrementabil|riducibil|aumentarl|eccedente\s+l.aliquota|parte\s+eccedente|raggiunger|diminuirl|ridurl|azzerarl|variazion|in\s+aumento|in\s+diminuzione|"
    r"aumentata|diminuita|elevata|ridotta\s+(?:sino|fino)|maggiorazione|limite|standard|"
    r"fissata\s+al|stabilit[ao]\s+(?:dalla|dal)\s+(?:legge|comma|art)|previst[ao]\s+(?:dalla|dal)\s+(?:legge|comma|art)",
    flags=re.IGNORECASE,
)
STATO_DOPO = re.compile(r"^[^\d]{0,30}(riservat|spettanza\s+statal|allo\s+stato|quota\s+statal|dello\s+stato)", flags=re.IGNORECASE)
RIDUZIONE = re.compile(
    r"(riduz\w*|ridott\w*|ridurre|abbattiment\w*|base\s+imponibile|abbattut\w*|imposta\s+dovuta|detrazion\w*|"
    r"percentual\w*|pari\s+al|nella\s+misura\s+del)\W*(?:\w+\W+){0,3}$",
    flags=re.IGNORECASE,
)
# "aliquota pari al 6 per mille", "aliquota nella misura del 8,60‰": "pari al" e "nella misura del" riferiti
# all'aliquota non sono una riduzione
ALIQUOTA_PARI = re.compile(r"aliquot\w*\W+(?:\w+\W+){0,3}(?:pari\s+a|nella\s+misura|in\s+misura|nella\s+percentuale)\w*\W+(?:\w+\W+){0,1}$",
                           flags=re.IGNORECASE)
# testo di legge citato: "è pari allo 0,5 per cento e il Comune ... può aumentarla di 0,1 punti"
LEGGE_DOPO = re.compile(r"^[^;]{0,140}?\b(?:pu[oò]|possono)\s+(?:solo\s+)?(?:aumentarl|ridurl|diminuirl|azzerarl|modificarl)|"
                        r"^[^;]{0,60}?con\s+possibilit|^\s*\(\s*art\.?\s*\d",
                        flags=re.IGNORECASE)
# intervalli di legge: "nella misura compresa tra zero e 1,06%", "tra 0,76% e 1,06%", "da 0,46 a 1,06%"
INTERVALLO = re.compile(r"compres[ao]\s+tra\s*(?:zero|[\d,.]+\s*(?:%|‰|per\s*(?:mille|cento))?)?\s*(?:e\s*)?$|"
                        r"\btra\s+(?:zero|[\d,.]+\s*(?:%|‰|per\s*(?:mille|cento))?)\s+e\s*$|"
                        r"\bda\s+[\d,.]+\s*(?:%|‰|per\s*(?:mille|cento))?\s+a\s*$", flags=re.IGNORECASE)
# "l'aliquota di base è pari allo 0,86 per cento", "gettito ... ad aliquota pari allo 0,76%": valori di legge
ALIQUOTA_DI_LEGGE = re.compile(r"di\s+base|aliquota\s+base|(?<!ali)quota\s+pari|gettito|riservat|allo\s+stato", flags=re.IGNORECASE)
RIDUZIONE_DOPO = re.compile(r"^\s*(?:\)|\.)?\s*(della\s+base|di\s+riduzione|dell.imposta|del\s+valore|di\s+sconto)", flags=re.IGNORECASE)

ESCLUSIONI = re.compile(r"\b(esclus\w*|ad\s+eccezione|eccett\w*|tranne|diversi\s+da|diverse\s+da|ad\s+esclusione|fatta\s+eccezione|"
                        r"non\s+(?:siano|sono|legat\w*|costituent\w*|adibit\w*|rientrant\w*))\b",
                        flags=re.IGNORECASE)

# in ordine: prima le fattispecie specifiche, l'aliquota ordinaria per ultima
CATEGORIE = [
    ("assimilazione_anziani_disabili", r"anzian\w*.{0,80}(?:ricover|istitut)|(?:ricover|istitut).{0,80}anzian|disabil\w*.{0,60}ricover"),
    ("comodato_gratuito", r"comodat\w*"),
    ("canone_concordato", r"canone\s+concordat\w*|locat\w*\s+a\s+canone|l\.?\s*431|legge\s+n?\.?\s*431"),
    ("fabbricati_costruiti_merce", r"costruit\w*\s+(?:e\s+destinat\w*\s+)?(?:dall.impresa\s+costruttrice\s+)?(?:alla\s+)?vendita|beni\s+merce|immobili\s+merce"),
    ("fabbricati_rurali_strumentali", r"rural\w*\s+(?:ad\s+uso\s+)?strumental\w*|strumental\w*\s+all.attivit\w*\s+agricol\w*|\bD\s*/\s*10\b"),
    ("abitazione_principale_lusso", r"abitazion\w*\s+principal\w*|\bA\s*/?\s*1\s*,?\s*A\s*/?\s*8\b"),
    ("terreni_agricoli", r"terren\w*"),
    ("aree_fabbricabili", r"aree\s+(?:fabbricabil\w*|edificabil\w*)|area\s+fabbricabile"),
    ("gruppo_d_stato", r"(?:gruppo|categori\w*|cat\.)\s*(?:catastal\w*\s*)?[\"“”']?D\b(?!\s*/\s*10)|\bD\s*/\s*[1-9]\b|fabbricat\w*\s+produttiv\w*|immobili\s+produttiv\w*|ad\s+uso\s+produttivo"),
    ("altri_fabbricati", r"ordinari\w*|di\s+base|aliquota\s+base|\baltr[ie]\b|restant\w*|tutt[ie]\s+(?:gli|le|i)\b|"
                         r"general\w*|residual\w*|non\s+rientrant\w*|non\s+inclus\w*|fabbricat\w*|unit\w*\s+immobiliar\w*|immobil\w*"),
]
CATEGORIE = [(c, re.compile(p, flags=re.IGNORECASE | re.DOTALL)) for c, p in CATEGORIE]
PUNTO_ELENCO = re.compile(r"(?:^|\n)\s*(?:[•\-–o©*▪]|\d{1,2}[.)]|[a-zA-Z][.)])\s", flags=re.MULTILINE)
LETTERE = re.compile(r"[A-Za-zÀ-ÿ]{3,}")


def _valore(numero: str) -> float | None:
    try:
        return round(float(numero.replace(".", ",").replace(",", ".")), 4)
    except ValueError:
        return None


def categoria(descrizione: str) -> str:
    testo = ESCLUSIONI.split(descrizione, maxsplit=1)[0]
    for cod, pattern in CATEGORIE:
        if pattern.search(testo):
            return cod
    return ""


def _tributo_precedente(testo: str, pos: int) -> str:
    """'imu' o 'altro' secondo l'ultimo tributo nominato prima della posizione (finestra di 2500 caratteri)."""
    finestra = testo[max(0, pos - 2500):pos]
    ultimo_imu = max((m.end() for m in TRIBUTO_IMU.finditer(finestra)), default=-1)
    ultimo_altro = max((m.end() for m in TRIBUTO_ALTRO.finditer(finestra)), default=-1)
    return "altro" if ultimo_altro > ultimo_imu else "imu"


def _candidati(testo: str) -> List[Dict[str, Any]]:
    trovati = []
    for m in ALIQUOTA.finditer(testo):
        unita = "percentuale" if m.group(2).strip() in ("%",) or "cento" in m.group(2).lower() else "per_mille"
        trovati.append((m.start(), m.end(), m.group(1), unita))
    # numeri a fine riga sotto un'intestazione con l'unità
    for m in NUMERO_FINE_RIGA.finditer(testo):
        if any(s <= m.start() < e for s, e, _, _ in trovati):
            continue
        intest = list(INTESTAZIONE_UNITA.finditer(testo, max(0, m.start() - 3000), m.start()))
        if not intest:
            continue
        u = intest[-1].group(1)
        trovati.append((m.start(), m.end(), m.group(1), "percentuale" if u == "%" else "per_mille"))
    trovati.sort()

    risultati = []
    fine_prec = 0
    for idx, (inizio, fine, numero, unita) in enumerate(trovati):
        prima_completa = testo[fine_prec:inizio]
        fine_prec = fine
        val = _valore(numero)
        if val is None or val > (1.2 if unita == "percentuale" else 12.0):
            continue
        # testo prima: dall'ultimo numero o dall'ultimo punto elenco
        elenchi = list(PUNTO_ELENCO.finditer(prima_completa))
        prima = prima_completa[elenchi[-1].start():] if elenchi else prima_completa
        prima = prima[-350:]
        prossimo = trovati[idx + 1][0] if idx + 1 < len(trovati) else len(testo)
        dopo = testo[fine:min(prossimo, fine + 300)]
        dopo_el = PUNTO_ELENCO.search(dopo)
        if dopo_el:
            dopo = dopo[:dopo_el.start()]
        if prima.rstrip().endswith(("-", "−", "–")) and not elenchi:
            continue
        if LIMITE.search(prima[-90:]) or STATO_DOPO.search(testo[fine:fine + 60]):
            continue
        if (RIDUZIONE.search(prima[-60:]) and not (ALIQUOTA_PARI.search(prima[-80:]) and not ALIQUOTA_DI_LEGGE.search(prima[-80:]))) or RIDUZIONE_DOPO.search(testo[fine:fine + 40]):
            continue
        if INTERVALLO.search(re.sub(r"\s+", " ", testo[max(0, inizio - 60):inizio])):
            continue
        if LEGGE_DOPO.search(testo[fine:fine + 160]):
            continue
        if _tributo_precedente(testo, inizio) != "imu":
            continue
        # descrizione: il testo prima se descrive qualcosa, altrimenti quello dopo
        desc_prima = re.sub(r"\s+", " ", prima).strip()
        desc_dopo = re.sub(r"\s+", " ", dopo).strip()
        # "aliquota dello 0,76 per cento per i fabbricati...": la descrizione segue il numero
        # "pertinenze: aliquota pari al 6 (sei) per mille; fabbricati rurali ...": se subito dopo il numero la
        # voce si chiude (";" o "."), la descrizione è quella prima, non la voce successiva
        chiusa_subito = bool(re.match(r"\s*[;.]", testo[fine:fine + 5]))
        descrive_dopo = not chiusa_subito and bool(re.search(r"(?:aliquot\w*|misura)\s+(?:dell?[oa'’]?|pari\s+al?l?[oa'’]?|nella\s+misura\s+del|del)\s*$",
                                       desc_prima, flags=re.IGNORECASE))
        cat = categoria(desc_prima[-250:]) if len(LETTERE.findall(desc_prima)) >= 2 and not descrive_dopo else ""
        descr = desc_prima[-200:]
        if not cat:
            cat = categoria(desc_dopo[:250])
            descr = desc_dopo[:200] if cat else descr
        if not cat and descrive_dopo and len(LETTERE.findall(desc_prima)) >= 2:
            # "1) aree fabbricabili: aliquota pari al 8,6 per mille;": dopo il numero non c'è descrizione,
            # vale quella prima di "aliquota"
            cat = categoria(desc_prima[-250:])
        if not cat:
            continue
        risultati.append({
            "pos": inizio,
            "categoria_codice": cat,
            "descrizione_riga": descr,
            "aliquota_valore": val,
            "aliquota_raw": numero,
            "unita_misura": unita,
            "modalita_estrazione": "testo_libero",
        })
    return risultati


_DISPOSITIVO = re.compile(r"\n\s*(?:D\s*E\s*L\s*I\s*B\s*E\s*R\s*A|DELIBERA|delibera)\s*(?::|\n)")


# PDF con il font codificato male: il testo estratto ha i caratteri spostati di 29 posizioni
# ("&RPXQH GL %HOOLQ]DJR" = "Comune di Bellinzago"). Si decodifica riga per riga quando la versione
# decodificata contiene più parole italiane comuni dell'originale.
_PAROLE_COMUNI = re.compile(r"\b(?:di|del|della|delle|dei|che|il|la|le|per|con|comune|consiglio|aliquot\w*|anno|imposta|mille|cento)\b",
                            flags=re.IGNORECASE)


def _decodifica_spostata(riga: str) -> str:
    return "".join(chr(ord(c) + 29) if 1 <= ord(c) <= 93 and c not in " \n\r\t" else c for c in riga)


def normalizza_testo(testo: str) -> str:
    # solo se nel documento il testo spostato prevale (parole comuni dopo la decodifica molto più numerose)
    if len(_PAROLE_COMUNI.findall(_decodifica_spostata(testo))) <= 3 * len(_PAROLE_COMUNI.findall(testo)) + 10:
        return testo
    righe = []
    for riga in testo.split("\n"):
        decodificata = _decodifica_spostata(riga)
        n_dec, n_orig = len(_PAROLE_COMUNI.findall(decodificata)), len(_PAROLE_COMUNI.findall(riga))
        # riga spostata: più parole comuni dopo la decodifica, o nessuna lettera minuscola leggibile prima
        if n_dec > n_orig or (n_dec == n_orig == 0 and not re.search(r"[a-z]{3}", riga)):
            riga = decodificata
        righe.append(riga)
    return "\n".join(righe)


# delibere TASI elencate dal MEF tra quelle IMU: l'oggetto parla di TASI e non di IMU
_OGGETTO = re.compile(r"oggetto\s*:?\s*(.{0,250})", flags=re.IGNORECASE | re.DOTALL)


def solo_tasi(testo: str) -> bool:
    m = _OGGETTO.search(testo[:6000])
    if not m:
        return False
    oggetto = m.group(1)
    return bool(re.search(r"\bTASI\b|servizi\s+indivisibili", oggetto, flags=re.IGNORECASE)) and not TRIBUTO_IMU.search(oggetto) \
        and not re.search(r"\bIUC\b|imposta\s+unica", oggetto, flags=re.IGNORECASE)


def aliquote_da_testo(testo: str) -> List[Dict[str, Any]]:
    testo = normalizza_testo(testo)
    if solo_tasi(testo):
        return []
    candidati = _candidati(testo)
    dispositivi = list(_DISPOSITIVO.finditer(testo))
    if dispositivi:
        inizio = dispositivi[-1].start()
        nel_dispositivo = [c for c in candidati if c["pos"] >= inizio]
        if nel_dispositivo:
            candidati = nel_dispositivo
    risultati, visti = [], set()
    for c in candidati:
        chiave = (c["categoria_codice"], c["aliquota_valore"], c["unita_misura"])
        if chiave in visti:
            continue
        visti.add(chiave)
        c = dict(c)
        c.pop("pos")
        risultati.append(c)
    return risultati
