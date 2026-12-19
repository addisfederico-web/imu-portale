"""IMIS della provincia di Trento: aliquote per categoria catastale e parametri di ogni comune, per anno.

In Trentino al posto dell'IMU c'è l'IMIS (legge provinciale 14/2014). Il Consorzio dei Comuni Trentini pubblica
nel "Portale IMIS" (https://www.consulenza.comunitrentini.tn.it/imis/<anno>/) la scheda di ogni comune che ha
inserito e confermato i dati: aliquota per ogni categoria catastale (ordinaria, abitazione principale, fabbricati
strumentali agricoli), detrazione per l'abitazione principale, agevolazioni, fattispecie particolari, scadenze.
Si entra con l'accesso ospite del portale ("Accedi subito al sistema", nessuna credenziale).

Uscita: export_imis_tn/<anno>/aliquote_imis_tn_<anno>.csv   (una riga per comune e categoria catastale)
        export_imis_tn/<anno>/parametri_imis_tn_<anno>.csv  (detrazione, agevolazioni, fattispecie, scadenze)
Uso:    python imis_trento.py [anno ...]   (senza anni: l'anno in corso e il prossimo, se il portale c'è)
"""
import csv
import datetime as dt
import re
import sys
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup

BASE = Path(__file__).resolve().parent
OUT = BASE / "export_imis_tn"
PORTALE = "https://www.consulenza.comunitrentini.tn.it/imis/{anno}/"

CAMPI_ALIQ = ["codice_catastale", "codice_istat", "comune", "anno", "categoria", "descrizione_categoria",
              "aliquota", "aliquota_oltre_soglia", "aliquota_abitazione_principale",
              "aliquota_strumentali_agricoli", "url_scheda"]
CAMPI_PAR = ["codice_catastale", "codice_istat", "comune", "anno", "sezione", "voce", "valore", "url_scheda"]


def norm(t: str) -> str:
    import unicodedata
    t = unicodedata.normalize("NFKD", t.split("/")[0]).encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", t).split())


def comuni_tn() -> dict[str, tuple[str, str]]:
    """codice Istat a 5 cifre senza zeri iniziali (es. 22001) -> (codice catastale, nome)."""
    with (BASE / "comuni_tn.csv").open(encoding="utf-8") as f:
        return {str(int(r["codice_istat"])): (r["codice_catastale"], r["comune"]) for r in csv.DictReader(f, delimiter=";")}


def sessione(anno: int) -> requests.Session | None:
    s = requests.Session()
    s.headers["User-Agent"] = "Mozilla/5.0 (dati aperti IMIS)"
    base = PORTALE.format(anno=anno)
    try:
        r = s.get(base + "accesso/", timeout=60)
    except requests.RequestException:
        return None
    m = re.search(r"value='([a-f0-9]{32})' id='code'", r.text) or re.search(r'id="code"[^>]*value="([a-f0-9]{32})"', r.text)
    if r.status_code != 200 or not m:
        return None
    ok = s.post(base + "_app/_ajax/login/accountTemporaneo.php", data={"code": m.group(1)}, timeout=60)
    return s if ok.text.strip() == "OK" else None


def get(s: requests.Session, url: str) -> str:
    for tentativo in range(3):
        try:
            r = s.get(url, timeout=90)
            if r.status_code == 200:
                return r.text
        except requests.RequestException:
            pass
        time.sleep(5 * (tentativo + 1))
    raise RuntimeError(f"non scaricabile: {url}")


def testo(c) -> str:
    return " ".join(c.get_text(" ").split())


