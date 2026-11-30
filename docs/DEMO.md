# Live demonstration script

About 10 minutes. Run every command from the project root. Each step lists what to
show and what to say. All traces are saved files, so the output is the same every time.

## 0. Build and test (1 min)

```bash
make clean && make && make test
```

Show: the build has no warnings. Scroll the test output. Every proposal test case
prints `ok` with its expected hits (H), faults (M), eviction write-backs (E) and
completion flushes (C), and the last line reads `0 failed`. The loader error messages
in the middle are expected, because those tests feed it invalid files on purpose.

## 1. One policy, several processes (1 min)

```bash
./bin/vmsim run -p lru -f 400 traces/zipf_seed11.csv
```

Say: four processes share 400 frames (global replacement). The table separates
page-ins, eviction write-backs and completion flushes per process.

## 2. Validation against the paper (1 min)

```bash
./bin/vmsim run -p lru -f 0.1% data/msr_hm_0.csv
```

Say: on the paper's own MSR hm_0 trace, LRU at 0.1% of the pages gives a 52.63% fault
rate. The paper's Table 2 reports 0.5263, so our simulator and the trace conversion
match the paper exactly. (Run `make experiments` once first so the CSV exists.)

## 3. The replication: FIFO-Reinsertion beats LRU (1 min)

```bash
./bin/vmsim compare data/msr_hm_0.csv 0.1%,10% | cut -d, -f1,2,6
```

Say: FIFO-R (the paper's FIFO-Reinsertion) has a lower fault rate than LRU. Our
proposal's CLOCK, where a page load sets the reference bit, does not. That one bit
on insertion decides the result.

## 4. The problem we found: stale reference bits (2 min)

```bash
./bin/test_sim | grep -A2 "worked example"
```

Explain with the report's worked example (F = 6, 62 references). In phase 1 pages 0
and 1 are hit, so their bits are 1. The process then moves to pages 10-13. When page
14 needs a frame, FIFO-R spares the stale pages 0 and 1 (bit 1) and evicts page 13,
the only page with bit 0, although page 13 belongs to the new working set. FIFO-R
pays one extra fault; LRU, FIFO, CLOCK and FIFO-RD do not.

## 5. Our extension: FIFO-RD (2 min)

```bash
./bin/vmsim run -p fifo-r  -f 2000 traces/shift_k5_seed47.csv
./bin/vmsim run -p lru     -f 2000 traces/shift_k5_seed47.csv
./bin/vmsim run -p fifo-rd -f 2000 traces/shift_k5_seed47.csv
```

Expected fault rates (the `all` row): FIFO-R 23.28%, LRU 22.93%, FIFO-RD 22.33%.

Say: each process works through 5 working sets, so it changes phase 4 times. The
`phases` column shows the detector found all 4 changes of every process on this
trace (over all our shift traces it finds 98% of them, with a few false alarms).
FIFO-R loses to LRU here, as the paper's footnote 2 predicted for virtual memory.
FIFO-RD clears the changing process's reference bits at each detected change and has
the lowest fault rate of the three.

Then show the map (`results/figures/fig_footnote2_map.png`, Figure 5 in the report).
FIFO-R is worse than LRU (red) in 7 of the 30 cells. FIFO-RD turns 5 of them blue; the
other 2 are within 0.12% of LRU, where every policy is at the compulsory-miss floor.

## 6. Error handling (1 min)

```bash
./bin/vmsim run -p lru -f 0 traces/belady.csv
./bin/vmsim run -p bogus -f 3 traces/belady.csv
printf 'pid,page,op\n1,0,R\n1,1,X\n' > /tmp/bad.csv && ./bin/vmsim run -p lru -f 2 /tmp/bad.csv
./bin/vmgen zipf -n abc
```

Say: bad frame counts, policies, trace rows and generator options are rejected with
a clear message and the line number. No partial results are printed.

## 7. Belady's anomaly and the thrashing warning (1 min)

```bash
./bin/vmsim compare traces/belady.csv 3,4
./bin/vmsim run -p clock -f 4 traces/phase_ws8.csv
```

Say: the comparison flags FIFO's anomaly (9 faults with 3 frames, 10 with 4). On the
changing-locality trace the thrashing warning (a heuristic, not a real OS detector)
turns on 12 references into the 8-page phase and clears in phase 3.

## 8. Reproduce everything (optional)

```bash
make experiments
```

About 3 minutes. Regenerates every trace, table and chart in `results/`.
