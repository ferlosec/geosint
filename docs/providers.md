# Providers

Vision models read the image and propose clues and candidate places. They never decide a verdict. Every provider with a key gets the same prompts and the same downscaled, face-blurred JPEG (longest side 1600 px; a local Ollama model gets its image encoder's native size), at the same time. Their answers are merged.

| Provider | Key | Cost | Sensitive mode | Data use (provider's terms) |
|---|---|---|---|---|
| Gemini | `GEMINI_API_KEY` or `GOOGLE_API_KEY` | free tier | off | Free tier: Google uses inputs and responses to improve its products (not in the EEA, Switzerland or UK). Paid tier: not used. |
| Groq | `GROQ_API_KEY` | free tier | off | Inference data is not retained by default; the terms do not state whether it is used for training. |
| Mistral | `MISTRAL_API_KEY` | free tier | off | Not used for training unless the account's training setting allows it (Commercial Terms 4.2). |
| OpenRouter | `OPENROUTER_API_KEY` | free models | off | Training depends on the provider that serves each model; free models follow their own account privacy setting. |
| OpenAI | `OPENAI_API_KEY` | paid | stays on | API inputs are not used for training unless the account opts in. |
| Anthropic | `ANTHROPIC_API_KEY` | paid | stays on | Commercial terms: Anthropic may not train models on API content. |
| Ollama | none | local | stays on | Runs on this machine; the image does not leave it. |

The table is `src/geosint/data/providers.toml`, with the source of each line and the date it was checked. Ollama is the default: it runs whenever it answers, with no key, and every hosted provider with a key runs beside it. `--providers` limits the run to the providers named. GitHub Models is not listed: GitHub retired it on 2026-07-30.

## Models

No model name is fixed in geosint. For each provider:

1. The provider's model-list API is read with the key.
2. Models are kept by the fields the provider publishes: Mistral `capabilities.vision`, OpenRouter image input, text output and a price of zero, Gemini `generateContent`. Ollama: the installed models the server reports with the `vision` capability. Groq, OpenAI and Anthropic publish no image field; the test decides.
3. Up to 12 models, newest first, get one test image drawn at random and are asked for a one-sentence description in a trivial JSON schema. A model passes when it returns valid JSON with a non-empty description; what it says is not judged. Passing models are ranked by speed. Testing stops once three pass (one for Ollama: the largest installed model within half the GPU memory first, then heavier ones, lightest first). A local model is first loaded into memory with a long timeout ("Loading <model> into memory…" with the elapsed time), so a slow disk never fails the test. The answer is read from the reply's content or, for thinking models, its reasoning field; thinking is turned off for JSON calls where the server allows it; JSON wrapped in other text is accepted.
4. Only passes are cached, for a week. A failure is tried again on the next run and after a model download, and its exact reason (timeout, empty reply, invalid JSON, HTTP status with the body) is shown in the notes. When every model fails the test, the first one is still asked for the first read and is used if it answers.

A model set by the analyst is used as it is, untested: `[models]` in the config, `GEOSINT_<PROVIDER>_MODEL`, `--model`, or the Model field in the web console. The analysing screen shows the model each provider runs under Models. A provider is left out only when its model fails both the test and the first read; the result notes give both reasons.

## Ensemble

1. **First read.** Every provider answers the same strict JSON: interpretation, up to 5 ranked places with coordinates and radius, clues with boxes.
2. **Merge.** Every place is geocoded. Places within 2 km are one place. A model backs a place when it named it, or when one of its positions lies within its stated radius (at least 2 km, at most 25 km). Each model counts once per place, with its best confidence and rank there.
3. **Score.** The model score of a place is the sum of each backing model's confidence divided by the rank it gave, over the number of models that answered. A place one model backs counts at most 0.5, however sure that model says it is.
4. **Shown** as "2 of 3 models agree (Gemini, Groq)" in the Location rows, on each possible place, and as one evidence row per place with every model's confidence and rank.

The checks then run on the merged places.

## Rate limits

Each provider's limits are respected. A 429 or 5xx answer is retried up to 5 times after the server's `Retry-After` (at most 20 s) or a doubling pause. A provider that stays limited is left out of that run with its error in the notes. The others go on.

## Grounded search

Gemini runs the first read with Google Search grounding. The prompt asks it to resolve readable text, brand names and landmarks to named places, and says a search result alone is not evidence. Every page it cites is stored as an evidence row (`web search (Gemini)`, the page title, the URL). When a model refuses JSON mode with the search tool, it is asked again without JSON mode. When it refuses the tool, it is asked without it, and that model is not grounded again. Clue passes and the summary are not grounded.

## Sensitive mode

`--sensitive`, `sensitive = true` in the config, `GEOSINT_SENSITIVE=1`, or the switch in the Providers and keys panel. Only providers whose terms say inputs are not used for training run, plus local models. With the table above: OpenAI, Anthropic, Ollama. Off by default.

## Ollama

geosint looks for Ollama at `http://localhost:11434`. Under WSL it also tries the Windows host (the default gateway), and says where it found it: `Ollama found on the Windows host 172.x.x.x`. `OLLAMA_HOST` or `ollama_url` in the config pins one address; nothing else is tried.

The Providers and keys panel and menu [6] read this machine's GPU memory and RAM, then suggest a local model. The list comes from the Ollama library's vision listing at that moment: entries marked vision, not embedding models, each with its size tags. Download sizes come from the Ollama registry. The largest model within half the GPU memory is suggested, so the GPU stays usable; the installed model is named when it already is within that. It is downloaded only when the analyst says yes. Ollama calls wait up to 900 s; hosted providers 180 s.

A local model of 12 billion parameters or less is called small. The result then has one note: "Small local model. A larger local model or a free Gemini key gives stronger results."

## Web console

The Keys and models drawer (K, or the key icon) never opens by itself. When fewer than two models run, one line above the answer says so ("No model reads photos. File, map and land checks run." or "One model: … A second cross-checks it.") with a Set up a model (or Add a model) button. The header chip lists the active stack ("local model + Gemini + GeoCLIP") or "No AI model". The drawer has the sensitive mode switch, the local model with this machine's GPU and RAM, one key field per hosted service with its sign-up link, and a table of every provider: cost, key state, the model in use, what it adds and its data terms.

`MAPILLARY_TOKEN` (or `mapillary` under `[keys]`) adds the nearest Mapillary photo to Street view and the street-level photo search. `TINEYE_API_KEY` adds automated reverse image search; it sends the face-blurred copy, as the `x-api-key` header. Both are masked in every log.

## Config file

`~/.config/geosint/config.toml` (Linux), `~/Library/Application Support/geosint/config.toml` (macOS), `%LOCALAPPDATA%\geosint\config.toml` (Windows). `GEOSINT_CONFIG_DIR` overrides.

```toml
sensitive = false
cache_days = 30
tiles = false       # true: investigate mode, the model also reads four quarter crops (slower)
geoclip = false     # turns GeoCLIP off (on by default: the first read and possible places)
ocr = true          # read text on this machine (RapidOCR)
# ollama_url = "http://localhost:11434"   # set it to pin one address
# Overpass endpoints to try, in order. Leave out to use the built-in list of public instances.
overpass = ["https://overpass-api.de/api/interpreter"]

[keys]
gemini = "..."
groq = "..."
mistral = "..."
openrouter = "..."
openai = "..."
anthropic = "..."
mapillary = "..."
tineye = "..."

[models]            # optional: skips the test for that provider
# groq = "<model id>"
```

Environment variables win over the file. Keys are never printed, logged, cached or written to a report. Screens show `set (N chars)`.

Keys typed in menu [6] or the web console panel are held in memory for that session. Both offer to save the key to `config.toml`: other settings in the file are kept, the file is written atomically with mode 0600.

## Prompt contract

The model returns strict JSON:

- `clues`: kind (`text`, `infrastructure`, `building`, `vegetation`, `terrain`, `landmark`, `skyline`, `shadow`, `weather`), label, value, language, script, bounding box as image fractions, confidence, OSM feature keys from a fixed list, curated cue ids.
- `sun`: shadows visible, estimated elevation and uncertainty, shadow direction in the image.
- `weather`: sky, ground, precipitation.
- `candidates`: up to 5 places with reason and confidence.

The prompt tells the model to ignore people. Fused output drops any clue whose label mentions a person, face, crowd, pedestrian or similar. Malformed JSON from a provider is an error row, not a guess.

## Choosing providers

`--providers gemini,groq` or `Geosint(providers=["gemini", "groq"])`. A named provider without a key, or one sensitive mode excludes, does not run. Without a provider, geosint still runs provenance, faces and authenticity, checks GeoCLIP places (on unless `geoclip = false`), and reports that no clue source was configured.

## Local model settings

Nothing is fixed per model or machine. Before a local model loads, geosint reads from Ollama its layers, attention heads and file size, and from its image encoder the native input size and patch size; nvidia-smi gives the free GPU memory. The image is sent at the encoder's native size. The reply limit (`num_predict`) is the prompt's JSON schema with every list filled to the count the prompt allows. The context (`num_ctx`) is the largest call's prompt, image tokens and reply limit, plus a margin, rounded up, and is the same for every call so Ollama does not reload the model. If the model and its cache would not fit in free GPU memory, the image is made smaller step by step, then the largest smaller installed vision model is taken. Thinking is off. A reply cut at its limit is asked again once with a firmer instruction, never with a larger limit. After loading, the Models step shows "on GPU" or "partly on CPU (<n> of <m> layers on GPU)". What a run measures (runtime memory, characters per token) is kept per model file in `local_models.json` in the cache folder and used on the next run. `--debug` prints the numbers of every call.
