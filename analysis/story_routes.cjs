// Walking routes for the story page, computed by the website's own engine (dist/engine.js),
// so the story shows exactly what the map would show for the same walk and time.
//
//   node analysis/story_routes.cjs > dist/story/routes.json
// Walk: Philadelphia Museum of Art to the Liberty Bell, July 15, 3 PM EDT, buildings + trees.
const fs = require('fs'), path = require('path');
const DIST = path.join(__dirname, '..', 'dist');
global.window = global;
const SunCalc = require(path.join(DIST, 'vendor/suncalc.js'));
const Engine = require(path.join(DIST, 'engine.js'));
const views = JSON.parse(fs.readFileSync(path.join(DIST, 'cities/views.json')));
const slug = 'philadelphia', when = '2026-07-15T15:00';
const A = [-75.181, 39.9656], B = [-75.150282, 39.949465];
eval(fs.readFileSync(path.join(DIST, 'data', slug + '.js'), 'utf8'));
const engine = Engine.create(global.CITYDATA);
const v = views[slug];
const t0 = new Date(when + ':00' + v.tz.summer).getTime();
const [lon, lat] = [(v.bounds[0][0] + v.bounds[1][0]) / 2, (v.bounds[0][1] + v.bounds[1][1]) / 2];
const memo = new Map();
const slots = k => {
  if (!memo.has(k)) memo.set(k, engine.shadeSlot(SunCalc.getPosition(new Date(t0 + k * Engine.SLOT_MIN * 60000), lat, lon), true, false));
  return memo.get(k);
};
const r5 = x => Math.round(x * 1e5) / 1e5, r1 = x => Math.round(x * 10) / 10;
const pack = r => ({minutes: r1(r.minutes), sunMinutes: r1(r.sunMinutes), meters: Math.round(r.length),
  parts: r.parts.map(p => ({sun: Math.round(p.sun * 100) / 100, name: p.name, c: p.coords.map(q => [r5(q[0]), r5(q[1])])}))});
const out = {walk: {from: 'Philadelphia Museum of Art', to: 'Liberty Bell', a: A, b: B, date: '2026-07-15', time: '15:00', zone: v.tz.summerName},
             tradeoff: [], routes: {}};
for (const extra of [0, 1, 2, 3, 4, 5, 6, 8, 10]) {
  const r = engine.routes(A, B, slots, extra, false);
  out.tradeoff.push({extra, minutes: r1(r.best.minutes), sunMinutes: r1(r.best.sunMinutes)});
  if (extra === 0) out.routes.fastest = pack(r.fast);
  if (extra === 2 || extra === 10) out.routes['extra' + extra] = pack(r.best);
}
process.stdout.write(JSON.stringify(out));
