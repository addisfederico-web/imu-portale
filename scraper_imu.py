import concurrent.futures
import csv
import datetime
import glob
import hashlib
import io
import json
import os
import re
import threading
import time
from urllib.parse import unquote, urlencode, urljoin
from bs4 import BeautifulSoup
import requests
from requests.adapters import HTTPAdapter

HOST = "https://www1.finanze.gov.it"
BASE_PATH = "/finanze2/dipartimentopolitichefiscali/fiscalitalocale/nuova_imu/"
BASE_DIR_URL = HOST + BASE_PATH
CSV_ENDPOINT = BASE_DIR_URL + "dati/download_csv_IMU.php"
DOWNLOAD_LIB_URL = BASE_DIR_URL + "download_lib.php"
RISULTATO_URL = BASE_DIR_URL + "risultato.htm"

OUTPUT_DELIBERE_DIR = "atti_imu_delibere"
INDICI_DIR = "indici_csv"
EXPORT_DIR = "export_imu"
MANIFEST_DIR = "manifest_imu"
SAVE_EVERY_N_PDFS = 50
DEFAULT_WORKERS = 6

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept-Language": "it-IT,it;q=0.9,en;q=0.8",
    "Referer": BASE_DIR_URL + "sceltaregione.htm",
}

MAPPA_PAGINA_REGIONE = {
    "abruzzo": "abruzzo.htm",
    "basilicata": "basilicata.htm",
    "calabria": "calabria.htm",
    "campania": "campania.htm",
    "emilia romagna": "emiliaromagna.htm",
    "emilia-romagna": "emiliaromagna.htm",
    "friuli venezia giulia": "friuli.htm",
    "friuli-venezia giulia": "friuli.htm",
    "lazio": "lazio.htm",
    "liguria": "liguria.htm",
    "lombardia": "lombardia.htm",
    "marche": "marche.htm",
    "molise": "molise.htm",
    "piemonte": "piemonte.htm",
    "puglia": "puglia.htm",
    "sardegna": "sardegna.htm",
    "sicilia": "sicilia.htm",
    "toscana": "toscana.htm",
    "trentino alto adige": "trentino.htm",
    "trentino-alto adige": "trentino.htm",
    "umbria": "umbria.htm",
    "valle d'aosta": "valledaosta.htm",
    "valle daosta": "valledaosta.htm",
    "veneto": "veneto.htm",
}

_THREAD_LOCAL = threading.local()
_LOCK = threading.Lock()
_SCADENZA: float = 0.0  # epoch oltre il quale non si avviano nuovi download (0 = nessun limite)


def get_session() -> requests.Session:
    sess = getattr(_THREAD_LOCAL, "session", None)
    if sess is None:
        sess = requests.Session()
        adapter = HTTPAdapter(pool_connections=16, pool_maxsize=16, max_retries=1)
        sess.mount("https://", adapter)
        sess.mount("http://", adapter)
        sess.headers.update(HEADERS)
        _THREAD_LOCAL.session = sess
    return sess


def clean_name(text: str) -> str:
    text = re.sub(r'[\\/*?:"<>|]', "_", (text or "").strip())
    return re.sub(r"\s+", "_", text)


def _get_ci(row: dict, *candidates: str) -> str:
    lowered = {(k or "").strip().upper(): (v or "").strip() for k, v in row.items()}
    for cand in candidates:
        val = lowered.get(cand.upper(), "")
        if val:
            return val
    for k, v in lowered.items():
        if v and any(cand.upper() in k for cand in candidates):
            return v
    return ""


def estrai_nomi_pdf(row: dict) -> list[str]:
    nomi = []
    for col_name, val in row.items():
        if col_name and any(k in col_name.upper() for k in ("FILE", "PDF", "ATTO", "DOC", "LINK", "URL")) and val:
            for part in re.split(r"[,;\s]+", val):
                fn = part.strip().strip('"').strip("'")
                if fn.lower().endswith(".pdf") or fn.startswith("http"):
                    if fn not in nomi:
                        nomi.append(fn)
    return nomi


