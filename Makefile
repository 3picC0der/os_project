CC      ?= cc
CFLAGS  ?= -std=c11 -O2 -Wall -Wextra -pedantic
LDLIBS  = -lm

all: bin/vmsim bin/vmgen bin/test_sim

bin/vmsim: src/main.c src/sim.c src/trace.c src/sim.h src/trace.h | bin
	$(CC) $(CFLAGS) -o $@ src/main.c src/sim.c src/trace.c $(LDLIBS)

bin/vmgen: src/gen.c | bin
	$(CC) $(CFLAGS) -o $@ src/gen.c $(LDLIBS)

bin/test_sim: tests/test_sim.c src/sim.c src/trace.c src/sim.h src/trace.h | bin
	$(CC) $(CFLAGS) -Isrc -o $@ tests/test_sim.c src/sim.c src/trace.c $(LDLIBS)

bin:
	mkdir -p bin

# Unit tests: the proposal's test plan, FIFO-RD, and the invariants after every step.
test: bin/test_sim
	./bin/test_sim

# All experiments: generates traces, runs every policy, writes CSVs and charts (~3 min).
experiments: bin/vmsim bin/vmgen
	python3 analysis/run_experiments.py

# Final report PDF from docs/final_report.html (needs Google Chrome).
CHROME ?= /Applications/Google Chrome.app/Contents/MacOS/Google Chrome
report:
	cd docs && "$(CHROME)" --headless=new --disable-gpu --no-pdf-header-footer \
	    --print-to-pdf=ICS433_Final_Report.pdf "file://$$PWD/final_report.html"

# Submission archive of everything committed to git (no binaries, no converted CSVs).
# The MSR traces in data/ are left out (see .gitattributes); they stay in the repository.
ZIP = dist/ICS433_Final_Project_Belal_Shebl_Muhammad_Ammar_Sohail.zip
zip:
	mkdir -p dist
	git archive --format=zip --prefix=ICS433_Final_Project/ -o $(ZIP) HEAD

clean:
	rm -rf bin

.PHONY: all test experiments report zip clean
