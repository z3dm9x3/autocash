"use strict";
// A drum counter (odometer): every decimal place is a wheel with the digits 0-9. When the number grows, the wheels
// that have to change spin up to their new digits - the lower ones more turns, the higher ones fewer. A new target
// that comes while the wheels still spin only retargets the wheels whose digit has to change; the others go on.
// A number that does not grow (or a negative one) is set at once, no spin: the caller decides (app.js).

const Odometer = (() => {
  const MAX_CYCLES = 6;  // full turns a wheel makes at most per change - the eye can not follow more
  const FAST = 14;  // digits per second: faster wheels are blurred
  const reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const mod = (a, n) => ((a % n) + n) % n;
  const easeOut = (t) => 1 - Math.pow(1 - t, 3);

  function wheelEl() {
    const el = document.createElement("span");
    el.className = "wheel";
    const strip = document.createElement("span");
    strip.className = "strip";
    for (let d = 0; d <= 10; d++) {  // 0..9 and 0 again: the turn from 9 to 0 is seamless
      const digit = document.createElement("span");
      digit.className = "dg";
      digit.textContent = String(d % 10);
      strip.append(digit);
    }
    el.append(strip);
    return {el, strip, pos: 0, tween: null, fast: false};
  }

  function create(root, clock = () => performance.now()) {
    const wheels = [];  // wheels[k] is the place of 10^k
    const sign = document.createElement("span");
    sign.className = "sgn";
    let target = 0;
    let negative = false;
    let raf = 0;
    let last = 0;

    function layout() {
      const parts = [sign];
      for (let k = wheels.length - 1; k >= 0; k--) {
        parts.push(wheels[k].el);
        if (k > 0 && k % 3 === 0) {
          const sep = document.createElement("span");
          sep.className = "sep";
          parts.push(sep);
        }
      }
      root.replaceChildren(...parts);
    }

    function grow(count) {
      if (wheels.length >= count) return;
      while (wheels.length < count) wheels.push(wheelEl());
      layout();
    }

    function shrink(count) {
      if (wheels.length <= count) return;
      wheels.length = count;
      layout();
    }

    function draw(w) {
      w.strip.style.marginTop = `${-mod(w.pos, 10)}em`;
    }

    function tick(now) {
      const dt = Math.max(1, now - last) / 1000;
      last = now;
      let busy = false;
      for (const w of wheels) {
        if (!w.tween) { if (w.fast) { w.fast = false; w.el.classList.remove("fast"); } continue; }
        const t = w.tween;
        const p = Math.min(1, (now - t.t0) / t.dur);
        const before = w.pos;
        w.pos = t.from + t.delta * easeOut(p);
        if (p >= 1) { w.pos = t.from + t.delta; w.tween = null; }
        else busy = true;
        const fast = Math.abs(w.pos - before) / dt > FAST;
        if (fast !== w.fast) { w.fast = fast; w.el.classList.toggle("fast", fast); }
        draw(w);
      }
      return busy;
    }

    function frame(now) {
      raf = 0;
      if (tick(now)) raf = requestAnimationFrame(frame);
    }

    function run() {
      if (!raf) { last = performance.now(); raf = requestAnimationFrame(frame); }
    }

    return {
      // n: a whole number >= 0; spin: roll up from the number shown now (only when n is above it)
      set(n, {spin = false, minus = false} = {}) {
        n = Math.max(0, Math.round(n));
        negative = minus;
        sign.textContent = minus ? "-" : "";
        const count = String(n).length;
        if (!spin || reduced || n <= target) {
          shrink(count);
          grow(count);
          const digits = String(n);
          for (let k = 0; k < wheels.length; k++) {
            wheels[k].tween = null;
            wheels[k].pos = Number(digits[digits.length - 1 - k]);
            draw(wheels[k]);
          }
          target = n;
          return;
        }
        grow(count);
        const now = clock();
        const tenth = (k) => Math.pow(10, k);
        for (let k = 0; k < wheels.length; k++) {
          const w = wheels[k];
          const move = Math.floor(n / tenth(k)) - Math.floor(target / tenth(k));
          if (move <= 0) continue;  // this place does not change: a spin that is going on goes on
          const digit = Math.floor(n / tenth(k)) % 10;
          const cur = w.tween ? w.pos : mod(w.pos, 10);
          const dist = mod(digit - mod(cur, 10), 10);
          const delta = dist + 10 * Math.min(Math.floor(move / 10), MAX_CYCLES);
          if (delta <= 0) {  // the wheel shows the new digit already: stop it there (it may be on its way elsewhere)
            w.tween = null;
            w.pos = digit;
            draw(w);
            continue;
          }
          w.tween = {from: w.pos, delta, t0: now, dur: Math.min(2600, 550 + 85 * delta)};
        }
        target = n;
        run();
      },
      // runs the animation as if `now` (ms, performance.now() scale) had come: the tests, a page whose frames stop
      advance(now) { last = now - 16; return tick(now); },
      get target() { return target; },
      get negative() { return negative; },
      // the digits the wheels will show when they stop, or show now (for the tests in the browser)
      digits() { return wheels.map((w) => (w.tween ? mod(Math.round(w.tween.from + w.tween.delta), 10)
        : mod(Math.round(w.pos), 10))).reverse().join(""); },
      spinning() { return wheels.some((w) => w.tween); },
    };
  }

  // The number shown for a period never goes down: a withdrawal (a lower balance) holds it, and it moves again only
  // when the balance passes the highest number shown (customer, 2026-12-15: 10k, a withdrawal of 5k and a deposit of
  // 2k - the number stays until the deposits have given the 5k back). `hold` is {key: period, shown: the number}.
  // Returns {set, spin}: whether the counter has to show `net`, and whether it spins up to it. A new period (or the
  // first answer) shows the real balance; only the first answer and growth from a number >= 0 spin.
  function holdNext(hold, key, net) {
    if (hold.key !== key || hold.shown === null) {
      const first = hold.shown === null;
      hold.key = key;
      hold.shown = net;
      return {set: true, spin: first && net > 0};
    }
    if (net > hold.shown) {
      const spin = hold.shown >= 0;
      hold.shown = net;
      return {set: true, spin};
    }
    return {set: false, spin: false};
  }

  return {create, holdNext};
})();