def _manifest_anno(anno: str) -> str:
    return os.path.join(MANIFEST_DIR, f"{anno}.json")


def load_manifest(anni: list[str]) -> dict:
    """Un file per anno: i run dei diversi anni girano in parallelo senza toccare gli stessi file."""
    data = {"files": {}, "csv_hashes": {}, "regolamenti_links": {}}
    for anno in anni:
        if os.path.exists(_manifest_anno(anno)):
            with open(_manifest_anno(anno), "r", encoding="utf-8") as f:
                parte = json.load(f)
            for sezione in data:
                data[sezione].update(parte.get(sezione, {}))
    return data


def _anno_voce(sezione: str, chiave: str, valore) -> str:
    if sezione == "csv_hashes":
        return chiave.split("_")[0]
    return str(valore.get("anno", ""))


def save_manifest(manifest: dict):
    per_anno: dict[str, dict] = {}
    for sezione in ("files", "csv_hashes", "regolamenti_links"):
        for chiave, valore in manifest.get(sezione, {}).items():
            parte = per_anno.setdefault(_anno_voce(sezione, chiave, valore),
                                        {"files": {}, "csv_hashes": {}, "regolamenti_links": {}})
            parte[sezione][chiave] = valore
    with _LOCK:
        os.makedirs(MANIFEST_DIR, exist_ok=True)
        for anno, parte in per_anno.items():
            tmp_path = f"{_manifest_anno(anno)}.tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(parte, f, indent=2, ensure_ascii=False)
            os.replace(tmp_path, _manifest_anno(anno))


_CACHE_LINK_COMUNE: dict[tuple[str, str, str], dict[str, str]] = {}


def link_documenti_comune(anno: str, regione: str, pr: str, cc: str, tipo_cod: str) -> dict[str, str]:
    """Una sola POST a risultato.htm per (anno, tipo, comune): restituisce {nome_file: url_con_key}."""
    chiave = (anno, tipo_cod, cc)
    with _LOCK:
        if chiave in _CACHE_LINK_COMUNE:
            return _CACHE_LINK_COMUNE[chiave]

    pagina_htm = MAPPA_PAGINA_REGIONE.get((regione or "").lower().strip(), "sceltaregione.htm")
    payload = {
        "anno": anno,
        "lista": "1",
        "r": "1",
        "pagina": pagina_htm,
        "cm": "",
        "pr": pr,
        "cc": cc,
        "tipo": tipo_cod,
        "DOWNLOAD": "Procedi",
    }
    links: dict[str, str] = {}
    try:
        r = get_session().post(RISULTATO_URL, data=payload, timeout=25)
        r.raise_for_status()
        r.encoding = "latin-1"
        soup = BeautifulSoup(r.text, "html.parser")
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if "download_lib.php" not in href:
                continue
            m = re.search(r"[?&]nome=([^&]+)", href)
            if m:
                links[unquote(m.group(1)).strip()] = urljoin(RISULTATO_URL, href)
    except Exception:
        return {}

    with _LOCK:
        _CACHE_LINK_COMUNE[chiave] = links
    return links


def atti_gia_estratti() -> set[tuple[str, str]]:
    """(anno, nome_file) delle delibere già presenti nei CSV di riepilogo.

    I PDF non restano nella repo: una delibera è da scaricare finché le sue aliquote non sono
    nei CSV (così un PDF scaricato ma non elaborato, ad esempio per un run interrotto, viene ripreso)
    o finché è stata letta con una versione precedente del lettore.
    """
    from estrai_aliquote_imu import METODI_ATTUALI

    visti: set[tuple[str, str]] = set()
    for path in glob.glob(os.path.join(EXPORT_DIR, "*", "riepilogo_imu_comuni_*.csv")):
        with open(path, "r", encoding="utf-8") as f:
            for row in csv.DictReader(f, delimiter=";"):
                # lette con un lettore precedente: si riscaricano per rileggerle
                if row.get("anno") and row.get("file_pdf") and row.get("metodo") in METODI_ATTUALI:
                    visti.add((row["anno"], row["file_pdf"]))
    return visti


