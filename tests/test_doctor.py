from geosint import config, doctor
from geosint.clues import catalog


class _Net:
    """Answers by host; records every URL asked."""

    def __init__(self, down=()):
        self.down, self.asked = set(down), []

    def request(self, method, url, **k):
        self.asked.append(url)
        host = url.split("/")[2]
        if host in self.down:
            raise ConnectionError(host)
        return {"status": 200, "json": {"version": "0"}}


def test_sources_come_from_the_modules_and_each_has_an_address():
    names = [n for n, _ in doctor.sources()]
    assert len(names) == len(set(names)) >= 15
    assert all(u.startswith("https://") and "{" not in u for _, u in doctor.sources())


def test_one_source_down_gets_its_own_fix_and_keyed_sources_without_a_key_are_not_asked():
    cfg = config.Config()
    out = doctor._sources(cfg, _Net(down={"api.panoramax.xyz"}))
    by = {c.name: c for c in out}
    assert by["Panoramax"].state == doctor.BAD and "Only this source" in by["Panoramax"].fix
    assert by["Nominatim"].state == doctor.OK and by["Mapillary"].state == doctor.OFF and by["TinEye"].state == doctor.OFF


def test_overpass_is_reachable_when_any_endpoint_answers():
    c = doctor._overpass(config.Config(), _Net(down={"overpass-api.de"}))
    assert c.state == doctor.OK and "overpass-api.de" in c.detail


def test_a_key_is_tested_with_a_real_call_and_never_shown(monkeypatch):
    cfg = config.Config(keys={"groq": "secret-key-123"})
    monkeypatch.setattr(catalog, "discover", lambda p, cfg, net: ["m1"])
    monkeypatch.setattr(catalog, "test", lambda p, m, cfg, net, rng: catalog.Ranked(m, 0.0, 10, "HTTP 401"))
    out = doctor._keys(cfg, _Net())
    groq = next(c for c in out if c.name == catalog.label("groq"))
    assert groq.state == doctor.BAD and groq.fix
    assert all("secret-key-123" not in (c.detail + c.fix) for c in out)


def test_offline_sends_nothing_but_the_local_ollama_question(tmp_path, monkeypatch):
    monkeypatch.setenv("GEOSINT_DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("GEOSINT_CACHE_DIR", str(tmp_path / "c"))
    cfg = config.Config()
    net = _Net(down={"localhost:11434"})
    checks = doctor.run(cfg, net, offline=True)
    assert all(u.startswith(cfg.ollama_url) for u in net.asked)
    assert {c.group for c in checks} >= {"Python", "Packages", "Local models", "Ollama", "Storage"}
    assert all(c.fix for c in checks if c.state == doctor.BAD)
