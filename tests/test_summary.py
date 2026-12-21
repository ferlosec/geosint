"""The AI summary validator: what a model may say on top of a result. Placeholders only."""

from geosint import summary

FACTS = {
    "scene": "<scene>",
    "verdict": "NARROWED",
    "decided_level": "city",
    "place": "<Place>, <Region>",
    "radius_m": 900,
    "levels": {"country": {"value": "<Country> (AA)", "percent": 80, "passes": True}},
    "percent_calibrated": False,
    "possible_places": [{"place": "<Place>", "fit_percent": 60, "suggested_by": ["<model>"]}],
    "signals": [{"id": "C1", "seen": "<seen>", "outcome": "match", "found": "<found>", "source": "<source>"},
                {"id": "C2", "seen": "<seen two>", "outcome": "not found", "found": "", "source": "<source>"}],
    "clues_seen": 4,
    "cannot_check": {"count": 0, "why": ""},
    "no_checks_reason": "",
}
GOOD = ["A street with shops and trees.", "Taken in <Place> [C1].", "The map has the feature seen in the photo [C1]."]


def test_a_grounded_summary_passes():
    assert summary.validate(GOOD, FACTS) == ""


def test_too_few_or_too_many_sentences_fail():
    assert "sentences" in summary.validate(GOOD[:2], FACTS)
    assert "sentences" in summary.validate(GOOD + ["One more [C1]."] * 3, FACTS)


def test_several_sentences_in_one_item_are_counted_one_by_one():
    packed = [" ".join(GOOD), "Another one [C1]. And another [C1]. And a last one [C2]."]
    assert summary.split(packed)[:3] == GOOD and len(summary.split(packed)) == 6
    assert "got 6" in summary.validate(packed, FACTS)


def test_a_long_sentence_fails():
    long = "It " + "really " * summary.MAX_WORDS + "is in <Place> [C1]."
    assert "longer than" in summary.validate([GOOD[0], long, GOOD[2]], FACTS)


def test_not_a_list_of_strings_fails():
    assert summary.validate("text", FACTS) and summary.validate([1, 2, 3], FACTS)


def test_people_tags_ids_and_unknown_citations_fail():
    assert "people" in summary.validate([GOOD[0], "A woman walks in <Place> [C1].", GOOD[2]], FACTS)
    assert "raw map tag" in summary.validate([GOOD[0], "The map has amenity=cafe here [C1].", GOOD[2]], FACTS)
    assert "raw map tag" in summary.validate([GOOD[0], "The entry Q12345 is here [C1].", GOOD[2]], FACTS)
    assert "not a signal" in summary.validate([GOOD[0], "It is in <Place> [C9].", GOOD[2]], FACTS)


def test_no_clues_is_refused_when_there_are_clues():
    assert "no clues" in summary.validate([GOOD[0], "There are no clues in the photo.", GOOD[2]], FACTS)


def test_a_location_claim_needs_a_citation_and_known_numbers():
    assert "without a citation" in summary.validate([GOOD[0], "Taken in <Place>.", GOOD[2]], FACTS)
    assert "number not in the result" in summary.validate([GOOD[0], "It is 4321 m from <Place> [C1].", GOOD[2]], FACTS)


def test_a_place_that_is_not_in_the_result_fails():
    assert "not in the result" in summary.validate([GOOD[0], "It is near Zzzplace [C1].", GOOD[2]], FACTS)


def test_hedging_is_refused():
    for word in ("likely", "may", "appears", "suggests", "not decided", "not confirmed"):
        assert "hedges" in summary.validate([GOOD[0], f"It {word} be in <Place> [C1].", GOOD[2]], FACTS)

