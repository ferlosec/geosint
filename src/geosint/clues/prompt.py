"""The clue extraction prompt. One prompt for every provider; strict JSON out."""

from __future__ import annotations

import json
import re

from geosint import refdata

SYSTEM = """You are a geolocation analyst. You extract verifiable clues from one photo.
Rules:
- Ignore people. Do not describe, identify or speculate about any person, face, body, clothing or identity. People are never clues.
- Report only what is visible. No guessing beyond the pixels. Lower confidence when unsure.
- Transcribe text exactly as written, with ISO 639-1 language and ISO 15924 script.
- Every clue has a bounding box [x0, y0, x1, y1] as fractions of image width and height (0 to 1).
- Location candidates are hypotheses. They are checked against map data later.
- Output one JSON object and nothing else."""

# Every category the model must cover: at least one clue, or the category named in "none_visible".
CATEGORIES = {
    "text": "signs, shop names, house numbers, plates, any writing",
    "landmark": "named places or well-known structures the scene resembles",
    "water": "sea, lake, river, canal, pond, wetland, salt flat: and how the water looks",
    "terrain": "mountains, hills, flat land, coast, desert, valley",
    "vegetation": "trees, crops, grass, the biome they suggest",
    "landuse": "roads, farms, fields, settlements, industry",
    "building": "buildings, bridges, towers, poles, any built structure and its style",
    "sky": "sky, light, snow, season cues",
    "road": "road markings, bollards, signs, kerbs, driving side",
}
KINDS = sorted(set(CATEGORIES) | {"infrastructure", "skyline", "shadow", "weather"})

# The most items each list in an answer may hold. The prompts state them, and a local model's reply limit
# is computed from the schema with every list filled to these counts.
CLUE_CAP = 2 * len(CATEGORIES)
CAPS = {"clues": CLUE_CAP, "locations": 5, "candidates": 5, "named_places": 3, "landmarks": 3, "none_visible": len(CATEGORIES),
        "bbox": 4, "osm": 3, "cues": 3, "sentences": 5}  # sentences: summary.MAX_SENTENCES
DEFAULT_CAP = 3
TEXT_WORDS = 12  # the prompts ask for text values under this many words
WORDS = {"sentences": 25}  # longer text values, by key
OPTIONAL = {"attrs": 3}  # objects whose keys are filled only when seen: at most this many
CHARS_PER_WORD = 6
FIRMER = ("Your last answer was cut off before the JSON ended. Return the JSON object only. Keep every list to the "
          "number asked, every text value under 12 words, and never repeat an item.")

SCHEMA = """{
  "clues": [
    {
      "kind": "building | infrastructure | landmark | landuse | road | shadow | sky | skyline | terrain | text | vegetation | water | weather",
      "label": "short description of the thing seen",
      "value": "exact transcription for text clues, else empty",
      "confidence": 0.0,
      "bbox": [0.0, 0.0, 1.0, 1.0],
      "language": "ISO 639-1 or empty",
      "script": "ISO 15924, e.g. Latn, Cyrl, Arab, or empty",
      "osm": ["feature keys from the list below that this clue shows"],
      "attrs": {
        "phone": "digits as written, if a phone number is visible",
        "postcode": "as written, if a postcode is visible",
        "driving_side": "left | right, only if traffic or parked cars show it",
        "plate_band_code": "country letters on a licence plate band, if legible",
        "brand": "shop or company name, if visible",
        "name": "proper name of the landmark, building, street or business, if written or if you recognise it with confidence. Never a description",
        "relief": "terrain clues: mountains | hills | flat | coast | desert | valley",
        "water": "water clues: sea | lake | river | canal | pond | wetland | salt | reservoir",
        "biome": "vegetation clues: tropical | arid | mediterranean | temperate | boreal | tundra | alpine",
        "season": "sky or vegetation clues: winter | spring | summer | autumn, only if visible",
        "cues": ["cue ids from the list below"]
      }
    }
  ],
  "none_visible": ["categories with nothing visible"],
  "landmarks": [
    {"name": "proper name of a known place this resembles", "reason": "what in the photo matches it", "confidence": 0.0}
  ],
  "sun": {
    "shadows_visible": "true or false: are there shadows cast by sunlight?",
    "sun_elevation_deg": "number 0-90 measured from a shadow, or null",
    "elevation_uncertainty_deg": "number, your error margin in degrees",
    "shadow_direction_image": "left | right | toward_camera | away_from_camera | null",
    "evidence": "which object and shadow you measured"
  },
  "weather": {
    "sky": "clear | partly_cloudy | overcast | unknown",
    "ground": "dry | wet | snow | unknown",
    "precipitation": false,
    "foliage": "full | partial | bare | unknown"
  },
  "scene": "urban | suburban | rural | mountain | coastal | indoor | unknown",
  "candidates": [
    {"name": "most specific place name, city, country", "country_code": "ISO 3166-1 alpha-2", "lat": null, "lon": null, "confidence": 0.0, "reason": "which clues"}
  ]
}"""