def recupera_url_con_key(
    anno: str, regione: str, pr: str, cc: str, nome_file: str, tipo_cod: str = "D"
) -> str:
    links = link_documenti_comune(anno, regione, pr, cc, tipo_cod)
    if nome_file in links:
        return links[nome_file]
    nome_l = nome_file.lower()
    for nome, url in links.items():
        if nome.lower() == nome_l:
            return url
    return ""


def scarica_pdf_delibera_e_url(
    anno: str, regione: str, pr: str, cc: str, nome_file: str
) -> tuple[bytes, str]:
    # Il link diretto senza key non restituisce il PDF (tutti i 7408 PDF già scaricati
    # sono arrivati dal link con key): si usa prima il link con key, il diretto resta di riserva.
    session = get_session()
    url_con_key = recupera_url_con_key(anno, regione, pr, cc, nome_file, tipo_cod="D")
    if url_con_key:
        r = session.get(url_con_key, timeout=30)
        r.raise_for_status()
        if r.content.lstrip()[:4] == b"%PDF":
            return r.content, url_con_key

    url_diretto = f"{DOWNLOAD_LIB_URL}?{urlencode({'nome': nome_file})}"
    try:
        r = session.get(url_diretto, timeout=30)
        if r.status_code == 200 and r.content.lstrip()[:4] == b"%PDF":
            return r.content, url_diretto
    except Exception:
        pass
    return b"", url_diretto


def salva_csv_regolamenti_anno(anno: str, items: list[dict]):
    anno_dir = os.path.join(EXPORT_DIR, str(anno))
    os.makedirs(anno_dir, exist_ok=True)
    csv_path = os.path.join(anno_dir, f"link_regolamenti_imu_{anno}.csv")
    fieldnames = [
        "codice_catastale",
        "comune",
        "provincia",
        "regione",
        "anno",
        "numero_atto",
        "data_atto",
        "data_pubblicazione",
        "nome_file_principale",
        "url_regolamento",
        "url_variante_am",
        "ha_variante_am",
        "note",
    ]
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, delimiter=";")
        writer.writeheader()
        for item in sorted(
            items,
            key=lambda x: (x.get("codice_catastale", ""), x.get("nome_file_principale", "")),
        ):
            writer.writerow({k: item.get(k, "") for k in fieldnames})


def risolvi_anni_target() -> list[str]:
    raw_env = (os.environ.get("ANNI_IMU") or os.environ.get("ANNO_CORRENTE") or "").strip()
    if raw_env:
        anni_filtrati = [a.strip() for a in re.split(r"[\s,;]+", raw_env) if a.strip()]
        if anni_filtrati:
            return anni_filtrati

    anno_corrente = datetime.date.today().year
    return [str(y) for y in range(anno_corrente + 1, 2013, -1)]


def leggi_intero_env(nome_var: str, predefinito: int) -> int:
    raw = (os.environ.get(nome_var) or "").strip()
    if not raw:
        return predefinito
    try:
        val = int(raw)
        return val if val > 0 else predefinito
    except ValueError:
        return predefinito


def _processa_task_delibera(task: dict) -> dict | None:
    anno = task["anno"]
    regione = task["regione"]
    pr = task["pr"]
    cc = task["cc"]
    nome_file = task["nome_file"]
    rel_path = task["rel_path"]

    if _SCADENZA and time.time() > _SCADENZA:
        return None

    try:
        contenuto, url_doc = scarica_pdf_delibera_e_url(anno, regione, pr, cc, nome_file)
    except Exception as e:
        print(f"    Errore download {nome_file}: {e}", flush=True)
        return None

    if not contenuto:
        return None

    os.makedirs(os.path.dirname(rel_path), exist_ok=True)
    with open(rel_path, "wb") as f:
        f.write(contenuto)

    return {
        "file_id": task["file_id"],
        "record": {
            "tipo": "delibere",
            "regione": regione,
            "provincia": pr,
            "comune": task["comune"],
            "codice_catastale": cc,
            "numero_delibera": task["numero_delibera"],
            "data_delibera": task["data_delibera"],
            "data_pubblicazione": task["data_pubblicazione"],
            "note": task["note"],
            "anno": anno,
            "url_documento": url_doc,
            "sha256": hashlib.sha256(contenuto).hexdigest(),
            "bytes": len(contenuto),
        },
    }


