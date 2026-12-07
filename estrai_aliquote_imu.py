import concurrent.futures
import csv
import datetime
import glob
import json
import os
import re
import signal
import time
from collections import defaultdict
from typing import Any, Dict, List
from urllib.parse import urlencode

VERSIONE_SCRIPT = "VERSIONE_TABELLA_PROSPETTO_V15"
ATTIS_DIR = "atti_imu_delibere"
MANIFEST_DIR = "manifest_imu"
EXPORT_DIR = "export_imu"
DEFAULT_FLUSH_OGNI_FILE = 250
DEFAULT_WORKERS = min(4, os.cpu_count() or 2)
MAX_PAGINE_OCR = 10
OCR_DPI = 150
# Tempo massimo per un PDF: un documento anomalo non deve bloccare il blocco intero
TEMPO_MASSIMO_PDF = 180
DOWNLOAD_LIB_URL = (
    "https://www1.finanze.gov.it/finanze2/dipartimentopolitichefiscali/"
    "fiscalitalocale/nuova_imu/download_lib.php"
)

# Valori di "metodo" prodotti da questa versione: se una riga di riepilogo ha un metodo diverso
# viene da una versione precedente dell'estrazione e il PDF, se presente su disco, viene rielaborato.
METODI_ATTUALI = {
    "tabella_prospetto",
    "testo_libero_pypdf",
    "testo_libero_pdfplumber",
    "testo_libero_ocr",
    "nessun_testo",
}

COLS_CAT = [
    "codice_catastale",
    "comune",
    "provincia",
    "regione",
    "anno",
    "numero_delibera",
    "data_delibera",
    "file_pdf",
    "url_delibera",
    "categoria_codice",
    "descrizione_riga",
    "aliquota_valore",
    "aliquota_raw",
    "unita_misura",
    "modalita_estrazione",
]

COLS_RIEP = [
    "codice_catastale",
    "comune",
    "provincia",
    "regione",
    "anno",
    "numero_delibera",
    "data_delibera",
    "file_pdf",
    "url_delibera",
    "stato_estrazione",
    "metodo",
    "aliquote_trovate",
]

CATEGORIE_CHIAVE = [
    ("abitazione_principale_lusso", r"abitazione\s+principale.*?(?:a/1|a/8|a/9|lusso|signorili|ville|castelli)"),
    ("assimilazione_anziani_disabili", r"assimilazione\s+all.?abitazione\s+principale.*?(?:anziani|disabili|741)"),
    ("pertinenze_abitazione_principale", r"pertinenze.*?(?:c/2|c/6|c/7|abitazione\s+principale)"),
    ("fabbricati_rurali_strumentali", r"(?:fabbricati\s+rurali\s+(?:ad\s+uso\s+)?strumental|rurali?\s+(?:ad\s+uso\s+)?strumental|d/10)"),
    ("fabbricati_costruiti_merce", r"(?:fabbricati\s+costruiti.*?vendita|beni\s+merce|immobili\s+merce)"),
    ("terreni_agricoli", r"terreni\s+agricoli"),
    ("aree_fabbricabili", r"aree\s+fabbricabili"),
    ("gruppo_d_stato", r"(?:gruppo\s+catastale\s+d|immobili.*?gruppo\s+d|categoria\s+d)"),
    ("altri_fabbricati", r"(?:altri\s+fabbricati|restanti\s+fabbricati|diversi\s+dall.?abitazione\s+principale|altri\s+immobili)"),
    ("canone_concordato", r"canone\s+concordato"),
    ("comodato_gratuito", r"comodato(?:\s+d.?uso)?\s+gratuito"),
]