FIRST_SCHEMA = """{
  "interpretation": "one or two sentences on what the scene shows: places and scenery only, never people",
  "locations": [
    {"country": "", "country_code": "ISO 3166-1 alpha-2", "region": "", "city": "", "landmark": "named place, or empty",
     "lat": null, "lon": null, "radius_km": 0, "confidence": 0, "reasons": "which visible things point there"}
  ],
  "named_places": [{"name": "proper name of a landmark you recognise", "reason": "what in the photo matches it", "confidence": 0}],
  "clues": [{"type": "one category name", "label": "short description of the thing seen", "bbox": [0, 0, 0, 0]}],
  "none_visible": ["categories with nothing visible"]
}"""


SEARCH = ("You can search the web. Use it to resolve readable text, brand names and landmarks to named places and "
          "coordinates. Base every location on what is visible in the photo; a search result alone is not evidence.")


def first(context: str = "", guess: str = "", size: tuple[int, int] = (0, 0), search: bool = False) -> str:
    """The first read: where is this, and what in the picture says so. Short, so small models answer it well."""
    parts = [
        f"Where was this photo taken? Answer as a geolocation analyst. Never describe people. Every text value under {TEXT_WORDS} words.",
        "Return one JSON object and nothing else, matching this schema:",
        FIRST_SCHEMA,
        "locations: up to 5, most likely first. Always give your best estimate, with latitude and longitude. "
        "confidence is 0 to 100. radius_km is how far off you may be.",
        f"named_places: at most {CAPS['named_places']}. "
        f"clues: the visible things you used as evidence, at most {CLUE_CAP}, each one once. Each needs a bbox [x, y, width, height] in image pixels"
        + (f"; the image is {size[0]} x {size[1]} pixels" if size[0] else "") + ". "
        "Give at least one clue per category, or put the category name in none_visible. Categories:\n"
        + "\n".join(f"- {k}: {v}" for k, v in CATEGORIES.items()),
    ]
    if search:
        parts.append(SEARCH)
    if context:
        parts.append(f"Analyst context (may be wrong): {context}")
    if guess:
        parts.append(f"The analyst thinks it may be in or near: {guess}. Check this first, but say so if the photo does not fit.")
    return "\n\n".join(parts)


def first_to_standard(d: dict, size: tuple[int, int]) -> dict:
    """A first-read answer in the shape the fuse step reads: clues, landmarks, candidates, interpretation."""
    w, h = (size[0] or 1), (size[1] or 1)
    clues = []
    for c in d.get("clues") or []:
        if not isinstance(c, dict) or not c.get("label"):
            continue
        box = c.get("bbox")
        frac = None
        if isinstance(box, (list, tuple)) and len(box) == 4 and all(isinstance(v, (int, float)) for v in box):
            x, y, bw, bh = (float(v) for v in box)
            if max(x, y, bw, bh) > 1.0:  # pixels; a model that answers in fractions is taken as it is
                x, y, bw, bh = x / w, y / h, bw / w, bh / h
            frac = [max(0.0, min(1.0, x)), max(0.0, min(1.0, y)), max(0.0, min(1.0, x + bw)), max(0.0, min(1.0, y + bh))]
            if frac[2] - frac[0] <= 0 or frac[3] - frac[1] <= 0:
                frac = None
        clues.append({"kind": str(c.get("type") or "").lower().strip(), "label": str(c["label"]), "bbox": frac,
                      "value": str(c.get("text") or ""), "confidence": 0.5})
    places, cands = [], []
    for p in d.get("named_places") or []:
        if isinstance(p, dict) and p.get("name"):
            places.append({"name": p["name"], "reason": p.get("reason") or "", "confidence": _unit(p.get("confidence"))})
    for g in (d.get("locations") or [])[:5]:
        if not isinstance(g, dict):
            continue
        parts = [str(g.get(k) or "").strip() for k in ("landmark", "city", "region", "country")]
        name = ", ".join(dict.fromkeys(x for x in parts if x))
        if not name:
            continue
        if parts[0] and not any(str(x["name"]).lower() == parts[0].lower() for x in places):
            places.append({"name": parts[0], "reason": str(g.get("reasons") or ""), "confidence": _unit(g.get("confidence"))})
        cands.append({"name": name, "country_code": g.get("country_code") or "", "lat": g.get("lat"), "lon": g.get("lon"),
                      "confidence": _unit(g.get("confidence")), "reason": str(g.get("reasons") or ""), "radius_km": g.get("radius_km")})
    return {"clues": clues, "landmarks": places, "candidates": cands, "none_visible": d.get("none_visible") or [],
            "interpretation": str(d.get("interpretation") or "")}


def _unit(v) -> float:
    """A 0-100 confidence as 0-1; a model that answers 0-1 is taken as it is."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return 0.3
    return max(0.0, min(1.0, x / 100 if x > 1 else x))


SUN = """Look only at the shadows in this photo.

Pick one vertical object standing on flat ground (a person-free post, pole, bollard, wall edge, tree trunk or
building corner) and its shadow on the ground. Estimate the object's height and its shadow's length in the same
unit. Sun elevation in degrees = atan(height / shadow length). Long shadows mean a low sun, short shadows a high sun.

