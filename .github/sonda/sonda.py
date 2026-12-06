import io, re, sys, time, zipfile, json, csv
import requests
S = requests.Session(); S.headers["User-Agent"] = "Mozilla/5.0 (X11; Linux x86_64) dati-comuni/1.0"
def get(u, **k):
    try:
        r = S.get(u, timeout=k.pop("timeout", 180), **k); print(f"-- {r.status_code} {len(r.content)} {u}"); return r
    except Exception as e:
        print(f"-- ERR {e} {u}"); return None
def zhead(r, n=6):
    if not r or r.status_code != 200: return
    z = zipfile.ZipFile(io.BytesIO(r.content))
    for nm in z.namelist()[:5]:
        print("   file:", nm)
        if nm.lower().endswith((".csv", ".txt")):
            t = z.read(nm)[:3000].decode("utf-8", "replace").splitlines()[:n]
            for l in t: print("   |", l[:400])
def sec(t): print("\n########", t)

sec("ISTAT pagina codici comuni")
r = get("https://www.istat.it/classificazione/codici-dei-comuni-delle-province-e-delle-regioni/")
if r is not None:
    for l in sorted(set(re.findall(r'href="([^"]+\.(?:zip|csv|xlsx|xls))"', r.text))): print("   link", l)
sec("POSAS"); zhead(get("https://demo.istat.it/data/posas/POSAS_2025_it_Comuni.zip"))
for y in (2019, 2002): r = get(f"https://demo.istat.it/data/posas/POSAS_{y}_it_Comuni.zip")
sec("D7B"); zhead(get("https://demo.istat.it/data/d7b/D7B2024.csv.zip"))
for y in (2019, 2002): r = get(f"https://demo.istat.it/data/d7b/D7B{y}.csv.zip")
sec("MEF redditi"); zhead(get("https://www1.finanze.gov.it/finanze3/analisi_stat/v_4_0_0/contenuti/Redditi_e_principali_variabili_IRPEF_su_base_comunale_CSV_2023.zip?d=1615465800", headers={"Referer":"https://www1.finanze.gov.it/finanze3/analisi_stat/index.php?search_class%5B0%5D=cCOMUNE&opendata=yes"}), 3)
r = get("https://www1.finanze.gov.it/finanze3/analisi_stat/index.php?search_class%5B0%5D=cCAP&opendata=yes")
if r is not None:
    for l in sorted(set(re.findall(r'(contenuti/[^"\']+\.zip)', r.text)))[:40]: print("   link", l)
r = get("https://www1.finanze.gov.it/finanze3/analisi_stat/index.php?search_class%5B0%5D=cCOMUNE&opendata=yes")
if r is not None:
    for l in sorted(set(re.findall(r'(contenuti/[^"\']+\.zip)', r.text)))[:60]: print("   link", l)
sec("IdroGEO lista"); r = get("https://idrogeo.isprambiente.it/api/pir/comuni")
if r is not None: print("  ", r.text[:600])
r = get("https://idrogeo.isprambiente.it/api/pir/comuni/90047")
if r is not None: print("  ", r.text[:3000])
sec("ISPRA suolo"); r = get("https://www.isprambiente.gov.it/it/attivita/suolo-e-territorio/suolo/il-consumo-di-suolo/i-dati-sul-consumo-di-suolo")
if r is not None:
    for l in sorted(set(re.findall(r'href="([^"]+\.(?:xlsx|zip|csv))"', r.text))): print("   link", l)
sec("DPC sismica"); r = get("https://rischi.protezionecivile.gov.it/it/sismico/attivita/classificazione-sismica/")
if r is not None:
    for l in sorted(set(re.findall(r'(https?://[^"\']+\.(?:csv|xlsx|pdf))', r.text)))[:20]: print("   link", l)
    m = re.findall(r'(https?://[^"\']+classificazione[^"\']+\.csv)', r.text)
    if m:
        c = get(m[0]); print("  ", c.content[:800].decode("utf-8","replace"))
sec("MobilityDB IT")
r = get("https://files.mobilitydatabase.org/feeds_v2.csv")
if r is not None:
    rows = list(csv.DictReader(io.StringIO(r.text)))
    it = [x for x in rows if x["location.country_code"] == "IT" and x["data_type"] == "gtfs"]
    print("   feed gtfs IT:", len(it), "attivi:", sum(1 for x in it if x.get("status") in ("active", "")))
    print("   colonne:", list(rows[0].keys()))
    for x in it:
        if "Sardegna" in x["location.subdivision_name"]: print("   SAR", x["id"], x["provider"], x.get("status"), x["urls.latest"], x["urls.license"])
sec("ECB MIR IT chiavi")
r = get("https://data-api.ecb.europa.eu/service/data/MIR/M.IT.B.A2C..R.A.2250.EUR.N?lastNObservations=1&format=csvdata")
if r is not None:
    for l in r.text.splitlines()[1:]: print("  ", ",".join(l.split(",")[:13])[:200], "|", l.split(",")[32][:120] if len(l.split(","))>32 else "")
sec("ISTAT SDMX strutture")
for df in ["73_67_DF_DCCV_DELITTIPS_9","73_67_DF_DCCV_DELITTIPS_8","DF_DCSS_ABITAZIONI_TV_1","DF_DCSS_ABITAZIONI_TV_2","122_54_DF_DCSC_TUR_1","122_54_DF_DCSC_TUR_7","11_111_DF_DCSC_RESID_CONSTR_1","DF_DCSS_HUDW_2_PROV"]:
    time.sleep(14)
    r = get(f"https://esploradati.istat.it/SDMXWS/rest/dataflow/IT1/{df}/latest?references=datastructure", timeout=300)
    if r is None or r.status_code != 200: continue
    dims = re.findall(r'<structure:Dimension id="([^"]+)"[^>]*position="(\d+)"', r.text)
    dsd = re.findall(r'<structure:DataStructure id="([^"]+)"', r.text)
    print("  ", df, "DSD", dsd, "DIMS", [d for d,_ in sorted(dims, key=lambda x:int(x[1]))])
