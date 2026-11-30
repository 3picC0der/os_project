"""Run every experiment with the C simulator and summarise the results.

Usage (from the project root, after `make`):
    python3 analysis/run_experiments.py

What it does
  1. Generates the seeded traces with bin/vmgen (saved in traces/) and, the
     first time, converts the MSR Cambridge traces in data/ to CSV.
  2. Runs bin/vmsim compare on every trace (FIFO, LRU, CLOCK, FIFO-R, FIFO-RD).
  3. Writes CSV tables and results/results.md.
  4. Draws the charts in results/figures/.

The C program does all of the simulation; this script only runs it,
averages across seeds (mean and sample standard deviation) and plots.

Experiments
  A. Replication of the paper: Zipf, five MSR block traces, cache sizes
     0.1%, 1% and 10% of the distinct pages. Metric: fault-rate reduction vs FIFO.
  B. The paper's footnote 2 (our contribution): workloads whose working sets
     shift 1-25 times per process, over a range of memory sizes. Where does
     FIFO-R lose to LRU, and does FIFO-RD (FIFO-R + phase demotion) fix it?
     Also: how accurately the phase-change rule finds the real changes.
  C. The proposal's thrashing-warning heuristic on the changing-locality trace.
"""
import csv
import io
import os
import statistics
import subprocess
import sys
import tempfile

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TRACES = os.path.join(ROOT, "traces")
DATA = os.path.join(ROOT, "data")
RESULTS = os.path.join(ROOT, "results")
FIGURES = os.path.join(RESULTS, "figures")
LOGS = os.path.join(RESULTS, "logs")
VMSIM = os.path.join(ROOT, "bin", "vmsim")
VMGEN = os.path.join(ROOT, "bin", "vmgen")

SEEDS = [11, 23, 47]
POLICIES = ["FIFO", "LRU", "CLOCK", "FIFO-R", "FIFO-RD"]
SIZES = ["0.1%", "1%", "10%"]            # the paper's 0.1% and 10% of distinct pages, plus 1%
SMALL_FRAMES = ["2", "3", "4", "8"]      # frame counts from our proposal
MSR_TRACES = ["hm_0", "prn_0", "proj_0", "usr_2", "web_2"]   # data/msr_<name>.oracleGeneral.zst
HM0_SIZES = ["0.03%", "0.1%", "0.3%", "1%", "3%", "10%"]
PAPER_LRU_HM0 = 0.5263                   # HotOS'23 Table 2, LRU miss ratio on MSR hm_0 at 0.1%

# Workload parameters (also recorded in results/workloads.csv).
ZIPF_ARGS = ["-n", "4", "-r", "25000", "-p", "1000", "-a", "0.9", "-w", "0.3"]
PROCS, PAGES = 4, 1000                   # 4 processes, 1,000 pages per phase each
PHASES = [1, 2, 5, 10, 25]               # working-set phases per process (1 = no shift)
SHIFT_K = 10                             # the shift workload used in the replication tables
SWEEP_FRAMES = ["100", "200", "400", "1000", "2000", "3000"]   # one phase of all 4 = 4,000 pages
PHASE_WS = [3, 4, 5, 6, 8, 12, 16]       # middle-phase working-set sizes, F = 4

# Colors: one fixed categorical slot per policy (validated palette), never re-assigned.
COLOR = {"FIFO": "#2a78d6", "LRU": "#eb6834", "CLOCK": "#1baf7a",
         "FIFO-R": "#eda100", "FIFO-RD": "#e87ba4"}
INK, SECONDARY, MUTED, GRID, BASE = "#0b0b0b", "#52514e", "#898781", "#e1e0d9", "#c3c2b7"
# Diverging map for "better / worse than LRU": red - gray - blue.
DIVERGING = LinearSegmentedColormap.from_list("worse_better", ["#e34948", "#f0efec", "#2a78d6"])


def sh(args, out_path=None):
    """Runs a command; returns (stdout, stderr). Writes stdout to a file if asked."""
    proc = subprocess.run(args, check=True, capture_output=True, text=True)
    if out_path:
        with open(out_path, "w") as f:
            f.write(proc.stdout)
    return proc.stdout, proc.stderr


