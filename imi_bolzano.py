"""IMI/GIS della provincia di Bolzano: aliquote e detrazioni di ogni comune, per anno (dal 2014).

In Alto Adige al posto dell'IMU c'è l'IMI (Gemeindeimmobiliensteuer, GIS, legge provinciale 3/2014). Ogni comune
compila una "Tabella riassuntiva aliquote e detrazioni" su un modello unico della Provincia, con un codice ASCOT per
ogni fattispecie, e la Provincia le pubblica tutte nel portale degli enti locali
(https://enti-locali.provincia.bz.it, sezione "Aliquote, regolamenti e delibere dei singoli comuni (IMI)").
Il portale usa un CMS (Kontent.ai) con API pubblica di sola lettura: da lì si prende l'elenco delle pubblicazioni.

Uscita: export_imi_bz/<anno>/aliquote_imi_bz_<anno>.csv (una riga per aliquota/detrazione della tabella)
        export_imi_bz/manifest.json (tabelle già lette: si riscaricano solo quelle nuove o cambiate)
Uso:    python imi_bolzano.py [anno ...]      (senza anni: tutti)
"""
import csv
import json
import re
import subprocess
import sys
import tempfile
import time
import unicodedata
from pathlib import Path

import requests

BASE = Path(__file__).resolve().parent
OUT = BASE / "export_imi_bz"
MANIFEST = OUT / "manifest.json"
API = "https://deliver.kontent.ai/ec375baf-ae62-018e-40ff-29bb8bde2b56/items"
VERSIONE_LETTORE = "2"
S = requests.Session()
S.headers["User-Agent"] = "Mozilla/5.0 (dati aperti IMI)"

CAMPI = ["codice_catastale", "comune", "anno", "numero", "posizione", "descrizione", "aliquota_raw", "aliquota_valore",
         "detrazione_euro", "codice_ascot", "codice_f24", "comune_con_esigenza_abitativa", "delibere",
         "url_tabella", "url_delibera", "metodo"]

# righe della tabella: "… 0,40%   721,88 €   A0100   3980" (detrazione, ASCOT e F24 possono mancare)
RE_VALORI = re.compile(
    r"(?P<aliq>\d{1,2}[,.]\d{1,3})\s*%"
    r"(?:\s+(?P<detr>\d{1,3}(?:\.\d{3})*,\d{2})\s*€)?"
    r"(?:\s+(?P<ascot>[A-Z]{1,2}[0-9][0-9A-Z]{2,4}|DETF)\b)?"
    r"(?:\s+(?P<f24>\d{4}))?\s*$")
RE_SOLO_DETR = re.compile(
    r"(?<![\d,])(?P<detr>\d{1,3}(?:\.\d{3})*,\d{2})\s*€"
    r"(?:\s+(?P<ascot>[A-Z]{1,2}[0-9][0-9A-Z]{2,4}|DETF)\b)?(?:\s+(?P<f24>\d{4}))?\s*$")
RE_RIGA = re.compile(r"^\s{0,4}(\d{1,2})\s+(\S.*)$")


def norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", t).split())


def comuni_bz() -> dict[str, tuple[str, str]]:
    """nome (italiano o tedesco, normalizzato) -> (codice catastale, nome italiano)."""
    out = {}
    with (BASE / "comuni_bz.csv").open(encoding="utf-8") as f:
        for r in csv.DictReader(f, delimiter=";"):
            for n in (r["comune"], r["comune_de"]):
                out[norm(n)] = (r["codice_catastale"], r["comune"])
    return out


def trova_comune(tag: str, nomi: dict) -> tuple[str | None, str]:
    """«Eppan an der Weinstrasse|Appiano sulla strada del Vino» -> codice catastale. Il portale abbrevia alcuni nomi
    («Salurn a.d.W.», «St. Christina Gröden»): in quel caso basta che la prima parola sia di un solo comune."""
    for n in tag.split("|"):
        if norm(n) in nomi:
            return nomi[norm(n)]
    for n in tag.split("|"):
        w = norm(n.replace("St.", "Sankt").replace("S. ", "Santa ")).split()
        if not w:
            continue
        cand = {v for k, v in nomi.items() if k.split()[0] == w[0] or (len(w) > 1 and k.startswith(" ".join(w[:2])))}
        if len(cand) == 1:
            return cand.pop()
        cand = {v for k, v in nomi.items() if len(w) > 1 and w[0] in ("sankt", "santa") and w[1][:5] in k}
        if len(cand) == 1:
            return cand.pop()
    return None, ""


def get(url: str, **kw) -> requests.Response:
    for tentativo in range(4):
        try:
            r = S.get(url, timeout=120, **kw)
            if r.status_code == 200:
                return r
        except requests.RequestException:
            pass
        time.sleep(5 * (tentativo + 1))
    raise RuntimeError(f"non scaricabile: {url}")


