# imu-portale-immobiliare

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

`indici_csv/` contiene gli indici scaricati dal MEF; `manifest_imu.json` tiene traccia dei documenti già elaborati.

## Aggiornamento

Il workflow `Aggiorna IMU per Anno` gira ogni giorno e controlla i nuovi documenti dal 2025 all'anno prossimo. I PDF vengono scaricati, elaborati e poi scartati: nella repo restano solo i CSV.

Per un anno specifico (es. lo storico) avviarlo a mano indicando `anno_corrente`; con `auto_continua = true` prosegue da solo con gli anni precedenti fino ad `anno_minimo`, riprendendo lo stesso anno se non finisce entro il tempo massimo.