def compare(trace, frames):
    """Runs all policies on one trace; returns the rows and any FIFO-anomaly lines."""
    out, err = sh([VMSIM, "compare", trace, ",".join(frames)])
    rows = list(csv.DictReader(io.StringIO(out)))
    for row, label in zip(rows, frames * len(POLICIES)):   # rows come policy by policy
        row["size"] = label
    return rows, [line for line in err.splitlines() if line]


def write_csv(name, rows):
    with open(os.path.join(RESULTS, name), "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def mean_sd(values):
    return statistics.mean(values), (statistics.stdev(values) if len(values) > 1 else 0.0)


# ---------------------------------------------------------------- traces

def zipf_trace(seed):
    return os.path.join(TRACES, f"zipf_seed{seed}.csv")


def shift_trace(k, seed):
    """k = 1 (no shift) is byte-for-byte the Zipf trace, so that file is reused."""
    return zipf_trace(seed) if k == 1 else os.path.join(TRACES, f"shift_k{k}_seed{seed}.csv")


def msr_trace(name):
    return os.path.join(DATA, f"msr_{name}.csv")


def make_traces():
    os.makedirs(TRACES, exist_ok=True)
    manifest = []

    def gen(path, args):
        sh([VMGEN] + args, path)
        manifest.append({"trace": os.path.relpath(path, ROOT), "command": " ".join(["vmgen"] + args)})

    for seed in SEEDS:
        gen(zipf_trace(seed), ["zipf", "-s", str(seed)] + ZIPF_ARGS)
        for k in PHASES[1:]:
            gen(shift_trace(k, seed), ["shift", "-s", str(seed)] + ZIPF_ARGS + ["-k", str(k)])
    for ws in PHASE_WS:
        gen(os.path.join(TRACES, f"phase_ws{ws}.csv"), ["phase", "-p", str(ws)])
    write_csv("workloads.csv", manifest)

    for name in MSR_TRACES:                  # real traces: convert once, CSV is not committed
        zst = os.path.join(DATA, f"msr_{name}.oracleGeneral.zst")
        if not os.path.exists(msr_trace(name)) and os.path.exists(zst):
            print(f"converting MSR {name} (first run only)...")
            subprocess.run([sys.executable, os.path.join(ROOT, "tools", "msr_to_trace.py"),
                            zst, msr_trace(name)], check=True)


# ---------------------------------------------------------------- experiments

def run_replication():
    """Experiment A: all policies on Zipf, the k = 10 shift workload, MSR and Belady's trace."""
    jobs = []
    for seed in SEEDS:
        jobs.append(("zipf", seed, zipf_trace(seed), SMALL_FRAMES + SIZES))
        jobs.append(("shift", seed, shift_trace(SHIFT_K, seed), SMALL_FRAMES + SIZES))
    for name in MSR_TRACES:
        if os.path.exists(msr_trace(name)):
            jobs.append((f"msr_{name}", "-", msr_trace(name), HM0_SIZES if name == "hm_0" else SIZES))
        else:
            print(f"note: data/msr_{name}.oracleGeneral.zst missing; see README. Skipping it.")
    jobs.append(("belady", "-", os.path.join(TRACES, "belady.csv"), SMALL_FRAMES))

    rows, anomalies = [], []
    for workload, seed, path, frames in jobs:
        print(f"A: {workload} seed {seed} ...", flush=True)
        result, anomaly = compare(path, frames)
        for r in result:
            r.update(workload=workload, seed=seed)
        rows += result
        anomalies += [f"{workload} (seed {seed}): {a}" for a in anomaly]
    write_csv("all_runs.csv", rows)
    with open(os.path.join(RESULTS, "fifo_anomalies.txt"), "w") as f:
        f.write("\n".join(anomalies) + "\n" if anomalies else "none\n")
    return rows


def run_footnote2():
    """Experiment B: phases per process x memory size, 3 seeds each."""
    rows = []
    for k in PHASES:
        for seed in SEEDS:
            print(f"B: {k} phases, seed {seed} ...", flush=True)
            result, _ = compare(shift_trace(k, seed), SWEEP_FRAMES)
            for r in result:
                r.update(phases_per_proc=k, seed=seed)
            rows += result
    write_csv("footnote2_runs.csv", rows)
    return rows


def run_detector_accuracy():
    """How well does the phase-change rule find the real changes in the shift traces?

    vmgen shift gives each phase PAGES fresh pages, so the true phase of a reference
    is page // PAGES. A detection counts as found if it comes within 100 of that
    process's references after a true change; any other detection is a false alarm."""
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        for k in PHASES:
            true = found = alarms = 0
            delays = []
            for seed in SEEDS:
                prefix = os.path.join(tmp, f"k{k}_{seed}")
                sh([VMSIM, "run", "-p", "lru", "-f", "100", "-l", prefix, shift_trace(k, seed)])
                count, phase, changes, detected = {}, {}, {}, {}
                with open(prefix + "_steps.csv") as f:
                    for r in csv.DictReader(f):
                        pid, ph = r["pid"], int(r["page"]) // PAGES
                        count[pid] = count.get(pid, 0) + 1
                        if pid in phase and phase[pid] != ph:
                            changes.setdefault(pid, []).append(count[pid])
                        phase[pid] = ph
                        if r["phase_change"] == "1":
                            detected.setdefault(pid, []).append(count[pid])
                for pid in count:
                    left = list(detected.get(pid, []))
                    for c in changes.get(pid, []):
                        true += 1
                        match = next((d for d in left if c <= d < c + 100), None)
                        if match is not None:
                            found += 1
                            delays.append(match - c + 1)
                            left.remove(match)
                    alarms += len(left)
            rows.append({"phases_per_proc": k, "true_changes": true, "found": found,
                         "missed": true - found, "false_alarms": alarms,
                         "median_delay_refs": f"{statistics.median(delays):g}" if delays else "",
                         "max_delay_refs": max(delays) if delays else ""})
    write_csv("detector_accuracy.csv", rows)
    return rows


def run_warning_onset():
    """Experiment C: warning onset and clearance vs. middle-phase working-set size (F = 4)."""
    rows = []
    for ws in PHASE_WS:
        trace = os.path.join(TRACES, f"phase_ws{ws}.csv")
        for policy in POLICIES:
            prefix = os.path.join(LOGS, f"phase_ws{ws}_{policy}")
            sh([VMSIM, "run", "-p", policy.lower(), "-f", "4", "-l", prefix, trace])
            with open(prefix + "_warnings.csv") as f:
                events = list(csv.DictReader(f))
            on = next((int(e["step"]) for e in events if e["event"] == "ON"), None)
            off = next((int(e["step"]) for e in events if e["event"] == "OFF"
                        and on and int(e["step"]) > on), None)
            rows.append({"ws": ws, "policy": policy,
                         "warning_on_step": on or "", "warning_off_step": off or "",
                         "refs_into_phase2_until_on": on - 80 if on else "",
                         "refs_into_phase3_until_off": off - 240 if off else ""})
    write_csv("warning_onset.csv", rows)
    return rows


# ---------------------------------------------------------------- summaries

def family(workload):
    """MSR traces are grouped as one family; the rest are their own."""
    return "msr" if workload.startswith("msr_") else workload


def reductions(rows, fam, size, policy, base="FIFO"):
    """Per-run fault-rate reduction of `policy` relative to `base` (the paper's metric)."""
    rate = {(r["workload"], r["seed"], r["size"], r["policy"]): float(r["fault_rate"]) for r in rows}
    out = []
    for (w, seed, s, p), x in rate.items():
        if family(w) == fam and s == size and p == policy:
            b = rate[(w, seed, s, base)]
            out.append((b - x) / b if b else 0.0)
    return out


def summarise(rows):
    """Mean +- sd across seeds for every workload, size and policy."""
    groups = {}
    for r in rows:
        groups.setdefault((r["workload"], r["size"], r["policy"]), []).append(r)
    fifo = {(r["workload"], r["seed"], r["size"]): float(r["fault_rate"])
            for r in rows if r["policy"] == "FIFO"}
    summary = []
    for (workload, size, policy), items in groups.items():
        rate_m, rate_sd = mean_sd([float(r["fault_rate"]) for r in items])
        red_m, red_sd = mean_sd([(fifo[(workload, r["seed"], size)] - float(r["fault_rate"]))
                                 / fifo[(workload, r["seed"], size)] for r in items])
        avg = lambda col: statistics.mean(float(r[col]) for r in items)  # noqa: E731
        summary.append({
            "workload": workload, "size": size, "frames": items[0]["frames"],
            "policy": policy, "runs": len(items),
            "fault_rate_mean": f"{rate_m:.4f}", "fault_rate_sd": f"{rate_sd:.4f}",
            "reduction_vs_fifo_mean": f"{red_m:.4f}", "reduction_vs_fifo_sd": f"{red_sd:.4f}",
            "page_ins_mean": f"{avg('page_ins'):.0f}",
            "evict_writebacks_mean": f"{avg('evict_writebacks'):.0f}",
            "completion_flushes_mean": f"{avg('completion_flushes'):.0f}",
            "warn_steps_mean": f"{avg('warn_steps'):.0f}",
            "phase_changes": items[0]["phase_changes"],
        })
    write_csv("summary.csv", summary)
    return summary


def wins(rows, a, b, fam, size):
    """In how many runs of a family/size does policy `a` have a lower fault rate than `b`?"""
    rate = {(r["workload"], r["seed"], r["policy"]): float(r["fault_rate"])
            for r in rows if family(r["workload"]) == fam and r["size"] == size}
    runs = [(w, seed) for (w, seed, p) in rate if p == a]
    return sum(rate[(w, seed, a)] < rate[(w, seed, b)] for w, seed in runs), len(runs)


def summarise_footnote2(rows):
    """Mean fault rate per (phases, frames, policy); change vs LRU; detected phase changes."""
    cells = []
    for k in PHASES:
        for frames in SWEEP_FRAMES:
            def mean_rate(policy):
                return statistics.mean(float(r["fault_rate"]) for r in rows
                                       if r["phases_per_proc"] == k and r["frames"] == frames
                                       and r["policy"] == policy)
            lru = mean_rate("LRU")
            cell = {"phases_per_proc": k, "frames": frames}
            for p in POLICIES:
                cell[f"{p}_fault_rate"] = f"{mean_rate(p):.4f}"
            for p in ["FIFO-R", "FIFO-RD"]:
                cell[f"{p}_vs_LRU_pct"] = f"{100 * (lru - mean_rate(p)) / lru:+.2f}"
            detected = [int(r["phase_changes"]) for r in rows if r["phases_per_proc"] == k
                        and r["frames"] == frames and r["policy"] == "LRU"]
            cell["true_phase_changes"] = PROCS * (k - 1)
            cell["detected_phase_changes_mean"] = f"{statistics.mean(detected):.1f}"
            cells.append(cell)
    write_csv("footnote2.csv", cells)
    return cells


def find(summary, workload, size, policy):
    return next((x for x in summary if x["workload"] == workload and x["size"] == size
                 and x["policy"] == policy), None)


def write_markdown(summary, rows, f2, accuracy, onset):
    lines = ["# Results", "",
             "Generated by `analysis/run_experiments.py`. Fault rate = faults / references "
             "(the paper's miss ratio). Synthetic workloads: mean ± sample SD over seeds 11, 23 "
             "and 47. MSR traces are single real traces. Page-ins, eviction write-backs and "
             "completion flushes are counted separately. Phase changes are detected from the "
             "references alone, so the count is the same for every policy.", ""]

    names = [("zipf", "Zipf (4 processes, 1,000 pages each, alpha 0.9, 30% writes)", SMALL_FRAMES + SIZES),
             ("shift", f"Shift (Zipf with {SHIFT_K} working-set phases per process)", SMALL_FRAMES + SIZES)]
    names += [(f"msr_{n}", f"MSR {n} (real block trace, read-only)", HM0_SIZES if n == "hm_0" else SIZES)
              for n in MSR_TRACES]
    for workload, title, sizes in names:
        if not any(x["workload"] == workload for x in summary):
            continue
        lines += [f"## {title}", "",
                  "| size | frames | policy | fault rate (mean ± sd) | reduction vs FIFO | page-ins | "
                  "eviction write-backs | completion flushes | warning steps | phase changes |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        for size in sizes:
            for policy in POLICIES:
                s = find(summary, workload, size, policy)
                if s:
                    lines.append(f"| {size} | {s['frames']} | {policy} | {s['fault_rate_mean']} ± "
                                 f"{s['fault_rate_sd']} | {float(s['reduction_vs_fifo_mean']):+.2%} | "
                                 f"{s['page_ins_mean']} | {s['evict_writebacks_mean']} | "
                                 f"{s['completion_flushes_mean']} | {s['warn_steps_mean']} | "
                                 f"{s['phase_changes']} |")
        lines.append("")

    lines += ["## Head to head against LRU (the paper's Fig. 2 statistic)", "",
              "Runs in which the policy has a lower fault rate than LRU.", "",
              "| workload | size | CLOCK | FIFO-R | FIFO-RD |", "|---|---|---|---|---|"]
    for fam in ["zipf", "msr", "shift"]:
        for size in SIZES:
            cols = [wins(rows, p, "LRU", fam, size) for p in ["CLOCK", "FIFO-R", "FIFO-RD"]]
            if cols[0][1]:
                lines.append(f"| {fam} | {size} | " + " | ".join(f"{w} of {n}" for w, n in cols) + " |")

    lines += ["", "## Footnote 2: working-set shifts vs memory size (FIFO-RD is our extension)", "",
              f"{PROCS} processes, {PAGES} pages per phase each, mean of seeds 11, 23, 47. "
              "Change vs LRU = (LRU fault rate - policy fault rate) / LRU fault rate; "
              "positive means fewer faults than LRU.", "",
              "| phases per process | frames | LRU | FIFO-R | FIFO-RD | FIFO-R vs LRU | FIFO-RD vs LRU | "
              "phase changes (true / detected) |",
              "|---|---|---|---|---|---|---|---|"]
    for c in f2:
        lines.append(f"| {c['phases_per_proc']} | {c['frames']} | {c['LRU_fault_rate']} | "
                     f"{c['FIFO-R_fault_rate']} | {c['FIFO-RD_fault_rate']} | {c['FIFO-R_vs_LRU_pct']}% | "
                     f"{c['FIFO-RD_vs_LRU_pct']}% | {c['true_phase_changes']} / "
                     f"{c['detected_phase_changes_mean']} |")

    lines += ["", "## Phase-change detection on the shift traces (3 seeds each)", "",
              "| phases per process | true changes | found | missed | false alarms | "
              "median delay (refs) | max delay (refs) |", "|---|---|---|---|---|---|---|"]
    lines += [f"| {a['phases_per_proc']} | {a['true_changes']} | {a['found']} | {a['missed']} | "
              f"{a['false_alarms']} | {a['median_delay_refs']} | {a['max_delay_refs']} |" for a in accuracy]

    lines += ["", "## Thrashing-warning onset (heuristic), phase workload, F = 4", "",
              "| middle working set | policy | refs into phase 2 until ON | refs into phase 3 until OFF |",
              "|---|---|---|---|"]
    lines += [f"| {o['ws']} | {o['policy']} | {o['refs_into_phase2_until_on'] or 'never'} | "
              f"{o['refs_into_phase3_until_off'] or '-'} |" for o in onset]
    with open(os.path.join(RESULTS, "results.md"), "w") as f:
        f.write("\n".join(lines) + "\n")


# ---------------------------------------------------------------- charts

def style(ax, title):
    ax.set_title(title, loc="left", color=INK, fontsize=10)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ["top", "right"]:
        ax.spines[side].set_visible(False)
    for side in ["left", "bottom"]:
        ax.spines[side].set_color(BASE)
    ax.tick_params(colors=SECONDARY, labelsize=8.5)


def fig_replication(rows):
    """Fault-rate reduction vs FIFO (the paper's Fig. 5 metric) for each workload family."""
    panels = [("zipf", "Zipf, 3 seeds"),
              ("msr", f"MSR block traces, mean of {len(MSR_TRACES)} traces"),
              ("shift", f"Shifting working sets ({SHIFT_K} phases), 3 seeds")]
    shown = ["LRU", "CLOCK", "FIFO-R", "FIFO-RD"]
    width = 0.2
    fig, axes = plt.subplots(1, 3, figsize=(12, 3.8), sharey=True)
    for ax, (fam, title) in zip(axes, panels):
        for i, policy in enumerate(shown):
            xs, ys, errs = [], [], []
            for j, size in enumerate(SIZES):
                vals = reductions(rows, fam, size, policy)
                if vals:
                    m, sd = mean_sd(vals)
                    xs.append(j + (i - 1.5) * width)
                    ys.append(100 * m)
                    # seed-to-seed SD; for MSR the spread is between different traces,
                    # so it is shown per trace in the report's table instead
                    errs.append(0.0 if fam == "msr" else 100 * sd)
            ax.bar(xs, ys, width - 0.03, color=COLOR[policy], label=policy,
                   yerr=errs, error_kw={"ecolor": SECONDARY, "elinewidth": 0.8, "capsize": 0})
        ax.axhline(0, color=BASE, linewidth=1)
        ax.set_xticks(range(len(SIZES)), [f"{s} of pages" for s in SIZES])
        style(ax, title)
    axes[0].set_ylabel("fault-rate reduction vs FIFO (%)", color=INK, fontsize=9)
    axes[0].legend(frameon=False, fontsize=8.5, loc="upper left")
    fig.tight_layout()
    fig.savefig(os.path.join(FIGURES, "fig_replication.png"), dpi=180)
    plt.close(fig)


def fig_msr_hm0(summary):
    rows = [x for x in summary if x["workload"] == "msr_hm_0"]
    if not rows:
        return
    fig, ax = plt.subplots(figsize=(6.5, 3.6))
    for policy in POLICIES:
        ys = [float(next(x for x in rows if x["size"] == s and x["policy"] == policy)
                     ["fault_rate_mean"]) for s in HM0_SIZES]
        ax.plot(range(len(HM0_SIZES)), ys, color=COLOR[policy], linewidth=2, marker="o",
                markersize=4, label=policy)
    ax.plot([HM0_SIZES.index("0.1%")], [PAPER_LRU_HM0], marker="x", markersize=11, color=INK,
            linestyle="none", label="paper, LRU (Table 2)")
    ax.set_xticks(range(len(HM0_SIZES)), HM0_SIZES)
    ax.set_xlabel("cache size (% of distinct pages)", color=INK, fontsize=9)
    ax.set_ylabel("fault rate", color=INK, fontsize=9)
    style(ax, "MSR hm_0: fault rate vs cache size (lower is better)")
    ax.legend(frameon=False, fontsize=8.5)
    fig.tight_layout()
    fig.savefig(os.path.join(FIGURES, "fig_msr_hm0.png"), dpi=180)
    plt.close(fig)


def fig_footnote2(f2):
    """Heat maps: % change in fault rate vs LRU, for FIFO-R and for FIFO-RD."""
    grid = {p: [[float(next(c for c in f2 if c["phases_per_proc"] == k and c["frames"] == fr)
                       [f"{p}_vs_LRU_pct"]) for fr in SWEEP_FRAMES] for k in PHASES]
            for p in ["FIFO-R", "FIFO-RD"]}
    lim = max(abs(v) for p in grid for row in grid[p] for v in row)
    fig, axes = plt.subplots(1, 2, figsize=(11, 3.6), sharey=True)
    titles = {"FIFO-R": "FIFO-R (the paper's policy) vs LRU",
              "FIFO-RD": "FIFO-RD (our extension) vs LRU"}
    for ax, p in zip(axes, ["FIFO-R", "FIFO-RD"]):
        im = ax.imshow(grid[p], cmap=DIVERGING, vmin=-lim, vmax=lim, aspect="auto")
        for i, row in enumerate(grid[p]):
            for j, v in enumerate(row):
                label = "0.0" if abs(v) < 0.05 else f"{v:+.1f}"     # no "-0.0"
                ax.text(j, i, label, ha="center", va="center", fontsize=8.5, color=INK)
        ax.set_xticks(range(len(SWEEP_FRAMES)), SWEEP_FRAMES)
        ax.set_yticks(range(len(PHASES)), [str(k) for k in PHASES])
        ax.set_xlabel("memory size F (frames); one phase of all processes = 4,000 pages",
                      color=INK, fontsize=8.5)
        ax.set_title(titles[p], loc="left", color=INK, fontsize=10)
        ax.tick_params(colors=SECONDARY, labelsize=8.5, length=0)
        for side in ax.spines.values():
            side.set_visible(False)
    axes[0].set_ylabel("working-set phases per process", color=INK, fontsize=9)
    bar = fig.colorbar(im, ax=axes, fraction=0.025, pad=0.02)
    bar.set_label("fault-rate change vs LRU (%)\nblue = fewer faults, red = more", fontsize=8.5,
                  color=INK)
    bar.ax.tick_params(labelsize=8, colors=SECONDARY)
    bar.outline.set_visible(False)
    fig.savefig(os.path.join(FIGURES, "fig_footnote2_map.png"), dpi=180, bbox_inches="tight")
    plt.close(fig)


def fig_phase_timeline(ws=8, policy="LRU"):
    """Working set and window fault rate over time, warning periods shaded."""
    with open(os.path.join(LOGS, f"phase_ws{ws}_{policy}_steps.csv")) as f:
        steps = list(csv.DictReader(f))
    x = [int(s["step"]) for s in steps]
    warn = [int(s["sys_warn"]) for s in steps]
    fig, (top, bottom) = plt.subplots(2, 1, figsize=(8, 4.4), sharex=True)
    top.plot(x, [int(s["ws"]) for s in steps], color=COLOR[policy], linewidth=2, label="working-set size")
    top.axhline(4, color=MUTED, linestyle="--", linewidth=1)
    top.text(2, 4.25, "F = 4 frames", color=SECONDARY, fontsize=8.5)
    bottom.plot(x, [float(s["fault_rate"]) for s in steps], color=COLOR[policy], linewidth=2)
    bottom.axhline(0.5, color=MUTED, linestyle="--", linewidth=1)
    bottom.text(266, 0.55, "0.50 threshold", color=SECONDARY, fontsize=8.5)
    for ax in (top, bottom):
        ax.fill_between(x, 0, 1, where=warn, transform=ax.get_xaxis_transform(),
                        color=GRID, step="mid", label="warning on")
        for b in (80, 240):
            ax.axvline(b, color=MUTED, linewidth=0.8)
    style(top, f"Phase workload, {policy}, F = 4: working-set size (pages)")
    style(bottom, "Window fault rate (last 20 references)")
    bottom.set_xlabel("reference number (phases change at 80 and 240)", color=INK, fontsize=9)
    top.legend(frameon=False, fontsize=8.5, loc="upper right")
    fig.tight_layout()
    fig.savefig(os.path.join(FIGURES, "fig_phase_timeline.png"), dpi=180)
    plt.close(fig)


def fig_onset(onset):
    fig, ax = plt.subplots(figsize=(6.5, 3.6))
    offsets = {"FIFO": -0.2, "LRU": -0.1, "CLOCK": 0.0, "FIFO-R": 0.1, "FIFO-RD": 0.2}
    for policy in POLICIES:
        pts = [(PHASE_WS.index(o["ws"]) + offsets[policy], o["refs_into_phase2_until_on"])
               for o in onset if o["policy"] == policy and o["refs_into_phase2_until_on"] != ""]
        if pts:
            ax.plot(*zip(*pts), marker="o", markersize=7, linestyle="none",
                    color=COLOR[policy], label=policy)
    for i, ws in enumerate(PHASE_WS):          # label the cases that never warn
        if not any(o["ws"] == ws and o["refs_into_phase2_until_on"] != "" for o in onset):
            ax.text(i, 2, "never\n(D ≤ F)", ha="center", color=SECONDARY, fontsize=8.5)
    ax.set_ylim(0, 20)
    ax.set_xlim(-0.6, len(PHASE_WS) - 0.4)
    ax.set_yticks(range(0, 21, 4))
    ax.set_xticks(range(len(PHASE_WS)), [str(w) for w in PHASE_WS])
    ax.set_xlabel("working-set size of the middle phase (pages); F = 4", color=INK, fontsize=9)
    ax.set_ylabel("references until warning turns on", color=INK, fontsize=9)
    style(ax, "Thrashing-warning onset after the working set grows")
    ax.legend(frameon=False, fontsize=8.5, loc="upper left", ncol=2)
    fig.tight_layout()
    fig.savefig(os.path.join(FIGURES, "fig_warning_onset.png"), dpi=180)
    plt.close(fig)


def main():
    for d in (FIGURES, LOGS):
        os.makedirs(d, exist_ok=True)
    make_traces()
    rows = run_replication()
    summary = summarise(rows)
    f2 = summarise_footnote2(run_footnote2())
    accuracy = run_detector_accuracy()
    onset = run_warning_onset()
    write_markdown(summary, rows, f2, accuracy, onset)
    fig_replication(rows)
    fig_msr_hm0(summary)
    fig_footnote2(f2)
    fig_phase_timeline()
    fig_onset(onset)
    print("done: see results/results.md and results/figures/")


if __name__ == "__main__":
    main()
