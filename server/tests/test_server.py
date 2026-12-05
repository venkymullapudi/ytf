import json

from fastapi.testclient import TestClient

from app import Results, create_app


def make_client(tmp_path):
    data = tmp_path / "data"
    (data / "accounts").mkdir(parents=True)
    (data / "latest.json").write_text(json.dumps({"accounts": [], "leaderboard": []}))
    (data / "accounts" / "someone.json").write_text(json.dumps({"account": {"username": "someone"}}))
    web = tmp_path / "web"
    web.mkdir()
    for n in ("index.html", "account.html", "app.js", "styles.css"):
        (web / n).write_text(n)
    (tmp_path / "secret.txt").write_text("no")
    return TestClient(create_app(Results(None, data.resolve(), ttl=0), web_dir=web))


def test_serves_site_and_results(tmp_path):
    c = make_client(tmp_path)
    assert c.get("/").text == "index.html"
    assert c.get("/app.js").text == "app.js"
    assert c.get("/healthz").json() == {"ok": True}
    assert c.get("/data/latest.json").json() == {"accounts": [], "leaderboard": []}
    r = c.get("/data/accounts/SomeOne.json")
    assert r.status_code == 200 and r.json()["account"]["username"] == "someone"
    assert r.headers["content-type"].startswith("application/json")
    assert "nosniff" in r.headers["x-content-type-options"]


def test_rejects_unknown_and_traversal(tmp_path):
    c = make_client(tmp_path)
    assert c.get("/data/accounts/nobody.json").status_code == 404
    assert c.get("/data/accounts/..%2F..%2Fsecret.json").status_code == 404
    assert c.get("/secret.txt").status_code == 404
    assert c.get("/data/accounts/way_too_long_username_x.json").status_code == 404
