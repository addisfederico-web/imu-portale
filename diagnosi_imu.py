"""Testi di un campione di delibere IMU in testo libero (anni prima del prospetto ministeriale del 2025).

Servono per migliorare la lettura delle aliquote dal testo: scarica N delibere per anno (variabile
CAMPIONE_PER_ANNO, default 8), ne estrae il testo come fa estrai_aliquote_imu.py e lo salva in
diagnosi/testi/<anno>/<codice>_<file>.txt, insieme alle aliquote lette oggi (in testa al file).
"""
import csv
import os
import random
import tempfile

import requests

import estrai_aliquote_imu as ea

ANNI = [str(a) for a in range(int(os.environ.get("DA", 2014)), int(os.environ.get("A", 2024)) + 1)]
N = int(os.environ.get("CAMPIONE_PER_ANNO") or 8)
# "1": solo delibere in cui il lettore non trova aliquote (salvate in diagnosi/non_lette/<anno>)
SOLO_NON_LETTE = os.environ.get("SOLO_NON_LETTE", "1") == "1"
MAX_CARATTERI = 60000
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"}


def leggi(path):
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f, delimiter=";"))


def main():
    sess = requests.Session()
    sess.headers.update(UA)
    for anno in ANNI:
        riep = leggi(os.path.join(ea.EXPORT_DIR, anno, f"riepilogo_imu_comuni_{anno}.csv"))
        cat = {}
        for r in leggi(os.path.join(ea.EXPORT_DIR, anno, f"aliquote_imu_categorie_{anno}.csv")):
            cat.setdefault(r["file_pdf"], []).append(r)
        random.seed(int(anno))
        candidati = [r for r in riep if r["url_delibera"]
                     and (not SOLO_NON_LETTE or r["stato_estrazione"] != "ok")]
        campione = random.sample(candidati, min(N, len(candidati)))
        cartella = os.path.join("diagnosi", "non_lette" if SOLO_NON_LETTE else "testi", anno)
        os.makedirs(cartella, exist_ok=True)
        for r in campione:
            try:
                risposta = sess.get(r["url_delibera"], timeout=60)
            except requests.RequestException as e:
                print(anno, r["comune"], "download non riuscito", e)
                continue
            if risposta.status_code != 200 or risposta.content.lstrip()[:4] != b"%PDF":
                print(anno, r["comune"], "non è un PDF", risposta.status_code)
                continue
            with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
                f.write(risposta.content)
                f.flush()
                testo, metodo = ea.estrai_testo_pdf(f.name)
            lette = "\n".join(f"# {c['categoria_codice']} | {c['aliquota_raw']} {c['unita_misura']} | {c['descrizione_riga'][:120]}"
                              for c in cat.get(r["file_pdf"], []))
            nome = f"{r['codice_catastale']}_{r['comune']}_{r['file_pdf']}".replace("/", "_").replace(" ", "_")
            with open(os.path.join(cartella, nome + ".txt"), "w", encoding="utf-8") as out:
                out.write(f"# {r['comune']} ({r['provincia']}) {anno} - metodo {metodo}\n# aliquote lette oggi:\n{lette}\n"
                          f"# ===== testo =====\n{testo[:MAX_CARATTERI]}")
            print(anno, r["comune"], metodo, len(testo))


if __name__ == "__main__":
    main()
