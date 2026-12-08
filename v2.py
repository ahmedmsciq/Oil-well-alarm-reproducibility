"""Critical alarm deadline audit, using V1 synthetic traces and unit-slot service."""
import argparse
import csv
import heapq
import json
from collections import deque
from itertools import product
from pathlib import Path
from statistics import mean

from baseline import DEADLINES, DURATION, generate, simulate, write_csv

RATES = (0.03, 0.07)
OUTAGES = (0, 10, 30, 60)
PRIMARY_CAPACITIES = (1, 2)
BACKUP_DELAYS = (0, 3, 8, 15, 25)
TARGET_PCT = 99.0
DEADLINE = DEADLINES["critical"]


def exact_critical(arrivals, slots, deadline=DEADLINE):
    """Maximum critical completions on time. Slots indexed by service start."""
    queue = deque()
    served = set()
    for second, capacity in enumerate(slots):
        if second < len(arrivals):
            queue.extend(a for a in arrivals[second] if a[2] == "critical")
        while queue and queue[0][0] + deadline <= second:
            queue.popleft()
        for _ in range(min(capacity, len(queue))):
            issued, well, _ = queue.popleft()
            served.add((issued, well))
    return served


def deadline_policy(arrivals, slots, end):
    """Prioritize eligible critical, then eligible routine, then overdue records."""
    critical, routine, overdue = deque(), deque(), []
    on_time = {"critical": 0, "routine": 0}
    for second in range(end):
        if second < len(arrivals):
            for alarm in arrivals[second]:
                (critical if alarm[2] == "critical" else routine).append(alarm)
        for queue, deadline in ((critical, DEADLINE), (routine, DEADLINES["routine"])):
            while queue and queue[0][0] + deadline <= second:
                heapq.heappush(overdue, queue.popleft())
        for _ in range(slots[second]):
            if critical:
                critical.popleft()
                on_time["critical"] += 1
            elif routine:
                routine.popleft()
                on_time["routine"] += 1
            elif overdue:
                heapq.heappop(overdue)
            else:
                break
    return on_time


def service_slots(unavailable, primary_capacity, starts, duration, backup_delay, end):
    slots = [0 if t in unavailable else primary_capacity for t in range(end)]
    if backup_delay is not None:
        for start in starts:
            for second in range(start + backup_delay, start + duration):
                slots[second] = 1
    return slots


def counts_by_severity(completed):
    return {kind: sum(t - a <= deadline for a, _, s, t in completed if s == kind)
            for kind, deadline in DEADLINES.items()}


def verify_exact():
    def brute(jobs, slots, t=0, used=frozenset()):
        if t == len(slots):
            return len(used)
        eligible = [i for i, r in enumerate(jobs) if i not in used and r <= t < r + 2]
        from itertools import combinations
        return max(brute(jobs, slots, t + 1, used.union(group))
                   for k in range(min(len(eligible), slots[t]) + 1)
                   for group in combinations(eligible, k))
    checked = 0
    for release in product(range(3), repeat=3):
        arrivals = [[(t, i, "critical") for i, r in enumerate(release) if r == t] for t in range(3)]
        for slots in product(range(3), repeat=4):
            assert len(exact_critical(arrivals, slots, 2)) == brute(release, slots)
            checked += 1
    return checked


