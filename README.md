# Virtual Memory Management Simulator

ICS 433 (Operating Systems Lab) term project, KFUPM.
Team: Belal Shebl (202361930), Muhammad Ammar Sohail (202356790).

A multi-process virtual-memory simulator written in C. Python is used only to run
the experiments and draw the charts. The final report is
[`docs/ICS433_Final_Report.pdf`](docs/ICS433_Final_Report.pdf), the presentation slides are
[`docs/ICS433_Final_Presentation.pptx`](docs/ICS433_Final_Presentation.pptx), the recorded demo is
[`docs/ICS433_Demo_Video.mp4`](docs/ICS433_Demo_Video.mp4) (1 min 51 s), and the demo script with
expected output is [`docs/DEMO.md`](docs/DEMO.md).

## What the project does

**Use case:** the page cache of a shared server. Several processes share one pool
of physical frames. When memory is full, a replacement policy picks a page to evict.

**Paper we replicate:** J. Yang et al., *"FIFO can be Better than LRU: the Power of
Lazy Promotion and Quick Demotion"*, HotOS 2023. On thousands of block and web cache
traces, the paper finds that **FIFO-Reinsertion** (a form of Clock) has a lower miss
ratio than LRU. In its footnote 2 the authors guess that this may *not* hold for
virtual memory, where working sets change suddenly. They did not test it.

**What we did:**

1. **Replication.** FIFO, LRU, CLOCK and FIFO-Reinsertion on Zipf workloads and on five
   of the paper's own MSR Cambridge block traces. On MSR hm_0 our LRU fault rate is
   0.5263, exactly the paper's Table 2 value.
2. **Contribution: the paper's footnote 2, tested and fixed.**
   * We map where FIFO-Reinsertion loses to LRU when processes change working sets
     (large memory, frequent changes) and show why: reference bits set in the *old*
     phase protect stale pages for one more pass of the clock hand, while new pages,
     loaded with bit 0, are evicted first.
   * We add **FIFO-RD** (FIFO-Reinsertion with phase demotion). A process has changed
     phase when every page in its last 20 references is new (used for the first time
     inside that window) and some page was used twice. At that moment FIFO-RD clears
     the reference bits of that process's resident pages, so its old working set is
     evicted on the hand's next pass. It is about 30 lines of C and uses only the
     per-process working-set window the simulator already keeps.
   * FIFO-Reinsertion is worse than LRU in 7 of our 30 (phase count, memory size)
     settings. FIFO-RD beats LRU in 5 of them and is within 0.12% of it in the other 2.
     The detector finds 98% of the real phase changes and never fires on the Zipf
     workloads, where FIFO-RD equals FIFO-Reinsertion exactly.
   * On four of the five real MSR traces FIFO-RD stays within 0.5% of
     FIFO-Reinsertion. On prn_0, a print server whose single stream keeps writing and
     re-reading new blocks, it fires often and costs up to 2.8% (see the report).
3. **The proposal's analysis:** page-ins, eviction write-backs and completion flushes
   counted separately, process cleanup, working sets, a thrashing-warning heuristic,
   and Belady's anomaly check.

## Requirements

* A C11 compiler (`cc`, `gcc` or `clang`) and `make`. Nothing else for the simulator.
* For the experiments only: Python 3 with matplotlib (`pip install -r requirements.txt`)
  and the `zstd` command to unpack the MSR traces (`brew install zstd` or
  `apt install zstd`).
* For `make report` only: Google Chrome (prints the HTML report to PDF).

Tested on macOS 26 (Apple M1) with Apple clang 15, Python 3.14 and matplotlib 3.11.

## Build and test

```bash
make            # builds bin/vmsim, bin/vmgen and bin/test_sim
make test       # unit tests; the last line must read "0 failed"
```

The test output prints one line per test case with the expected hits (H), faults (M),
eviction write-backs (E) and completion flushes (C). The loader error messages in the
middle are expected: those tests feed it invalid files on purpose.

## Run

One policy on one trace (policies: `fifo`, `lru`, `clock`, `fifo-r`, `fifo-rd`):

```bash
./bin/vmsim run -p lru -f 400 traces/zipf_seed11.csv
./bin/vmsim run -p fifo-rd -f 2000 traces/shift_k5_seed47.csv
./bin/vmsim run -p clock -f 4 -l results/logs/demo traces/phase_ws8.csv   # also writes step and warning logs
./bin/vmsim run -p lru -f 4 -c traces/phase_ws8.csv                       # checks every invariant after every step
```

All five policies on one trace, for several memory sizes. A size is a number of
frames or a percentage of the trace's distinct pages:

```bash
./bin/vmsim compare traces/belady.csv 2,3,4,8          # also reports Belady's FIFO anomaly
./bin/vmsim compare traces/zipf_seed11.csv 0.1%,1%,10%
```

Generate workloads (the same arguments always give the same trace):

