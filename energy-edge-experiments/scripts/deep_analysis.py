#!/usr/bin/env python3
"""Full per-request analysis of experiment CSVs.
Run from repo root:  python3 scripts/deep_analysis.py [results/v2]
"""
import csv, statistics, os, glob, sys

base = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'results')
version_dir = sys.argv[1] if len(sys.argv)>1 else sorted(glob.glob(os.path.join(base,'v*')))[-1]
print(f'Analysing: {version_dir}\n')

MODES = ['scheduler','roundrobin','random']
CONDS = ['baseline','stressed']

def pct(data,p):
    s=sorted(data); idx=(p/100)*(len(s)-1); lo=int(idx); hi=min(lo+1,len(s)-1)
    return s[lo]+(idx-lo)*(s[hi]-s[lo])

def stats(v):
    return dict(n=len(v), mean=statistics.mean(v),
                p50=pct(v,50), p75=pct(v,75), p90=pct(v,90),
                p95=pct(v,95), p99=pct(v,99), mx=max(v))

all_data = {}
for mode in MODES:
    for cond in CONDS:
        path = os.path.join(version_dir, f'{mode}_{cond}.csv')
        if not os.path.exists(path): continue
        rows = []
        with open(path) as f:
            for r in csv.DictReader(f):
                r['e2e'] = float(r['e2e_latency_ms'])
                r['inf'] = float(r['infer_latency_ms'])
                rows.append(r)
        all_data[f'{mode}_{cond}'] = rows

SEP = '='*68
for metric, key in [('E2E','e2e'),('INFERENCE','inf')]:
    print(f'\n{SEP}\n{metric} LATENCY PERCENTILES (ms)\n{SEP}')
    for name, rows in all_data.items():
        s = stats([r[key] for r in rows])
        print(f'  {name:<28} n={s["n"]} mean={s["mean"]:.1f} '
              f'p50={s["p50"]:.1f} p90={s["p90"]:.1f} p95={s["p95"]:.1f} p99={s["p99"]:.1f} max={s["mx"]:.1f}')

print(f'\n{SEP}\nPER-NODE INFERENCE LATENCY\n{SEP}')
for name, rows in all_data.items():
    by = {}
    for r in rows: by.setdefault(r['selected_node'],[]).append(r['inf'])
    print(f'  {name}:')
    for nd in sorted(by):
        s = stats(by[nd])
        print(f'    {nd:8s} n={s["n"]:3d} ({100*s["n"]/len(rows):4.1f}%) mean={s["mean"]:.1f} p95={s["p95"]:.1f}')

print(f'\n{SEP}\nBASELINE vs STRESSED — inference p95\n{SEP}')
for mode in MODES:
    b = all_data.get(f'{mode}_baseline')
    s = all_data.get(f'{mode}_stressed')
    if b and s:
        bp = pct([r['inf'] for r in b], 95)
        sp = pct([r['inf'] for r in s], 95)
        print(f'  {mode:<12} base={bp:.1f}  stress={sp:.1f}  delta={sp-bp:+.1f}ms ({100*(sp-bp)/bp:+.1f}%)')

print(f'\n{SEP}\nOUTLIERS (E2E > 300ms)\n{SEP}')
for name, rows in all_data.items():
    out = [r for r in rows if r['e2e'] > 300]
    if out:
        print(f'  {name}: {len(out)}')
        for r in out:
            print(f'    {r["task_id"]} node={r["selected_node"]} e2e={r["e2e"]:.1f} inf={r["inf"]:.1f} overhead={r["e2e"]-r["inf"]:.1f}ms')
