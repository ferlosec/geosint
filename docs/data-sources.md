# Data sources

Every request carries `User-Agent: geosint/<version> (+https://github.com/ferlosec/geosint)`. Responses are cached for 30 days in the cache directory. Every request is listed in `result.json` and the HTML report with status and cached or live.

Everything below works without keys. Keys are upgrades: see [providers.md](providers.md).

### On this machine

| Source | Used for | Licence |
|---|---|---|
| [Ollama](https://ollama.com) with a vision model | First read and clues. geosint suggests the largest vision model within half the GPU memory, from the Ollama library's vision listing at that moment, with sizes from the Ollama registry. It downloads only after a yes. | Per model, shown on its Ollama page |
| [GeoCLIP](https://github.com/VicenteVivan/geo-clip) | Most likely areas with probabilities, in the first read and as possible places. On by default, on the CPU; `geoclip = false` turns it off. The first run downloads the [CLIP ViT-L/14](https://huggingface.co/openai/clip-vit-large-patch14) image encoder from Hugging Face (about 1.7 GB); offline, only the local copy is used | MIT |
| [open_clip](https://github.com/mlfoundations/open_clip) ViT-B-32 | Image similarity for photo match | MIT, weights per model card |
| [RapidOCR](https://github.com/RapidAI/RapidOCR) | Text in the photo, full image and 2x2 tiles | Apache 2.0 |
| [YuNet](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) | Finding faces to blur | MIT, see data/models/YUNET_LICENSE |

### Over the network

| Source | Used for | Limit kept | Terms |
|---|---|---|---|
| [Nominatim](https://nominatim.openstreetmap.org) | Geocoding places, reverse geocoding | 1 request per second, 1 at a time, cached | [Usage policy](https://operations.osmfoundation.org/policies/nominatim/), © OpenStreetMap contributors, ODbL |
| [Photon](https://photon.komoot.io) | Second geocoder: cross-checks every Nominatim result, and finds what Nominatim does not. Another place with the same name is checked too. | 1 request per second, 1 at a time, cached | [Fair use](https://photon.komoot.io), © OpenStreetMap contributors, ODbL |
| [Overpass API](https://overpass-api.de) and public mirrors | Feature and name checks around each place | 1 query per second on overpass-api.de and overpass.openstreetmap.fr, 2 at a time per server, mirrors in turn | © OpenStreetMap contributors, ODbL |
| [Overture Maps](https://docs.overturemaps.org) places, newest release on AWS | Names read in the photo, looked up among places around each place | duckdb reads only the row groups inside the area; one query at a time; cached | Places [CDLA-Permissive-2.0](https://cdla.dev/permissive-2-0/); each row keeps its source licence |
| [Wikidata](https://www.wikidata.org) API and SPARQL | Named places: type, position, photos that depict them | 2 requests per second (API), 1 per second (SPARQL), cached | CC0 |
| [Wikimedia Commons API](https://commons.wikimedia.org/w/api.php) | Geotagged photos and photos of a named place, for photo match | 2 requests per second, 4 at a time, thumbnails only, cached | [API etiquette](https://www.mediawiki.org/wiki/API:Etiquette), each file under its own licence |
| [Panoramax](https://panoramax.fr) federated API | Street-level photos for photo match | 5 requests per second, 4 at a time, thumbnails only, cached | Each photo under its own licence, mostly CC BY-SA 4.0 |
| [KartaView](https://kartaview.org) API v2 | Street-level photos for photo match | 5 requests per second, 4 at a time, thumbnails only, cached | CC BY-SA 4.0 |
| [Name Suggestion Index](https://nsi.guide) (jsDelivr npm copy) | Brands and operators read in the photo, and the countries where they operate | One download, cached 30 days | BSD-3-Clause |
| [Unicode CLDR](https://cldr.unicode.org) territory containment | Region codes in the brand list resolved to countries | One download, cached 30 days | Unicode License v3 |
| [Copernicus DEM GLO-30](https://registry.opendata.aws/copernicus-dem/) on AWS | Terrain relief at each place, 30 m | HTTP range reads of the cloud-optimised GeoTIFF, cached | © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018, provided under COPERNICUS by the European Union and ESA |
| [AWS Terrain Tiles](https://registry.opendata.aws/terrain-tiles/) | Terrain relief where Copernicus DEM has no tile, the skyline horizon, the 3D view | Cached | Mapzen terrarium: SRTM, GMTED, ETOPO1 and others, see the [attribution list](https://github.com/tilezen/joerd/blob/master/docs/attribution.md) |
| [ESA WorldCover](https://esa-worldcover.org) 10 m 2021 on AWS | Land cover at each place | HTTP range reads, cached | CC BY 4.0, Zanaga et al. 2022 |
| [Sentinel-2 L2A](https://registry.opendata.aws/sentinel-2-l2a-cogs/) via [Earth Search](https://earth-search.aws.element84.com/v1) | Snow seen in the photo against the scene classification within 3 days of the capture date | STAC search and HTTP range reads, cached | [Copernicus Sentinel data terms](https://sentinels.copernicus.eu/documents/247904/690755/Sentinel_Data_Legal_Notice), free and open |
| [Open-Meteo](https://open-meteo.com) historical archive | Weather and time zone at the capture time and place, climate zone | 5 requests per second, cached | [Terms](https://open-meteo.com/en/terms), CC BY 4.0, ERA5 Copernicus |
| [OpenStreetMap tiles](https://tile.openstreetmap.org) | Report map, web console street layer | Cached, single connection | [Tile usage policy](https://operations.osmfoundation.org/policies/tiles/), © OpenStreetMap contributors |
| [Esri World Imagery](https://www.arcgis.com/home/item.html?id=10df2279f9684e4a9f6a7f08febac2a9) | Satellite layer and 3D texture, display only | Fetched by the browser | Attribution shown: Esri, Maxar, Earthstar Geographics, GIS User Community |
| [Ollama registry](https://registry.ollama.ai) | Download sizes of the vision models geosint can suggest | Cached | [Ollama terms](https://ollama.com/terms) |

With `MAPILLARY_TOKEN`: [Mapillary](https://www.mapillary.com) Graph API adds street-level photos (4 at a time, thumbnails only, CC BY-SA 4.0, [terms](https://www.mapillary.com/terms)).

A request that fails is tried again after a timeout, a dropped connection, 429 or 5xx: at most 2 more times, with doubling backoff, honouring `Retry-After`. A source that still does not answer is named in the notes, and the checks it serves are `CAN'T CHECK`.

Reverse image search (Google Lens, Bing, Yandex, TinEye) is offered as links to each service's upload page. The image URL is never passed: the service would see the faces. The web console offers the face-blurred copy to upload. With `TINEYE_API_KEY`, geosint sends the face-blurred copy to the TinEye API and lists the copies found. No result page is scraped.

Nothing in the solar position computation uses the network.

## Mirrors

Overpass queries go to `overpass-api.de` first, then `overpass.openstreetmap.fr`, `overpass.kumi.systems`, `maps.mail.ru/osm/tools/overpass` and `overpass.private.coffee`, with waits between attempts. A response is cached only if it is valid JSON with an `elements` list and no runtime error. An HTML error page served with status 200 is retried, never cached as "nothing found".

## Offline

`--offline` reads the cache only. A request not in the cache is not sent; the check it serves does not run, and the notes say so.