def pubblicazioni() -> list[dict]:
    voci, skip = [], 0
    while True:
        r = get(API, params={"system.type": "publication_item", "elements.publication_categories[contains]": "gis_imi",
                             "limit": 500, "skip": skip, "depth": 0, "language": "it"}).json()
        voci += r["items"]
        if len(r["items"]) < 500:
            return voci
        skip += 500


def anno_di(it: dict) -> int | None:
    m = re.search(r"20[1-3]\d", (it["elements"]["title"]["value"] or "") + " " + it["system"]["name"])
    return int(m.group()) if m else None


def allegato(it: dict, *chiavi: str) -> dict | None:
    for a in it["elements"]["attachment"]["value"]:
        t = (a["name"] + " " + (a.get("description") or "")).lower()
        if any(k in t for k in chiavi):
            return a
    return None


def testo_pdf(b: bytes) -> tuple[str, str]:
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "t.pdf"
        p.write_bytes(b)
        t = subprocess.run(["pdftotext", "-layout", str(p), "-"], capture_output=True, text=True).stdout
        if len(re.findall(r"\d,\d+\s*%", t)) >= 3:
            return t, "testo"
        # scansione: OCR (italiano + tedesco, la tabella è bilingue)
        subprocess.run(["pdftoppm", "-r", "250", "-gray", "-png", "-l", "12", str(p), str(Path(d) / "p")],
                       capture_output=True)
        from PIL import Image

        def ocr(img: Path, giro: int) -> str:
            if giro:
                Image.open(img).rotate(giro, expand=True).save(Path(d) / "r.png")
                img = Path(d) / "r.png"
            return subprocess.run(["tesseract", str(img), "-", "-l", "ita+deu", "--psm", "6"],
                                  capture_output=True, text=True).stdout

        def punti(t: str) -> int:  # quante parole vere: un testo letto storto è fatto di sillabe a caso
            return len(re.findall(r"(?i)abitazion|aliquot|detrazion|categori|hauptwohnung|steuersatz|immobil", t))

        immagini = sorted(Path(d).glob("p-*.png"))
        giro = 0
        if immagini:  # alcune tabelle sono scansionate in orizzontale: si sceglie il verso sulla seconda pagina
            prova = immagini[min(1, len(immagini) - 1)]
            giro = max((0, 90, 270), key=lambda g: punti(ocr(prova, g)))
        pagine = [ocr(img, giro) for img in immagini]
        return "\n".join(pagine), "ocr"


def descrizione_it(prima: str) -> str:
    """La prima riga di una voce ha la descrizione tedesca a sinistra e quella italiana a destra."""
    pezzi = [p.strip() for p in re.split(r"\s{2,}", prima) if p.strip()]
    pezzi = [p for p in pezzi if not RE_VALORI.search(p) and not re.fullmatch(r"zusätzlich|ulteriori", p, re.I)]
    return pezzi[-1] if len(pezzi) > 1 else (pezzi[0] if pezzi else "")


def leggi_tabella(t: str) -> tuple[list[dict], str]:
    """Una voce per ogni riga con aliquota o detrazione. Il numero della voce si prende solo se segue il precedente
    (le righe di testo che iniziano con un numero non sono voci); nelle tabelle del 2014 i numeri non ci sono.
    La descrizione italiana viene poi completata con il codice ASCOT (vedi completa_descrizioni)."""
    righe = t.splitlines()
    esigenza = ""
    for r in righe[:80]:
        if re.search(r"(?i)con esigenza abitativa", r) and re.match(r"^\s*[xX]\s", r):
            esigenza = "si"
        elif re.search(r"(?i)senza esigenza abitativa", r) and re.match(r"^\s*[xX]\s", r):
            esigenza = "no"
    voci, numero, titolo = [], 0, ""
    for r in righe:
        m = RE_RIGA.match(r)
        if m and int(m.group(1)) in (numero + 1, numero + 2) and re.match(r"[A-ZÄÖÜ]", m.group(2)):
            numero, titolo = int(m.group(1)), descrizione_it(m.group(2))
        v = RE_VALORI.search(r) or RE_SOLO_DETR.search(r)
        if not v:
            continue
        g = v.groupdict()
        aliq = g.get("aliq") or ""
        voci.append({"numero": numero or "", "posizione": len(voci) + 1, "descrizione": titolo,
                     "aliquota_raw": aliq.replace(".", ","),
                     "aliquota_valore": aliq.replace(",", ".") if aliq else "",
                     "detrazione_euro": (g.get("detr") or "").replace(".", "").replace(",", "."),
                     "codice_ascot": g.get("ascot") or "", "codice_f24": g.get("f24") or ""})
    return voci, esigenza