```bash
./bin/vmgen zipf  -s 11 -n 4 -r 25000 -p 1000 -a 0.9 -w 0.3        > my_trace.csv
./bin/vmgen shift -s 11 -n 4 -r 25000 -p 1000 -a 0.9 -w 0.3 -k 10  > my_trace.csv
./bin/vmgen phase -p 8                                              > my_trace.csv
```

`-n` processes, `-r` references of the first process, `-p` pages per phase,
`-a` Zipf skew, `-w` write probability, `-k` working-set phases per process.

Reproduce every result, table and chart (about 3 minutes):

```bash
make experiments    # = python3 analysis/run_experiments.py
```

Results go to `results/results.md`, `results/*.csv` and `results/figures/`.
A step-by-step demo with expected output is in [`docs/DEMO.md`](docs/DEMO.md).

**macOS Homebrew note:** if `import matplotlib.pyplot` fails with a `pyexpat` /
`libexpat` symbol error, run
`DYLD_LIBRARY_PATH=/opt/homebrew/opt/expat/lib make experiments`.

### The MSR traces

Five real block traces are committed in `data/` as `msr_<name>.oracleGeneral.zst`
(hm_0, prn_0, proj_0, usr_2, web_2; 106 MB in total). They are the paper authors'
public copies from
`https://ftp.pdl.cmu.edu/pub/datasets/twemcacheWorkload/cacheDatasets/msr/`.
`make experiments` converts each one to `data/msr_<name>.csv` on its first run
(the CSVs are large, so they are not committed).

**The submission ZIP (`make zip`) does not include these traces**, to keep it small
(about 7 MB instead of 108 MB). Everything else runs without them: the build, the
tests, the synthetic experiments, and the demo except its MSR steps. `make experiments`
skips a missing trace with a note. To run the MSR experiments, clone the repository
(`git clone https://github.com/3picC0der/os_project`) or download the five files from
its [`data/`](https://github.com/3picC0der/os_project/tree/main/data) folder into `data/`.

To convert one yourself:

```bash
python3 tools/msr_to_trace.py data/msr_hm_0.oracleGeneral.zst data/msr_hm_0.csv
```

## Trace format

A CSV file whose first line is exactly `pid,page,op`. Each following line is one
reference, run in file order: a positive `pid`, a non-negative virtual `page`, and
`op` = `R` or `W`. A page is the pair (pid, page), so processes never share pages.
Any invalid line rejects the whole file with its line number. A header-only file is a
valid empty trace; a zero-byte file is rejected.

## Memory model

* `F` frames, all empty at start, shared by every process (global replacement).
* A fault takes the lowest free frame; otherwise the policy evicts any process's page.
* **FIFO** evicts the oldest load. **LRU** evicts the least recently used page.
* **CLOCK** (the proposal's rule): every reference, *including a load*, sets the
  reference bit. The hand clears 1-bits until it finds a 0, and moves past every insertion.
* **FIFO-R** (the paper's FIFO-Reinsertion): the same as CLOCK, except a load leaves
  the bit at 0. A page survives the hand only if it was hit.
* **FIFO-RD** (our extension): FIFO-R, plus at each detected phase change the
  reference bits of that process's resident pages are cleared.
* Every fault = 1 page-in. Evicting a dirty page = 1 **eviction write-back**.
* A process finishes right after its last reference. Its dirty pages are counted as
  **completion flushes** (separate from write-backs) and its frames are freed.
  The clock hand keeps its position.
* **Working set:** the distinct pages in a process's last 20 references.
* **Thrashing warning (a simulation heuristic, not a real OS detector):** a process
  warns when it has ≥ 20 references, total working-set demand D > F, and the fault
  rate over its last 20 references is ≥ 0.50.
* **Phase change:** every page in the process's 20-reference window is used for the
  first time inside the window, at least one of them was used twice, and the process
  had been in a settled working set (the rule false) for at least 20 references.
  It depends only on the references, so it is detected the same way for every policy.

## Project layout

```
src/trace.c, trace.h   CSV loading, strict validation, dense ids, first-use marks
src/sim.c, sim.h       frames, the five policies, cleanup, working sets, warnings,
                       phase changes, invariants
src/main.c             vmsim command line (run / compare)
src/gen.c              vmgen seeded workload generator
tests/test_sim.c       unit tests: proposal test table, cleanup / Clock hand, warnings,
                       phase changes, FIFO-RD, invariants on random traces
tools/msr_to_trace.py  converts an MSR trace to our CSV format
analysis/run_experiments.py   runs all experiments, writes tables and charts
traces/                saved input traces (generated once, reused by every policy)
data/                  the five MSR traces (compressed)
results/               CSV results, results.md, step/warning logs, figures
docs/                  final report (PDF + HTML source), presentation slides (PPTX),
                       demo video and script, diagrams, and the Phase 2 progress report
                       in docs/phase2/
```
