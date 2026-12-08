"""Compute the expected outage-only ceiling and compare with saved simulation."""
import csv
from pathlib import Path

def ceiling(length, activation, probability, deadline=10, cycle=300):
    lost = lambda blackout: max(0, blackout-deadline+1)
    return 100*(1-((1-probability)*lost(min(activation,length))+probability*lost(length))/cycle)

def main():
    rows=[]
    with Path('results/summary.csv').open() as f:
        for row in csv.DictReader(f):
            length,delay=int(row['outage_s']),int(row['delay_s'])
            p=float(row['backup_failure_probability'])
            bound=ceiling(length,delay,p)
            rows.append(dict(row, analytical_ceiling_pct=f'{bound:.6f}',
                excludes_99_in_expectation=bound<99))
    with Path('analytical_bound.csv').open('w', newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

if __name__=='__main__':
    assert abs(ceiling(60,0,.1)-98.3)<1e-12
    assert abs(ceiling(30,11,0)-99.33333333333333)<1e-12
    assert ceiling(30,9,0)==100
    main()
