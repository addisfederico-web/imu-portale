import cProfile, glob, io, os, pstats, sys, time, signal
sys.path.insert(0, os.getcwd())
import estrai_aliquote_imu as e
pdfs = sorted(glob.glob("atti_imu_delibere/**/*.pdf", recursive=True))[:24]
print("PDF:", len(pdfs), flush=True)
class Lento(Exception): pass
def h(*a): raise Lento()
signal.signal(signal.SIGALRM, h)
for p in pdfs:
    pr = cProfile.Profile(); t = time.time(); esito = "ok"
    signal.alarm(240)
    try:
        pr.enable(); r = e.elabora_singolo_pdf((p, {}, "2022")); pr.disable()
    except Lento:
        pr.disable(); esito = "OLTRE 240s"
    signal.alarm(0)
    dt = time.time() - t
    print(f"{dt:7.1f}s {esito} {os.path.getsize(p)//1024}KB {p.split('/')[-1]} metodo={r[1].get('metodo') if esito=='ok' and r else '-'}", flush=True)
    if dt > 20:
        s = io.StringIO(); pstats.Stats(pr, stream=s).sort_stats("cumulative").print_stats(18); print(s.getvalue()[-3500:], flush=True)
