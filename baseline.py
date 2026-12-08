"""Synthetic alarm scheduling experiment. Python 3.10+, standard library only."""
import argparse
import csv
import gzip
import json
import math
import random
from collections import Counter, deque
from pathlib import Path
from statistics import mean

DURATION = 3600
WELLS = 12
CRITICAL_PROBABILITY = 0.15
DEADLINES = {"critical": 10, "routine": 60}
SCENARIOS = {
    "nominal": (0.03, 0, 1),
    "high_load_only": (0.07, 0, 1),
    "brief_outages": (0.03, 10, 1),
    "long_outages": (0.03, 30, 1),
    "high_load_and_outages": (0.07, 30, 1),
    "high_load_extra_capacity": (0.07, 30, 2),
}
POLICIES = ("fifo", "critical_first", "critical_first_edf")


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def percentile(values, probability):
    ordered = sorted(values)
    return ordered[max(0, math.ceil(probability * len(ordered)) - 1)]


def generate(seed, rate, outage_duration):
    traffic_rng = random.Random(seed)
    outage_rng = random.Random(seed + 100_000)
    arrivals = []
    for second in range(DURATION):
        alarms = []
        for well in range(WELLS):
            if traffic_rng.random() < rate:
                severity = "critical" if traffic_rng.random() < CRITICAL_PROBABILITY else "routine"
                alarms.append((second, well, severity))
        arrivals.append(alarms)
    starts = [
        window + outage_rng.randrange(30, 240)
        for window in range(0, DURATION, 300)
    ] if outage_duration else []
    unavailable = {second for start in starts for second in range(start, start + outage_duration)}
    return arrivals, unavailable, starts


def simulate(arrivals, unavailable, capacity, policy):
    pending = deque()
    critical = deque()
    routine = deque()
    completed = []
    second = 0
    while second < len(arrivals) or pending or critical or routine:
        if second < len(arrivals):
            for alarm in arrivals[second]:
                if policy == "critical_first":
                    (critical if alarm[2] == "critical" else routine).append(alarm)
                else:
                    pending.append(alarm)
        if second not in unavailable:
            for _ in range(capacity):
                if policy == "critical_first":
                    queue = critical or routine
                    if not queue:
                        break
                    alarm = queue.popleft()
                elif not pending:
                    break
                elif policy == "critical_first_edf":
                    alarm = min(pending, key=lambda a: (a[2] != "critical", a[0] + DEADLINES[a[2]], a[1]))
                    pending.remove(alarm)
                else:
                    alarm = pending.popleft()
                completed.append((*alarm, second + 1))
        second += 1
    return completed


def paired_ci(differences):
    rng = random.Random(20261206)
    boot = [mean(rng.choices(differences, k=len(differences))) for _ in range(3000)]
    return [round(percentile(boot, p), 3) for p in (0.025, 0.975)]


def run(output, seeds):
    output.mkdir(parents=True, exist_ok=True)
    trials, outages, summaries = [], [], []
    with gzip.open(output / "events.csv.gz", "wt", newline="", encoding="utf-8") as handle:
        events = csv.writer(handle)
        events.writerow(["scenario","seed","policy","well","severity","issued_s","received_s","latency_s","within_deadline"])
        for scenario, (rate, outage_duration, capacity) in SCENARIOS.items():
            for seed in range(1, seeds + 1):
                arrivals, unavailable, starts = generate(seed, rate, outage_duration)
                outages.extend(dict(scenario=scenario, seed=seed, start_s=s, end_exclusive_s=s+outage_duration) for s in starts)
                for policy in POLICIES:
                    completed = simulate(arrivals, unavailable, capacity, policy)
                    assert sorted(tuple(a) for batch in arrivals for a in batch) == sorted(row[:3] for row in completed)
                    assert all((received - 1 not in unavailable and received > issued) for issued, _, _, received in completed)
                    assert all(count <= capacity for count in Counter(row[3] for row in completed).values())
                    for issued, well, severity, received in completed:
                        delay = received - issued
                        events.writerow([scenario,seed,policy,well,severity,issued,received,delay,int(delay <= DEADLINES[severity])])
                    for severity, deadline in DEADLINES.items():
                        delays = [received - issued for issued, _, group, received in completed if group == severity]
                        on_time = sum(delay <= deadline for delay in delays)
                        trials.append(dict(scenario=scenario,seed=seed,policy=policy,severity=severity,
                                           alarms=len(delays),on_time=on_time,late=len(delays)-on_time,
                                           on_time_pct=100*on_time/len(delays),median_delay_s=percentile(delays,.5),
                                           p95_delay_s=percentile(delays,.95)))
            for severity in DEADLINES:
                subset = [r for r in trials if r["scenario"] == scenario and r["severity"] == severity]
                baseline = {r["seed"]:r["on_time_pct"] for r in subset if r["policy"] == "fifo"}
                for policy in POLICIES:
                    group = [r for r in subset if r["policy"] == policy]
                    delta = [r["on_time_pct"] - baseline[r["seed"]] for r in group]
                    low, high = paired_ci(delta)
                    summaries.append(dict(scenario=scenario,severity=severity,policy=policy,alarms=sum(r["alarms"] for r in group),
                                          late=sum(r["late"] for r in group),mean_on_time_pct=round(mean(r["on_time_pct"] for r in group),3),
                                          mean_trial_p95_s=round(mean(r["p95_delay_s"] for r in group),3),
                                          delta_vs_fifo_pp=round(mean(delta),3),ci95_low_pp=low,ci95_high_pp=high))
    write_csv(output / "summary.csv", summaries)
    write_csv(output / "trials.csv", trials)
    write_csv(output / "outages.csv", outages)
    (output / "config.json").write_text(json.dumps(dict(duration_s=DURATION,wells=WELLS,seeds=seeds,
        critical_probability=CRITICAL_PROBABILITY,deadlines_s=DEADLINES,scenario_fields=["alarm_probability_per_well_per_second",
        "outage_duration_s","messages_per_available_second"],scenarios=SCENARIOS),indent=2)+"\n")
    print(f"Finished {len(SCENARIOS)} scenarios, {seeds} seeds, {len(POLICIES)} policies, {len(trials)} class-level trial records.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("results"))
    parser.add_argument("--seeds", type=int, default=40)
    args = parser.parse_args()
    if args.seeds < 1:
        parser.error("--seeds must be positive")
    run(args.output, args.seeds)
