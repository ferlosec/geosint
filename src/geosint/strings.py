"""Words shown to people, in one place: web console, terminal, reports.

Short, common words for readers whose first language is not English. Verdict names stay as they are.
<placeholders> in braces are filled in by the caller.
"""

# verdicts in plain words. The code (FIXED, NARROWED ...) stays in the exports and is shown small beside the label.
VERDICT_LABEL = {
    "FIXED": "Street level",
    "NARROWED:street": "Street level",
    "NARROWED:city": "City level",
    "NARROWED:country": "Country level",
    "NARROWED": "Located to an area",
    "UNRESOLVED": "Not located",
    "PLACE NOT FOUND": "Not located: no real place",
    "SYNTHETIC (declared)": "AI-made, the file says so",
    "LIKELY SYNTHETIC": "Likely AI-made",
    "EDITED": "Edited",
    "NO SYNTHETIC SIGNALS": "No AI or edit marks",
    "UNDETERMINED": "Can't tell",
    "TIME-CONSISTENT": "Time fits",
    "TIME-INCONSISTENT": "Time does not fit",
    "TIME-BOUND": "Possible time window",
    "CONSISTENT": "Claim fits",
    "INCONSISTENT": "Claim does not fit",
    "UNVERIFIABLE": "Claim can't be checked",
}
VERDICT_MEANS = {
    "FIXED": "Located to street level. The photo was taken within the radius shown.",
    "NARROWED:city": "Located to this city. The radius is the area the checks cover.",
    "NARROWED:country": "Located to this country. No city passed the city level.",
    "NARROWED": "Located to this area.",
    "UNRESOLVED": "No place passed a level, or two places passed equally.",
    "PLACE NOT FOUND": "The file says it is AI-made and nothing in it matches a real place.",
    "SYNTHETIC (declared)": "The file itself declares that an AI tool made it.",
    "LIKELY SYNTHETIC": "Marks of an AI tool were found. The file does not declare it.",
    "EDITED": "The file was changed after capture. It may still show a real place.",
    "NO SYNTHETIC SIGNALS": "Nothing in the file points to AI or editing. This does not prove it is real.",
    "UNDETERMINED": "The file has too little data to say anything.",
    "TIME-CONSISTENT": "The stated capture time fits the shadows.",
    "TIME-INCONSISTENT": "The stated capture time does not fit the shadows or the other dates in the file.",
    "TIME-BOUND": "The shadows fit this time window on the stated date.",
    "CONSISTENT": "Two or more checks match the claimed place and time. None conflicts.",
    "INCONSISTENT": "At least one check conflicts with the claimed place or time.",
    "UNVERIFIABLE": "Too few checks could run.",
}


F_COORDS = "Coordinates"
F_CLOSEST = "Closest possible place"
NOT_CONFIRMED = "below every level"
COUNTRY_ONLY = "none: located to country level"


def verdict_label(verdict: str, level: str = "") -> str:
    """The verdict in plain words; the code itself when it has no label."""
    return VERDICT_LABEL.get(f"{verdict}:{level}") or VERDICT_LABEL.get(verdict) or verdict.replace("_", " ")


def verdict_means(verdict: str, level: str = "") -> str:
    return VERDICT_MEANS.get(f"{verdict}:{level}") or VERDICT_MEANS.get(verdict, "")


# levels
LEVEL = {"country": "Country", "city": "City", "street": "Street"}
TO_LEVEL = "to {level}"
NOT_CALIBRATED = "(not yet calibrated)"
CALIBRATION_HELP = "Fit per level from the checks at this place. Weights are set by hand, not yet fitted: not probabilities."

# summary
SUMMARY_TITLE = "Summary · {n} checks"
SUMMARY_TEMPLATE = " · written from the result"
SUMMARY_HEADING = "SUMMARY"

