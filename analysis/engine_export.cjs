// Run the website's shade engine (dist/engine.js) in Node for one city and one sun position,
// and write each segment's sunlit share per sidewalk. Used by notebook 01 to check the Python
// re-implementation (analysis/heatscape/shade.py) against the code the browser runs.
//
//   node analysis/engine_export.cjs <slug> <azimuth_rad> <altitude_rad> <trees 0|1> <out.json>
const fs = require('fs'), path = require('path');
const DIST = path.join(__dirname, '..', 'dist');
const [slug, az, alt, trees, out] = process.argv.slice(2);
global.window = global;
const Engine = require(path.join(DIST, 'engine.js'));
eval(fs.readFileSync(path.join(DIST, 'data', slug + '.js'), 'utf8'));
const engine = Engine.create(global.CITYDATA);
const t0 = Date.now();
const s = engine.shadeSlot({azimuth: +az, altitude: +alt}, trees === '1', false);
const ms = Date.now() - t0;
fs.writeFileSync(out, JSON.stringify({slug, ms, left: Array.from(s.left, v => +v.toFixed(5)), right: Array.from(s.right, v => +v.toFixed(5))}));
console.log(JSON.stringify({slug, edges: s.left.length, ms}));
