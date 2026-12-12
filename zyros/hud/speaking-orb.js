// Zyros Speaking Orb — WebGL / Canvas parçacık küresi ve uçuşan parçacık altyazı motoru.
// Temel kaynak: Ship Notes (aqualang89/shipnotes-components, MIT) — Zyros'un çevrimdışı WebView HUD'una uyarlanmıştır.
(() => {
  const NAMES = ["listening", "thinking", "searching", "speaking", "done"];
  const COLORS = [
    [238, 196, 102], // listening (şampanya altın)
    [212, 160, 62],  // thinking (derin kehribar altın)
    [250, 224, 150], // searching (açık platin altın)
    [255, 206, 92],  // speaking (parlak erimiş altın)
    [136, 239, 194], // done (zümrüt onay)
  ];
  const SPK = 3;
  const TAU = Math.PI * 2;
  const SEED_CACHE = new Map();

  function seedsFor(count) {
    const jitter = count > 1000 ? ((1 - 1000 / count) * 1.6) / Math.sqrt(count) : 0;
    const rnd = (n) => {
      const x = Math.sin(n * 12.9898) * 43758.5453;
      return x - Math.floor(x);
    };
    if (!SEED_CACHE.has(count)) {
      SEED_CACHE.set(
        count,
        Array.from({ length: count }, (_, i) => {
          const y0 = 1 - (2 * (i + 0.5)) / count;
          const a = i * 2.399963229728653 + (rnd(i) - 0.5) * jitter * 6;
          const y = Math.max(-1, Math.min(1, y0 + (rnd(i + 0.37) - 0.5) * jitter));
          const rad = Math.sqrt(Math.max(0, 1 - y * y));
          return {
            x: Math.cos(a) * rad,
            y,
            z: Math.sin(a) * rad,
            a,
            u: i / count,
            sa: Math.sin(a),
            ca: Math.cos(a),
          };
        }),
      );
    }
    return SEED_CACHE.get(count);
  }

  const BAND_TILT = [
    [0.32, 0],
    [-0.72, 1.02],
    [1.08, -0.82],
  ].map(([tilt, rot]) => [
    Math.cos(tilt + 1),
    Math.sin(tilt + 1),
    Math.cos(rot),
    Math.sin(rot),
  ]);

  const autoCount = () => (matchMedia("(pointer: coarse)").matches ? 5000 : 8000);
  const clamp = (v, a = 0, b = 1) => Math.max(a, Math.min(b, v));
  const ease = (p) => p * p * (3 - 2 * p);

  // Türkçe ve İngilizce sesli harflere göre yaklaşık hece sayısı
  function syl(w) {
    const clean = String(w || "").toLowerCase().replace(/[^a-zçğıöşüâîû]/gi, "");
    const m = clean.match(/[aeıioöuüâîûy]+/gi);
    return Math.max(1, m ? m.length : 1);
  }

  function pulseEnv(words, t) {
    let e = 0;
    for (const w of words) {
      if (t < w.start - 0.05 || t > w.end + 0.15) continue;
      const n = syl(w.w);
      const len = Math.max(0.08, w.end - w.start);
      const k = clamp((t - w.start) / len) * n;
      const within = k - Math.floor(k);
      e = Math.max(
        e,
        (0.55 + 0.45 * Math.sin(Math.PI * clamp(within * 1.15))) *
          clamp((t - w.start + 0.05) / 0.05) *
          clamp((w.end + 0.15 - t) / 0.15),
      );
    }
    return e;
  }

  function groupsOf(words) {
    const out = [];
    let cur = [];
    words.forEach((w, i) => {
      cur.push(i);
      if (/[.!?]$/.test(w.w) || (cur.length >= 4 && /[,;:]$/.test(w.w)) || cur.length >= 8) {
        out.push(cur);
        cur = [];
      }
    });
    if (cur.length) out.push(cur);
    return out;
  }

  function cleanCaptionText(raw) {
    let text = String(raw || "");
    text = text.replace(/```[\s\S]*?```/g, " ");
    text = text.replace(/`([^`\n]+)`/g, "$1");
    text = text.replace(/\*\*([^*]+)\*\*/g, "$1");
    text = text.replace(/\s+/g, " ").trim();
    if (text.length > 260) {
      const cut = text.slice(0, 260);
      const sp = cut.lastIndexOf(" ");
      text = (sp > 160 ? cut.slice(0, sp) : cut) + "…";
    }
    return text;
  }

  const VS =
    "attribute vec2 p;attribute vec3 d;uniform vec2 res;varying float a;varying float s;" +
    "void main(){float size=max(d.x,2.0);float k=min(1.0,d.x*d.x/(size*size));a=d.y*k;s=d.z*k;" +
    "gl_Position=vec4(p/res*2.0-1.0,0.0,1.0)*vec4(1,-1,1,1);gl_PointSize=size;}";

  const FS =
    "precision mediump float;uniform vec3 col;varying float a;varying float s;" +
    "void main(){float r=length(gl_PointCoord-.5)*2.0;if(r>1.0)discard;" +
    "float dot=mix(1.0,.065,smoothstep(.17,.23,r))*(1.0-smoothstep(.9,1.0,r));" +
    "float sp=mix(1.0,.065,smoothstep(.08,.12,r))*(1.0-smoothstep(.17,.2,r));" +
    "gl_FragColor=vec4(col*dot*a+vec3(sp*s),min(1.0,dot*a+sp*s));}";

  function setupGL(canvas) {
    let gl = null;
    try {
      gl = canvas.getContext("webgl", {
        premultipliedAlpha: true,
        preserveDrawingBuffer: true,
        antialias: false,
      });
    } catch {
      return null;
    }
    if (!gl) return null;
    const sh = (type, src) => {
      const s = gl.createShader(type);
      gl.shaderSource(s, src);
      gl.compileShader(s);
      return s;
    };
    const prog = gl.createProgram();
    gl.attachShader(prog, sh(gl.VERTEX_SHADER, VS));
    gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, FS));
    gl.linkProgram(prog);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) return null;
    gl.useProgram(prog);
    const buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    const lp = gl.getAttribLocation(prog, "p");
    const ld = gl.getAttribLocation(prog, "d");
    gl.enableVertexAttribArray(lp);
    gl.enableVertexAttribArray(ld);
    gl.vertexAttribPointer(lp, 2, gl.FLOAT, false, 20, 0);
    gl.vertexAttribPointer(ld, 3, gl.FLOAT, false, 20, 8);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE);
    return {
      gl,
      res: gl.getUniformLocation(prog, "res"),
      col: gl.getUniformLocation(prog, "col"),
    };
  }

  function sprite(rgb, core) {
    const c = document.createElement("canvas");
    c.width = c.height = 64;
    const g = c.getContext("2d");
    const grad = g.createRadialGradient(32, 32, 0, 32, 32, 32);
    grad.addColorStop(0, `rgba(${rgb},1)`);
    grad.addColorStop(core, `rgba(${rgb},1)`);
    grad.addColorStop(core + 0.03, `rgba(${rgb},.065)`);
    grad.addColorStop(0.94, `rgba(${rgb},.065)`);
    grad.addColorStop(1, `rgba(${rgb},0)`);
    g.fillStyle = grad;
    g.fillRect(0, 0, 64, 64);
    return c;
  }

  class SpeakingOrbEngine {
    constructor(root, onEnd) {
      this.root = root;
      this.onEndCb = onEnd;
      this._state = "listening";
      this._rest = null;
      this._level = 0.25;
      this._externalEnv = 0;
      this._particlesOverride = null;
      this._recording = false;
      this.auto = undefined;
      this.weights = NAMES.map((n) => (n === this._state ? 1 : 0));
      this.time = 0;
      this.last = 0;
      this.slow = 0;
      this.env = 0;
      this.onsets = [];
      this.line = null;
      this.frame = 0;
      this.glyphCache = new Map();
    }

    mount() {
      if (!this.root) return;
      const canvases = this.root.querySelectorAll("canvas");
      this.canvas = this.root.querySelector("#orb-halo") || canvases[0];
      this.dots = this.root.querySelector("#orb-dots") || canvases[1];
      this.fx = this.root.querySelector("#orb-fx") || canvases[2];
      this.capEl = this.root.querySelector("#orb-cap") || this.root.querySelector(".cap");
      this.orbBox = this.root.querySelector("#hero-orb") || this.canvas.parentElement;

      this.ctx = this.canvas.getContext("2d");
      this.fctx = this.fx.getContext("2d");
      this.gl = setupGL(this.dots);
      if (!this.gl) this.dctx = this.dots.getContext("2d");

      this.media = matchMedia("(prefers-reduced-motion: reduce)");
      this.resize = () => {
        if (!this.orbBox) return;
        const rect = this.orbBox.getBoundingClientRect();
        const side = Math.max(1, Math.min(rect.width, rect.height));
        const dpr = Math.min(devicePixelRatio || 1, 2);
        const size = Math.max(1, Math.round(side * dpr));
        this.canvas.width = this.canvas.height = this.dots.width = this.dots.height = size;
        this.root.style.setProperty("--cap-size", Math.round(clamp(side * 0.105, 22, 34)) + "px");
        const hr = this.root.getBoundingClientRect();
        this.fx.width = Math.max(1, Math.round(hr.width * dpr));
        this.fx.height = Math.max(1, Math.round(hr.height * dpr));
        this.glyphCache = new Map();
        this.draw(this.time);
      };
      this.observer = new ResizeObserver(this.resize);
      this.observer.observe(this.root);
      this.resize();

      this.onMotion = () => {
        cancelAnimationFrame(this.frame);
        this.last = 0;
        this.start();
      };
      this.media.addEventListener("change", this.onMotion);
      this.start();
    }

    unmount() {
      cancelAnimationFrame(this.frame);
      this.observer?.disconnect();
      this.media?.removeEventListener("change", this.onMotion);
    }

    start() {
      if (!this._recording) this.frame = requestAnimationFrame(this.tick);
    }

    get state() {
      return this._state;
    }

    setState(v) {
      this._state = NAMES.includes(v) ? v : "listening";
      this.orbBox?.setAttribute("aria-label", `Ses çekirdeği: ${this._state}`);
    }

    get level() {
      return this._level;
    }

    setLevel(n) {
      this._level = Number.isFinite(n) ? clamp(n) : 0.25;
    }

    setExternalEnv(n) {
      this._externalEnv = Number.isFinite(n) ? clamp(n) : 0;
    }

    get particles() {
      if (this._particlesOverride != null) return this._particlesOverride;
      return (this.auto ??= this.gl ? autoCount() : 1000);
    }

    setParticles(n) {
      this._particlesOverride = Number.isFinite(n) ? clamp(n, 200, 20000) : null;
    }

    setRest(v) {
      this._rest = v || null;
    }

    estimate(toks, t = 0) {
      return toks.map((w) => {
        const pause = /[,.!?]$/.test(w) ? 0.16 : 0;
        const d = 0.085 + 0.072 * syl(w) + pause;
        const o = { w, start: t, end: t + d - pause };
        t += d;
        return o;
      });
    }

    // Piper TTS zaten Python'da konuştuğu için tarayıcı SpeechSynthesis kullanılmaz;
    // parçacık-uçuşlu altyazı ve konuşma dalgası zamanlaması sürdürülür.
    sayText(text, opts = {}) {
      const cleaned = cleanCaptionText(text);
      if (!cleaned) {
        this.clearCaption();
        return;
      }
      const toks = cleaned.split(/\s+/).filter(Boolean);
      const words = opts.words?.length
        ? opts.words.map((w, i) => ({ w: toks[i] ?? w.w, start: w.start, end: w.end }))
        : this.estimate(toks, 0);
      this.line = {
        toks,
        words,
        t0: this.time,
        who: opts.who || "ai",
        live: true,
      };
      if (opts.who !== "user") this.setState("speaking");
    }

    clearCaption() {
      this.line = null;
      this.root?.classList.remove("has-caption");
      if (this.capEl) {
        if (this.capEl.childElementCount) this.capEl.textContent = "";
        this.capEl.dataset.g = "";
        this.capEl.classList.remove("user");
      }
      if (this.fctx && this.fx?.width) {
        this.fctx.setTransform(1, 0, 0, 1, 0, 0);
        this.fctx.clearRect(0, 0, this.fx.width, this.fx.height);
      }
    }

    tick = (now) => {
      if (this._recording) return;
      const dt = this.last ? Math.min((now - this.last) / 1000, 0.05) : 0;
      this.last = now;
      this.time += dt;

      if (this._particlesOverride == null && dt) {
        this.slow = dt > 0.028 ? this.slow + 1 : 0;
        if (this.slow > 30 && (this.auto ?? 0) > 1200) {
          this.auto = Math.max(1200, Math.round((this.auto ?? 1500) * 0.65));
          this.slow = 0;
        }
      }

      const k = 1 - Math.exp(-dt * 7);
      this.weights = this.weights.map((w, i) => w + ((NAMES[i] === this._state ? 1 : 0) - w) * k);

      const L = this.line;
      let raw = this._state === "speaking" ? this._externalEnv : 0;
      let lt = 0;
      if (L) {
        lt = this.time - L.t0;
        if (this._state === "speaking") {
          raw = Math.max(raw, pulseEnv(L.words, lt));
        }
        const end = L.words.at(-1)?.end ?? 0;
        if (lt > end + 2.2 && !L.after) {
          L.after = true;
          this.onEndCb?.();
        }
      }

      const prev = this.env;
      this.env += (raw - this.env) * (raw > this.env ? 0.55 : 0.18);
      if (this.env - prev > 0.06 && this.time - (this.onsets.at(-1) ?? -1) > 0.12) {
        this.onsets.push(this.time);
      }
      this.onsets = this.onsets.filter((o) => this.time - o < 1.2);

      const reduced = !!this.media?.matches;
      this.paint(reduced ? 0 : this.time, this.weights, {
        env: reduced ? 0 : this.env,
        onsets: reduced ? [] : this.onsets,
      });
      this.caption(L ? lt : 0, L);
      this.frame = requestAnimationFrame(this.tick);
    };

    draw(t) {
      this.paint(t, this.weights || NAMES.map((n) => (n === this._state ? 1 : 0)), {
        env: this.env || 0,
        onsets: this.onsets || [],
      });
    }

    caption(t, L) {
      const el = this.capEl;
      if (!el) return;
      if (!L || !L.words.length) {
        this.root.classList.remove("has-caption");
        if (el.childElementCount) el.textContent = "";
        el.dataset.g = "";
        return;
      }
      const W = L.words;
      const G = (L.groups ??= groupsOf(W));
      let gi = -1;
      G.forEach((g, i) => {
        if (t >= W[g[0]].start - 0.04) gi = i;
      });
      const last = W[W.length - 1].end;
      const fade = clamp(1 - (t - last - 2.2) / 0.45);
      if (gi < 0 || fade <= 0) {
        this.root.classList.remove("has-caption");
        if (el.childElementCount) el.textContent = "";
        el.dataset.g = "";
        if (this.fctx && this.fx?.width) {
          this.fctx.setTransform(1, 0, 0, 1, 0, 0);
          this.fctx.clearRect(0, 0, this.fx.width, this.fx.height);
        }
        return;
      }

      this.root.classList.add("has-caption");
      const key = gi + ":" + W.length + ":" + (L.who || "");
      el.classList.toggle("user", L.who === "user");
      if (el.dataset.g !== key) {
        el.dataset.g = key;
        el.textContent = "";
        for (const i of G[gi]) {
          const s = document.createElement("span");
          s.textContent = W[i].w + " ";
          el.append(s);
        }
      }

      const reduce = !!this.media?.matches;
      [...el.children].forEach((s, k) => {
        const w = W[G[gi][k]];
        const fly = !reduce && L.who !== "user";
        const a = reduce
          ? t >= w.start ? 1 : 0
          : fly
            ? ease(clamp((t - w.start - 0.3) / 0.14))
            : ease(clamp((t - w.start + 0.04) / 0.14));
        const on = t >= w.start - 0.04 && t < w.end + 0.12;
        s.style.opacity = (a * fade * (on ? 1 : 0.62)).toFixed(3);
        s.style.transform = fly ? "" : `translateY(${((1 - a) * 0.25).toFixed(3)}em)`;
        s.style.color = on ? "var(--cap)" : "";
      });

      this.flight(
        t,
        L.who === "user" || reduce ? [] : G[gi].map((i, k) => [W[i], el.children[k]]),
      );
    }

    glyphs(word, span) {
      const cs = getComputedStyle(this.capEl);
      const font = `${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
      const r = span.getBoundingClientRect();
      const key = word + "|" + font;
      if (this.glyphCache.has(key)) return this.glyphCache.get(key);
      const w = Math.max(1, Math.ceil(r.width) + 4);
      const h = Math.max(1, Math.ceil(r.height));
      const c = document.createElement("canvas");
      c.width = w;
      c.height = h;
      const g = c.getContext("2d");
      g.font = font;
      g.fillStyle = "#fff";
      const fs = parseFloat(cs.fontSize) || 18;
      const m = g.measureText(word);
      const A = m.fontBoundingBoxAscent ?? m.actualBoundingBoxAscent ?? fs * 0.8;
      const D = m.fontBoundingBoxDescent ?? m.actualBoundingBoxDescent ?? fs * 0.2;
      g.fillText(word, 0, (h - (A + D)) / 2 + A);
      const d = g.getImageData(0, 0, w, h).data;
      const pts = [];
      const step = Math.max(1, fs / 20);
      for (let y = 0; y < h; y += step) {
        for (let x = 0; x < w; x += step) {
          const i = ((y | 0) * w + (x | 0)) * 4 + 3;
          if (d[i] > 140) pts.push([x, y]);
        }
      }
      this.glyphCache.set(key, pts);
      return pts;
    }

    flight(t, items) {
      const g = this.fctx;
      const W = this.fx.width;
      const H = this.fx.height;
      if (!W || !H) return;
      g.setTransform(1, 0, 0, 1, 0, 0);
      g.clearRect(0, 0, W, H);
      if (!items.length) return;

      const hr = this.root.getBoundingClientRect();
      if (!hr.width) return;
      const k = W / hr.width;
      const orb = this.canvas.getBoundingClientRect();
      const cx = orb.left - hr.left + orb.width / 2;
      const cy = orb.top - hr.top + orb.height / 2;
      const R = orb.width * 0.36;
      const capRect = this.capEl.getBoundingClientRect();
      const capCx = capRect.left - hr.left + capRect.width * 0.25;
      const capCy = capRect.top - hr.top + capRect.height / 2;
      const baseAngle = Math.atan2(capCy - cy, capCx - cx);
      const rnd = (n) => {
        const x = Math.sin(n * 12.9898) * 43758.5453;
        return x - Math.floor(x);
      };

      g.setTransform(k, 0, 0, k, 0, 0);
      g.globalCompositeOperation = "lighter";
      const [cr, cg, cb] = COLORS[SPK];
      const dot = Math.max(1, (parseFloat(getComputedStyle(this.capEl).fontSize) || 18) / 22);

      items.forEach(([w, span], wi) => {
        const age = t - w.start + 0.06;
        if (age < 0 || age > 0.72 || !span) return;
        const pts = this.glyphs(w.w, span);
        const sr = span.getBoundingClientRect();
        const ox = sr.left - hr.left;
        const oy = sr.top - hr.top;
        const seed = w.start * 977 + wi;
        for (let j = 0; j < pts.length; j++) {
          const r1 = rnd(seed + j * 1.7);
          const r2 = rnd(seed + j * 3.1 + 0.3);
          const r3 = rnd(seed + j * 5.3 + 0.7);
          const del = r1 * 0.12;
          const p = clamp((age - del) / 0.36);
          if (p <= 0) continue;
          const land = clamp((age - del - 0.34) / 0.1);
          const al = (1 - land) * Math.min(1, p * 5);
          if (al <= 0) continue;
          const e = 1 - Math.pow(1 - p, 3);
          const a0 = baseAngle + (r2 - 0.5) * 1.4;
          const sx = cx + Math.cos(a0) * R * (0.85 + 0.15 * r3);
          const sy = cy + Math.sin(a0) * R * (0.92 + 0.08 * r3);
          const tx = ox + pts[j][0];
          const ty = oy + pts[j][1];
          const mx = (sx + tx) / 2 + (r3 - 0.5) * R * 0.45;
          const my = (sy + ty) / 2 + (r2 - 0.5) * R * 0.65;
          const x = (1 - e) * (1 - e) * sx + 2 * (1 - e) * e * mx + e * e * tx;
          const y = (1 - e) * (1 - e) * sy + 2 * (1 - e) * e * my + e * e * ty;
          const wm = e * e;
          g.fillStyle = `rgba(${(cr + (255 - cr) * wm) | 0},${(cg + (255 - cg) * wm) | 0},${(cb + (255 - cb) * wm) | 0},${al.toFixed(3)})`;
          const s = dot * (1.4 - 0.5 * e);
          g.fillRect(x - s / 2, y - s / 2, s, s);
        }
      });
      g.globalCompositeOperation = "source-over";
    }

    paint(t, w, { env, onsets }) {
      const ctx = this.ctx;
      const size = this.canvas.width;
      if (!size) return;
      const VIEW = 540;
      const HALF = 270;
      const unit = size / VIEW;
      ctx.setTransform(unit, 0, 0, unit, 0, 0);
      ctx.clearRect(0, 0, VIEW, VIEW);

      const rgb = [0, 1, 2].map((c) => Math.round(COLORS.reduce((s, col, i) => s + col[c] * w[i], 0)));
      const color = rgb.join(",");
      const ws = w[SPK];
      const glow = 0.08 + 0.055 * env * ws;
      const halo = ctx.createRadialGradient(HALF, HALF, 10, HALF, HALF, 255 + 15 * env * ws);
      halo.addColorStop(0, `rgba(${color},${glow})`);
      halo.addColorStop(0.57, `rgba(${color},${glow * 0.47})`);
      halo.addColorStop(1, `rgba(${color},0)`);
      ctx.fillStyle = halo;
      ctx.fillRect(0, 0, VIEW, VIEW);

      const count = this.particles;
      const seeds = seedsFor(count);
      const ring = Math.round(count * 0.65);
      const fine = Math.max(0.5, Math.pow(1000 / count, 0.55));
      const light = Math.min(1, Math.pow(1000 / (count * fine * fine), 0.35));
      if (!this.buf || this.buf.length < count * 5) this.buf = new Float32Array(count * 5);

      const buf = this.buf;
      const [w0, w1, w2, w3, w4] = w;
      const spin = t * 0.23;
      const cs = Math.cos(spin);
      const sn = Math.sin(spin);
      const wave = 8 + this.level * 22;
      const rings = onsets.map((o) => {
        const a = t - o;
        return { h: -1.15 + a * 2.1, g: Math.pow(1 - a / 1.2, 2) };
      });

      for (let i = 0; i < count; i++) {
        const p = seeds[i];
        let vx = 0, vy = 0, vz = 0, lit = 0;
        if (w0 > 0.001) {
          const x = p.x * cs + p.z * sn;
          const z = p.z * cs - p.x * sn;
          const r = (192 + Math.sin(p.y * 11 - t * 3 + p.a * 0.03) * wave + Math.sin(p.a * 0.17 + t * 2) * 5) * w0;
          vx += x * r;
          vy += p.y * r;
          vz += z * r;
        }
        if (w1 > 0.001) {
          const theta = p.u * TAU * 3 + t * 0.57;
          const phi = p.u * TAU * 8 - t * 0.48;
          const rt = 137 + 41 * Math.cos(phi) + 24 * p.sa;
          const bx = rt * Math.cos(theta);
          const bz = rt * Math.sin(theta);
          const by = 65 * Math.sin(phi) + 17 * p.y;
          vx += bx * w1;
          vy += (by * 0.77 - bz * 0.52) * w1;
          vz += (by * 0.52 + bz * 0.77) * w1;
        }
        if (w2 > 0.001) {
          const band = i % 3;
          const angle = p.u * TAU * 5 + t * (0.7 + band * 0.2);
          const radius = 196 + 11 * p.sa;
          const sx = Math.cos(angle) * radius;
          const sy = Math.sin(angle) * radius;
          const sy2 = sy * BAND_TILT[band][0];
          const sz = sy * BAND_TILT[band][1];
          const cr2 = BAND_TILT[band][2];
          const sr2 = BAND_TILT[band][3];
          vx += (sx * cr2 - sy2 * sr2) * w2;
          vy += (sx * sr2 + sy2 * cr2) * w2;
          vz += sz * w2;
        }
        if (w3 > 0.001) {
          const x = p.x * cs + p.z * sn;
          const z = p.z * cs - p.x * sn;
          const lobe = Math.sin(x * 2.3 + t * 1.4) * Math.sin(p.y * 2.9 - t * 1.1) * Math.cos(z * 2.1 + t * 0.8);
          let r = 184 + 16 * env + lobe * (5 + 19 * env) + Math.sin(p.y * 7 - t * 2.2) * 3 * env;
          for (const R of rings) {
            const d = (p.y - R.h) / 0.15;
            const g = Math.exp(-d * d) * R.g;
            r += 7 * g;
            lit += g;
          }
          vx += x * r * w3;
          vy += p.y * r * w3;
          vz += z * r * w3;
          lit *= w3;
        }
        if (w4 > 0.001) {
          if (i < ring) {
            const q = (i / ring) * TAU;
            const rr = 173 + 9 * p.sa;
            vx += Math.cos(q) * rr * w4;
            vy += Math.sin(q) * rr * w4;
            vz += 8 * p.sa * w4;
          } else {
            const q = (i - ring) / Math.max(1, count - ring);
            const first = q < 0.38;
            const v = first ? q / 0.38 : (q - 0.38) / 0.62;
            vx += ((first ? -81 + 58 * v : -23 + 116 * v) + 6 * p.sa) * w4;
            vy += ((first ? 57 * v : 57 - 133 * v) + 6 * p.ca) * w4;
          }
        }
        const depth = (vz + 240) / 480;
        const persp = 850 / (850 - vz);
        const alpha = 0.22 + 0.72 * depth + 0.35 * env * ws;
        const r =
          (0.8 + depth * 1.35) *
          (0.75 + 0.25 * Math.sin(p.a + t * 1.6)) *
          fine *
          (1 + 0.5 * Math.min(1, lit));
        const o = i * 5;
        buf[o] = (HALF + vx * persp) * unit;
        buf[o + 1] = (HALF + vy * persp) * unit;
        buf[o + 2] = r * 9 * unit;
        buf[o + 3] = Math.min(1, (alpha + 1.2 * lit) * light);
        buf[o + 4] = vz > 75 || lit > 0.25 ? (Math.max(alpha - 0.5, 0) + lit * 0.8) * 0.75 * light : 0;
      }

      if (this.gl) this.drawGL(buf, count, rgb, size);
      else this.draw2D(buf, count, color, size);
    }

    drawGL(buf, count, rgb, size) {
      const { gl, res, col } = this.gl;
      gl.viewport(0, 0, size, size);
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT);
      gl.uniform2f(res, size, size);
      gl.uniform3f(col, rgb[0] / 255, rgb[1] / 255, rgb[2] / 255);
      gl.bufferData(gl.ARRAY_BUFFER, buf.subarray(0, count * 5), gl.DYNAMIC_DRAW);
      gl.drawArrays(gl.POINTS, 0, count);
    }

    draw2D(buf, count, color, size) {
      const ctx = this.dctx;
      if (!ctx) return;
      if (this.spriteColor !== color) {
        this.spriteColor = color;
        this.dot = sprite(color, 0.2);
        this.spark = sprite("255,255,255", 0.5);
      }
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.clearRect(0, 0, size, size);
      ctx.globalCompositeOperation = "lighter";
      for (let i = 0; i < count; i++) {
        const o = i * 5;
        const x = buf[o];
        const y = buf[o + 1];
        const s = buf[o + 2];
        ctx.globalAlpha = buf[o + 3];
        ctx.drawImage(this.dot, x - s / 2, y - s / 2, s, s);
        if (buf[o + 4] > 0) {
          const h = s * 0.2;
          ctx.globalAlpha = buf[o + 4];
          ctx.drawImage(this.spark, x - h / 2, y - h / 2, h, h);
        }
      }
      ctx.globalAlpha = 1;
      ctx.globalCompositeOperation = "source-over";
    }
  }

  window.SpeakingOrbEngine = SpeakingOrbEngine;
})();
