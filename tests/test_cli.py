from cbs_eod.cli import main


def test_load_then_status_before_any_eod(conn, capsys):
    assert main(["load", "--accounts", "50", "--seed", "7"]) == 0
    assert "Loaded 50 accounts" in capsys.readouterr().out

    assert main(["status"]) == 0
    out = capsys.readouterr().out
    assert "Business date: Fri 2026-01-30" in out
    assert "No EOD has run yet." in out


def test_run_two_days_skips_the_weekend_and_reports_each_step(conn, capsys):
    assert main(["run", "--days", "2"]) == 0
    out = capsys.readouterr().out
    assert "EOD for Fri 2026-01-30" in out
    assert "Next business date: Mon 2026-02-02" in out
    assert "EOD for Mon 2026-02-02" in out
    assert "Next business date: Tue 2026-02-03" in out
    assert out.count("date_roll") == 2

    assert main(["status"]) == 0
    out = capsys.readouterr().out
    assert "Last EOD: Mon 2026-02-02" in out
    assert "date_roll              DONE     attempts 1" in out


def test_restart_of_a_finished_day_changes_nothing(conn, capsys):
    main(["run"])
    capsys.readouterr()
    assert main(["run", "--date", "2026-01-30"]) == 0
    out = capsys.readouterr().out
    assert out.count("skipped (already done)") == 4
    assert "Next business date: Mon 2026-02-02" in out


def test_wrong_date_is_refused_with_exit_code_1(conn, capsys):
    assert main(["run", "--date", "2026-03-02"]) == 1
    assert "asked to close 2026-03-02" in capsys.readouterr().err
