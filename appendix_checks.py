import csv, random
from pathlib import Path
from statistics import mean

root=Path(__file__).resolve().parent
with (root/'results/trials.csv').open() as f:
    rows=list(csv.DictReader(f))
assert len(rows)==20480 and all(int(r['critical'])==int(r['on_time'])+int(r['late']) for r in rows)
cases=[(30,0.,9),(30,0.,11),(30,.05,10),(60,.05,9),(60,.1,0)]
all_cases=[]
for outage,p,delay in cases:
    selected=[r for r in rows if (r['rate'],int(r['outage_s']),float(r['backup_failure_probability']),int(r['delay_s']))==('0.07',outage,p,delay)]
    assert len(selected)==80
    rates=[float(r['on_time_pct']) for r in selected]
    assert len({r['seed'] for r in selected})==80
    rng=random.Random(8800)
    boot=sorted(mean(rng.choices(rates,k=len(rates))) for _ in range(10000))
    all_cases.append(dict(outage_s=outage,backup_unavailability=p,activation_s=delay,n_runs=80,mean_pct=round(mean(rates),4),ci_low_pct=round(boot[250],4),ci_high_pct=round(boot[9749],4),worst_run_pct=round(min(rates),4),runs_ge_99=sum(x>=99 for x in rates)))
with (root/'results/appendix_checks.csv').open('w',newline='') as f:
    w=csv.DictWriter(f,fieldnames=list(all_cases[0]));w.writeheader();w.writerows(all_cases)

