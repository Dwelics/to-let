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
