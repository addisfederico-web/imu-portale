# imu-portale

Aliquote IMU di ogni comune, per anno, dai dati del Dipartimento delle Finanze (MEF), con i link a delibere e regolamenti.

## Dati prodotti (`export_imu/<anno>/`)

Formato di tutti i CSV: UTF-8, separatore `;`, così le virgole dei numeri non spezzano le colonne.

- `aliquota_valore`: numero con il punto (`0.86` = 0,86%), da usare per l'import e i calcoli.
- `aliquota_raw`: valore come scritto nella delibera, con la virgola (`0,86`), pronto da mostrare.

- `aliquote_imu_categorie_<anno>.csv`: una riga per aliquota (comune, fattispecie, aliquota, link della delibera).
  - `modalita_estrazione = tabella_prospetto`: letta dal prospetto ministeriale standard (dal 2025), affidabile.
  - `modalita_estrazione = testo_libero`: letta dal testo della delibera (anni prima del 2025, IMIS/GIS del Trentino-Alto Adige), da verificare.
  - `unita_misura`: `percentuale`, `per_mille`, `flag_si_no` (assimilazione anziani/disabili), `esente`.
  - Le righe con condizioni (aliquote diversificate) hanno la descrizione nella forma `fattispecie - condizioni`.
- `riepilogo_imu_comuni_<anno>.csv`: una riga per delibera, con `url_delibera` e l'esito dell'estrazione.
- `link_regolamenti_imu_<anno>.csv`: un regolamento per riga, con `url_regolamento` e `url_variante_am`.

`indici_csv/` contiene gli indici scaricati dal MEF; `manifest_imu/<anno>.json` tiene traccia dei documenti già elaborati (un file per anno).

## Aggiornamento (automatico)

Il workflow `Aggiorna IMU` gira ogni giorno da solo e controlla gli indici MEF dell'anno in corso e del prossimo (nel 2026: 2026 e 2027). Lo storico dal 2014 è già completo: per ricontrollarlo si avvia il workflow a mano con l'opzione "storico completo". Elabora solo i documenti che non sono ancora nei CSV: quelli già elaborati non vengono mai riscaricati.

- Lavora a blocchi (`PDF_PER_BLOCCO`) per al massimo 300 minuti al giorno se la repo è pubblica, 50 se è privata (lo rileva da solo): lo storico si completa nei primi giorni, poi il run trova solo i documenti nuovi o aggiornati in pochi minuti.
- Dopo ogni blocco i CSV vengono salvati e i PDF eliminati: nella repo restano solo i CSV.
- PDF senza testo selezionabile (scansioni): OCR in italiano sulle prime 10 pagine.
