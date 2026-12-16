// A small DOM stub so the real odometer.js runs under node.
const fs = require("fs");
class El { constructor(t){this.tag=t;this.children=[];this.style={};this.classList={_s:new Set(),add(c){this._s.add(c)},remove(c){this._s.delete(c)},toggle(c,f){f?this._s.add(c):this._s.delete(c)}};this.textContent="";}
  append(...c){this.children.push(...c)} replaceChildren(...c){this.children=c} }
global.document = {createElement: (t) => new El(t)};
global.window = {matchMedia: () => ({matches: false})};
global.requestAnimationFrame = () => 0; global.performance = {now: () => 0};
const path = process.argv[2] || require("path").join(__dirname, "static", "odometer.js");
eval(fs.readFileSync(path, "utf8") + "\nglobal.Odometer = Odometer;");
let now = 1000; const root = new El("div"); const o = Odometer.create(root, () => now);
const step = (ms) => { now += ms; o.advance(now); };
const out = []; const check = (name, got, want) => { out.push([got === want ? "ok  " : "FAIL", name, got, want]); };
o.set(10000, {spin: false}); check("start", o.digits(), "10000");
o.set(12345, {spin: true}); step(100); check("spinning", o.spinning(), true); check("target digits", o.digits(), "12345");
o.set(12399, {spin: true}); step(100); check("retarget mid-spin", o.digits(), "12399");
o.set(15002, {spin: true}); step(50); check("retarget again", o.digits(), "15002");
step(4000); check("settled", o.spinning(), false); check("settled digits", o.digits(), "15002");
// the wheel that does not change keeps spinning on: the thousands go 5 -> 6 while the units spin
o.set(15999, {spin: true}); step(30); o.set(16004, {spin: true}); step(5000); check("units retarget keeps the thousands", o.digits(), "16004");
o.set(99999, {spin: true}); step(5000); o.set(100001, {spin: true}); step(30); check("new wheel while spinning", o.digits(), "100001");
step(5000); check("new wheel settled", o.digits(), "100001"); check("no spin left", o.spinning(), false);
// a wheel that is about to land on a digit is retargeted to another one
o.set(100009, {spin: true}); step(2000); o.set(100010, {spin: true}); step(5000); check("carry", o.digits(), "100010");
o.set(5, {spin: true}); check("a lower number is set at once", o.digits(), "5");
// many random growths with random pauses always end on the right digits
let v = 0; let bad = 0;
o.set(0, {spin: false});
for (let i = 0; i < 400; i++) { v += Math.floor(Math.random() * 5000) + 1; o.set(v, {spin: true}); step(Math.random() * 900); if (o.digits() !== String(v)) bad++; }
step(6000); check("random growth: digits at every moment", bad, 0); check("random growth: final", o.digits(), String(v));
// the hold of the balance: 10k, a withdrawal of 5k and a deposit of 2k -> 7k: the number stays at 10k
const hold = {key: null, shown: null}; const H = Odometer.holdNext;
let r = H(hold, "d", 10000); check("first answer sets and spins", JSON.stringify(r), '{"set":true,"spin":true}');
r = H(hold, "d", 7000); check("a withdrawal: held", JSON.stringify(r), '{"set":false,"spin":false}'); check("shown stays", hold.shown, 10000);
r = H(hold, "d", 9000); check("deposits, still below the peak: held", r.set, false);
r = H(hold, "d", 10000); check("back at the peak: held (not above)", r.set, false);
r = H(hold, "d", 10400); check("above the peak: spins to it", JSON.stringify(r), '{"set":true,"spin":true}'); check("new peak", hold.shown, 10400);
r = H(hold, "d", 3000); check("a big withdrawal: held again", r.set, false);
r = H(hold, "other", 3000); check("a new period: the real number, no spin", JSON.stringify(r), '{"set":true,"spin":false}');
r = H(hold, "other", -500); check("below zero: held at 3000", r.set, false);
r = H(hold, "neg", -500); check("a new period below zero: set, no spin", JSON.stringify(r), '{"set":true,"spin":false}');
r = H(hold, "neg", -100); check("less negative: set without spin", JSON.stringify(r), '{"set":true,"spin":false}');
r = H(hold, "neg", 200); check("up through zero: set without spin", JSON.stringify(r), '{"set":true,"spin":false}');
let walls = 0; for (const w of out) if (w[0] === "FAIL") walls++;
console.log(out.map((r) => r.join(" | ")).join("\n")); process.exit(walls ? 1 : 0);
