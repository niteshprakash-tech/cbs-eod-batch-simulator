# Roadmap

Target completion: 2026-12-21

- [ ] Schema: business date, accounts, transactions, interest accruals, standing instructions, EOD checkpoint table
- [ ] Synthetic data generator (repeatable from a seed) and a loader
- [ ] Step runner: run steps in order, record each in the checkpoint table, skip finished steps on restart
- [ ] Daily interest accrual step (with tests)
- [ ] GitHub Actions CI: PostgreSQL service container, run pytest
- [ ] Dormancy marking step (with tests)
- [ ] Standing-instruction sweep step, including insufficient-funds handling (with tests)
- [ ] EOD/BOD date roll with a holiday calendar (with tests)
- [ ] Crash tests: stop the run part-way, restart it, and compare the result with an uninterrupted run
- [ ] CLI: `cbs-eod load`, `run`, `status`, with a run summary
- [ ] README: summary, quick start, sample output, layout, tests, why I built it