def run(out, seeds):
    out.mkdir(parents=True, exist_ok=True)
    trials, summary, decisions = [], [], []
    end = DURATION + max(DEADLINES.values())
    options = [("primary_only", None)] + [(f"backup_delay_{d}s", d) for d in BACKUP_DELAYS]
    for rate, duration, capacity in product(RATES, OUTAGES, PRIMARY_CAPACITIES):
        group = []
        for seed in range(1, seeds + 1):
            arrivals, unavailable, starts = generate(seed, rate, duration)
            totals = {kind: sum(a[2] == kind for batch in arrivals for a in batch) for kind in DEADLINES}
            fifo = counts_by_severity(simulate(arrivals, unavailable, capacity, "fifo"))
            priority = counts_by_severity(simulate(arrivals, unavailable, capacity, "critical_first"))
            for option, delay in options:
                slots = service_slots(unavailable, capacity, starts, duration, delay, end)
                prefix = [0]
                for count in slots:
                    prefix.append(prefix[-1] + count)
                no_slot = sum(prefix[a + DEADLINE] == prefix[a]
                              for batch in arrivals for a, _, kind in batch if kind == "critical")
                ceiling = len(exact_critical(arrivals, slots))
                achieved = deadline_policy(arrivals, slots, end)
                assert ceiling == achieved["critical"]
                reference = priority["critical"] if delay is None else achieved["critical"]
                assert 0 <= ceiling - reference <= totals["critical"] - no_slot
                assert totals["critical"] >= no_slot + ceiling
                group.append(dict(rate_per_well_s=rate, outage_s=duration, capacity_per_s=capacity,
                    seed=seed, option=option, critical=totals["critical"], routine=totals["routine"],
                    fifo_primary_on_time=fifo["critical"], priority_primary_on_time=priority["critical"],
                    priority_primary_routine_on_time=priority["routine"], no_slot=no_slot,
                    capacity_conflict=totals["critical"]-no_slot-ceiling, ceiling=ceiling,
                    policy_gap=ceiling-reference, deadline_policy_on_time=achieved["critical"],
                    deadline_policy_routine_on_time=achieved["routine"]))
        trials.extend(group)
        options_summary = []
        for option, _ in options:
            records = [r for r in group if r["option"] == option]
            def pct(field, denominator="critical"):
                return mean(100*r[field]/r[denominator] for r in records)
            row = dict(rate_per_well_s=rate,outage_s=duration,capacity_per_s=capacity,option=option,
                       fifo_primary_pct=pct("fifo_primary_on_time"), priority_primary_pct=pct("priority_primary_on_time"),
                       priority_primary_routine_pct=pct("priority_primary_routine_on_time","routine"),
                       ceiling_pct=pct("ceiling"), no_slot_pct=pct("no_slot"),capacity_conflict_pct=pct("capacity_conflict"),
                       policy_gap_pct=pct("policy_gap"), deadline_policy_routine_pct=pct("deadline_policy_routine_on_time","routine"),
                       worst_seed_ceiling_pct=min(100*r["ceiling"]/r["critical"] for r in records))
            options_summary.append(row)
            summary.append({k:round(v,3) if k.endswith("_pct") else v for k,v in row.items()})
        primary = options_summary[0]
        qualifying = [r["option"] for r in options_summary if r["ceiling_pct"] >= TARGET_PCT]
        decisions.append(dict(rate_per_well_s=rate,outage_s=duration,capacity_per_s=capacity,
                       primary_ceiling_pct=round(primary["ceiling_pct"],3), target_pct=TARGET_PCT,
                       first_tested_option_meeting_target=qualifying[0] if qualifying else "none",
                       all_tested_options_meeting_target=";".join(qualifying)))
    write_csv(out/"trials.csv", trials)
    write_csv(out/"summary.csv", summary)
    write_csv(out/"decision_99.csv", decisions)
    (out/"config.json").write_text(json.dumps(dict(seeds=seeds, rates=RATES, outage_seconds=OUTAGES,
        primary_messages_per_s=PRIMARY_CAPACITIES, backup_activation_seconds=BACKUP_DELAYS,
        backup_messages_per_s=1, synthetic_target_pct=TARGET_PCT, deadlines_s=DEADLINES),indent=2)+"\n")
    if seeds == 40:
        with Path(__file__).with_name("v1_summary.csv").open() as handle:
            original = [r for r in csv.DictReader(handle) if r["severity"] == "critical"]
        for label, rate, duration, cap in [
            ("nominal",.03,0,1),("high_load_only",.07,0,1),("brief_outages",.03,10,1),
            ("long_outages",.03,30,1),("high_load_and_outages",.07,30,1),("high_load_extra_capacity",.07,30,2)]:
            row = next(r for r in summary if (r["rate_per_well_s"],r["outage_s"],r["capacity_per_s"],r["option"]) ==
                       (rate,duration,cap,"primary_only"))
            for policy, field in [("fifo","fifo_primary_pct"),("critical_first","priority_primary_pct")]:
                expected = next(float(r["mean_on_time_pct"]) for r in original if (r["scenario"],r["policy"])==(label,policy))
                assert row[field] == expected, (label, policy)
        print("All 12 overlapping V1 critical rates reproduced.")
    print(f"Completed {len(decisions)} scenarios, {seeds} seeds and {len(trials)} scenario/seed/path records.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seeds", type=int, default=40)
    parser.add_argument("--output", type=Path, default=Path("results"))
    args = parser.parse_args()
    if args.seeds < 1:
        parser.error("seeds must be positive")
    print(f"Exact scheduler verified against {verify_exact()} exhaustive small instances.", flush=True)
    run(args.output, args.seeds)
