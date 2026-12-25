# Roadmap

Target completion: 2026-12-21

- [x] Schema: business date, accounts, transactions, interest accruals, standing instructions, EOD checkpoint table
- [x] Synthetic data generator (repeatable from a seed) and a loader
- [x] Step runner: run steps in order, record each in the checkpoint table, skip finished steps on restart
- [x] Daily interest accrual step (with tests)
- [x] GitHub Actions CI: PostgreSQL service container, run pytest
- [x] Dormancy marking step (with tests)
- [x] Standing-instruction sweep step, including insufficient-funds handling (with tests)
- [x] EOD/BOD date roll with a holiday calendar (with tests)
- [x] Crash tests: stop the run part-way, restart it, and compare the result with an uninterrupted run
- [x] CLI: `cbs-eod load`, `run`, `status`, with a run summary
- [x] README: summary, quick start, sample output, layout, tests, why I built it

Status: complete
