# imu-portale

Aliquote IMU di ogni comune, per anno, dai dati del Dipartimento delle Finanze (MEF), con i link a delibere e regolamenti.

## Dati prodotti (`export_imu/<anno>/`)

Formato di tutti i CSV: UTF-8, separatore `;`, così le virgole dei numeri non spezzano le colonne.

- `aliquota_valore`: numero con il punto (`0.86` = 0,86%), da usare per l'import e i calcoli.
- `aliquota_raw`: valore come scritto nella delibera, con la virgola (`0,86`), pronto da mostrare.

- `aliquote_imu_categorie_<anno>.csv`: una riga per aliquota (comune, fattispecie, aliquota, link della delibera).
  - `modalita_estrazione = tabella_prospetto`: letta dal prospetto ministeriale standard (dal 2025), affidabile.
  - `modalita_estrazione = testo_libero`: letta dal testo della delibera (anni prima del 2025, IMIS/GIS del Trentino-Alto Adige), da verificare. Il lettore (`testo_imu.py`) riconosce "%", "‰", "per mille", "per cento" e le tabelle con l'unità nell'intestazione; scarta le aliquote TASI/TARI delle delibere IUC, i limiti di legge, le quote dello Stato e le riduzioni; usa il dispositivo (dopo "DELIBERA") quando contiene aliquote.
  - `unita_misura`: `percentuale`, `per_mille`, `flag_si_no` (assimilazione anziani/disabili), `esente`.
  - Le righe con condizioni (aliquote diversificate) hanno la descrizione nella forma `fattispecie - condizioni`.
- `riepilogo_imu_comuni_<anno>.csv`: una riga per delibera, con `url_delibera` e l'esito dell'estrazione.
- `link_regolamenti_imu_<anno>.csv`: un regolamento per riga, con `url_regolamento` e `url_variante_am`.

## IMI della provincia di Bolzano (`export_imi_bz/<anno>/aliquote_imi_bz_<anno>.csv`)

In Alto Adige al posto dell'IMU c'è l'IMI (GIS, legge provinciale 3/2014), con regole proprie. La Provincia pubblica per ogni comune e anno una **tabella riassuntiva su modello unico** (portale enti locali, sezione IMI): `imi_bolzano.py` le legge tutte dal 2014 (il 2020 non è stato pubblicato dalla Provincia).

- Una riga per voce della tabella: `descrizione` (italiano), `aliquota_raw`/`aliquota_valore` (percentuale), `detrazione_euro`, `codice_ascot` (codice provinciale della fattispecie, uguale in tutti i comuni: A0100 = abitazione principale), `codice_f24`, `comune_con_esigenza_abitativa` (aliquote più alte per le seconde case), link alla tabella e alla delibera.
- Le righe senza codice ASCOT sono di solito l'aliquota ordinaria (0,76% di base).
- `metodo = ocr`: tabella scansionata, letta con OCR (poche, da verificare). Alcuni anni alcuni comuni pubblicano solo la delibera senza tabella: per quegli anni il comune manca.
- Workflow `Aggiorna IMI Bolzano`: ogni lunedì, legge solo le tabelle nuove (`export_imi_bz/manifest.json`).

## IMIS della provincia di Trento (`export_imis_tn/<anno>/`)

In Trentino al posto dell'IMU c'è l'IMIS (legge provinciale 14/2014). `imis_trento.py` legge le schede che i comuni confermano nel Portale IMIS del Consorzio dei Comuni Trentini (accesso ospite, dal 2024; nel 2026 131 comuni su 166).

- `aliquote_imis_tn_<anno>.csv`: una riga per comune e categoria catastale (A01…F04, FBR = aree fabbricabili) con `aliquota` (ordinaria), `aliquota_oltre_soglia` (D1 con rendita oltre 75.000 €, D7/D8 oltre 50.000 €), `aliquota_abitazione_principale`, `aliquota_strumentali_agricoli`.
- `parametri_imis_tn_<anno>.csv`: detrazione per l'abitazione principale, agevolazioni (comodato, anziani in casa di riposo, AIRE), fattispecie particolari, importo minimo, scadenze.
- Il portale usa per qualche comune un codice Istat vecchio: il comune si riconosce anche per nome.
- Workflow `Aggiorna IMIS Trento`: ogni lunedì, anno in corso e prossimo. I comuni che non sono nel portale si coprono con le delibere del MEF (`export_imu`).

## Serie storica (`export_imu/serie/imu_aliquote_comuni.csv`)

Per i grafici: una riga per comune, anno e fattispecie (`altri_fabbricati` = aliquota ordinaria, `abitazione_principale_lusso`, `gruppo_d_stato`, `aree_fabbricabili`, `terreni_agricoli`) con `aliquota_percento` (i per mille divisi per 10). `origine`: `delibera` (letta da una delibera dell'anno) o `anno_precedente` (nessuna delibera la modifica: per legge resta in vigore l'ultima, dell'anno in `anno_fonte`). Valori oltre i limiti di legge scartati. Si rigenera a ogni aggiornamento (`serie_imu.py`).

`indici_csv/` contiene gli indici scaricati dal MEF; `manifest_imu/<anno>.json` tiene traccia dei documenti già elaborati (un file per anno).

## Aggiornamento (automatico)

Il workflow `Aggiorna IMU` gira ogni giorno da solo e controlla gli indici MEF dell'anno in corso e del prossimo (nel 2026: 2026 e 2027). Lo storico dal 2014 è già completo: per ricontrollarlo si avvia il workflow a mano con l'opzione "storico completo". Elabora solo i documenti che non sono ancora nei CSV, più quelli letti con una versione precedente del lettore (`METODI_ATTUALI` in `estrai_aliquote_imu.py`): questi vengono riscaricati e riletti, anche negli anni passati, così lo storico resta allineato.

- Lavora a blocchi (`PDF_PER_BLOCCO`) per al massimo 300 minuti al giorno se la repo è pubblica, 50 se è privata (lo rileva da solo): lo storico si completa nei primi giorni, poi il run trova solo i documenti nuovi o aggiornati in pochi minuti.
- Dopo ogni blocco i CSV vengono salvati e i PDF eliminati: nella repo restano solo i CSV.
- PDF senza testo selezionabile (scansioni): OCR in italiano sulle prime 10 pagine.