def pulisci_testo_csv(valore: Any) -> str:
    if valore is None:
        return ""
    s = str(valore)
    s = s.replace('"', "").replace(";", "").replace("\r", " ").replace("\n", " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def pulisci_url_csv(valore: Any) -> str:
    if valore is None:
        return ""
    s = str(valore).replace('"', "").replace("\r", " ").replace("\n", " ").strip()
    return s


def risolvi_url_delibera(meta: Dict[str, Any], nome_file: str) -> str:
    url = (meta.get("url_documento") or "").strip()
    if url:
        return url
    if nome_file:
        return f"{DOWNLOAD_LIB_URL}?{urlencode({'nome': nome_file})}"
    return ""


def estrai_testo_pdf(pdf_path: str) -> tuple[str, str]:
    testo = ""
    try:
        import pypdf

        reader = pypdf.PdfReader(pdf_path)
        parti = [(page.extract_text() or "") for page in reader.pages]
        testo = "\n".join(parti).strip()
        if len(re.sub(r"\s+", "", testo)) >= 60:
            return testo, "testo_libero_pypdf"
    except Exception:
        pass

    try:
        import pdfplumber

        parti = []
        with pdfplumber.open(pdf_path) as pdf:
            for page in pdf.pages:
                parti.append(page.extract_text() or "")
        testo = "\n".join(parti).strip()
        if len(re.sub(r"\s+", "", testo)) >= 60:
            return testo, "testo_libero_pdfplumber"
    except Exception:
        pass

    try:
        import pytesseract
        from pdf2image import convert_from_path

        images = convert_from_path(
            pdf_path,
            dpi=OCR_DPI,
            first_page=1,
            last_page=MAX_PAGINE_OCR,
            thread_count=1,
        )
        ocr_parti = []
        for img in images:
            txt = pytesseract.image_to_string(img, lang="ita", config="--psm 6")
            if txt:
                ocr_parti.append(txt)
        testo_ocr = "\n".join(ocr_parti).strip()
        if testo_ocr:
            return testo_ocr, "testo_libero_ocr"
    except Exception:
        pass

    return testo, "nessun_testo"


def normalizza_aliquota(valore_str: str) -> float | None:
    if not valore_str:
        return None
    s = valore_str.replace("%", "").replace("‰", "").replace("per mille", "").strip().replace(" ", "")
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        val = float(s)
        if 0.0 <= val <= 100.0:
            return round(val, 4)
    except ValueError:
        return None
    return None


def _detect_categoria(testo_rif: str) -> str:
    for cod, pattern in CATEGORIE_CHIAVE:
        if re.search(pattern, testo_rif, flags=re.IGNORECASE):
            return cod
    return "altra_fattispecie"


# Fattispecie del prospetto ministeriale (2025 in poi): ogni riga logica della tabella inizia con una di queste.
FATTISPECIE_PROSPETTO = [
    ("abitazione_principale_lusso", r"Abitazione\s*principale"),
    ("assimilazione_anziani_disabili", r"Assimilazione"),
    ("fabbricati_rurali_strumentali", r"Fabbricati\s*rurali"),
    ("gruppo_d_stato", r"Fabbricati\s*appartenenti"),
    ("fabbricati_costruiti_merce", r"Fabbricati\s*costruiti"),
    ("terreni_agricoli", r"Terreni\s*agricoli"),
    ("aree_fabbricabili", r"Aree\s*fabbricabili"),
    ("altri_fabbricati", r"Altri\s*fabbricati"),
]

# Sottocategorie riconosciute nelle condizioni delle righe diversificate.
SOTTOCATEGORIE_CONDIZIONI = [
    ("canone_concordato", r"canone\s+concordato|art\.?\s*2,\s*comma\s*3,?\s*della\s*legge\s*n\.?\s*431"),
    ("comodato_gratuito", r"comodato(?:\s+d.?uso)?\s+gratuito"),
]

_RE_VALORE_PERCENTUALE = re.compile(r"^\d{1,2}(?:,\d{1,4})?%$")


def _normalizza_cella(cella: Any) -> str:
    testo = re.sub(r"\s+", " ", str(cella or "")).strip()
    # Alcuni PDF hanno il testo a lettere spaziate ("T e r r e n i a g r i c o l i").
    if re.fullmatch(r"(?:\S ){3,}\S", testo):
        testo = testo.replace(" ", "")
    return testo


def _valore_cella(cella: str) -> tuple[str, Any, str] | None:
    """Riconosce la cella del valore: (aliquota_raw, aliquota_valore, unita_misura)."""
    compatto = cella.replace(" ", "")
    if _RE_VALORE_PERCENTUALE.match(compatto):
        raw = compatto[:-1]
        return raw, normalizza_aliquota(raw), "percentuale"
    if compatto.upper() in ("SI", "NO"):
        return compatto.upper(), "", "flag_si_no"
    if re.match(r"esent[ie]", cella, flags=re.IGNORECASE):
        return "ESENTE", "", "esente"
    return None


def _categoria_fattispecie(testo: str) -> str:
    for cod, pattern in FATTISPECIE_PROSPETTO:
        if re.match(pattern, testo, flags=re.IGNORECASE):
            return cod
    return ""


def estrai_righe_tabella_prospetto(pdf_path: str) -> List[Dict[str, Any]] | None:
    """Legge la tabella del prospetto aliquote con pdfplumber.

    Le righe della tabella possono essere spezzate su più righe o su più pagine: una riga
    logica inizia con una fattispecie nota e prosegue finché non ne inizia un'altra.
    Restituisce None se il PDF non contiene la tabella del prospetto.
    """
    try:
        import pdfplumber

        righe_tabella: List[List[str]] = []
        with pdfplumber.open(pdf_path) as pdf:
            # Solo il prospetto ministeriale (dal 2025): le delibere in testo libero (anni
            # precedenti, IMIS/GIS del Trentino-Alto Adige) hanno tabelle di altro tipo.
            if not pdf.pages or "Prospetto aliquote IMU" not in (pdf.pages[0].extract_text() or ""):
                return None
            for page in pdf.pages:
                for tabella in page.extract_tables():
                    for riga in tabella:
                        celle = [_normalizza_cella(c) for c in riga]
                        if any(celle):
                            righe_tabella.append(celle)
    except Exception:
        return None

    logiche: List[Dict[str, Any]] = []
    corrente: Dict[str, Any] | None = None
    for celle in righe_tabella:
        piene = [c for c in celle if c]
        valore = _valore_cella(piene[-1]) if piene else None
        testi = piene[:-1] if valore else piene
        categoria = _categoria_fattispecie(celle[0]) if celle[0] else ""

        inizia_nuova = bool(categoria) or corrente is None or (valore is not None and corrente["valore"] is not None)
        if inizia_nuova:
            corrente = {"categoria": categoria, "fattispecie": [], "condizioni": [], "valore": None}
            logiche.append(corrente)
        if testi:
            if celle[0] and testi[0] == celle[0]:
                corrente["fattispecie"].append(testi[0])
                corrente["condizioni"].extend(testi[1:])
            else:
                corrente["condizioni"].extend(testi)
        if valore is not None and corrente["valore"] is None:
            corrente["valore"] = valore

    risultati: List[Dict[str, Any]] = []
    visti: set[tuple[str, str, str]] = set()
    for riga in logiche:
        if riga["valore"] is None:
            continue
        fattispecie = " ".join(riga["fattispecie"]).strip()
        condizioni = " ".join(riga["condizioni"]).strip()
        categoria = riga["categoria"] or _categoria_fattispecie(fattispecie) or "altra_fattispecie"
        if condizioni:
            for cod, pattern in SOTTOCATEGORIE_CONDIZIONI:
                if re.search(pattern, condizioni, flags=re.IGNORECASE):
                    categoria = cod
                    break
        descrizione = pulisci_testo_csv(f"{fattispecie} - {condizioni}" if condizioni else fattispecie)
        raw, val, unita = riga["valore"]
        chiave = (categoria, raw, descrizione)
        if chiave in visti:
            continue
        visti.add(chiave)
        risultati.append({
            "categoria_codice": categoria,
            "descrizione_riga": descrizione,
            "aliquota_valore": val if val is not None else "",
            "aliquota_raw": raw,
            "unita_misura": unita,
            "modalita_estrazione": "tabella_prospetto",
        })

    return risultati or None


# Testo libero (delibere non in formato prospetto, es. IMIS/GIS del Trentino-Alto Adige, e anni
# precedenti al 2025): un numero è un'aliquota solo se seguito dall'unità, così le date
# (es. "01.01.2026") non vengono lette come aliquote.
_RE_ALIQUOTA_CON_UNITA = re.compile(
    r"(?<![\d.,])(\d{1,2}(?:[.,]\d{1,4})?)\s*(%|‰|per\s*mille)",
    flags=re.IGNORECASE,
)


# Nel testo libero (delibere prima del 2025, IMIS/GIS) molti numeri non sono aliquote decise dal comune:
# limiti di legge ("può aumentarla sino al 10,6 per mille"), quote dello Stato, aliquote TASI,
# variazioni percentuali di altre tabelle. Si guarda il testo subito prima del numero.
_RE_LIMITE_DI_LEGGE = re.compile(
    r"sino\s+a|fino\s+a|non\s+pu[oò]\s+eccedere|non\s+superiore|massim[ao]|minim[ao]|"
    r"riservat[ao]\s+allo\s+stato|spettanza\s+statale|quota\s+statale|allo\s+stato|"
    r"incrementabil|riducibil|aumentarl|diminuirl|ridurl|azzera|variazion|comma\s+\d|"
    r"aliquota\s+di\s+base|aliquota\s+base",
    flags=re.IGNORECASE,
)
_RE_TASI = re.compile(r"\btasi\b|servizi\s+indivisibili|tributo\s+per\s+i\s+servizi", flags=re.IGNORECASE)


_RE_QUOTA_STATO_DOPO = re.compile(r"^[^\d]{0,25}(riservat|spettanza\s+statal|allo\s+stato|quota\s+statal)", flags=re.IGNORECASE)


def aliquota_testo_scartata(prima: str, dopo: str, contesto: str, val: float, unita: str) -> bool:
    """True se il numero non è un'aliquota IMU decisa dal comune.

    `prima` è il testo che lo precede sulla stessa riga (dal numero precedente), `dopo` quello che segue.
    """
    if prima.rstrip().endswith(("-", "−", "–")):
        return True  # variazioni negative di altre tabelle
    if _RE_LIMITE_DI_LEGGE.search(prima[-70:]) or _RE_QUOTA_STATO_DOPO.search(dopo) or _RE_TASI.search(contesto):
        return True
    # scala IMU: al massimo 1,2% (12 per mille), maggiorazioni comprese
    return val > (1.2 if unita == "percentuale" else 12.0)


def estrai_aliquote_generiche(testo: str) -> List[Dict[str, Any]]:
    risultati: List[Dict[str, Any]] = []
    visti: set[tuple[str, float, str]] = set()
    righe = [re.sub(r"\s+", " ", r).strip() for r in testo.splitlines() if r.strip()]

    for i, riga in enumerate(righe):
        if not _RE_ALIQUOTA_CON_UNITA.search(riga):
            continue

        precedente = righe[i - 1] if i > 0 else ""
        contesto = riga if len(riga) >= 60 or not precedente else f"{precedente} {riga}"
        desc_pulita = pulisci_testo_csv(contesto[:220])

        fine_precedente = 0
        for m in list(_RE_ALIQUOTA_CON_UNITA.finditer(riga))[:3]:
            numero, unita_raw = m.group(1), m.group(2)
            prima = riga[fine_precedente:m.start()]
            dopo = riga[m.end():m.end() + 40]
            fine_precedente = m.end()
            val = normalizza_aliquota(numero)
            if val is None:
                continue
            unita = "percentuale" if unita_raw == "%" else "per_mille"
            if aliquota_testo_scartata(prima, dopo, contesto, val, unita):
                continue
            # la categoria è quella scritta davanti al numero; se lì non c'è, quella della riga
            cat_codice = _detect_categoria(prima)
            if cat_codice == "altra_fattispecie":
                cat_codice = _detect_categoria(contesto)
            chiave = (cat_codice, val, desc_pulita[:120])
            if chiave in visti:
                continue
            visti.add(chiave)
            risultati.append({
                "categoria_codice": cat_codice,
                "descrizione_riga": desc_pulita,
                "aliquota_valore": val,
                "aliquota_raw": pulisci_testo_csv(numero),
                "unita_misura": unita,
                "modalita_estrazione": "testo_libero",
            })

    return risultati


def carica_metadata_manifest(anni: List[str]) -> Dict[str, Dict[str, Any]]:
    files: Dict[str, Dict[str, Any]] = {}
    for anno in anni:
        path = os.path.join(MANIFEST_DIR, f"{anno}.json")
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                files.update(json.load(f).get("files", {}))
    return files


def pota_manifest(anni: List[str], elaborati: set[tuple[str, str]]) -> None:
    """Toglie dal manifest le schede dei PDF già presenti nei CSV.

    Le schede servono solo finché il PDF non è stato elaborato (i suoi dati sono poi nel
    riepilogo): così il manifest non cresce con lo storico. Tocca solo gli anni del run.
    """
    for anno in anni:
        path = os.path.join(MANIFEST_DIR, f"{anno}.json")
        if not os.path.exists(path):
            continue
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        files = data.get("files", {})
        restanti = {
            file_id: rec
            for file_id, rec in files.items()
            if (str(rec.get("anno", "")), pulisci_testo_csv(file_id.rsplit("/", 1)[-1])) not in elaborati
        }
        if len(restanti) == len(files):
            continue
        data["files"] = restanti
        tmp_path = f"{path}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.replace(tmp_path, path)
        print(f"Manifest {anno}: rimosse {len(files) - len(restanti)} schede di PDF già elaborati", flush=True)


def carica_cache_csv_esistenti(anni: List[str]) -> tuple[Dict[tuple[str, str], Dict[str, Any]], Dict[tuple[str, str], List[Dict[str, Any]]]]:
    riep_cache: Dict[tuple[str, str], Dict[str, Any]] = {}
    cat_cache: Dict[tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)

    for riep_path in (p for a in anni for p in glob.glob(os.path.join(EXPORT_DIR, a, f"riepilogo_imu_comuni_{a}.csv"))):
        try:
            with open(riep_path, "r", encoding="utf-8") as f:
                for row in csv.DictReader(f, delimiter=";"):
                    if row.get("file_pdf") and row.get("anno"):
                        riep_cache[(row["anno"], row["file_pdf"])] = row
        except Exception:
            pass

    for cat_path in (p for a in anni for p in glob.glob(os.path.join(EXPORT_DIR, a, f"aliquote_imu_categorie_{a}.csv"))):
        try:
            with open(cat_path, "r", encoding="utf-8") as f:
                for row in csv.DictReader(f, delimiter=";"):
                    if row.get("file_pdf") and row.get("anno"):
                        cat_cache[(row["anno"], row["file_pdf"])].append(row)
        except Exception:
            pass

    return riep_cache, cat_cache


def interpreta_percorso_pdf(pdf_path: str, anno_fallback: str) -> tuple[str, str, str, str, str, str]:
    norm_path = os.path.normpath(pdf_path)
    parti = norm_path.split(os.sep)
    nome_file = parti[-1] if parti else ""

    anno_trovato = ""
    idx_anno = -1
    for i in range(len(parti) - 2, -1, -1):
        if re.fullmatch(r"20\d{2}", parti[i]):
            anno_trovato = parti[i]
            idx_anno = i
            break

    anno = anno_trovato or anno_fallback
    if idx_anno >= 2:
        comune_cc = parti[idx_anno - 1]
        regione_cartella = parti[idx_anno - 2]
        file_id = "/".join(parti[idx_anno - 2 :]) if idx_anno >= 2 else nome_file
    else:
        comune_cc = parti[-2] if len(parti) >= 2 else ""
        regione_cartella = parti[-3] if len(parti) >= 3 else ""
        file_id = "/".join(parti[1:]) if len(parti) > 1 else nome_file

    cc = comune_cc.split("_")[-1] if "_" in comune_cc else ""
    comune = comune_cc.rsplit("_", 1)[0].replace("_", " ") if "_" in comune_cc else comune_cc
    regione = regione_cartella.replace("_", " ")
    return nome_file, anno, regione, comune, cc, file_id


def leggi_intero_env(nome_var: str, predefinito: int | None) -> int | None:
    raw = (os.environ.get(nome_var) or "").strip()
    if not raw:
        return predefinito
    try:
        val = int(raw)
        return val if val > 0 else predefinito
    except ValueError:
        return predefinito


class TempoScaduto(Exception):
    pass


def _tempo_scaduto(*_):
    raise TempoScaduto()


def elabora_singolo_pdf(
    task: tuple[str, Dict[str, Any], str],
) -> tuple[str, Dict[str, Any], List[Dict[str, Any]]] | None:
    """Elabora un PDF entro TEMPO_MASSIMO_PDF secondi; oltre, lo registra come "tempo_scaduto"."""
    signal.signal(signal.SIGALRM, _tempo_scaduto)
    signal.alarm(TEMPO_MASSIMO_PDF)
    try:
        return _elabora_singolo_pdf(task)
    except TempoScaduto:
        pdf_path, meta, anno_env = task
        nome_file, anno, regione, comune, cc, _ = interpreta_percorso_pdf(pdf_path, anno_env)
        print(f"Tempo scaduto ({TEMPO_MASSIMO_PDF}s): {nome_file}", flush=True)
        return str(meta.get("anno") or anno), {
            "codice_catastale": pulisci_testo_csv(meta.get("codice_catastale") or cc),
            "comune": pulisci_testo_csv(meta.get("comune") or comune),
            "provincia": pulisci_testo_csv(meta.get("provincia", "")),
            "regione": pulisci_testo_csv(meta.get("regione") or regione),
            "anno": pulisci_testo_csv(meta.get("anno") or anno),
            "numero_delibera": pulisci_testo_csv(meta.get("numero_delibera", "")),
            "data_delibera": pulisci_testo_csv(meta.get("data_delibera", "")),
            "file_pdf": pulisci_testo_csv(nome_file),
            "url_delibera": pulisci_url_csv(risolvi_url_delibera(meta, nome_file)),
            "stato_estrazione": "tempo_scaduto",
            "metodo": "tempo_scaduto",
            "aliquote_trovate": 0,
        }, []
    finally:
        signal.alarm(0)


def _elabora_singolo_pdf(
    task: tuple[str, Dict[str, Any], str],
) -> tuple[str, Dict[str, Any], List[Dict[str, Any]]] | None:
    pdf_path, meta, anno_env = task
    # Oltre la scadenza il PDF non viene elaborato: non finisce nei CSV e lo scraper lo riprende al run successivo.
    scadenza = float(os.environ.get("SCADENZA_ESTRAZIONE_EPOCH") or 0)
    if scadenza and time.time() > scadenza:
        return None
    nome_file, anno, regione, comune, cc, _ = interpreta_percorso_pdf(pdf_path, anno_env)
    if meta:
        cc = meta.get("codice_catastale") or cc
        comune = meta.get("comune") or comune
        regione = meta.get("regione") or regione
        anno = str(meta.get("anno") or anno)

    url_delibera = pulisci_url_csv(risolvi_url_delibera(meta, nome_file))

    estratte = estrai_righe_tabella_prospetto(pdf_path)
    if estratte:
        metodo_testo = "tabella_prospetto"
    else:
        testo, metodo_testo = estrai_testo_pdf(pdf_path)
        if not testo.strip():
            riep_row = {
                "codice_catastale": pulisci_testo_csv(cc),
                "comune": pulisci_testo_csv(comune),
                "provincia": pulisci_testo_csv(meta.get("provincia", "")),
                "regione": pulisci_testo_csv(regione),
                "anno": pulisci_testo_csv(anno),
                "numero_delibera": pulisci_testo_csv(meta.get("numero_delibera", "")),
                "data_delibera": pulisci_testo_csv(meta.get("data_delibera", "")),
                "file_pdf": pulisci_testo_csv(nome_file),
                "url_delibera": url_delibera,
                "stato_estrazione": "nessun_testo_estratto",
                "metodo": pulisci_testo_csv(metodo_testo),
                "aliquote_trovate": 0,
            }
            return anno, riep_row, []
        estratte = estrai_aliquote_generiche(testo)

    stato = "ok" if estratte else "nessuna_aliquota_riconosciuta"
    riep_row = {
        "codice_catastale": pulisci_testo_csv(cc),
        "comune": pulisci_testo_csv(comune),
        "provincia": pulisci_testo_csv(meta.get("provincia", "")),
        "regione": pulisci_testo_csv(regione),
        "anno": pulisci_testo_csv(anno),
        "numero_delibera": pulisci_testo_csv(meta.get("numero_delibera", "")),
        "data_delibera": pulisci_testo_csv(meta.get("data_delibera", "")),
        "file_pdf": pulisci_testo_csv(nome_file),
        "url_delibera": url_delibera,
        "stato_estrazione": stato,
        "metodo": pulisci_testo_csv(metodo_testo),
        "aliquote_trovate": len(estratte),
    }

    cat_rows = []
    for item in estratte:
        cat_rows.append({
            "codice_catastale": pulisci_testo_csv(cc),
            "comune": pulisci_testo_csv(comune),
            "provincia": pulisci_testo_csv(meta.get("provincia", "")),
            "regione": pulisci_testo_csv(regione),
            "anno": pulisci_testo_csv(anno),
            "numero_delibera": pulisci_testo_csv(meta.get("numero_delibera", "")),
            "data_delibera": pulisci_testo_csv(meta.get("data_delibera", "")),
            "file_pdf": pulisci_testo_csv(nome_file),
            "url_delibera": url_delibera,
            "categoria_codice": pulisci_testo_csv(item["categoria_codice"]),
            "descrizione_riga": pulisci_testo_csv(item["descrizione_riga"]),
            "aliquota_valore": item["aliquota_valore"],
            "aliquota_raw": pulisci_testo_csv(item["aliquota_raw"]),
            "unita_misura": pulisci_testo_csv(item["unita_misura"]),
            "modalita_estrazione": pulisci_testo_csv(item["modalita_estrazione"]),
        })

    return anno, riep_row, cat_rows


def salva_csv_per_anno(
    categorie_per_anno: Dict[str, List[Dict[str, Any]]],
    riepilogo_per_anno: Dict[str, List[Dict[str, Any]]],
    etichetta_flush: str,
) -> None:
    tutti_anni = sorted(set(categorie_per_anno.keys()) | set(riepilogo_per_anno.keys()))
    for anno in tutti_anni:
        anno_dir = os.path.join(EXPORT_DIR, str(anno))
        os.makedirs(anno_dir, exist_ok=True)

        cat_path = os.path.join(anno_dir, f"aliquote_imu_categorie_{anno}.csv")
        with open(cat_path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(
                f,
                fieldnames=COLS_CAT,
                delimiter=";",
                quotechar='"',
                quoting=csv.QUOTE_MINIMAL,
                doublequote=True,
            )
            w.writeheader()
            w.writerows(categorie_per_anno.get(anno, []))

        riep_path = os.path.join(anno_dir, f"riepilogo_imu_comuni_{anno}.csv")
        with open(riep_path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(
                f,
                fieldnames=COLS_RIEP,
                delimiter=";",
                quotechar='"',
                quoting=csv.QUOTE_MINIMAL,
                doublequote=True,
            )
            w.writeheader()
            w.writerows(riepilogo_per_anno.get(anno, []))

        print(
            f"[{etichetta_flush}][{anno}] {cat_path} ({len(categorie_per_anno.get(anno, []))} righe) | "
            f"{riep_path} ({len(riepilogo_per_anno.get(anno, []))} atti)",
            flush=True,
        )


def main():
    print(f"Avvio {VERSIONE_SCRIPT}", flush=True)
    os.makedirs(EXPORT_DIR, exist_ok=True)
    anni_env = [a for a in re.split(r"[\s,;]+", (os.environ.get("ANNO_CORRENTE") or os.environ.get("ANNI_IMU") or "").strip()) if a]
    anno_env = anni_env[0] if anni_env else str(datetime.date.today().year)
    anni_manifest = anni_env or [anno_env]
    manifest_files = carica_metadata_manifest(anni_manifest)
    riep_cache, cat_cache = carica_cache_csv_esistenti(anni_manifest)
    max_atti = leggi_intero_env("MAX_ATTIVITA_PER_RUN", None)
    flush_ogni = leggi_intero_env("FLUSH_OGNI_FILE", DEFAULT_FLUSH_OGNI_FILE) or DEFAULT_FLUSH_OGNI_FILE
    num_workers = leggi_intero_env("EXTRACT_WORKERS", DEFAULT_WORKERS) or DEFAULT_WORKERS

    pdf_paths = sorted(glob.glob(os.path.join(ATTIS_DIR, "**", "*.pdf"), recursive=True))
    if max_atti is not None:
        pdf_paths = pdf_paths[:max_atti]

    # I PDF non restano nella repo: i CSV esistenti sono la base e vengono elaborati solo
    # i PDF presenti su disco (quelli appena scaricati, o con estrazione di versione precedente).
    risultati: Dict[tuple[str, str], tuple[Dict[str, Any], List[Dict[str, Any]]]] = {
        chiave: (riga, cat_cache.get(chiave, [])) for chiave, riga in riep_cache.items()
    }
    da_elaborare: List[tuple[str, Dict[str, Any], str]] = []

    for pdf_path in pdf_paths:
        nome_file, anno, _, _, _, file_id = interpreta_percorso_pdf(pdf_path, anno_env)
        meta = manifest_files.get(file_id, {})
        anno_eff = str(meta.get("anno") or anno)
        esistente = risultati.get((anno_eff, pulisci_testo_csv(nome_file)))
        if esistente is None or esistente[0].get("metodo") not in METODI_ATTUALI:
            da_elaborare.append((pdf_path, meta, anno_env))

    print(
        f"Atti già nei CSV: {len(risultati)} | PDF su disco: {len(pdf_paths)} | "
        f"Nuovi da estrarre: {len(da_elaborare)} (worker paralleli: {num_workers})",
        flush=True,
    )

    def raggruppa_per_anno() -> tuple[Dict[str, List[Dict[str, Any]]], Dict[str, List[Dict[str, Any]]]]:
        categorie: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        riepilogo: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for (anno_r, _), (riga, cat_rows) in sorted(
            risultati.items(), key=lambda kv: (kv[0][0], kv[1][0].get("codice_catastale", ""), kv[0][1])
        ):
            riepilogo[anno_r].append(riga)
            categorie[anno_r].extend(cat_rows)
        return categorie, riepilogo

    if not da_elaborare:
        salva_csv_per_anno(*raggruppa_per_anno(), "finale")
        pota_manifest(anni_manifest, set(risultati))
        return

    with concurrent.futures.ProcessPoolExecutor(max_workers=num_workers) as executor:
        for idx, esito in enumerate(
            executor.map(elabora_singolo_pdf, da_elaborare, chunksize=1),
            start=1,
        ):
            if esito is None:
                continue
            anno, riep_row, cat_rows = esito
            risultati[(anno, riep_row["file_pdf"])] = (riep_row, cat_rows)

            if idx % flush_ogni == 0:
                salva_csv_per_anno(*raggruppa_per_anno(), f"flush_{idx}")

    salva_csv_per_anno(*raggruppa_per_anno(), "finale")
    pota_manifest(anni_manifest, set(risultati))


if __name__ == "__main__":
    main()
