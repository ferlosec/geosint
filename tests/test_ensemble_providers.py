"""Hosted providers: model discovery, the scored test, the ensemble, sensitive mode, grounding. No live calls.

No model names, places or sample images: placeholders and generated values only.
"""

import copy
import random

from geosint import config, hardware
from geosint.clues import catalog, ensemble, providers
from geosint.clues.fuse import Guess
from geosint.geo import haversine
from geosint.models import Candidate
from geosint.net import Net


def test_default_order_and_sensitive_mode():
    cfg = config.Config(keys={p: "k" for p in ("anthropic", "groq", "gemini", "openrouter", "mistral", "openai")})
    assert providers.hosted(cfg) == ["gemini", "groq", "mistral", "openrouter", "openai", "anthropic"]
    cfg.sensitive = True
    kept = providers.hosted(cfg)
    assert kept and all(catalog.get(p).trains is False for p in kept)
    assert "gemini" not in kept and catalog.get("ollama").private


def test_ollama_runs_first_with_or_without_hosted_keys(monkeypatch):
    monkeypatch.setattr(providers, "find_ollama", lambda cfg: "this machine")
    assert providers.configured(config.Config()) == ["ollama"]
    assert providers.configured(config.Config(keys={"groq": "k"})) == ["ollama", "groq"]
    assert providers.configured(config.Config(keys={"groq": "k"}, offline=True)) == ["groq"]


def test_keys_read_from_the_provider_file(monkeypatch):
    monkeypatch.setenv("MISTRAL_API_KEY", "m-key")
    monkeypatch.setenv("OPENROUTER_API_KEY", "o-key")
    cfg = config.load()
    assert cfg.key("mistral") == "m-key" and cfg.key("openrouter") == "o-key"
    assert cfg.models == {}  # no model is fixed in code


