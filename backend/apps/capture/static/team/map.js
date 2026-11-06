/* The street map behind the pin on F1-03 (P3-I15): OpenStreetMap tiles drawn by Leaflet 1.9.4
 * (vendored, BSD-2-Clause: scripts/fetch_leaflet.py). The pin stays in the middle of the map
 * (screens.js draws it); after "Move the pin" the teammate drags the map under it, so the finger
 * never hides the pin. Before that the map can't be moved by accident.
 *
 * OpenStreetMap's tile policy (ADR-0007 §5c): the credit stays on the map (screens.js); tiles go
 * with our address as the Referer (the page itself sends none elsewhere); they are never fetched
 * ahead or kept for offline use (the service worker leaves other addresses alone). Without
 * internet the map still shows the area's outline and the phone's location circle. */

const ZOOM = 18; // about 0.6 m a pixel in Bengaluru: houses and lanes are clear
const SAME_PLACE_M = 0.05;

let L = null; // Leaflet, once loaded
let loading = null;
let map = null; // one map for the whole app, moved into each new F1-03 screen
let host = null;
let outline = null;
let outlineShape = null;
let circle = null;
let shown = null; // {lat, lng} the map was last set to
let shownFor = null; // the draft it was set for
let moving = false;
let onMoved = null;

export const tilesAddress = () => document.body.dataset.tiles || "";
export const mapReady = () => L !== null;
/** A finger is moving the map right now (the app waits before redrawing). */
export const isMoving = () => moving;

/** Load Leaflet once. Offline it comes from the phone (the service worker keeps it). */
export function loadMap() {
  if (!loading) {
    loading = import("./leaflet.js")
      .then(() => {
        L = window.L || null;
        return L !== null;
      })
      .catch((error) => {
        console.warn("the street map could not load", error);
        loading = null;
        return false;
      });
  }
  return loading;
}

function metres(a, b) {
  const rad = Math.PI / 180;
  const x = (b.lng - a.lng) * rad * Math.cos(((a.lat + b.lat) / 2) * rad);
  const y = (b.lat - a.lat) * rad;
  return Math.hypot(x, y) * 6371008.8;
}

function create(holder) {
  host = document.createElement("div");
  host.className = "leaflet-host";
  // On the page first: Leaflet reads the box's position when it starts, and a box that is not
  // on the page has none, so Leaflet would set its own (relative) and the map would be 0 high.
  holder.prepend(host);
  map = L.map(host, {
    zoomControl: false, // pinch to zoom; no small buttons (SC-11)
    attributionControl: false, // our own credit, always visible and big enough (screens.js)
    dragging: false,
    touchZoom: false,
    doubleClickZoom: false,
    scrollWheelZoom: false,
    boxZoom: false,
    keyboard: false,
    minZoom: 15,
    maxZoom: 19,
    inertia: false,
  });
  const address = tilesAddress();
  if (address) {
    L.tileLayer(address, {
      maxZoom: 19,
      keepBuffer: 1, // few tiles outside the view: light use, as the policy asks
      updateWhenIdle: true, // no tiles while the finger is still moving
      referrerPolicy: "strict-origin-when-cross-origin", // our address only, never the page
    }).addTo(map);
  }
  map.on("movestart", () => {
    moving = true;
  });
  map.on("moveend", () => {
    moving = false;
    if (!onMoved || !shown) return;
    const centre = map.getCenter();
    const point = { lat: centre.lat, lng: centre.lng };
    if (metres(point, shown) < SAME_PLACE_M) return; // the app set it, the teammate didn't move it
    shown = point;
    onMoved(point.lat, point.lng);
  });
}

/** Put the map into this screen's `holder` and show the pin.
 * pin {lat, lng}: the middle of the map; gps {lat, lng, accuracy_m} or null: the phone's own
 * location (a circle); area: the area's shape (GeoJSON) or null; movable: "Move the pin" is on;
 * moved(lat, lng): the teammate moved the map; label: the map's name for screen readers. */
export function showMap(holder, { ref, pin, gps, area, movable, moved, label }) {
  if (!L) return false;
  onMoved = null; // the app moves the map now, not the teammate
  if (map) holder.prepend(host);
  else create(holder);
  host.setAttribute("aria-label", label);
  if (movable) host.removeAttribute("role"); // it takes the arrow keys now
  else host.setAttribute("role", "img");
  map.invalidateSize({ animate: false, pan: false });
  const zoom = shownFor === ref && map.getZoom() !== undefined ? map.getZoom() : ZOOM;
  shown = { lat: pin.lat, lng: pin.lng };
  shownFor = ref;
  map.setView([pin.lat, pin.lng], zoom, { animate: false });
  if (area !== outlineShape) {
    outline?.remove();
    outlineShape = area;
    outline = area
      ? L.geoJSON(area, { interactive: false, style: { color: "#0b57d0", weight: 2, opacity: 0.7, fillOpacity: 0.03 } }).addTo(map)
      : null;
  }
  circle?.remove();
  circle =
    gps && gps.accuracy_m
      ? L.circle([gps.lat, gps.lng], { radius: gps.accuracy_m, interactive: false, color: "#0b57d0", weight: 1, fillOpacity: 0.15 }).addTo(map)
      : null;
  for (const handler of [map.dragging, map.touchZoom, map.doubleClickZoom, map.scrollWheelZoom, map.keyboard]) {
    if (movable) handler.enable();
    else handler.disable();
  }
  onMoved = movable ? moved : null;
  return true;
}