Return JSON only:
{"shadows_visible": true or false, "sun_elevation_deg": number or null, "elevation_uncertainty_deg": number,
 "shadow_direction_image": "left | right | toward_camera | away_from_camera | null",
 "evidence": "which object and shadow you measured, with the two lengths"}

shadows_visible is false only when nothing casts a sharp shadow (overcast, night, indoor, all in shade).
Never describe people."""


COVER = ("Cover every category below. Give at least one clue for each, with its own bbox and confidence, "
         "or put the category name in none_visible:\n"
         + "\n".join(f"- {k}: {v}" for k, v in CATEGORIES.items()))

LANDMARKS = ("landmarks: does this resemble a known named place? Give up to 3 proper names with the reason. "
             "They are hypotheses and are checked against Wikidata, OpenStreetMap and geotagged photos. Empty if none.")

STRICT = ("Your last answer listed too few clues. Look again at every part of the image: background, edges, sky, "
          "ground, small signs. List every visible clue, one per object, at least one per category or in none_visible.")


def tile(context: str = "") -> str:
    """Prompt for one quarter of the image: clues only, boxes relative to this crop."""
    return "\n\n".join([
        "This is one quarter of a larger photo, cropped so small details are readable. "
        "List only clues you can see in this crop. Boxes are fractions of this crop.",
        "Return JSON: {\"clues\": [...], \"none_visible\": [...]} where each clue follows this schema:",
        SCHEMA[SCHEMA.index("{", 2):SCHEMA.index("  ],")].strip().rstrip(","),
        COVER,
        "Feature keys for \"osm\": " + ", ".join(sorted(refdata.load("osm_features.toml")["features"])),
        "Cue ids for attrs.cues: " + "; ".join(cue_ids()),
        *( [f"Analyst context (may be wrong, use only to read clues): {context}"] if context else []),
    ])


def strict(context: str = "") -> str:
    return build(context) + "\n\n" + STRICT


def cue_ids() -> list[str]:
    out = []
    for name in ("plates.toml", "road_lines.toml", "bollards.toml", "poles.toml"):
        out += [f'{c["id"]} ({c["label"]})' for c in refdata.load(name).get("cue", [])]
    return out


def build(context: str = "") -> str:
    feats = ", ".join(sorted(refdata.load("osm_features.toml")["features"]))
    parts = [
        f"Extract geolocation clues from this image: at most {CLUE_CAP} clues, each object once, every text value under {TEXT_WORDS} words.",
        "Return JSON matching this schema:",
        SCHEMA,
        COVER,
        f"Feature keys for \"osm\": {feats}",
        "Cue ids for attrs.cues: " + "; ".join(cue_ids()),
        "sun.sun_elevation_deg: estimate from the ratio of a vertical object's height to its shadow length "
        "(elevation = atan(height / shadow)). Null if no measurable shadow.",
        "Give at most 5 candidates, most likely first. Use null lat/lon if unsure; names are geocoded. "
        "Make candidate names as specific as the clues allow: a named square, street or landmark with its city beats a city alone.",
        "For every landmark you recognise, add a landmark clue with attrs.name set to its proper name. "
        "Named landmarks are searched on OpenStreetMap around each candidate and are the strongest check.",
        LANDMARKS,
    ]
    if context:
        parts.append(f"Analyst context (may be wrong, use only to read clues): {context}")
    return "\n\n".join(parts)


def _expand(v, key: str = ""):
    """The schema with each list at its cap and each text at the length an answer may have."""
    if isinstance(v, dict):
        items = list(v.items())
        if key in OPTIONAL:
            items = sorted(items, key=lambda kv: -len(json.dumps(kv[1])))[:OPTIONAL[key]]
        return {k: _expand(x, k) for k, x in items}
    if isinstance(v, list):
        return [_expand(v[0], key) if v else ""] * CAPS.get(key, DEFAULT_CAP)
    if isinstance(v, str):
        if key in WORDS:
            return "x" * (WORDS[key] * CHARS_PER_WORD)
        if "|" in v:
            return "x" * max(len(x.strip()) for x in v.split("|"))
        return "x" * min(len(v) or TEXT_WORDS * CHARS_PER_WORD, TEXT_WORDS * CHARS_PER_WORD)
    return v


def reply_chars(text: str) -> int:
    """Characters of the longest answer a prompt allows: its JSON schema with every list filled to its cap.

    The schema is the largest {...} in the prompt that parses as JSON. A template written as prose
    (true or false, a | b) counts twice its length.
    """
    best, dec = None, json.JSONDecoder()
    for m in re.finditer(r"\{", text):
        try:
            obj, end = dec.raw_decode(text, m.start())
        except ValueError:
            continue
        if isinstance(obj, dict) and (best is None or end - m.start() > best[1]):
            best = (obj, end - m.start())
    if best is not None:
        return len(json.dumps(_expand(best[0]), ensure_ascii=False))
    spans = [m.group(0) for m in re.finditer(r"\{.*\}", text, re.S)]
    return 2 * max((len(x) for x in spans), default=len(text) // 4)