def test_model_list_filters_on_the_named_fields():
    p = catalog.get("openrouter")
    raw = {"data": [
        {"id": "<a>", "created": 3, "architecture": {"input_modalities": ["text", "image"], "output_modalities": ["text"]}, "pricing": {"prompt": "0", "completion": "0"}},
        {"id": "<b>", "created": 9, "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]}, "pricing": {"prompt": "0", "completion": "0"}},
        {"id": "<c>", "created": 5, "architecture": {"input_modalities": ["image"], "output_modalities": ["text"]}, "pricing": {"prompt": "0.000001", "completion": "0"}},
        {"id": "<d>", "created": 7, "architecture": {"input_modalities": ["image", "text"], "output_modalities": ["text"]}, "pricing": {"prompt": "0", "completion": "0"}},
    ]}
    assert catalog.listed(p, raw) == ["<d>", "<a>"]  # image input, priced at zero, newest first
    g = catalog.get("gemini")
    raw = {"models": [{"name": "models/<x>", "supportedGenerationMethods": ["embedContent"]},
                      {"name": "models/<y>", "supportedGenerationMethods": ["generateContent"], "outputTokenLimit": 10},
                      {"name": "models/<z>", "supportedGenerationMethods": ["generateContent"], "outputTokenLimit": 99}]}
    assert catalog.listed(g, raw) == ["<z>", "<y>"]
    m = catalog.get("mistral")
    assert catalog.listed(m, {"data": [{"id": "<v>", "capabilities": {"vision": True}}, {"id": "<t>", "capabilities": {"vision": False}}]}) == ["<v>"]


def test_probe_image_is_random_and_only_the_json_is_judged():
    a = catalog.probe_image(random.Random(1))
    b = catalog.probe_image(random.Random(2))
    assert a.size == (640, 480) and a.tobytes() != b.tobytes()
    assert catalog.judge({"description": "<any sentence>"}) == ""  # what it says is not judged
    assert catalog.judge({"description": "  "}).startswith("invalid JSON: no description")
    assert catalog.judge({"word": "<w>"}) == "invalid JSON: no description (keys: word)"
    assert catalog.judge("not json") == "invalid JSON: not an object"


def test_rank_tests_until_enough_pass_and_caches(monkeypatch):
    p = catalog.get("groq")
    tried = []

    def fake_test(p_, model, cfg, net, rng):
        tried.append(model)
        return catalog.Ranked(model, 1.0 if model.endswith("ok>") else 0.0, 5)

    monkeypatch.setattr(catalog, "test", fake_test)
    models = ["<m1>", "<m2-ok>", "<m3-ok>", "<m4>", "<m5-ok>", "<m6-ok>", "<m7-ok>"]
    got = catalog.rank(p, models, config.Config(), None)
    assert sum(r.score >= catalog.PASS_SCORE for r in got) >= catalog.PROBE_ENOUGH and "<m7-ok>" not in tried
    cfg = config.Config(keys={"groq": "k"})
    monkeypatch.setattr(catalog, "discover", lambda p, cfg, net: models)
    assert catalog.choose("groq", cfg, None)[0].endswith("ok>")
    tried.clear()
    assert catalog.choose("groq", cfg, None)[0].endswith("ok>") and not tried  # second time: from the cache
    assert catalog.choose("groq", config.Config(keys={"groq": "other"}), None) and tried  # another key: tested again
    cfg.models["groq"] = "<set by analyst>"
    assert catalog.choose("groq", cfg, None) == ("<set by analyst>", "set in the config")


def _cand(lat, lon, **kw):
    return Candidate(name="<place>", lat=lat, lon=lon, **kw)


def test_ensemble_agreement_raises_and_lone_answer_is_held():
    a = _cand(10.0, 20.0, providers=["gemini"], model_confidence=0.9)
    b = _cand(-30.0, 40.0, providers=["groq"], model_confidence=0.95)
    guesses = [Guess("<p>", "", 10.001, 20.001, 0.8, "", "groq", 1.0, 1), Guess("<p>", "", 10.0, 20.0, 0.7, "", "mistral", None, 2)]
    ensemble.apply([a, b], guesses, ["gemini", "groq", "mistral", "ocr"])
    assert a.agree == [3, 3] and b.agree == [1, 3]
    assert a.model_confidence > b.model_confidence and b.model_confidence <= ensemble.LONE_MAX
    assert ensemble.line(a) == "3 of 3 models agree" and "Gemini" in ensemble.backed_by(a)
    solo = _cand(0.0, 0.0, providers=["gemini"], model_confidence=0.99)
    ensemble.apply([solo], [], ["gemini"])
    assert solo.model_confidence == ensemble.LONE_MAX and ensemble.line(solo) == "1 model answered"


def test_vague_position_backs_within_its_radius_only():
    c = _cand(0.0, 0.0, providers=["gemini"], model_confidence=0.6)
    near = Guess("<p>", "", 0.1, 0.0, 0.5, "", "groq", 15.0, 1)  # about 11 km away, 15 km radius
    far = Guess("<p>", "", 0.5, 0.0, 0.5, "", "mistral", 500.0, 1)  # about 55 km: past the cap
    assert haversine(0.1, 0, 0, 0) < 15000 < haversine(0.5, 0, 0, 0)
    ensemble.apply([c], [near, far], ["gemini", "groq", "mistral"])
    assert c.agree == [2, 3]


class FakeNet:
    def __init__(self, answers):
        self.answers, self.bodies, self.tokens, self.limits = list(answers), [], {}, {}

    def request(self, method, url, json_body=None, **kw):
        self.bodies.append(copy.deepcopy(json_body))
        return self.answers.pop(0)


def _img():
    return catalog.probe_image(random.Random(0))


def test_gemini_grounding_falls_back_and_keeps_sources():
    cfg = config.Config(keys={"gemini": "k"})
    ok = {"status": 200, "cached": False, "json": {"candidates": [{"content": {"parts": [{"text": '{"a": 1}'}]},
          "groundingMetadata": {"groundingChunks": [{"web": {"uri": "https://example.com/x", "title": "example.com"}}]}}]}}
    net = FakeNet([{"status": 400, "json": {}, "cached": False}, ok])
    o = providers.call("gemini", _img(), cfg, net, model="<m>", text="t")
    assert not o.error and o.grounded and o.sources == [{"url": "https://example.com/x", "title": "example.com"}]
    assert "tools" in net.bodies[1] and "responseMimeType" not in net.bodies[1]["generationConfig"]
    assert catalog.grounding("gemini", cfg, "<m>") is True
    plain = {"status": 200, "cached": False, "json": {"candidates": [{"content": {"parts": [{"text": "{}"}]}}]}}
    net = FakeNet([{"status": 400, "json": {}, "cached": False}] * 2 + [plain])
    o = providers.call("gemini", _img(), cfg, net, model="<n>", text="t")
    assert not o.grounded and "tools" not in net.bodies[2] and catalog.grounding("gemini", cfg, "<n>") is False
    net = FakeNet([plain])
    providers.call("gemini", _img(), cfg, net, model="<n>", text="t")
    assert "tools" not in net.bodies[0]  # not tried again with a model that refused it


def test_openai_format_retries_without_json_mode_and_mistral_sends_a_string():
    cfg = config.Config(keys={"groq": "k", "mistral": "k"})
    ok = {"status": 200, "cached": False, "json": {"choices": [{"message": {"content": "{}"}}]}}
    net = FakeNet([{"status": 400, "json": {}, "cached": False}, ok])
    assert not providers.call("groq", _img(), cfg, net, model="<m>", text="t").error
    assert "response_format" in net.bodies[0] and "response_format" not in net.bodies[1]
    net = FakeNet([ok])
    providers.call("mistral", _img(), cfg, net, model="<m>", text="t")
    assert isinstance(net.bodies[0]["messages"][1]["content"][1]["image_url"], str)


def test_rate_limit_headers_in_one_line():
    net = Net(offline=True)
    net.limits["api.groq.com"] = {"x-ratelimit-remaining-requests": "9", "x-ratelimit-limit-requests": "10",
                                  "x-ratelimit-reset-requests": "6s"}
    assert providers.limits("groq", net) == "9/10 requests left, resets 6s"
    assert providers.limits("gemini", net) == ""


def test_windows_host_from_route_table(monkeypatch, tmp_path):
    route = "Iface\tDestination\tGateway\nX\t00000000\t0100A8C0\n"
    real = providers.Path

    def fake(p):
        return {"/proc/version": tmp_path / "v", "/proc/net/route": tmp_path / "r"}.get(p) or real(p)

    (tmp_path / "v").write_text("Linux version x-microsoft-standard-WSL2")
    (tmp_path / "r").write_text(route)
    monkeypatch.setattr(providers, "Path", fake)
    assert providers.windows_host() == "192.168.0.1"


def test_ollama_found_on_the_windows_host(monkeypatch):
    monkeypatch.setattr(providers, "windows_host", lambda: "10.0.0.1")
    monkeypatch.setattr(providers, "_up", lambda url: "10.0.0.1" in url)
    cfg = config.Config()
    assert providers.find_ollama(cfg) == "the Windows host 10.0.0.1" and cfg.ollama_url == "http://10.0.0.1:11434"
    providers.forget_ollama()
    pinned = config.Config(ollama_pinned=True)
    assert providers.find_ollama(pinned) == ""


def test_stack_names_providers_or_the_reason():
    cfg = config.Config(keys={"gemini": "k", "groq": "k"}, geoclip=False)
    assert providers.stack(cfg, ["gemini", "groq"]) == "Gemini + Groq"
    assert providers.stack(cfg, []) == providers.why_none(cfg)


def test_local_model_listing_is_read_not_fixed():
    page = ('<ul><li><a href="/library/fam-a"><span>vision</span><span>tools</span></a></li>'
            '<li><a href="/library/fam-b"><span>embedding</span><span>vision</span></a></li>'
            '<li><a href="/library/fam-c"><span>tools</span></a></li></ul>')
    assert hardware.families(page) == ["fam-a"]
    tags = '<a href="/library/fam-a:4b"></a><a href="/library/fam-a:27b"></a><a href="/library/fam-a:27b-q8_0"></a><a href="/library/fam-a:latest"></a>'
    assert hardware.size_tags("fam-a", tags) == ["27b", "4b"]
    assert hardware.params("fam-a:27b") == 27.0 and hardware.params("fam-a:latest") == 0.0


def test_geoclip_is_on_by_default_and_the_config_turns_it_off(tmp_path, monkeypatch):
    from geosint import config as cfgmod

    assert cfgmod.Config().geoclip is True
    monkeypatch.setenv("GEOSINT_CONFIG_DIR", str(tmp_path))
    (tmp_path / "config.toml").write_text("geoclip = false\n")
    assert cfgmod.load().geoclip is False