def _processa_task_regolamento(task: dict) -> tuple[str, dict] | None:
    # Oltre la scadenza, o senza link con key, il regolamento resta da fare al run successivo
    if _SCADENZA and time.time() > _SCADENZA:
        return None
    anno = task["anno"]
    regione = task["regione"]
    pr = task["pr"]
    cc = task["cc"]
    fn = task["fn"]
    fn_am = task["fn_am"]

    url_reg = recupera_url_con_key(anno, regione, pr, cc, fn, tipo_cod="R")
    url_am = recupera_url_con_key(anno, regione, pr, cc, fn_am, tipo_cod="R") if fn_am else ""
    if not url_reg or (fn_am and not url_am):
        return None

    record = {
        "codice_catastale": cc,
        "comune": task["comune"],
        "provincia": pr,
        "regione": regione,
        "anno": anno,
        "numero_atto": task["numero_atto"],
        "data_atto": task["data_atto"],
        "data_pubblicazione": task["data_pubblicazione"],
        "nome_file_principale": fn,
        "url_regolamento": url_reg,
        "url_variante_am": url_am,
        "ha_variante_am": "si" if url_am else "no",
        "note": task["note"],
    }
    return task["reg_key"], record


def main():
    os.makedirs(OUTPUT_DELIBERE_DIR, exist_ok=True)
    os.makedirs(INDICI_DIR, exist_ok=True)
    os.makedirs(EXPORT_DIR, exist_ok=True)

    manifest = load_manifest(risolvi_anni_target())
    files_db = manifest.setdefault("files", {})
    csv_hashes = manifest.setdefault("csv_hashes", {})
    regolamenti_links = manifest.setdefault("regolamenti_links", {})

    workers = leggi_intero_env("SCRAPER_WORKERS", DEFAULT_WORKERS)
    save_every = leggi_intero_env("SAVE_EVERY_N_PDFS", SAVE_EVERY_N_PDFS)
    max_atti = leggi_intero_env("MAX_ATTIVITA_PER_RUN", 0)
    max_minuti = leggi_intero_env("MAX_MINUTI_SCRAPER", 0)
    # I link dei regolamenti richiedono una richiesta lenta al MEF per comune: senza limite, sugli anni
    # storici il primo blocco li raccoglieva per ore e non restava tempo per le delibere
    max_regolamenti = leggi_intero_env("MAX_REGOLAMENTI_PER_RUN", 0)

    global _SCADENZA
    _SCADENZA = time.time() + max_minuti * 60 if max_minuti else 0.0
    completo = True
    in_coda_totale = 0  # MAX_ATTIVITA_PER_RUN vale per tutto il run, non per singolo anno

    gia_estratti = atti_gia_estratti()
    anni = risolvi_anni_target()
    print(f"Anni selezionati per scraper_imu: {', '.join(anni)} | workers={workers}", flush=True)

    nuove_delibere = 0
    nuovi_link_reg = 0
    session = get_session()

    for anno in anni:
        csv_key_r = f"{anno}_R"
        print(f"[REGOLAMENTI - SOLO LINK] Indice CSV IMU {anno}...", flush=True)
        try:
            r_csv_r = session.get(
                CSV_ENDPOINT, params={"tipo": "R", "anno": anno}, timeout=90
            )
            r_csv_r.raise_for_status()
            raw_r = r_csv_r.content
            if len(raw_r) >= 100 and b"CODICE_CATASTALE" in raw_r[:1000]:
                hash_r = hashlib.sha256(raw_r).hexdigest()
                csv_path_r = os.path.join(INDICI_DIR, f"imu_regolamenti_{anno}.csv")
                with open(csv_path_r, "wb") as f:
                    f.write(raw_r)

                testo_r = raw_r.decode("latin-1", errors="replace")
                reader_r = csv.DictReader(io.StringIO(testo_r), delimiter=";")
                task_reg = []
                for row in reader_r:
                    cc = _get_ci(row, "CODICE_CATASTALE", "COD_CATASTALE")
                    comune = _get_ci(row, "COMUNE", "DENOMINAZIONE_COMUNE")
                    pr = _get_ci(row, "PR", "PROVINCIA")
                    regione = _get_ci(row, "REGIONE", "DENOMINAZIONE_REGIONE")
                    if not regione and not cc:
                        continue

                    # FILE_REGOLAMENTO è il documento principale, FILE_DELIBERA la sua variante "AM":
                    # un solo record per regolamento (se manca il principale, l'AM diventa principale).
                    fn_principale = _get_ci(row, "FILE_REGOLAMENTO")
                    fn_am = _get_ci(row, "FILE_DELIBERA")
                    if not fn_principale:
                        fn_principale, fn_am = fn_am, ""
                    if not fn_principale:
                        continue
                    reg_key = f"{cc}_{anno}_{fn_principale}"
                    if reg_key in regolamenti_links:
                        continue
                    task_reg.append({
                        "reg_key": reg_key,
                        "cc": cc,
                        "comune": comune,
                        "pr": pr,
                        "regione": regione,
                        "anno": anno,
                        "fn": fn_principale,
                        "fn_am": fn_am,
                        "numero_atto": _get_ci(row, "NUMERO", "N_DELIBERA", "NUM_ATTO"),
                        "data_atto": _get_ci(row, "DATA_REGOLAMENTO", "DATA_DELIBERA", "DATA_ATTO"),
                        "data_pubblicazione": _get_ci(row, "DATA_PUBBLICAZIONE", "DATA_PUBB"),
                        "note": _get_ci(row, "NOTE", "OGGETTO", "DESCRIZIONE"),
                    })

                if max_regolamenti > 0 and len(task_reg) > max_regolamenti:
                    print(f"  Limite MAX_REGOLAMENTI_PER_RUN attivo: {max_regolamenti} di {len(task_reg)}.", flush=True)
                    task_reg = task_reg[:max_regolamenti]
                    completo = False
                if task_reg:
                    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
                        for esito in ex.map(_processa_task_regolamento, task_reg):
                            if esito is None:
                                completo = False
                                continue
                            reg_key, rec = esito
                            regolamenti_links[reg_key] = rec
                            nuovi_link_reg += 1

                csv_hashes[csv_key_r] = hash_r
                items_anno = [v for v in regolamenti_links.values() if str(v.get("anno")) == anno]
                salva_csv_regolamenti_anno(anno, items_anno)
                save_manifest(manifest)
        except Exception as e:
            print(f"  Indice regolamenti non disponibile per {anno}: {e}", flush=True)

        csv_key_d = f"{anno}_D"
        print(f"[DELIBERE ALIQUOTE] Indice CSV IMU {anno}...", flush=True)
        try:
            r_csv_d = session.get(
                CSV_ENDPOINT, params={"tipo": "D", "anno": anno}, timeout=90
            )
            r_csv_d.raise_for_status()
        except Exception as e:
            print(f"  Indice delibere non disponibile per {anno}: {e}", flush=True)
            continue

        raw_d = r_csv_d.content
        if len(raw_d) < 100 or b"CODICE_CATASTALE" not in raw_d[:1000]:
            print(f"  Nessun dato valido nel CSV delibere {anno}", flush=True)
            continue

        nuovo_hash_d = hashlib.sha256(raw_d).hexdigest()
        csv_path_d = os.path.join(INDICI_DIR, f"imu_delibere_{anno}.csv")
        with open(csv_path_d, "wb") as f:
            f.write(raw_d)

        testo_d = raw_d.decode("latin-1", errors="replace")
        reader_d = csv.DictReader(io.StringIO(testo_d), delimiter=";")
        tasks_d = []

        for row in reader_d:
            cc = _get_ci(row, "CODICE_CATASTALE", "COD_CATASTALE")
            comune = _get_ci(row, "COMUNE", "DENOMINAZIONE_COMUNE")
            pr = _get_ci(row, "PR", "PROVINCIA")
            regione = _get_ci(row, "REGIONE", "DENOMINAZIONE_REGIONE")
            if not regione:
                continue

            for nome_file in estrai_nomi_pdf(row):
                if nome_file.startswith("http"):
                    continue
                reg_clean = clean_name(regione.title())
                com_clean = clean_name(comune)
                file_id = f"{reg_clean}/{com_clean}_{cc}/{anno}/{nome_file}"
                rel_path = os.path.join(
                    OUTPUT_DELIBERE_DIR, reg_clean, f"{com_clean}_{cc}", anno, nome_file
                )

                if (anno, nome_file) in gia_estratti or os.path.exists(rel_path):
                    continue

                tasks_d.append({
                    "file_id": file_id,
                    "rel_path": rel_path,
                    "regione": regione,
                    "pr": pr,
                    "comune": comune,
                    "cc": cc,
                    "anno": anno,
                    "nome_file": nome_file,
                    "numero_delibera": _get_ci(row, "NUMERO", "N_DELIBERA", "NUM_ATTO"),
                    "data_delibera": _get_ci(row, "DATA_DELIBERA", "DATA_ATTO", "DATA"),
                    "data_pubblicazione": _get_ci(row, "DATA_PUBBLICAZIONE", "DATA_PUBB"),
                    "note": _get_ci(row, "NOTE", "OGGETTO", "DESCRIZIONE"),
                })

        troncato_da_limite = False
        if max_atti > 0:
            disponibili = max(0, max_atti - in_coda_totale)
            if len(tasks_d) > disponibili:
                troncato_da_limite = True
                tasks_d = tasks_d[:disponibili]
                print(f"  Limite MAX_ATTIVITA_PER_RUN attivo: {len(tasks_d)} PDF in coda.", flush=True)
        in_coda_totale += len(tasks_d)

        scaricati_anno = 0
        if tasks_d:
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
                for res in ex.map(_processa_task_delibera, tasks_d):
                    if not res:
                        continue
                    files_db[res["file_id"]] = res["record"]
                    nuove_delibere += 1
                    scaricati_anno += 1

                    if scaricati_anno % save_every == 0:
                        print(f"    Scaricate {scaricati_anno} delibere per {anno}...", flush=True)
                        save_manifest(manifest)

        scadenza_raggiunta = bool(_SCADENZA) and time.time() > _SCADENZA
        anno_completo = not troncato_da_limite and not scadenza_raggiunta
        if anno_completo:
            csv_hashes[csv_key_d] = nuovo_hash_d
        else:
            completo = False
        save_manifest(manifest)
        print(
            f"  {'Completato' if anno_completo else 'Incompleto'} {anno} (delibere): "
            f"+{scaricati_anno}/{len(tasks_d)} nuovi PDF.",
            flush=True,
        )

    anni_reg = sorted({str(v.get("anno")) for v in regolamenti_links.values() if v.get("anno")})
    for a in anni_reg:
        salva_csv_regolamenti_anno(a, [v for v in regolamenti_links.values() if str(v.get("anno")) == a])

    save_manifest(manifest)
    print(
        f"{'Completato' if completo else 'Incompleto'}! Nuove delibere scaricate: {nuove_delibere} | "
        f"Nuovi link regolamenti: {nuovi_link_reg}",
        flush=True,
    )
    esito_file = os.environ.get("SCRAPER_ESITO")
    if esito_file:
        with open(esito_file, "w", encoding="utf-8") as f:
            f.write("completo" if completo else "incompleto")


if __name__ == "__main__":
    main()