# tiles
FILE_CHECK = "File check"
TIME = "Time"
CHECKS = "Checks"
CHECKS_WORD = "{n} matched"
CLUE_KIND = {
    "text": "Text", "landmark": "Known places", "building": "Buildings", "infrastructure": "Street objects", "road": "Roads",
    "landuse": "Land use", "vegetation": "Plants", "terrain": "Terrain", "water": "Water", "skyline": "Skyline", "sky": "Sky",
    "weather": "Weather", "shadow": "Shadows",
}
CLUE_TYPES = "Clue types"
EXPAND_PHOTO = "Show the photo large"
NO_CHECKS = "No checks ran: {why}"
NO_CHECKS_WORD = "NONE"
NO_CHECKS_SHORT = "no checks ran"
NO_PLACE = "no possible place to check"
NO_DATE = "NO DATE"
NO_DATE_SUB = "the file has no date"
NOT_DECISIVE = "shadow estimate not decisive"
NO_SHADOW = "no shadow to test it"
FOR_PLACE = "at location {n}"

# sections
LOCATION_DETAILS = "Location details"
HOW_FOUND = "How it was found"
CANT_CHECK = "Can't check"
CANT_CHECK_LINE = "Can't check: {n}"
NOT_CHECKED_HERE = "not checked at this place"
SEEN_MATCHED = "Seen → what it matched, or why not"
COMPARE = "Compare places"
PLACE_CHECKS = "Checks at this place"
POSSIBLE_PLACES = "Possible places"
OTHER_PLACES = "Other possible places"
FIT_NOTE = "fit, not yet calibrated"
SUGGESTED_BY = "Suggested by: {who}"
SHOW_ALL = "Show all {n}"
SHOW_LESS = "Show less"
REVERSE_SEARCH = "Reverse image search"
PIXEL_CHECKS = {
    "ela": ("Error level analysis",
            "What it shows: the photo saved again as a JPEG and the difference made bright. A part saved at a different quality "
            "from the rest can stand out. What it cannot show: whether anything was changed. Edges, text, fine texture and strong "
            "colour are bright in every photo. A photo saved many times, or not a JPEG, shows little."),
    "noise": ("Noise",
              "What it shows: the grain of the photo, measured block by block on smooth parts. Red blocks are noisier than the "
              "photo as a whole, blue quieter. A part pasted from another photo, or smoothed or sharpened, can differ. What it "
              "cannot show: whether anything was changed. Sky, shadow, focus blur, compression and the phone's own processing "
              "change the grain across every photo."),
    "copy_move": ("Copy-move",
                  "What it shows: patches that appear twice in the photo, joined by lines; each colour is one group moved by the "
                  "same shift. A cloned object, or something painted over with another part of the photo, can show as a group. "
                  "What it cannot show: whether anything was changed. Windows, tiles, fences and other repeated things match too. "
                  "Small, rotated or rescaled copies can be missed."),
}
PIXEL_NO_VERDICT = "An aid for the eye. It gives no verdict and does not change the file check."

REVERSE_SEARCH_WARNING = "Each link opens the service's upload page. Upload the face-blurred copy."
NOTES = "Notes ({n})"
TECH_LOG = "Technical log ({n})"
NOT_ENOUGH = "Not enough to decide"

# location fields
F_ACCURACY = "Accuracy"
F_PLACE = "Place"
F_LANDMARK = "Landmark"
F_CITY = "City"
F_COUNTRY = "Country"
F_MODELS = "Models"
GPS_CLAIM = "EXIF GPS, not confirmed by the photo"
GPS_OK = "EXIF GPS, confirmed by the checks"

# check outcomes: badge text and what each means
OUTCOME = {"MATCH": "MATCH", "NOT FOUND": "NOT FOUND", "CONFLICT": "CONFLICT", "CAN'T CHECK": "CAN'T CHECK"}
OUTCOME_HELP = {
    "MATCH": "Evidence supports this place.",
    "NOT FOUND": "No record in the source. Not evidence against the place.",
    "CONFLICT": "Evidence contradicts this place.",
    "CAN'T CHECK": "No source covers this kind of clue.",
}

