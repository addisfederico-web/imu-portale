"""Serie storica delle aliquote IMU principali per comune e anno, pronta per i grafici.

Scrive export_imu/serie/imu_aliquote_comuni.csv: una riga per comune, anno e fattispecie con
l'aliquota in percentuale (i valori in per mille sono divisi per 10).

Fattispecie: altri_fabbricati (aliquota ordinaria), abitazione_principale_lusso (A/1, A/8, A/9),
gruppo_d_stato (immobili produttivi del gruppo D), aree_fabbricabili, terreni_agricoli.

origine:
- delibera: aliquota letta da una delibera dell'anno (la più recente, se più d'una)
- anno_precedente: nessuna delibera dell'anno la modifica; per legge resta in vigore l'ultima deliberata
  (anno_fonte dice di quale anno è)

Valori fuori dai limiti di legge (ordinaria e gruppo D fino a 1,14% con la maggiorazione, abitazione
principale fino a 0,6%, aree e terreni fino a 1,14%) vengono scartati come errori di lettura.
"""

import csv
import glob
import os
from collections import defaultdict
from datetime import datetime

EXPORT_DIR = "export_imu"
OUT = os.path.join(EXPORT_DIR, "serie", "imu_aliquote_comuni.csv")
FATTISPECIE = {
    "altri_fabbricati": 1.14,
    "abitazione_principale_lusso": 0.6,
    "gruppo_d_stato": 1.14,
    "aree_fabbricabili": 1.14,
    "terreni_agricoli": 1.14,
}
COLONNE = ["codice_catastale", "comune", "provincia", "anno", "fattispecie", "aliquota_percento", "anno_fonte", "origine"]


def leggi(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f, delimiter=";"))


def data(d):
    try:
        return datetime.strptime(d, "%d/%m/%Y")
    except (ValueError, TypeError):
        return datetime.min


def percento(r):
    try:
        v = float(r["aliquota_valore"])
    except (ValueError, TypeError):
        return None
    if r["unita_misura"] == "per_mille":
        v = v / 10
    elif r["unita_misura"] != "percentuale":
        return None
    return round(v, 4)


def main():
    anni = sorted(os.path.basename(d) for d in glob.glob(os.path.join(EXPORT_DIR, "2*")) if os.path.basename(d).isdigit())
    anagrafica = {}
    # (comune, anno) -> fattispecie -> (data delibera, ordine, valore)
    deliberate = defaultdict(dict)
    for anno in anni:
        date = {r["file_pdf"]: data(r["data_delibera"])
                for r in leggi(os.path.join(EXPORT_DIR, anno, f"riepilogo_imu_comuni_{anno}.csv"))}
        for i, r in enumerate(leggi(os.path.join(EXPORT_DIR, anno, f"aliquote_imu_categorie_{anno}.csv"))):
            anagrafica[r["codice_catastale"]] = (r["comune"], r["provincia"])
            fatt = r["categoria_codice"]
            if fatt not in FATTISPECIE:
                continue
            v = percento(r)
            if v is None or not 0 <= v <= FATTISPECIE[fatt]:
                continue
            chiave = (date.get(r["file_pdf"], datetime.min), -i)
            attuale = deliberate[(r["codice_catastale"], anno)].get(fatt)
            # la delibera più recente; dentro la stessa delibera la prima riga
            if attuale is None or chiave > attuale[0]:
                deliberate[(r["codice_catastale"], anno)][fatt] = (chiave, v)

    righe = []
    for cc in sorted(anagrafica):
        nome, prov = anagrafica[cc]
        ultimo = {}
        for anno in anni:
            for fatt in FATTISPECIE:
                trovato = deliberate.get((cc, anno), {}).get(fatt)
                if trovato:
                    ultimo[fatt] = (trovato[1], anno)
                    origine = "delibera"
                elif fatt in ultimo:
                    origine = "anno_precedente"
                else:
                    continue
                v, anno_fonte = ultimo[fatt]
                righe.append({"codice_catastale": cc, "comune": nome, "provincia": prov, "anno": anno,
                              "fattispecie": fatt, "aliquota_percento": v, "anno_fonte": anno_fonte, "origine": origine})
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLONNE, delimiter=";")
        w.writeheader()
        w.writerows(righe)
    print(f"Serie IMU: {len(righe)} righe, {len(anagrafica)} comuni")


if __name__ == "__main__":
    main()