def leggi_scheda(html: str) -> tuple[list[dict], list[dict]]:
    soup = BeautifulSoup(html, "html.parser")
    aliquote, parametri = [], []
    for p in soup.find_all("div", class_=lambda c: c and "portlet" in c.split()):
        titolo = p.find(class_=lambda c: c and "caption" in c)
        corpo = p.find(class_=lambda c: c and "portlet-body" in c)
        if not titolo or not corpo:
            continue
        sezione = re.sub(r'^\d\)\s*|:\s*".*$', "", testo(titolo)).strip()
        tab = corpo.find("table")
        if sezione.startswith("Aliquote") and tab:
            for r in tab.find_all("tr"):
                c = [testo(x) for x in r.find_all(["td", "th"])]
                if len(c) < 2 or not re.match(r"^[A-Z]{1,2}[0-9R]{1,2}\b|^FBR\b", c[0]):
                    continue
                cat, _, desc = c[0].partition(" - ")
                valori = c[1].split()
                aliquote.append({"categoria": cat.strip(), "descrizione_categoria": desc.strip(),
                                 "aliquota": valori[0] if valori else "",
                                 "aliquota_oltre_soglia": valori[1] if len(valori) > 1 else "",
                                 "aliquota_abitazione_principale": c[2] if len(c) > 2 else "",
                                 "aliquota_strumentali_agricoli": " ".join(c[3].split()[:1]) if len(c) > 3 else ""})
        elif tab:
            for r in tab.find_all("tr"):
                c = [testo(x) for x in r.find_all(["td", "th"])]
                if len(c) >= 2 and not re.search(r"(?i)operatore|nome e ruolo", c[0]):
                    parametri.append({"sezione": sezione, "voce": c[0], "valore": " ".join(c[1:]).strip()})
        else:
            t = testo(corpo)
            if t and not re.search(r"(?i)^nessun", t):
                parametri.append({"sezione": sezione, "voce": "testo", "valore": t[:4000]})
    return aliquote, parametri


def anni_da_fare() -> list[int]:
    if len(sys.argv) > 1:
        return [int(a) for a in sys.argv[1:]]
    oggi = dt.date.today().year
    return [oggi, oggi + 1]


def main() -> int:
    codici = comuni_tn()
    for anno in anni_da_fare():
        s = sessione(anno)
        if s is None:
            print(f"{anno}: portale non disponibile")
            continue
        base = PORTALE.format(anno=anno)
        # l'elenco della pagina "Lista Enti" arriva da una chiamata ajax (tabella DataTables)
        elenco = get(s, base + "_app/_ajax/enti/getTable.php?sEcho=1&iDisplayStart=0&iDisplayLength=-1")
        ids = sorted(set(re.findall(r"value='(\d+)' class='idEnte'", elenco)), key=int)
        nomi_portale = {i: re.sub(r"<[^>]+>", "", n) for i, n in
                        re.findall(r"/ente\\?/(\d+)'>([^<]+)<", elenco)}
        per_nome = {norm(v[1]): v for v in codici.values()}
        righe_a, righe_p = [], []
        for ente in ids:
            url = f"{base}ente/{ente}"
            aliq, par = leggi_scheda(get(s, url))
            # il portale usa per qualche comune un codice Istat vecchio (es. Tesero, Comano Terme): si cerca per nome
            cat, nome = codici.get(ente) or per_nome.get(norm(nomi_portale.get(ente, "")), ("", ""))
            if not nome:
                print(f"  codice Istat {ente} non trovato nell'elenco dei comuni")
            istat = next((k for k, v in codici.items() if v == (cat, nome)), ente)
            comune = {"codice_catastale": cat, "codice_istat": istat.zfill(6), "comune": nome, "anno": anno,
                      "url_scheda": url}
            righe_a += [{**comune, **a} for a in aliq]
            righe_p += [{**comune, **p} for p in par]
            time.sleep(0.5)  # una richiesta alla volta, senza fretta
        if not ids:
            print(f"{anno}: nessun comune pubblicato")
            continue
        d = OUT / str(anno)
        d.mkdir(parents=True, exist_ok=True)
        for nome_file, campi, righe in ((f"aliquote_imis_tn_{anno}.csv", CAMPI_ALIQ, righe_a),
                                        (f"parametri_imis_tn_{anno}.csv", CAMPI_PAR, righe_p)):
            with (d / nome_file).open("w", encoding="utf-8", newline="") as f:
                w = csv.DictWriter(f, fieldnames=campi, delimiter=";")
                w.writeheader()
                w.writerows(righe)
        print(f"{anno}: {len(ids)} comuni, {len(righe_a)} aliquote, {len(righe_p)} parametri")
    return 0


if __name__ == "__main__":
    sys.exit(main())
