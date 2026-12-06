import io, re, time, csv, zipfile
import requests, openpyxl
S = requests.Session(); S.headers["User-Agent"] = "Mozilla/5.0 (X11; Linux x86_64) dati-comuni/1.0"
def get(u, **k):
    t=time.time()
    try:
        r = S.get(u, timeout=k.pop("timeout", 300), **k); print(f"-- {r.status_code} {len(r.content)} {time.time()-t:.0f}s {u}"); return r
    except Exception as e:
        print(f"-- ERR {e} {time.time()-t:.0f}s {u}"); return None
for u in ["https://www.istat.it/wp-content/uploads/2024/09/Bilancio-annuale-demografia-comunale_Anni-1991-2025.xlsx",
          "https://www.istat.it/wp-content/uploads/2024/09/Variazioni-amministrative-e-territoriali-dei-comuni-Anni-1991-2025.xlsx"]:
    r = get(u)
    if r is None or r.status_code != 200: continue
    wb = openpyxl.load_workbook(io.BytesIO(r.content), read_only=True)
    for ws in wb.worksheets:
        print("  SHEET", ws.title, ws.max_row, ws.max_column)
        for i, row in enumerate(ws.iter_rows(values_only=True)):
            if i > 7: break
            print("   |", [c for c in row][:30])
r = get("https://www.istat.it/storage/codici-unita-amministrative/Elenco-comuni-italiani.csv")
if r is not None:
    t = r.content.decode("cp1252"); rows = list(csv.reader(io.StringIO(t), delimiter=";"))
    print("  HEADER", [h.replace("\n"," ") for h in rows[0]]); print("  ROW", rows[1]); print("  n", len(rows))
A = "application/vnd.sdmx.data+csv;version=1.0.0"
for df, key in [("DF_DCSS_ABITAZIONI_TV_1", "A......."), ("122_54_DF_DCSC_TUR_1", "A.........."), ("73_67_DF_DCCV_DELITTIPS_9", "A....."), ("DF_DCSS_ABITAZIONI_TV_1", "A.090047......"), ("122_54_DF_DCSC_TUR_7", "A.090047.........")]:
    time.sleep(14)
    r = get(f"https://esploradati.istat.it/SDMXWS/rest/data/{df}/{key}?startPeriod=2021", headers={"Accept": A}, timeout=600)
    if r is not None and r.status_code == 200:
        lines = r.text.splitlines(); print("  righe", len(lines)); 
        for l in lines[:6]: print("   |", l[:300])
        cols = lines[0].split(",")
        rows = list(csv.reader(io.StringIO(r.text)))
        for j, c in enumerate(cols):
            vals = sorted({x[j] for x in rows[1:] if len(x) > j})
            print(f"   {c}: {len(vals)} valori es. {vals[:12]}")
