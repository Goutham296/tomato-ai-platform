import app, ledger


def test_restart_charges_holds_once(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "DB", str(tmp_path / "restart.db"))
    app.init()
    team = app.create_team({})
    with app.db() as c:
        t = dict(
            c.execute("SELECT * FROM teams WHERE id=?", (team["team_id"],)).fetchone()
        )
    ledger.reserve(app.db, t, 2.5, 100)
    app.init()
    app.init()
    with app.db() as c:
        row = c.execute(
            "SELECT spent,tokens FROM teams WHERE id=?", (t["id"],)
        ).fetchone()
        assert tuple(row) == (2.5, 100)
        assert c.execute("SELECT count(*) FROM holds").fetchone()[0] == 0
