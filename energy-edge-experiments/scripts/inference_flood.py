#!/usr/bin/env python3
"""Inference-load stressor for ubnt3+ubnt4.
Usage: python3 inference_flood.py --workers 4 --duration 600
"""
import argparse, time, threading, random, signal, json
try:
    import urllib.request as req_lib
except ImportError:
    import urllib2 as req_lib

DEFAULT_NODES    = ['ubnt3:8080', 'ubnt4:8080']
DEFAULT_WORKERS  = 4
DEFAULT_DURATION = 600
TIMEOUT          = 5
STATS_EVERY      = 10

PAYLOADS = {
    'mobilenet_v3': json.dumps({'model':'mobilenet_v3',
        'input':[random.random() for _ in range(224*224*3)]}).encode(),
    'distilbert':   json.dumps({'model':'distilbert',
        'input':'Energy-aware scheduling routes to optimal cluster nodes.'}).encode(),
}

stop_ev   = threading.Event()
lock      = threading.Lock()
total_ok  = total_err = 0
total_lat = 0.0

def worker(node, model):
    global total_ok, total_err, total_lat
    url, payload = f'http://{node}/infer', PAYLOADS[model]
    hdr = {'Content-Type':'application/json'}
    while not stop_ev.is_set():
        t0 = time.time()
        try:
            req_lib.urlopen(req_lib.Request(url,data=payload,headers=hdr),timeout=TIMEOUT).read()
            with lock:
                total_ok  += 1
                total_lat += (time.time()-t0)*1000
        except:
            with lock:
                total_err += 1

def printer(t0):
    prev = 0
    while not stop_ev.is_set():
        time.sleep(STATS_EVERY)
        if stop_ev.is_set(): break
        with lock: ok, err, avg = total_ok, total_err, (total_lat/total_ok if total_ok else 0)
        rps = (ok-prev)/STATS_EVERY
        print(f'  [{time.time()-t0:5.0f}s] ok={ok:5d} err={err:3d} {rps:.1f}/s avg={avg:.1f}ms', flush=True)
        prev = ok

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--nodes',    nargs='+', default=DEFAULT_NODES)
    ap.add_argument('--workers',  type=int,  default=DEFAULT_WORKERS)
    ap.add_argument('--duration', type=int,  default=DEFAULT_DURATION)
    a = ap.parse_args()
    signal.signal(signal.SIGINT,  lambda s,f: stop_ev.set())
    signal.signal(signal.SIGTERM, lambda s,f: stop_ev.set())
    t0 = time.time()
    models = list(PAYLOADS.keys())
    print(f'[flood] {a.workers} workers x {len(a.nodes)} nodes -> {a.nodes}', flush=True)
    for node in a.nodes:
        for i in range(a.workers):
            threading.Thread(target=worker, args=(node, models[i%2]), daemon=True).start()
    threading.Thread(target=printer, args=(t0,), daemon=True).start()
    while time.time() < t0+a.duration and not stop_ev.is_set():
        time.sleep(1)
    stop_ev.set()
    avg = (total_lat/total_ok) if total_ok else 0
    print(f'[flood] Done {time.time()-t0:.0f}s ok={total_ok} err={total_err} avg={avg:.1f}ms')

if __name__=='__main__': main()
