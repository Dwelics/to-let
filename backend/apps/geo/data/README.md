# Locality boundaries (OpenStreetMap data)

`hsr-layout.geojson` holds **HSR Layout** and its **7 sectors** (Bengaluru), as polygons.

## Source and licence

- **Data © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors.**
- It is available under the [Open Database License (ODbL) 1.0](https://opendatacommons.org/licenses/odbl/1-0/).
- **OSM elements:**
  - relation 17168010 (HSR Layout, `place=suburb`, version 2, 2025-05-07);
  - relations 17168003–17168009 (Sector 7…1, `place=quarter`, version 2, 2025-05-20).
- The OSM mapper took these from the BDA e-auction maps (`source` tag).
- Downloaded through the Overpass API. The OSM database state was `2026-11-05T06:47:20Z`.

## What the licence asks of us (ADR-0005 §4)

1. **Attribution.** Any public map, locality page or app screen that shows this data must say "© OpenStreetMap contributors" and link to `https://www.openstreetmap.org/copyright`.
2. **Share-alike.** The `Locality` table holds this data. If we use it publicly, we offer the same data under the ODbL: this file is enough.
3. **Keep it unchanged.** Homes get their locality by a point-in-polygon lookup, which the OSMF Geocoding Guideline treats as geocoding. That holds while the shapes stay unmodified OSM data. If a boundary is wrong:
   - fix it in OpenStreetMap itself;
   - then run `python scripts/fetch_osm_localities.py` again.
   - Never edit the coordinates here or in the admin.

## Refresh or add an area

1. Add the relation IDs to `AREAS` in `scripts/fetch_osm_localities.py`. Find the IDs on openstreetmap.org: right-click → "Query features".
2. Run the script. It makes one Overpass request.
3. Review the diff.
4. Load it: `docker compose exec web python manage.py load_localities`. That is a dev-DB write: you run it yourself.

# Places around the area (OpenStreetMap data, D-52)

`hsr-layout-places.json` holds the public places in and around HSR Layout that the seeker pages name: metro stations, bus stops, hospitals, clinics, medical shops, schools, colleges, grocery shops, parks, banks, places to eat, gyms, and PGs / hostels / guest houses. `apps/geo/places.py` reads it once per process; there is no table and nothing to load.

- **Data © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors**, under the [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/). The file says so in its own header (`attribution`, `license`).
- One row per place: `kind`, `name`, `name_kn` (OSM's `name:kn`, or empty), `lon`, `lat`, `locality` (the sector it lies in, or `null` outside HSR Layout) and `osm` (the element: `n`ode, `w`ay or `r`elation + its ID).
- **Nothing personal, nothing we can't stand behind.** Only the columns above are kept: never a phone number, e-mail, website, address, opening hours or the mapper's name. A place without a name is left out. The pages say that we have not checked these places, and they are never shown as homes on To-Let.
- **Attribution and share-alike** work as for the localities above: every page that shows a place carries the linked credit, and this file is the derived data we offer under the ODbL.
- **Distances** on a home's page are measured from the home's masked point (ADR-0005), never from its pin, and shown rounded ("about 400 m").

## Refresh the places

1. Run `python scripts/fetch_osm_places.py` (host Python, internet). It makes one Overpass request around the area's localities file and rewrites the JSON, one place per line.
2. Review the diff (new kinds need their words in the copy deck: `place.kind.*`, and `place.near.*` for the kinds a home's page names).
3. Commit it. Nothing to load: the next start of the web process reads the new file.

# The places people search for: Bengaluru (D-68) and all of India (D-69)

`bengaluru-areas.json` and `india/<state>.json` hold the places the place box offers (Find a home, Post a home): `manage.py load_areas` makes each row a locality with a point (no drawn shape). Every start loads a file once (`--if-empty`).

- **Data © [OpenStreetMap](https://www.openstreetmap.org/copyright) contributors**, under the [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/); each file says so in its header.
- `bengaluru-areas.json` (`scripts/fetch_osm_areas.py`): about 2,100 named places of the Bengaluru Urban and Bengaluru Rural districts (suburbs, neighbourhoods, quarters, towns, villages), each with the PIN code of the India Post boundary its point lies in (the boundaries come from OSM, sourced there from NIC's PostalGIS; we keep only the code, not the shape).
- `india/<state>.json` (`scripts/fetch_osm_india.py`): about 24,000 cities, towns, suburbs, quarters and neighbourhoods of every state and union territory, with the state's name, OSM's other English names (Bombay, Madras) plus a short list of renamed cities (Gurgaon / Gurugram), the Kannada name when OSM has one, and a PIN code only when the place itself carries one. Villages are left out outside Bengaluru (about 178,000 nodes): people there type the town or the pincode, or use the phone's place. A big state is split into parts (`kerala.json`, `kerala-2.json`) so each file stays under the repository's 500 KB limit.
- Columns: `slug, name, name_kn, kind, pincode, district, lon, lat, osm` (+ `state, aliases` in the India files). Nothing personal.

## Refresh them

1. `python scripts/fetch_osm_areas.py` / `python scripts/fetch_osm_india.py` (host Python, internet; one Overpass request each, `--save answer.json` keeps it, `--answer answer.json` rebuilds from it).
2. Review the diff.
3. Load: `docker compose exec web python manage.py load_areas` (updates what changed; a place staff changed is overwritten by a full load, so prefer `--file` for one file).
