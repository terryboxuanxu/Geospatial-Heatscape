/* Background thread for the shade map: loads the city data, computes shade for sun
 * positions (cached) and routes, so the page never freezes while it works.
 *
 * Messages in:  {type:'init', slug, version}
 *               {type:'shade', id, time, lat, lon, trees, colors}      -> PNG of shadows and crowns for the map
 *               {type:'route', id, a, b, time, lat, lon, trees, extra, winter}
 *               {type:'besttime', id, segments:{fast,best}, times:[...], lat, lon, trees, winter}
 * Messages out: {type:'ready'|'shade'|'route'|'besttime'|'error', id, ...}
 * Times are epoch milliseconds.
 */
/* global importScripts, HeatEngine, SunCalc, CITYDATA */
// suncalc.js and the data files attach to `window`, which a worker does not have.
self.window = self;
let engine = null;
const cache = new Map(); // `${minute}|${trees}` -> slot
let cacheLimit = 48;     // set from the city's size: about 60 MB of cached street numbers at most

const SLOT_MS = 15 * 60 * 1000;

function slot(time, lat, lon, trees) {
  const minute = Math.round(time / 60000);
  const key = minute + '|' + trees;
  let value = cache.get(key);
  if (!value) {
    value = engine.shadeSlot(SunCalc.getPosition(new Date(time), lat, lon), trees, false);
    cache.set(key, value);
    if (cache.size > cacheLimit) cache.delete(cache.keys().next().value);
  }
  return value;
}

// Slots after departure, computed only when a route reaches them.
const slotsFrom = (time, lat, lon, trees) => i => slot(time + i * SLOT_MS, lat, lon, trees);

// While idle, compute the shown slot and the next ones so a route request is quick.
let prefetch = null;
function schedulePrefetch(time, lat, lon, trees) {
  clearTimeout(prefetch);
  let i = 0;
  const step = () => {
    if (i > 3) return;
    slot(time + i++ * SLOT_MS, lat, lon, trees);
    prefetch = setTimeout(step, 0);
  };
  prefetch = setTimeout(step, 800); // after the time slider settles
}

let areaRings = null;
function loadArea(slug) {
  if (areaRings) return areaRings;
  try {
    const xhr = new XMLHttpRequest();
    xhr.open('GET', 'cities/' + slug + '.geojson', false);
    xhr.send();
    const land = JSON.parse(xhr.responseText).features.find(f => f.properties.layer === 'land').geometry;
    areaRings = land.type === 'Polygon' ? [land.coordinates] : land.coordinates;
  } catch (e) { areaRings = []; }
  return areaRings;
}
// Buildings inside the area, as a GeoJSON file (a Blob) the map reads in its own worker,
// so the page never parses or copies ~80,000 polygons on the main thread.
function buildingsFile(collection) {
  const parts = [];
  for (const f of collection.features) {
    const ring = f.geometry.coordinates[0];
    let x = 0, y = 0;
    for (let i = 0; i < ring.length - 1; i++) { x += ring[i][0]; y += ring[i][1]; }
    if (!engine.inArea(x / (ring.length - 1), y / (ring.length - 1))) continue;
    parts.push('{"type":"Feature","properties":{},"geometry":{"type":"Polygon","coordinates":[[' +
      ring.map(p => '[' + p[0].toFixed(6) + ',' + p[1].toFixed(6) + ']').join(',') + ']]}}');
  }
  const blob = new Blob(['{"type":"FeatureCollection","features":[', parts.join(','), ']}'], {type: 'application/json'});
  return blob;
}

self.onmessage = ({data: msg}) => {
  try {
    if (msg.type === 'init') {
      importScripts('vendor/suncalc.js', 'engine.js?' + msg.version, 'data/' + msg.slug + '.js?' + msg.version);
      const data = CITYDATA.v === 3 ? HeatEngine.unpack(CITYDATA) : CITYDATA;
      engine = HeatEngine.create(data);
      cacheLimit = Math.max(16, Math.min(48, Math.floor(60e6 / (engine.edges.length * 8))));
      engine.setDisplayArea(loadArea(msg.slug), msg.maxPixels || 4000);
      self.postMessage({type: 'ready', stats: {
        buildings: engine.buildingCount, trees: engine.treeCount, segments: engine.edges.length,
        component: engine.componentSize, meta: CITYDATA.meta,
        pois: (CITYDATA.pois || []).filter(p => engine.inArea(p[2], p[3])),  // places inside the dashed area
      }});
      // Map buildings come from the same download, inside the area only
      // (the data reaches 150 m further so edge streets get the right shade).
      self.postMessage({type: 'layers', buildings: buildingsFile(data.buildings)});
      CITYDATA.buildings = CITYDATA.trees = data.buildings = data.trees = null; // engine has its own copies
    } else if (msg.type === 'shade') {
      // The picture alone (street numbers wait for a route or idle time): the map fills in sooner.
      // With `view`, a sharper close-up of the map view, or {none} when it would not be sharper.
      const view = msg.view ? engine.viewFor(msg.view, msg.pixels) : undefined;
      if (view === null) { self.postMessage({type: 'shade', id: msg.id, none: true}); return; }
      const s = engine.shadeSlot(SunCalc.getPosition(new Date(msg.time), msg.lat, msg.lon), msg.trees, 'picture', view);
      const r = s.geometry.raster, rgba = new Uint8ClampedArray(r.width * r.height * 4);
      const palette = [null, msg.colors[1], msg.colors[2], msg.colors[3]];
      for (let i = 0; i < r.data.length; i++) {
        const c = palette[r.data[i]];
        if (c) { const k = i * 4; rgba[k] = c[0]; rgba[k + 1] = c[1]; rgba[k + 2] = c[2]; rgba[k + 3] = c[3]; }
      }
      const id = msg.id, night = s.night, size = {width: r.width, height: r.height};
      const raw = () => self.postMessage({type: 'shade', id, night, pixels: rgba.buffer, ...size, corners: r.corners}, [rgba.buffer]);
      if (typeof OffscreenCanvas === 'undefined') raw();  // older Safari: the page draws the picture
      else {
        const canvas = new OffscreenCanvas(r.width, r.height);
        canvas.getContext('2d').putImageData(new ImageData(rgba, r.width, r.height), 0, 0);
        canvas.convertToBlob({type: 'image/png'})
          .then(image => self.postMessage({type: 'shade', id, night, image, ...size, corners: r.corners}))
          .catch(raw);
      }
      schedulePrefetch(msg.time, msg.lat, msg.lon, msg.trees);
    } else if (msg.type === 'route') {
      const result = engine.routes(msg.a, msg.b, slotsFrom(msg.time, msg.lat, msg.lon, msg.trees), msg.extra, msg.winter);
      self.postMessage({type: 'route', id: msg.id, result});
    } else if (msg.type === 'besttime') {
      const out = msg.times.map(time => {
        const s = slot(time, msg.lat, msg.lon, msg.trees);
        return {time, night: s.night,
                fast: engine.exposureOf(msg.segments.fast, s, msg.winter),
                best: engine.exposureOf(msg.segments.best, s, msg.winter)};
      });
      self.postMessage({type: 'besttime', id: msg.id, hours: out});
    }
  } catch (error) {
    self.postMessage({type: 'error', id: msg.id, message: error.message || String(error), during: msg.type});
  }
};