RE_TEDESCO = re.compile(r"[äöüß]|\b(mit|und|der|die|das|des|für|von|vom|im|zur|wird|Absatz|Gesetzes|Wohnung|Gebäude)\b")


def completa_descrizioni(righe: list[dict]) -> None:
    """Il codice ASCOT identifica la fattispecie (es. A0100 abitazione principale) ed è lo stesso in tutti i comuni:
    la descrizione italiana più frequente per ogni codice si usa dove manca o è rimasta in tedesco."""
    from collections import Counter
    conta: dict[str, Counter] = {}
    for r in righe:
        if r["codice_ascot"] and r["descrizione"] and not RE_TEDESCO.search(r["descrizione"]):
            conta.setdefault(r["codice_ascot"], Counter())[r["descrizione"]] += 1
    for r in righe:
        if r["codice_ascot"] in conta and (not r["descrizione"] or RE_TEDESCO.search(r["descrizione"])):
            r["descrizione"] = conta[r["codice_ascot"]].most_common(1)[0][0]


def delibere(t: str) -> str:
    m = re.search(r"(?is)delibere consiliari(.{0,200}?)(GEMEINDE|COMUNE)", t)
    return " ".join(m.group(1).split()) if m else ""


def main() -> int:
    anni = {int(a) for a in sys.argv[1:]}
    OUT.mkdir(exist_ok=True)
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8")) if MANIFEST.exists() else {}
    nomi = comuni_bz()
    gia_lette: dict[str, list[dict]] = {}  # righe già estratte, dai CSV salvati
    for f in OUT.glob("*/aliquote_imi_bz_*.csv"):
        with f.open(encoding="utf-8") as fh:
            for r in csv.DictReader(fh, delimiter=";"):
                lista = gia_lette.setdefault(r["url_tabella"], [])
                if r not in lista:
                    lista.append(r)
    per_anno: dict[int, list[dict]] = {}
    fatti: set[tuple[str, int]] = set()
    for it in pubblicazioni():
        anno = anno_di(it)
        if anno is None or (anni and anno not in anni):
            continue
        tag = (it["elements"]["publication_tag"]["value"] or [{}])[0].get("name", "")
        cod, comune = trova_comune(tag, nomi)
        if not cod:
            print(f"comune non riconosciuto: {tag} ({it['system']['name']})")
            continue
        if (cod, anno) in fatti:  # la stessa pubblicazione compare una volta per lingua
            continue
        tab = allegato(it, "tabell", "riassunt", "zusammen", " tab", "tab.", "_tab")
        dlb = allegato(it, "beschluss", "delibera", "_st", " st.")
        if not tab:
            print(f"{anno} {comune}: nessuna tabella riassuntiva")
            continue
        chiave = tab["url"]
        m = manifest.get(chiave)
        if m and m.get("lettore") == VERSIONE_LETTORE and chiave in gia_lette:
            righe = gia_lette[chiave]
        else:
            t, metodo = testo_pdf(get(tab["url"]).content)
            voci, esigenza = leggi_tabella(t)
            righe = [{"codice_catastale": cod, "comune": comune, "anno": anno, **v,
                      "comune_con_esigenza_abitativa": esigenza, "delibere": delibere(t),
                      "url_tabella": tab["url"], "url_delibera": dlb["url"] if dlb else "", "metodo": metodo}
                     for v in voci]
            manifest[chiave] = {"anno": anno, "comune": comune, "lettore": VERSIONE_LETTORE, "righe": len(righe),
                                "metodo": metodo}
            print(f"{anno} {comune}: {len(righe)} righe ({metodo})", flush=True)
            MANIFEST.write_text(json.dumps(manifest, ensure_ascii=False, indent=0, sort_keys=True), encoding="utf-8")
        per_anno.setdefault(anno, []).extend(righe)
        gia_lette[chiave] = righe
        fatti.add((cod, anno))
    completa_descrizioni([r for righe in per_anno.values() for r in righe])
    for anno, righe in sorted(per_anno.items()):
        d = OUT / str(anno)
        d.mkdir(exist_ok=True)
        with (d / f"aliquote_imi_bz_{anno}.csv").open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=CAMPI, delimiter=";", extrasaction="ignore")
            w.writeheader()
            uniche = list({tuple(str(r.get(c, "")) for c in CAMPI if c != "url_delibera"): r for r in righe}.values())
            w.writerows(sorted(uniche, key=lambda r: (r["comune"], int(r["posizione"] or 0))))
        print(f"{anno}: {len({r['codice_catastale'] for r in uniche})} comuni, {len(uniche)} righe")
    return 0


if __name__ == "__main__":
    sys.exit(main())