# map
ATTRIBUTION_LINES = "Attribution lines"

# small-model notice (menu option 6 and the web key panel)
LIMIT_STEP = "stopped at your --timeout: {service} had not answered"
LIMIT_NOTE = "Not run, --timeout of {seconds} s reached: {services}."
SOURCE_FAILED = "{service} did not answer after 3 tries."
GENERATING_BOXES = "Generating clue boxes…"
STACK_HELP = "Models reading the photo. Click to change."
SMALL_MODEL = "Small local model. A free Gemini key adds a stronger second read."

# terminal footer
FOOTER = "o open in web console · e export · v verbose"

# analysing screen
ANALYSING = "Analysing…"
STEP = {
    "read": "Reading file", "file": "File check", "faces": "Hiding faces", "models": "Models", "first": "First read", "clues": "Clues",
    "text": "Text", "known": "Known places", "map": "Map checks", "photo": "Photo match",
    "weather": "Weather and terrain", "summary": "Summary",
}
# what a row waits on when it runs long
STEP_SERVICE = {
    "models": "the providers' model lists", "first": "the AI model", "clues": "the AI model", "text": "the text reader", "known": "Wikidata and the geocoder",
    "map": "OpenStreetMap (Overpass)", "photo": "Wikimedia Commons",
    "weather": "the weather archive and terrain data", "summary": "the AI model",
}
WAITING_ON = "Waiting on {service}…"
STEP_NOT_RUN = "not needed"
STEP_STATE = {"waiting": "waiting", "running": "running", "done": "done", "skipped": "skipped", "timed out": "timed out", "failed": "failed"}
FIRST_READ = "First read · checking…"
FIRST_READ_PLACE = "{place} · {pct}%"
NO_PLACE_NAMED = "no place named"
CANCEL = "Cancel"
STOPPING = "Stopping…"
N_MATCHED = "{n} matched"


def count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def tally(m: int, nf: int, c: int) -> str:
    return f"{m} matched · {tally_sub(nf, c)}"


def tally_sub(nf: int, c: int) -> str:
    return f"{nf} not found · {count(c, 'conflict', 'conflicts')}"


def clue_footer(n: int, f: int) -> str:
    return f"{count(n, 'clue box', 'clue boxes')} · {count(f, 'face', 'faces')} hidden"


# local model setup (menu option 6, first run, web key panel)
HW_LINE = "This machine: {hw}"
HW_SUGGEST = "Suggested local model: {model} ({size} GB download), {speed}."
HW_NONE = "No listed local vision model fits this machine. A free Gemini key works without a GPU."
HW_HAVE = "Local model: {model}, within half the GPU memory."
HW_HEAVY = "Local model: {model}, more than half the GPU memory. A lighter model keeps the GPU free."
HW_ASK = "Download {model} now ({size} GB)?"
HW_NO_OLLAMA = "Ollama is not running. Install: https://ollama.com/download"
PULLING = "Downloading {model}: {pct}%"
PULLED = "{model} installed. It runs next."
PULL_FAILED = "The download stopped: {why}"

# optional keys: what each adds, and where to get one
KEYS_INFO = [
    ("mapillary", "MAPILLARY_TOKEN", "Adds Mapillary to the street-level photo search.", "https://www.mapillary.com/dashboard/developers (free)"),
    ("tineye", "TINEYE_API_KEY", "Automated reverse image search.", "https://services.tineye.com/TinEyeAPI (paid)"),
]
KEYS_NOTE = "Keys are optional."
OLLAMA_FOUND = "Ollama found on {where} ({url})."
SENSITIVE = "Sensitive mode"
SENSITIVE_ON = "Sensitive mode: only providers whose terms say inputs are not used for training, and local models."

