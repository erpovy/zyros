// Dictation Dune — @louisstudios/dictation-dune bileşeninin Zyros HUD (Obsidian Black & Altın) uyarlaması.
// Orijinal matematik, noise3 tepeciği, harf piksel örnekleme ve tane uçuş/blur-wipe mantığı birebir korunmuştur.
(() => {
  const RAMP = "/|()1?jtfrxnuvczYUJCLQ0OZmwqpdbkhao*#MW&8%B@$";
  const DUST = ";:+~=-'";
  const MONO = 'ui-monospace, SFMono-Regular, "SF Mono", Menlo, Monaco, Consolas, monospace';
  const BASE_W = 440;
  const BASE_H = 136;
  const MAX_GRAINS = 440;
  const GRAINS_PER_WORD = 110;

  const clamp01 = (v) => (v < 0 ? 0 : v > 1 ? 1 : v);
  const smooth = (a, b, v) => {
    const t = clamp01((v - a) / (b - a));
    return t * t * (3 - 2 * t);
  };

  const NOISE = (() => {
    const t = new Float32Array(512);
    let s = 1234567;
    for (let i = 0; i < 512; i++) {
      s = (s * 1664525 + 1013904223) >>> 0;
      t[i] = s / 4294967296;
    }
    return t;
  })();
  const nh = (i, j, k) => NOISE[(i * 73 + j * 151 + k * 211) & 511];
  function noise3(x, y, z) {
    const xi = Math.floor(x), yi = Math.floor(y), zi = Math.floor(z);
    let fx = x - xi, fy = y - yi, fz = z - zi;
    fx = fx * fx * (3 - 2 * fx);
    fy = fy * fy * (3 - 2 * fy);
    fz = fz * fz * (3 - 2 * fz);
    const a = nh(xi, yi, zi) + (nh(xi + 1, yi, zi) - nh(xi, yi, zi)) * fx;
    const b = nh(xi, yi + 1, zi) + (nh(xi + 1, yi + 1, zi) - nh(xi, yi + 1, zi)) * fx;
    const c = nh(xi, yi, zi + 1) + (nh(xi + 1, yi, zi + 1) - nh(xi, yi, zi + 1)) * fx;
    const d = nh(xi, yi + 1, zi + 1) + (nh(xi + 1, yi + 1, zi + 1) - nh(xi, yi + 1, zi + 1)) * fx;
    const e = a + (b - a) * fy;
    const f = c + (d - c) * fy;
    return e + (f - e) * fz;
  }

  class DictationDuneEngine {
    constructor(box, opts = {}) {
      this.box = box;
      this.opts = {
        look: opts.look || "glyphs",
        color: opts.color || "#e8c56e",
        glyphs: opts.glyphs || RAMP,
        onStart: opts.onStart,
        onStop: opts.onStop,
      };
      this.glow = box.querySelector("#dune-glow");
      this.gctx = this.glow.getContext("2d");
      this.cv = box.querySelector("#dune-cv");
      this.ctx = this.cv.getContext("2d");
      this.textEl = box.querySelector("#dune-text");
      this.phEl = box.querySelector("#dune-ph");
      this.stRecEl = box.querySelector("#dune-st-rec");
      this.stProcEl = box.querySelector("#dune-st-proc");
      this.recDotEl = box.querySelector("#dune-rec-dot");
      this.procDotEl = box.querySelector("#dune-proc-dot");
      this.timerEl = box.querySelector("#dune-timer");
      this.btnEl = box.querySelector("#dune-btn");
      this.icIdleEl = box.querySelector("#dune-ic-idle");
      this.icStopEl = box.querySelector("#dune-ic-stop");
      this.icProcEl = box.querySelector("#dune-ic-proc");
      this.thinkEl = box.querySelector("#dune-think");

      this.samp = document.createElement("canvas");
      this.sctx = this.samp.getContext("2d", { willReadFrequently: true });
      this.mq = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;

      this.seed = 99;
      this.E = {
        T: 0, last: 0, raf: 0, dead: false,
        reduced: !!(this.mq && this.mq.matches),
        rise: 0, floorW: 0, L: 0, Lv: 0, spout: 0, lean: 0,
        bs: 1, bv: 0, pressed: false, pressUntil: -1,
        px: -1, hover: 0, hoverT: 0,
        grains: 0, anims: [], wipe: null,
        listening: false, processing: false, revealing: false,
        listenAt: 0, secs: 0, targetLevel: 0,
        dpr: 1, W: BASE_W, H: BASE_H, s: 1,
        atlas: null, atlasKey: "", acw: 0, ach: 0,
        rgb: [232, 197, 110], rgbKey: "",
        gw: 0, gh: 0, gimg: null, glowDirty: false,
      };
      this.wipeTimer = null;
      this.nextId = 1;
      this._grainCap = MAX_GRAINS;
      this._boundTick = (ts) => this._frame(ts);

      this.ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(() => this.measure()) : null;
      this.ro?.observe(this.box);
      this.box.addEventListener("pointermove", (ev) => {
        const r = this.box.getBoundingClientRect();
        this.E.px = ev.clientX - r.left;
        if (ev.clientY - r.top > r.height * 0.35) this.E.hoverT = this.E.T;
        this._kick();
      });
      this.btnEl.addEventListener("pointerdown", () => this._press(true));
      this.btnEl.addEventListener("pointerup", () => this._press(false));
      this.btnEl.addEventListener("pointerleave", () => this._press(false));
      this.btnEl.addEventListener("pointercancel", () => this._press(false));
      this.btnEl.addEventListener("click", () => {
        if (this.E.listening) {
          this.opts.onStop?.();
          this.cancel(true);
        } else {
          this.opts.onStart?.();
        }
      });
      this.mq?.addEventListener?.("change", () => {
        this.E.reduced = !!this.mq.matches;
        if (this.E.reduced) {
          for (const w of this.E.anims) {
            w.el.style.opacity = "";
            w.el.style.filter = "";
          }
          this.E.anims.length = 0;
          this.E.grains = 0;
        }
        this._kick();
      });
    }

    _rnd() {
      this.seed = (this.seed * 1664525 + 1013904223) >>> 0;
      return this.seed / 4294967296;
    }

    _gauss() {
      return (this._rnd() + this._rnd() + this._rnd() - 1.5) / 1.5;
    }

    _press(on) {
      this.E.pressed = on;
      this.E.pressUntil = -1;
      this._kick();
    }

    isListening() {
      return this.E.listening;
    }

    setLevel(v) {
      this.E.targetLevel = clamp01(Number(v) || 0);
    }

    _syncChrome() {
      const E = this.E;
      const mode = E.listening ? "listening" : E.processing ? "processing" : "idle";
      this.box.dataset.mode = mode;
      const empty = this.textEl.childElementCount === 0;
      this.phEl.dataset.on = empty && !E.processing ? "1" : "0";
      this.stRecEl.dataset.on = mode === "listening" ? "1" : "0";
      this.stProcEl.dataset.on = mode === "processing" ? "1" : "0";
      this.icIdleEl.dataset.on = mode === "idle" ? "1" : "0";
      this.icStopEl.dataset.on = mode === "listening" ? "1" : "0";
      this.icProcEl.dataset.on = mode === "processing" ? "1" : "0";
      this.btnEl.setAttribute("aria-pressed", String(E.listening));
      this.btnEl.setAttribute("aria-label", E.listening ? "Dikteyi durdur" : "Dikteyi başlat");
      if (E.processing) this.btnEl.setAttribute("aria-busy", "true");
      else this.btnEl.removeAttribute("aria-busy");
    }

    startListening() {
      clearTimeout(this.wipeTimer);
      const E = this.E;
      E.revealing = false;
      E.wipe = null;
      for (const w of E.anims) {
        w.el.style.opacity = "";
        w.el.style.filter = "";
      }
      E.anims.length = 0;
      E.grains = 0;
      this.textEl.replaceChildren();
      this.box.hidden = false;
      E.listening = true;
      E.processing = false;
      E.listenAt = E.T;
      E.secs = 0;
      this.timerEl.textContent = "0:00";
      if (E.rise < 0.01) E.floorW = 0;
      E.spout = Math.max(E.spout, 0.35);
      E.bv += 2.2;
      this._syncChrome();
      this.measure();
      this._kick();
    }

    startProcessing() {
      const E = this.E;
      if (this.box.hidden && !E.listening) return;
      E.listening = false;
      E.processing = true;
      E.bv -= 1.6;
      this._syncChrome();
      this._kick();
    }

    reveal(text) {
      const clean = String(text || "").trim();
      if (!clean) {
        this.cancel(true);
        return;
      }
      clearTimeout(this.wipeTimer);
      const E = this.E;
      this.box.hidden = false;
      E.listening = false;
      E.processing = false;
      E.revealing = true;
      E.wipe = null;
      for (const w of E.anims) {
        w.el.style.opacity = "";
        w.el.style.filter = "";
      }
      E.anims.length = 0;
      E.grains = 0;
      E.rise = Math.max(E.rise, 0.88);
      E.floorW = Math.max(E.floorW, 0.88);
      E.L = Math.max(E.L, 0.55);

      this.textEl.replaceChildren();
      const toks = clean.split(/\s+/).filter(Boolean).slice(0, 28);
      this._grainCap = Math.max(MAX_GRAINS, Math.min(1200, toks.length * 72));

      const frag = document.createDocumentFragment();
      const created = [];
      toks.forEach((tok, idx) => {
        const span = document.createElement("span");
        span.className = "dune-w";
        span.textContent = tok;
        if (!E.reduced) span.style.opacity = "0";
        frag.append(span);
        if (idx < toks.length - 1) frag.append(document.createTextNode(" "));
        created.push({ id: this.nextId++, text: tok, fly: true, order: idx, el: span });
      });
      this.textEl.append(frag);
      this._syncChrome();
      this.measure();
      void this.box.offsetWidth;

      if (!E.reduced) {
        for (const it of created) {
          this._launch(it, it.el);
        }
      }
      this._kick();

      const holdMs = E.reduced ? 1200 : Math.round(toks.length * 90 + 1160 + 1500);
      this.wipeTimer = setTimeout(() => this._startWipe(), holdMs);
    }

    _startWipe() {
      const E = this.E;
      const els = [...this.textEl.querySelectorAll(".dune-w")];
      if (E.reduced || !els.length) {
        this.cancel(true);
        return;
      }
      for (const w of E.anims) {
        w.el.style.opacity = "";
        w.el.style.filter = "";
      }
      E.anims.length = 0;
      E.grains = 0;
      E.wipe = { t0: E.T, els };
      this._kick();
    }

    cancel(force = false) {
      clearTimeout(this.wipeTimer);
      const E = this.E;
      if (!force && E.revealing) return;
      E.listening = false;
      E.processing = false;
      E.revealing = false;
      E.wipe = null;
      E.anims.length = 0;
      E.grains = 0;
      E.rise = 0;
      E.floorW = 0;
      E.L = 0;
      E.Lv = 0;
      this.textEl.replaceChildren();
      this._syncChrome();
      this.box.hidden = true;
      if (E.raf) {
        cancelAnimationFrame(E.raf);
        E.raf = 0;
      }
    }

    measure() {
      if (this.box.hidden) return;
      const cw = Math.max(240, this.box.clientWidth || BASE_W);
      const chh = Math.max(110, this.box.clientHeight || BASE_H);
      const s = Math.max(0.85, Math.min(1.12, cw / BASE_W));
      this.box.style.setProperty("--s", s.toFixed(3));
      this._sizeCanvas(s, cw, chh);
    }

    _sizeCanvas(s, w, h) {
      const E = this.E;
      const dpr = Math.min(window.devicePixelRatio || 1, 2.5);
      if (E.s === s && E.W === w && E.H === h && E.dpr === dpr && this.cv.width) return;
      E.s = s;
      E.W = w;
      E.H = h;
      E.dpr = dpr;
      this.cv.width = Math.round(w * dpr);
      this.cv.height = Math.round(h * dpr);
      E.gw = 0;
      this._kick();
    }

    _colorRgb(c) {
      const E = this.E;
      if (E.rgbKey === c) return E.rgb;
      this.samp.width = 2;
      this.samp.height = 2;
      this.sctx.setTransform(1, 0, 0, 1, 0, 0);
      this.sctx.fillStyle = "#ffffff";
      this.sctx.fillStyle = c;
      this.sctx.fillRect(0, 0, 2, 2);
      const d = this.sctx.getImageData(0, 0, 1, 1).data;
      E.rgb = [d[0], d[1], d[2]];
      E.rgbKey = c;
      return E.rgb;
    }

    _buildAtlas(chars, cw, ch, color) {
      const E = this.E;
      const key = chars + "|" + cw.toFixed(3) + "|" + ch.toFixed(3) + "|" + color + "|" + E.dpr;
      if (E.atlasKey === key && E.atlas) return;
      const a = E.atlas || document.createElement("canvas");
      const pw = Math.ceil(cw * E.dpr) + 2;
      const ph = Math.ceil(ch * E.dpr) + 2;
      a.width = pw * chars.length;
      a.height = ph;
      const c = a.getContext("2d");
      c.clearRect(0, 0, a.width, a.height);
      c.fillStyle = color;
      c.textAlign = "center";
      c.textBaseline = "middle";
      c.font = `600 ${(ch * E.dpr * 0.98).toFixed(2)}px ${MONO}`;
      for (let i = 0; i < chars.length; i++) c.fillText(chars[i], i * pw + pw / 2, ph / 2 + ph * 0.04);
      E.atlas = a;
      E.atlasKey = key;
      E.acw = pw;
      E.ach = ph;
    }

    _moundParams() {
      const E = this.E;
      const Hm = E.H * E.rise * (0.085 + 0.43 * clamp01(E.L));
      const Wm = E.W * (0.225 + 0.03 * clamp01(E.L));
      const cx = E.W / 2 + E.lean * E.W;
      return { Hm, Wm, cx };
    }

    _heightAt(x, m) {
      const E = this.E;
      const u = (x - m.cx) / m.Wm;
      const au = u < 0 ? -u : u;
      const sp = Math.min(1, E.spout);
      const tm = E.reduced ? 0 : E.T;
      const tri = au < 1 ? Math.min(1, 1.09 * Math.pow(1 - au, 1 + 0.3 * sp)) : 0;
      const wob = 1 + 0.26 * (noise3((x * 0.022) / E.s, tm * 1.25, 3.7) - 0.5);
      const lumpAt = 0.46 * Math.sin(tm * 0.83 + 1.3);
      const lump = 0.2 * Math.exp(-((u - lumpAt) * (u - lumpAt)) / 0.07) * (0.5 + 0.5 * Math.sin(tm * 1.9));
      const spt = 0.34 * sp * Math.exp(-(u * u) / 0.035);
      let h = m.Hm * (tri * wob + lump * (au < 1 ? 1 : 0) + spt);
      if (E.hover > 0.01 && E.px >= 0) {
        const d = (x - E.px) / (E.W * 0.05);
        h += m.Hm * 0.2 * E.hover * Math.exp(-d * d) * (au < 1.05 ? 1 : 0);
      }
      return h;
    }

    _drawMound() {
      const E = this.E;
      const ctx = this.ctx;
      const gctx = this.gctx;
      const s = E.s, W = E.W, H = E.H;
      const dots = this.opts.look === "dots";
      const cw = (dots ? 5 : 5.08) * s;
      const ch = (dots ? 5 : 8.5) * s;
      const cols = Math.floor(W / cw / 2) * 2 + 1;
      const rowsMax = Math.ceil((H * 0.74) / ch);
      const x0 = W / 2 - ((cols - 1) / 2) * cw;
      const yb = H - (dots ? 3.7 : 5.6) * s;
      if (E.gw !== cols || E.gh !== rowsMax) {
        E.gw = cols;
        E.gh = rowsMax;
        this.glow.width = cols;
        this.glow.height = rowsMax;
        this.glow.style.left = x0 - cw / 2 + "px";
        this.glow.style.width = cols * cw + "px";
        this.glow.style.height = rowsMax * ch + "px";
        this.glow.style.top = yb + ch / 2 - rowsMax * ch + "px";
        E.gimg = gctx.createImageData(cols, rowsMax);
      }
      const img = E.gimg;
      const gd = img.data;
      if (E.rise < 0.004) {
        if (E.glowDirty) {
          gd.fill(0);
          gctx.putImageData(img, 0, 0);
          E.glowDirty = false;
        }
        return;
      }
      gd.fill(0);
      const rgb = this._colorRgb(this.opts.color);
      const m = this._moundParams();
      const fade = E.listening || E.processing ? smooth(0, 0.8, E.rise) : smooth(0, 0.3, E.rise);
      const floorHalf = W * (dots ? 0.405 : 0.375) * E.floorW;
      const tz = E.reduced ? 0 : E.T * 1.5;
      const N = Math.max(2, this.opts.glyphs.length);
      if (!dots) this._buildAtlas(this.opts.glyphs + DUST, cw, ch, this.opts.color);
      const atlas = E.atlas, dpr = E.dpr, acw = E.acw, ach = E.ach;
      const big = [], mid = [], tiny = [];
      for (let i = 0; i < cols; i++) {
        const x = x0 + i * cw;
        const hr = (this._heightAt(x, m) + (noise3(i * 0.9, tz * 1.4, 9.1) - 0.5) * ch * 0.7) / ch;
        const fu = floorHalf > 1 ? Math.abs(x - W / 2) / floorHalf : 9;
        const top = Math.min(rowsMax - 1, Math.ceil(hr) + 3);
        for (let j = 0; j <= top; j++) {
          let v = -1;
          if (hr > j - 0.12 && (j > 0 || hr > 0.5)) v = clamp01((hr - j + 0.45) / 1.6);
          if (j === 0 && fu < 1) {
            const fd = (dots ? 0.07 : 0.84) * (1 - Math.pow(fu, 5));
            if (fd > v) v = fd;
          }
          const n = clamp01((noise3(i * 1.73, j * 1.37 + 20, tz) - 0.5) * 1.7 + 0.5);
          const y = yb - j * ch;
          if (v < 0) {
            const over = j - hr;
            if (j === 0 || over > 2.6 || hr < 0.55) continue;
            if (dots) {
              if (n > 0.5 + over * 0.17) tiny.push(x, y, 0.3 * fade);
            } else if (nh(i, j, Math.floor(tz * 2.2)) > 0.972) {
              const di = N + ((i * 7 + j * 3) % DUST.length);
              ctx.globalAlpha = 0.32 * fade;
              ctx.drawImage(atlas, di * acw, 0, acw, ach, x - acw / dpr / 2, y - ach / dpr / 2, acw / dpr, ach / dpr);
            }
            continue;
          }
          let ga;
          if (dots) {
            const share = 0.46 * Math.sqrt(v);
            if (n > 1 - share) { big.push(x, y); ga = 0.8; }
            else if (n > 0.88 - share) { mid.push(x, y); ga = 0.3; }
            else { tiny.push(x, y, (0.42 + 0.3 * v) * fade); ga = 0.05; }
          } else {
            const idx = Math.min(N - 1, Math.floor((v * 0.79 + n * 0.21) * N));
            ctx.globalAlpha = (0.24 + 0.76 * Math.pow(v, 1.35)) * fade;
            ctx.drawImage(atlas, idx * acw, 0, acw, ach, x - acw / dpr / 2, y - ach / dpr / 2, acw / dpr, ach / dpr);
            ga = v * v * (0.55 + 0.45 * n);
          }
          const row = rowsMax - 1 - j;
          if (row >= 0) {
            const o = (row * cols + i) * 4;
            gd[o] = rgb[0];
            gd[o + 1] = rgb[1];
            gd[o + 2] = rgb[2];
            gd[o + 3] = Math.round(255 * ga * fade);
          }
        }
      }
      if (dots) {
        ctx.fillStyle = this.opts.color;
        const TAU = Math.PI * 2;
        ctx.globalAlpha = fade;
        ctx.beginPath();
        for (let k = 0; k < big.length; k += 2) {
          ctx.moveTo(big[k] + cw * 0.38, big[k + 1]);
          ctx.arc(big[k], big[k + 1], cw * 0.38, 0, TAU);
        }
        ctx.fill();
        ctx.globalAlpha = 0.82 * fade;
        ctx.beginPath();
        for (let k = 0; k < mid.length; k += 2) {
          ctx.moveTo(mid[k] + cw * 0.25, mid[k + 1]);
          ctx.arc(mid[k], mid[k + 1], cw * 0.25, 0, TAU);
        }
        ctx.fill();
        const tr = cw * 0.12;
        for (let k = 0; k < tiny.length; k += 3) {
          ctx.globalAlpha = tiny[k + 2];
          ctx.fillRect(tiny[k] - tr, tiny[k + 1] - tr, tr * 2, tr * 2);
        }
      }
      ctx.globalAlpha = 1;
      gctx.putImageData(img, 0, 0);
      E.glowDirty = true;
    }

    _launch(it, el) {
      const E = this.E;
      const s = E.s;
      const br = this.box.getBoundingClientRect();
      const r = el.getBoundingClientRect();
      if (!r.width || !br.width) {
        el.style.opacity = "";
        return;
      }
      const left = r.left - br.left;
      const top = r.top - br.top;
      const cs = getComputedStyle(el);
      const fpx = parseFloat(cs.fontSize) || 16 * s;
      const g = 2.15 * s;
      const sw = Math.ceil(r.width / g) + 2;
      const sh = Math.ceil(r.height / g) + 2;
      this.samp.width = sw;
      this.samp.height = sh;
      this.sctx.setTransform(1 / g, 0, 0, 1 / g, 1, 1);
      this.sctx.font = `${cs.fontWeight} ${fpx}px ${cs.fontFamily}`;
      const mt = this.sctx.measureText(it.text);
      const asc = mt.fontBoundingBoxAscent || fpx * 0.95;
      const desc = mt.fontBoundingBoxDescent || fpx * 0.24;
      this.sctx.textBaseline = "alphabetic";
      this.sctx.fillStyle = "#000000";
      this.sctx.fillText(it.text, 0, (r.height - (asc + desc)) / 2 + asc);
      const data = this.sctx.getImageData(0, 0, sw, sh).data;
      let pts = [];
      for (let py = 0; py < sh; py++) {
        for (let px = 0; px < sw; px++) {
          if (data[(py * sw + px) * 4 + 3] > 78) {
            pts.push(left + (px - 0.5) * g, top + (py - 0.5) * g);
          }
        }
      }
      const room = Math.max(16, Math.min(GRAINS_PER_WORD, this._grainCap - E.grains));
      if (pts.length / 2 > room) {
        const keep = [];
        const n = pts.length / 2;
        for (let k = 0; k < room; k++) {
          const q = Math.floor(((k + this._rnd()) / room) * n);
          keep.push(pts[q * 2], pts[q * 2 + 1]);
        }
        pts = keep;
      }
      const born = E.T + it.order * 0.09;
      const m = this._moundParams();
      const grains = [];
      const wcx = left + r.width / 2;
      for (let k = 0; k < pts.length; k += 2) {
        const tx = pts[k], ty = pts[k + 1];
        const sx = m.cx + this._gauss() * E.W * 0.06;
        const hh = Math.max(3 * s, this._heightAt(sx, m));
        const sy = E.H - 4 * s - hh * (0.5 + 0.5 * this._rnd());
        const lead = (tx - left) / Math.max(1, r.width);
        const dist = Math.hypot(tx - sx, ty - sy);
        grains.push({
          sx, sy, tx, ty,
          cx: sx + (tx - sx) * (0.2 + 0.24 * this._rnd()) + this._gauss() * 5 * s,
          cy: ty + (sy - ty) * (0.02 + 0.12 * this._rnd()) + this._gauss() * 5 * s,
          t0: born + lead * 0.12 + this._rnd() * 0.26,
          dur: 0.21 + (dist / E.W) * 0.13 + this._rnd() * 0.08,
          jx: this._gauss() * 4.5 * s,
          jy: this._gauss() * 2.2 * s,
          w: 0.85 + this._rnd() * 0.3,
        });
      }
      E.grains += grains.length;
      E.anims.push({ id: it.id, el, born, grains });
      E.spout = Math.min(1.3, E.spout + 0.55);
      E.lean += (clamp01((wcx - E.W / 2) / E.W + 0.5) - 0.5) * 0.03;
    }

    _grainPos(g, t, out) {
      const u = (t - g.t0) / g.dur;
      if (u >= 1) {
        const k = 1 - Math.exp(-(t - g.t0 - g.dur) * 13);
        out[0] = g.tx + g.jx * (1 - k);
        out[1] = g.ty + g.jy * (1 - k);
        return 2;
      }
      if (u <= 0) {
        out[0] = g.sx;
        out[1] = g.sy;
        return 0;
      }
      const e = 1 - Math.pow(1 - Math.pow(u, 1.4), 2.3);
      const a = (1 - e) * (1 - e), b = 2 * (1 - e) * e, c = e * e;
      out[0] = a * g.sx + b * g.cx + c * (g.tx + g.jx);
      out[1] = a * g.sy + b * g.cy + c * (g.ty + g.jy);
      return 1;
    }

    _drawGrains() {
      const E = this.E;
      const ctx = this.ctx;
      const s = E.s, T = E.T;
      const pa = [0, 0], pb = [0, 0];
      ctx.fillStyle = this.opts.color;
      ctx.strokeStyle = this.opts.color;
      ctx.lineWidth = Math.max(0.8, 1.15 * s);
      ctx.lineCap = "round";
      for (let wi = E.anims.length - 1; wi >= 0; wi--) {
        const w = E.anims[wi];
        const a = T - w.born;
        const op = smooth(0.78, 0.97, a);
        const blur = 2.9 * s * (1 - smooth(0.9, 1.14, a));
        w.el.style.opacity = op.toFixed(3);
        w.el.style.filter = blur > 0.05 ? `blur(${blur.toFixed(2)}px)` : "";
        const dotFade = 1 - smooth(0.8, 0.98, a);
        if (a > 1.16) {
          w.el.style.opacity = "";
          w.el.style.filter = "";
          E.grains -= w.grains.length;
          E.anims.splice(wi, 1);
          continue;
        }
        for (let k = 0; k < w.grains.length; k++) {
          const g = w.grains[k];
          const st = this._grainPos(g, T, pa);
          if (st === 0) continue;
          if (st === 1) {
            this._grainPos(g, T - 0.012, pb);
            const dx = pa[0] - pb[0], dy = pa[1] - pb[1];
            const sp = Math.hypot(dx, dy);
            if (sp > 1.5 * s) {
              ctx.globalAlpha = Math.min(0.4, 0.1 + sp / (24 * s));
              ctx.beginPath();
              ctx.moveTo(pb[0], pb[1]);
              ctx.lineTo(pa[0], pa[1]);
              ctx.stroke();
            }
            const z = 2.5 * s * g.w;
            ctx.globalAlpha = 0.07;
            ctx.beginPath();
            ctx.arc(pa[0], pa[1], z * 1.3, 0, 6.2832);
            ctx.fill();
            ctx.globalAlpha = 1;
            ctx.fillRect(pa[0] - z / 2, pa[1] - z / 2, z, z);
          } else {
            const z = 1.3 * s;
            ctx.globalAlpha = 0.13 * dotFade;
            ctx.beginPath();
            ctx.arc(pa[0], pa[1], z * 1.5, 0, 6.2832);
            ctx.fill();
            ctx.globalAlpha = dotFade;
            ctx.fillRect(pa[0] - z / 2, pa[1] - z / 2, z, z);
          }
        }
      }
      ctx.globalAlpha = 1;
    }

    _kick() {
      const E = this.E;
      if (!E.raf && !E.dead && !this.box.hidden && !document.hidden) {
        E.raf = requestAnimationFrame(this._boundTick);
      }
    }

    _frame(ts) {
      const E = this.E;
      E.raf = 0;
      if (E.dead || this.box.hidden) return;
      const dt = E.last ? Math.min(0.05, Math.max(0.001, (ts - E.last) / 1000)) : 1 / 60;
      E.last = ts;
      E.T += dt;
      const T = E.T;

      if (E.pressUntil > 0 && T >= E.pressUntil) {
        E.pressed = false;
        E.pressUntil = -1;
      }

      let target = 0;
      if (E.listening) {
        target = Math.max(0.14 + 0.07 * Math.sin(T * 2.3), E.targetLevel);
      } else if (E.processing) {
        target = 0.05 + 0.04 * Math.sin(T * 3.1);
      }

      const want = E.listening || E.processing ? 1 : 0;
      if (E.reduced) {
        E.rise = want;
        E.floorW = want;
        E.L += (target - E.L) * Math.min(1, dt * 3);
        E.spout = 0;
      } else {
        E.rise += (want - E.rise) * (1 - Math.exp(-dt * (want ? 5 : 4.2)));
        if (want) E.floorW += (1 - E.floorW) * (1 - Math.exp(-dt * 6));
        E.Lv += (240 * (target - E.L) - 20 * E.Lv) * dt;
        E.L += E.Lv * dt;
        E.spout *= Math.exp(-dt * 3.4);
        E.lean *= Math.exp(-dt * 2.5);
      }
      if (!want && E.rise < 0.004) {
        E.rise = 0;
        E.floorW = 0;
      }
      E.hover += ((T - E.hoverT < 0.25 ? 1 : 0) - E.hover) * (1 - Math.exp(-dt * 9));

      if (E.listening) {
        const sc = Math.max(0, Math.floor(T - E.listenAt));
        if (sc !== E.secs) {
          E.secs = sc;
          this.timerEl.textContent = `${Math.floor(sc / 60)}:${sc % 60 < 10 ? "0" : ""}${sc % 60}`;
        }
      }

      const bt = E.pressed ? 0.92 : 1;
      E.bv += (620 * (bt - E.bs) - 26 * E.bv) * dt;
      E.bs += E.bv * dt;
      this.btnEl.style.transform = Math.abs(E.bs - 1) > 0.0008 ? `scale(${E.bs.toFixed(4)})` : "";
      this.recDotEl.style.transform = `scale(${(E.reduced ? 1 : 1 + 0.3 * clamp01(E.L)).toFixed(3)})`;
      this.procDotEl.style.transform = `scale(${(E.reduced ? 1 : 1.12 + 0.2 * Math.sin(T * 4.6)).toFixed(3)})`;

      if (E.processing) {
        const kids = this.thinkEl.children;
        for (let i = 0; i < kids.length; i++) {
          const ph = (T * 1.25 - i * 0.2) % 1;
          const o = E.reduced ? 0.9 : 0.5 + 0.5 * smooth(0, 0.3, ph < 0.5 ? ph : 1 - ph);
          kids[i].style.opacity = o.toFixed(3);
        }
      }

      if (E.wipe) {
        const w = E.wipe;
        const n = w.els.length;
        const a = T - w.t0;
        for (let i = 0; i < n; i++) {
          const k = smooth(0, 1, (a - 0.3 * (i / Math.max(1, n - 1))) / 0.22);
          w.els[i].style.opacity = (1 - k).toFixed(3);
          w.els[i].style.filter = k > 0.01 ? `blur(${(3.2 * E.s * k).toFixed(2)}px)` : "";
        }
        if (a > 0.56) {
          E.wipe = null;
          this.cancel(true);
          return;
        }
      }

      this.ctx.setTransform(E.dpr, 0, 0, E.dpr, 0, 0);
      this.ctx.clearRect(0, 0, E.W, E.H);
      this._drawMound();
      if (E.anims.length) this._drawGrains();

      const busy =
        E.listening || E.processing || E.rise > 0 || E.anims.length > 0 ||
        !!E.wipe || Math.abs(E.bs - 1) > 0.001 || Math.abs(E.bv) > 0.01 ||
        E.pressed || E.hover > 0.01;
      if (busy && !document.hidden) {
        this._kick();
      } else {
        E.last = 0;
        if (E.revealing && !this.wipeTimer) this.cancel(true);
      }
    }
  }

  window.DictationDuneEngine = DictationDuneEngine;
})();
