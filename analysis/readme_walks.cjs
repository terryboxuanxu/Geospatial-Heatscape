// The four example walks in the README, computed by the website's engine (dist/engine.js):
// Philadelphia, July 15, 3 PM EDT, buildings and LiDAR trees, up to 5 extra minutes.
//
//   node analysis/readme_walks.cjs
const fs = require('fs'), path = require('path');
const DIST = path.join(__dirname, '..', 'dist');
global.window = global;
const SunCalc = require(path.join(DIST, 'vendor/suncalc.js'));
const Engine = require(path.join(DIST, 'engine.js'));
const views = JSON.parse(fs.readFileSync(path.join(DIST, 'cities/views.json')));
eval(fs.readFileSync(path.join(DIST, 'data', 'philadelphia.js'), 'utf8'));
const engine = Engine.create(global.CITYDATA);
const v = views.philadelphia;
const t0 = new Date('2026-07-15T15:00:00' + v.tz.summer).getTime();
const [lon, lat] = [(v.bounds[0][0] + v.bounds[1][0]) / 2, (v.bounds[0][1] + v.bounds[1][1]) / 2];
const memo = new Map();
const slots = k => {
  if (!memo.has(k)) memo.set(k, engine.shadeSlot(SunCalc.getPosition(new Date(t0 + k * Engine.SLOT_MIN * 60000), lat, lon), true, false));
  return memo.get(k);
};
const walks = [  // coordinates of the places the site's search returns
  ['Museum of Art', [-75.181, 39.9656], 'Liberty Bell', [-75.150282, 39.949465]],
  ['30th Street Station', [-75.1822, 39.955715], 'Reading Terminal Market', [-75.158927, 39.953312]],
  ['Rittenhouse Square', [-75.171801, 39.949511], 'LOVE Park', [-75.165749, 39.954195]],
  ['City Hall', [-75.163604, 39.95239], 'Kimmel Center', [-75.165849, 39.946576]],
];
const r1 = x => Math.round(x * 10) / 10;
for (const [from, a, to, b] of walks) {
  const r = engine.routes(a, b, slots, 5, false);
  console.log(JSON.stringify({from, to, fastest_min: r1(r.fast.minutes), fastest_sun_min: r1(r.fast.sunMinutes),
                              shadiest_min: r1(r.best.minutes), shadiest_sun_min: r1(r.best.sunMinutes)}));
}
