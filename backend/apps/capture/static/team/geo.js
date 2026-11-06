/* Which of our areas holds a pin, worked out on the phone (F1-03 works without internet). The
 * shapes are OpenStreetMap's (ODbL), from GET /api/v1/team/areas. Like the server
 * (apps/geo/localities.locality_for_point), the smallest area wins: a sector before its layout.
 * The server decides again when the draft arrives (`out_of_area`). */

function inRing(lng, lat, ring) {
  let inside = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i, i += 1) {
    const [xi, yi] = ring[i];
    const [xj, yj] = ring[j];
    if (yi > lat !== yj > lat && lng < ((xj - xi) * (lat - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

function polygons(boundary) {
  return boundary.type === "Polygon" ? [boundary.coordinates] : boundary.coordinates;
}

function contains(boundary, lng, lat) {
  return polygons(boundary).some(
    ([outer, ...holes]) => inRing(lng, lat, outer) && !holes.some((hole) => inRing(lng, lat, hole)),
  );
}

function ringArea(ring) {
  let sum = 0;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i, i += 1) {
    sum += (ring[j][0] - ring[i][0]) * (ring[j][1] + ring[i][1]);
  }
  return Math.abs(sum / 2);
}

const size = (boundary) => polygons(boundary).reduce((total, [outer]) => total + ringArea(outer), 0);

/** The smallest of `areas` that holds the point, or null (outside every area we cover). */
export function areaFor(lat, lng, areas) {
  const holding = (areas || []).filter((area) => contains(area.boundary, lng, lat));
  holding.sort((a, b) => size(a.boundary) - size(b.boundary));
  return holding[0] || null;
}

/** Metres between two points (haversine; the same earth radius as the server). */
export function distanceM(a, b) {
  const rad = Math.PI / 180;
  const h =
    Math.sin(((b.lat - a.lat) * rad) / 2) ** 2 +
    Math.cos(a.lat * rad) * Math.cos(b.lat * rad) * Math.sin(((b.lng - a.lng) * rad) / 2) ** 2;
  return 2 * 6371008.8 * Math.asin(Math.sqrt(h));
}

/** A small drawing of the area's outline with the pin and its accuracy circle: used until the
 * street map (map.js, P3-I15) has loaded, or where it can't. SVG markup, sized by CSS. */
export function pinDrawing(area, lat, lng, accuracy) {
  const metresPerDegLat = 111320;
  const metresPerDegLng = 111320 * Math.cos((lat * Math.PI) / 180);
  const points = area ? polygons(area.boundary).flatMap(([outer]) => outer) : [];
  const xs = [lng, ...points.map((p) => p[0])];
  const ys = [lat, ...points.map((p) => p[1])];
  const pad = 0.0006;
  const [minX, maxX, minY, maxY] = [Math.min(...xs) - pad, Math.max(...xs) + pad, Math.min(...ys) - pad, Math.max(...ys) + pad];
  const width = 328;
  const height = 176;
  const scale = Math.min(width / ((maxX - minX) * metresPerDegLng), height / ((maxY - minY) * metresPerDegLat));
  const x = (value) => ((value - minX) * metresPerDegLng * scale).toFixed(1);
  const y = (value) => (height - (value - minY) * metresPerDegLat * scale).toFixed(1);
  const outline = area
    ? polygons(area.boundary)
        .map(([outer]) => `M${outer.map(([px, py]) => `${x(px)},${y(py)}`).join("L")}Z`)
        .join("")
    : "";
  const radius = Math.max(4, Math.min(60, (accuracy || 10) * scale));
  return `<svg class="pinmap" viewBox="0 0 ${width} ${height}" role="img" aria-hidden="true">
    ${outline ? `<path class="area" d="${outline}"/>` : ""}
    <circle class="acc" cx="${x(lng)}" cy="${y(lat)}" r="${radius.toFixed(1)}"/>
    <circle class="pin" cx="${x(lng)}" cy="${y(lat)}" r="7"/></svg>`;
}
