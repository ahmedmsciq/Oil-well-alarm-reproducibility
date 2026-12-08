"""Sensitivity to backup activation delay and simultaneous link outages."""
import csv
import json
import random
from itertools import product
from pathlib import Path
from statistics import mean

from baseline import DURATION, generate, write_csv
from v2 import DEADLINE, exact_critical

RATES = (0.03, 0.07)
OUTAGES = (30, 60)
FAILURE_PROBABILITIES = (0.0, 0.01, 0.05, 0.10)
DELAYS = range(16)
SEEDS = range(1, 81)
TARGET = 99.0


def evaluate(arrivals, down, starts, duration, delay, unavailable_backup):
    slots = [int(t not in down) for t in range(DURATION + DEADLINE)]
    for start, failed in zip(starts, unavailable_backup):
        if not failed:
            for t in range(start + delay, start + duration):
                slots[t] = 1
    return len(exact_critical(arrivals, slots))


def main():
    out = Path("results")
    out.mkdir(exist_ok=True)
    trials, summaries, decisions = [], [], []
    for rate, duration in product(RATES, OUTAGES):
        grid = {(p, delay): [] for p, delay in product(FAILURE_PROBABILITIES, DELAYS)}
        for seed in SEEDS:
            arrivals, down, starts = generate(seed, rate, duration)
            critical = sum(a[2] == "critical" for batch in arrivals for a in batch)
            rng = random.Random(300_000 + seed)
            draws = [rng.random() for _ in starts]
            for probability in FAILURE_PROBABILITIES:
                failed = [u < probability for u in draws]
                previous = critical
                for delay in DELAYS:
                    on_time = evaluate(arrivals, down, starts, duration, delay, failed)
                    assert on_time <= previous
                    previous = on_time
                    row = dict(rate=rate, outage_s=duration, backup_failure_probability=probability,
                               delay_s=delay, seed=seed, critical=critical, on_time=on_time,
                               late=critical-on_time, both_down_events=sum(failed),
                               on_time_pct=100*on_time/critical)
                    trials.append(row)
                    grid[probability, delay].append(row)
                    if probability:
                        assert on_time <= grid[0.0, delay][-1]["on_time"]
        for probability in FAILURE_PROBABILITIES:
            max_mean = max_holdout = max_every = None
            for delay in DELAYS:
                group = grid[probability, delay]
                scores = [r["on_time_pct"] for r in group]
                overall = mean(scores)
                holdout = mean(scores[40:])
                if overall >= TARGET:
                    max_mean = delay
                if holdout >= TARGET:
                    max_holdout = delay
                if min(scores) >= TARGET:
                    max_every = delay
                summaries.append(dict(rate=rate,outage_s=duration,backup_failure_probability=probability,
                                      delay_s=delay,mean_pct=round(overall,4),seed_1_to_40_pct=round(mean(scores[:40]),4),
                                      seed_41_to_80_pct=round(holdout,4),worst_seed_pct=round(min(scores),4),
                                      seeds_meeting_target=sum(x>=TARGET for x in scores)))
            decisions.append(dict(rate=rate,outage_s=duration,backup_failure_probability=probability,
                                  max_tested_delay_mean_s=max_mean,max_tested_delay_holdout_mean_s=max_holdout,
                                  max_tested_delay_every_seed_s=max_every))
    with Path("v2_summary.csv").open() as f:
        for old in csv.DictReader(f):
            if (old["option"] not in ("backup_delay_0s","backup_delay_3s","backup_delay_8s","backup_delay_15s")
                or int(old["capacity_per_s"]) != 1 or int(old["outage_s"]) not in OUTAGES):
                continue
            condition = (float(old["rate_per_well_s"]),int(old["outage_s"]),0.0,int(old["option"].split("_")[-1][:-1]))
            found = next(r for r in summaries if (r["rate"],r["outage_s"],r["backup_failure_probability"],r["delay_s"])==condition)
            assert abs(found["seed_1_to_40_pct"]-float(old["ceiling_pct"])) <= .00055
    write_csv(out/"trials.csv", trials)
    write_csv(out/"summary.csv", summaries)
    write_csv(out/"activation_limits.csv", decisions)
    (out/"config.json").write_text(json.dumps(dict(rates=RATES,outages_s=OUTAGES,
        both_down_probability_per_outage=FAILURE_PROBABILITIES,activation_delays_s=list(DELAYS),
        seeds=[1,80],target_pct=TARGET,deadline_s=DEADLINE,capacity_per_second=1),indent=2)+"\n")
    print(f"{len(trials)} trials. V2 overlap and monotonicity verified.")


if __name__ == "__main__":
    main()
