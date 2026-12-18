// Zyros Speaking Orb — WebGL / Canvas parçacık küresi, işleme göre 3B şekil değiştirme ve bekleme animasyonları.
// Temel kaynak: Ship Notes (aqualang89/shipnotes-components, MIT) — Zyros'un çevrimdışı WebView HUD'una uyarlanmıştır.
(() => {
  const NAMES = [
    "listening", "thinking", "searching", "speaking", "done",
    "coding", "vision", "music", "files", "memory", "timer", "shield",
  ];
  const COLORS = [
    [238, 196, 102], // 0: listening (şampanya altın)
    [212, 160, 62],  // 1: thinking (kehribar altın)
    [250, 224, 150], // 2: searching (açık platin altın)
    [255, 206, 92],  // 3: speaking (parlak erimiş altın)
    [136, 239, 194], // 4: done (zümrüt onay)
    [244, 184, 89],  // 5: coding (3B küp & oktahedron)
    [255, 240, 184], // 6: vision (tarayıcı göz)
    [255, 213, 107], // 7: music (dairesel ekolayzer)
    [230, 169, 87],  // 8: files (katmanlı belge düzlemleri)
    [245, 226, 184], // 9: memory (çift sarmal DNA)
    [255, 184, 92],  // 10: timer (kum saati)
    [255, 152, 79],  // 11: shield (onay kalkanı)
  ];
  const IDLE_SHOWS = ["z_logo", "wink", "saturn", "star", "infinity", "galaxy"];
  const IDLE_DURATION = 7.6;
  const IDLE_COOLDOWN_MIN = 10.5;
  const IDLE_COOLDOWN_MAX = 15.5;
  const SPK = 3;
  const TAU = Math.PI * 2;
  const SEED_CACHE = new Map();

  // Zyros Z monogram köşeleri (zyros-logo.svg ile aynı oranlar)
  const Z_POLY = [
    [69, 50], [165, 50], [165, 60], [85, 163], [165, 163],
    [154, 180], [58, 180], [58, 170], [138, 67], [58, 67],
  ].map(([x, y]) => [(x - 111.5) * 2.25, (y - 115) * 2.25]);

  // 3B Küp kenar çiftleri (coding modu)
  const CUBE_VERTS = [
    [-1, -1, -1], [1, -1, -1], [1, 1, -1], [-1, 1, -1],
    [-1, -1, 1], [1, -1, 1], [1, 1, 1], [-1, 1, 1],
  ];
  const CUBE_EDGES = [
    [0, 1], [1, 2], [2, 3], [3, 0],
    [4, 5], [5, 6], [6, 7], [7, 4],
    [0, 4], [1, 5], [2, 6], [3, 7],
  ];

  // 5 köşeli yıldız (idle "star" gösterisi)
  const STAR_PTS = Array.from({ length: 10 }, (_, idx) => {
    const a = (idx / 10) * TAU - Math.PI / 2;
    const rad = idx % 2 === 0 ? 185 : 82;
    return [Math.cos(a) * rad, Math.sin(a) * rad];
  });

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

  const autoCount = () => (matchMedia("(pointer: coarse)").matches ? 1500 : 2400);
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

  function polySample(poly, u) {
    const n = poly.length;
    const f = clamp(u, 0, 0.999999) * n;
    const idx = f | 0;
    const frac = f - idx;
    const a = poly[idx];
    const b = poly[(idx + 1) % n];
    return [a[0] + (b[0] - a[0]) * frac, a[1] + (b[1] - a[1]) * frac];
  }

  const VS =
    "attribute vec2 p;attribute vec3 d;uniform vec2 res;varying float a;varying float s;" +
    "void main(){float size=max(d.x,2.0);float k=min(1.0,d.x*d.x/(size*size));a=d.y*k;s=d.z*k;" +
    "gl_Position=vec4(p/res*2.0-1.0,0.0,1.0)*vec4(1,-1,1,1);gl_PointSize=size;}";

  const FS =
    "precision mediump float;uniform vec3 col;varying float a;varying float s;" +
    "void main(){float r=length(gl_PointCoord-.5)*2.0;if(r>1.0)discard;" +
    "float dot=mix(1.0,.045,smoothstep(.15,.27,r))*(1.0-smoothstep(.76,1.0,r));" +
    "float sp=mix(1.0,.05,smoothstep(.08,.13,r))*(1.0-smoothstep(.18,.23,r));" +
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
      this.weightVels = NAMES.map(() => 0);
      this.time = 0;
      this.last = 0;
      this.slow = 0;
      this.env = 0;
      this.onsets = [];
      this.line = null;
      this.frame = 0;
      this.glyphCache = new Map();

      // Bekleme (idle) eğlenceli gösteri durumu
      this._idle = false;
      this._idleShowIdx = -1;
      this._idleShowName = "";
      this._activeIdleShow = "";
      this._idleShowStart = 0;
      this._nextIdleAt = 6.0;
      this._idleMix = 0;
      this._idleMixVel = 0;

      // İmleç paralaks bakışı
      this._targetGazeX = 0;
      this._targetGazeY = 0;
      this._gazeX = 0;
      this._gazeY = 0;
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

      this.onPointerMove = (e) => {
        if (!this.orbBox || this.media?.matches) return;
        const r = this.orbBox.getBoundingClientRect();
        if (!r.width || !r.height) return;
        this._targetGazeX = clamp(((e.clientX - r.left) / r.width) * 2 - 1, -1, 1);
        this._targetGazeY = clamp(((e.clientY - r.top) / r.height) * 2 - 1, -1, 1);
      };
      this.onPointerLeave = () => {
        this._targetGazeX = 0;
        this._targetGazeY = 0;
      };
      this.orbBox?.addEventListener("pointermove", this.onPointerMove);
      this.orbBox?.addEventListener("pointerleave", this.onPointerLeave);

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
      this.orbBox?.removeEventListener("pointermove", this.onPointerMove);
      this.orbBox?.removeEventListener("pointerleave", this.onPointerLeave);
    }

    start() {
      if (!this._recording) this.frame = requestAnimationFrame(this.tick);
    }

    get state() {
      return this._state;
    }

    setState(v) {
      this._state = NAMES.includes(v) ? v : "listening";
      if (this._state !== "listening") {
        this._idleShowName = "";
      }
      this.orbBox?.setAttribute("aria-label", `Ses çekirdeği: ${this._state}`);
    }

    setIdle(active) {
      const next = !!active;
      if (next && !this._idle) {
        this._nextIdleAt = this.time + 4.5;
      }
      this._idle = next;
      if (!next) {
        this._idleShowName = "";
      }
    }

    triggerFunShow(forcedName = "") {
      if (this.media?.matches) return;
      if (forcedName && IDLE_SHOWS.includes(forcedName)) {
        this._idleShowName = forcedName;
      } else {
        this._idleShowIdx = (this._idleShowIdx + 1) % IDLE_SHOWS.length;
        this._idleShowName = IDLE_SHOWS[this._idleShowIdx];
      }
      this._activeIdleShow = this._idleShowName;
      this._idleShowStart = this.time;
      this._nextIdleAt = this.time + IDLE_DURATION + IDLE_COOLDOWN_MIN;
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
      return (this.auto ??= this.gl ? autoCount() : 850);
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
      if (document.body.classList.contains("voice-mode")) {
        this.frame = requestAnimationFrame(this.tick);
        return;
      }
      const dt = this.last ? Math.min((now - this.last) / 1000, 0.05) : 0;
      this.last = now;
      this.time += dt;

      if (this._particlesOverride == null && dt) {
        this.slow = dt > 0.028 ? this.slow + 1 : 0;
        if (this.slow > 30 && (this.auto ?? 0) > 900) {
          this.auto = Math.max(900, Math.round((this.auto ?? 1200) * 0.72));
          this.slow = 0;
        }
      }

      // Kritik sönümlü ikinci derece yay: hızlı sıçrama olmadan akıcı şekil geçişi
      const omega = 3.0;
      const exp = Math.exp(-omega * dt);
      for (let i = 0; i < NAMES.length; i++) {
        const target = NAMES[i] === this._state ? 1 : 0;
        const disp = this.weights[i] - target;
        const vel = this.weightVels[i];
        const nextDisp = (disp + (vel + omega * disp) * dt) * exp;
        const nextVel = (vel - (vel + omega * disp) * omega * dt) * exp;
        this.weights[i] = clamp(target + nextDisp, 0, 1);
        this.weightVels[i] = nextVel;
      }

      const gk = 1 - Math.exp(-dt * 3.0);
      this._gazeX += (this._targetGazeX - this._gazeX) * gk;
      this._gazeY += (this._targetGazeY - this._gazeY) * gk;

      // Bekleme gösterileri zamanlayıcısı (aniden sıfıra atlamadan yumuşak sönümleme)
      const reduced = !!this.media?.matches;
      let targetIdleMix = 0;
      if (!reduced && this._idle && this._state === "listening") {
        if (!this._idleShowName && this.time >= this._nextIdleAt) {
          this._idleShowIdx = (this._idleShowIdx + 1) % IDLE_SHOWS.length;
          this._idleShowName = IDLE_SHOWS[this._idleShowIdx];
          this._activeIdleShow = this._idleShowName;
          this._idleShowStart = this.time;
        }
        if (this._idleShowName) {
          const age = this.time - this._idleShowStart;
          if (age >= IDLE_DURATION) {
            this._idleShowName = "";
            const span = IDLE_COOLDOWN_MAX - IDLE_COOLDOWN_MIN;
            const pseudo = Math.sin(this.time * 7.3) * 0.5 + 0.5;
            this._nextIdleAt = this.time + IDLE_COOLDOWN_MIN + pseudo * span;
          } else {
            const fadeIn = clamp(age / 1.65);
            const fadeOut = clamp((IDLE_DURATION - age) / 1.85);
            targetIdleMix = ease(Math.min(fadeIn, fadeOut));
          }
        }
      } else if (!this._idle || this._state !== "listening") {
        this._idleShowName = "";
      }

      const mOmega = 2.4;
      const mExp = Math.exp(-mOmega * dt);
      const mDisp = this._idleMix - targetIdleMix;
      const mVel = this._idleMixVel;
      this._idleMix = clamp(targetIdleMix + (mDisp + (mVel + mOmega * mDisp) * dt) * mExp, 0, 1);
      this._idleMixVel = (mVel - (mVel + mOmega * mDisp) * mOmega * dt) * mExp;
      if (!this._idleShowName && this._idleMix <= 0.003) {
        this._idleMix = 0;
        this._idleMixVel = 0;
        this._activeIdleShow = "";
      }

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
      const ek = 1 - Math.exp(-dt * (raw > this.env ? 9.5 : 4.0));
      this.env += (raw - this.env) * ek;
      if (this.env - prev > 0.06 && this.time - (this.onsets.at(-1) ?? -1) > 0.12) {
        this.onsets.push(this.time);
      }
      this.onsets = this.onsets.filter((o) => this.time - o < 1.2);

      this.paint(reduced ? 0 : this.time, this.weights, {
        env: reduced ? 0 : this.env,
        onsets: reduced ? [] : this.onsets,
        idleMix: reduced ? 0 : this._idleMix,
        idleShow: this._activeIdleShow,
        idleAge: this._activeIdleShow ? this.time - this._idleShowStart : 0,
      });
      this.caption(L ? lt : 0, L);
      this.frame = requestAnimationFrame(this.tick);
    };

    draw(t) {
      this.paint(t, this.weights || NAMES.map((n) => (n === this._state ? 1 : 0)), {
        env: this.env || 0,
        onsets: this.onsets || [],
        idleMix: this._idleMix || 0,
        idleShow: this._activeIdleShow || "",
        idleAge: this._activeIdleShow ? this.time - this._idleShowStart : 0,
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

    paint(t, w, { env, onsets, idleMix = 0, idleShow = "", idleAge = 0 }) {
      const ctx = this.ctx;
      const size = this.canvas.width;
      if (!size) return;
      const VIEW = 540;
      const HALF = 270;
      const unit = size / VIEW;
      ctx.setTransform(unit, 0, 0, unit, 0, 0);
      ctx.clearRect(0, 0, VIEW, VIEW);

      const wSum = w.reduce((acc, v) => acc + v, 0);
      const wn = wSum > 0.001 ? w.map((v) => v / wSum) : w;
      const maxW = Math.max(...wn);
      const morphSwirl = Math.min(1, (1 - maxW) * 1.8);

      const rgb = [0, 1, 2].map((c) => Math.round(COLORS.reduce((s, col, i) => s + col[c] * wn[i], 0)));
      const color = rgb.join(",");
      const ws = wn[SPK];
      const glow = 0.065 + 0.048 * env * ws + 0.025 * idleMix;
      const halo = ctx.createRadialGradient(HALF, HALF, 10, HALF, HALF, 255 + 15 * env * ws + 10 * idleMix);
      halo.addColorStop(0, `rgba(${color},${glow})`);
      halo.addColorStop(0.57, `rgba(${color},${glow * 0.47})`);
      halo.addColorStop(1, `rgba(${color},0)`);
      ctx.fillStyle = halo;
      ctx.fillRect(0, 0, VIEW, VIEW);

      const count = this.particles;
      const seeds = seedsFor(count);
      const ring = Math.round(count * 0.65);
      const fine = Math.max(0.55, Math.pow(1000 / count, 0.48));
      const light = Math.min(0.82, Math.pow(1000 / (count * fine * fine), 0.35) * 0.78);
      if (!this.buf || this.buf.length < count * 5) this.buf = new Float32Array(count * 5);

      const buf = this.buf;
      const [w0, w1, w2, w3, w4, w5, w6, w7, w8, w9, w10, w11] = wn;
      const w0Base = w0 * (1 - idleMix);
      const wIdle = w0 * idleMix;

      const spin = t * 0.14;
      const cs = Math.cos(spin);
      const sn = Math.sin(spin);
      const wave = 7 + this.level * 18;
      const rings = onsets.map((o) => {
        const a = t - o;
        return { h: -1.15 + a * 1.75, g: Math.pow(1 - a / 1.2, 2) };
      });

      // Şekiller için önceden hesaplanan açı trig'leri (sakin, hipnotik dönüş hızı)
      const cYaw = Math.cos(t * 0.42);
      const sYaw = Math.sin(t * 0.42);
      const cPit = Math.cos(t * 0.27);
      const sPit = Math.sin(t * 0.27);
      const cIdle = Math.cos(t * 0.34);
      const sIdle = Math.sin(t * 0.34);
      const cGazeX = Math.cos(this._gazeX * 0.26);
      const sGazeX = Math.sin(this._gazeX * 0.26);
      const cGazeY = Math.cos(this._gazeY * 0.24);
      const sGazeY = Math.sin(this._gazeY * 0.24);

      // Göz kırpma çarpanı (idle "wink" — 7.6 sn gösterinin ortasında yumuşak kırpma)
      const winkPulse = idleShow === "wink"
        ? Math.max(0, 1 - Math.exp(-Math.pow((idleAge - 3.6) / 0.34, 2) * 3.2))
        : 1;
      const blinkScale = idleShow === "wink"
        ? 0.18 + 0.82 * winkPulse
        : 1;

      for (let i = 0; i < count; i++) {
        const p = seeds[i];
        let vx = 0, vy = 0, vz = 0, lit = 0;

        // 0. Dinleme (listening küresi)
        if (w0Base > 0.001) {
          const x = p.x * cs + p.z * sn;
          const z = p.z * cs - p.x * sn;
          const r = (192 + Math.sin(p.y * 11 - t * 1.9 + p.a * 0.03) * wave + Math.sin(p.a * 0.17 + t * 1.3) * 5) * w0Base;
          vx += x * r;
          vy += p.y * r;
          vz += z * r;
        }

        // 0-idle. Beklerken eğlenceli gösteriler
        if (wIdle > 0.001 && idleShow) {
          let ix = 0, iy = 0, iz = 0, ilit = 0;
          if (idleShow === "z_logo") {
            const [zx, zy] = polySample(Z_POLY, p.u);
            const thick = p.sa * 8.5;
            const lx = zx + p.ca * thick;
            const ly = zy + p.sa * thick;
            const lz = p.y * 22;
            const angZ = Math.sin(t * 0.58) * 0.26;
            const cZ = Math.cos(angZ);
            const sZ = Math.sin(angZ);
            ix = lx * cZ + lz * sZ;
            iy = ly;
            iz = lz * cZ - lx * sZ;
            const shimmer = Math.exp(-Math.pow(((lx + ly) / 140 - Math.sin(t * 1.35) * 1.3), 2) * 4);
            ilit = shimmer * 0.72;
          } else if (idleShow === "wink") {
            if (i < count * 0.56) {
              const q = (i / (count * 0.56)) * TAU;
              const rr = 186 + 9 * p.sa;
              ix = Math.cos(q) * rr;
              iy = Math.sin(q) * rr;
              iz = 16 * p.ca;
            } else if (i < count * 0.78) {
              const q = ((i - count * 0.56) / (count * 0.22)) * TAU;
              const lookX = Math.sin(t * 1.05) * 9;
              const er = 26 * (0.4 + 0.6 * ((i % 7) / 6));
              ix = -66 + lookX + Math.cos(q) * er;
              iy = -16 + Math.sin(q) * er * 1.15;
              iz = 26;
              ilit = 0.55;
            } else {
              const q = ((i - count * 0.78) / (count * 0.22)) * TAU;
              const lookX = Math.sin(t * 1.05) * 9;
              const er = 26 * (0.4 + 0.6 * ((i % 7) / 6));
              ix = 66 + lookX + Math.cos(q) * er;
              iy = -16 + Math.sin(q) * er * 1.15 * blinkScale;
              iz = 26;
              ilit = 0.65;
            }
          } else if (idleShow === "saturn") {
            if (i < count * 0.52) {
              const x = p.x * cs + p.z * sn;
              const z = p.z * cs - p.x * sn;
              const rr = 104 + 4 * Math.sin(p.y * 8 + t * 1.25);
              ix = x * rr;
              iy = p.y * rr;
              iz = z * rr;
            } else {
              const q = ((i - count * 0.52) / (count * 0.48)) * TAU * 3 + t * 0.46;
              const rr = 152 + 64 * ((i % 13) / 12) + 7 * p.sa;
              const rx = Math.cos(q) * rr;
              const rz = Math.sin(q) * rr;
              const ry = 6 * p.ca;
              ix = rx * 0.94 - ry * 0.34;
              iy = (rx * 0.34 + ry * 0.94) * 0.88 - rz * 0.48;
              iz = (rx * 0.34 + ry * 0.94) * 0.48 + rz * 0.88;
              ilit = 0.32;
            }
          } else if (idleShow === "star") {
            const [sx, sy] = polySample(STAR_PTS, (p.u + t * 0.025) % 1);
            const pulse = 0.93 + 0.08 * Math.sin(t * 1.9);
            const lx = sx * pulse + p.ca * 9;
            const ly = sy * pulse + p.sa * 9;
            const lz = p.y * 28;
            ix = lx * cIdle + lz * sIdle;
            iy = ly;
            iz = lz * cIdle - lx * sIdle;
            ilit = 0.4;
          } else if (idleShow === "infinity") {
            const a = p.u * TAU + t * 0.55;
            const denom = 1 + Math.sin(a) * Math.sin(a);
            const sc = 195 / denom;
            const lx = sc * Math.cos(a) + p.ca * 11;
            const ly = sc * Math.sin(a) * Math.cos(a) * 1.15 + p.sa * 11;
            const lz = 44 * Math.sin(a * 2 + t * 0.75) + p.y * 14;
            ix = lx * Math.cos(0.35) + lz * Math.sin(0.35);
            iy = ly;
            iz = lz * Math.cos(0.35) - lx * Math.sin(0.35);
            ilit = 0.36 * Math.max(0, Math.sin(a * 2 - t * 1.8));
          } else {
            // galaxy (3 kollu sarmal galaksi)
            const arm = i % 3;
            const frac = i / count;
            const rad = 24 + frac * 182;
            const ang = frac * TAU * 2.2 + (arm * TAU) / 3 - t * 0.58;
            const gx = Math.cos(ang) * rad + p.ca * (10 + frac * 14);
            const gz = Math.sin(ang) * rad + p.sa * (10 + frac * 14);
            const gy = (1 - frac) * 16 * p.y;
            ix = gx;
            iy = gy * 0.72 - gz * 0.69;
            iz = gy * 0.69 + gz * 0.72;
            ilit = Math.max(0, 1 - frac * 1.3) * 0.6;
          }
          vx += ix * wIdle;
          vy += iy * wIdle;
          vz += iz * wIdle;
          lit += ilit * wIdle;
        }

        // 1. Düşünme (torus düğümü)
        if (w1 > 0.001) {
          const theta = p.u * TAU * 3 + t * 0.36;
          const phi = p.u * TAU * 8 - t * 0.3;
          const rt = 137 + 41 * Math.cos(phi) + 24 * p.sa;
          const bx = rt * Math.cos(theta);
          const bz = rt * Math.sin(theta);
          const by = 65 * Math.sin(phi) + 17 * p.y;
          vx += bx * w1;
          vy += (by * 0.77 - bz * 0.52) * w1;
          vz += (by * 0.52 + bz * 0.77) * w1;
        }

        // 2. Arama (3 eğimli yörünge halkası)
        if (w2 > 0.001) {
          const band = i % 3;
          const angle = p.u * TAU * 5 + t * (0.45 + band * 0.13);
          const radius = 196 + 13 * p.sa;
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

        // 3. Konuşma (harmonik ses küresi + darbe halkaları)
        if (w3 > 0.001) {
          const x = p.x * cs + p.z * sn;
          const z = p.z * cs - p.x * sn;
          const lobe = Math.sin(x * 2.3 + t * 0.95) * Math.sin(p.y * 2.9 - t * 0.75) * Math.cos(z * 2.1 + t * 0.55);
          let r = 184 + 15 * env + lobe * (5 + 17 * env) + Math.sin(p.y * 7 - t * 1.5) * 3 * env;
          for (const R of rings) {
            const d = (p.y - R.h) / 0.16;
            const g = Math.exp(-d * d) * R.g;
            r += 6 * g;
            lit += g;
          }
          vx += x * r * w3;
          vy += p.y * r * w3;
          vz += z * r * w3;
          lit *= w3;
        }

        // 4. Tamamlandı (zümrüt onay çemberi + tik)
        if (w4 > 0.001) {
          if (i < ring) {
            const q = (i / ring) * TAU;
            const rr = 173 + 11 * p.sa;
            vx += Math.cos(q) * rr * w4;
            vy += Math.sin(q) * rr * w4;
            vz += 11 * p.ca * w4;
          } else {
            const q = (i - ring) / Math.max(1, count - ring);
            const first = q < 0.38;
            const v = first ? q / 0.38 : (q - 0.38) / 0.62;
            vx += ((first ? -81 + 58 * v : -23 + 116 * v) + 8 * p.sa) * w4;
            vy += ((first ? 57 * v : 57 - 133 * v) + 8 * p.ca) * w4;
          }
        }

        // 5. Kod / Sistem / Süreç (3B dönen tel kafes küp + iç çekirdek)
        if (w5 > 0.001) {
          let lx, ly, lz;
          if (i < count * 0.78) {
            const edge = CUBE_EDGES[i % 12];
            const a = CUBE_VERTS[edge[0]];
            const b = CUBE_VERTS[edge[1]];
            const u = ((i / 12) % 100) / 99;
            const sc = 118;
            lx = (a[0] + (b[0] - a[0]) * u) * sc + p.ca * 7;
            ly = (a[1] + (b[1] - a[1]) * u) * sc + p.sa * 7;
            lz = (a[2] + (b[2] - a[2]) * u) * sc + p.y * 6;
          } else {
            const pulse = 56 + 8 * Math.sin(t * 2.4);
            lx = p.x * pulse;
            ly = p.y * pulse;
            lz = p.z * pulse;
            lit += 0.48 * w5;
          }
          const rx = lx * cYaw + lz * sYaw;
          const rz = lz * cYaw - lx * sYaw;
          const ry = ly * cPit - rz * sPit;
          const fz = ly * sPit + rz * cPit;
          vx += rx * w5;
          vy += ry * w5;
          vz += fz * w5;
        }

        // 6. Ekran / Görüntü (tarayıcı göz + hareketli iris)
        if (w6 > 0.001) {
          let lx, ly, lz = 14 * p.ca;
          const scanX = Math.sin(t * 1.15) * 24;
          if (i < count * 0.48) {
            const u = (i / (count * 0.48)) * TAU;
            const sign = u < Math.PI ? 1 : -1;
            const xNorm = Math.cos(u);
            lx = xNorm * 205 + p.ca * 6;
            ly = sign * Math.pow(Math.max(0, 1 - xNorm * xNorm), 0.75) * 98 + p.sa * 7;
          } else if (i < count * 0.84) {
            const q = ((i - count * 0.48) / (count * 0.36)) * TAU;
            const rr = 68 + 9 * p.sa;
            lx = scanX + Math.cos(q) * rr;
            ly = Math.sin(q) * rr;
            lz = 24;
            lit += 0.4 * w6;
          } else {
            const q = ((i - count * 0.84) / (count * 0.16)) * TAU;
            const rr = 22 * (0.4 + 0.6 * p.u);
            lx = scanX + Math.cos(q) * rr;
            ly = Math.sin(q) * rr;
            lz = 36;
            lit += 0.75 * w6;
          }
          vx += lx * w6;
          vy += ly * w6;
          vz += lz * w6;
        }

        // 7. Müzik / Medya (dairesel ses ekolayzer çubukları)
        if (w7 > 0.001) {
          const bars = 24;
          const b = i % bars;
          const ang = (b / bars) * TAU + t * 0.22;
          const amp = 0.35 + 0.65 * Math.abs(Math.sin(b * 0.9 + t * 3.1) * Math.cos(b * 0.4 - t * 1.7));
          const slot = i / count;
          const rad = 112 + slot * 98 * amp;
          const lx = Math.cos(ang) * rad + p.ca * 6;
          const ly = Math.sin(ang) * rad + p.sa * 6;
          const lz = Math.sin(ang * 2 + t * 1.8) * 18;
          vx += lx * w7;
          vy += ly * w7;
          vz += lz * w7;
          lit += amp * 0.48 * w7;
        }

        // 8. Dosya / Belge / Arşiv (3 katmanlı yüzen belge düzlemi)
        if (w8 > 0.001) {
          const layer = i % 3;
          const gx = ((i % 43) / 42 - 0.5) * 190;
          const gz = (((i / 43) | 0) % 43 / 42 - 0.5) * 150;
          const gy = (layer - 1) * 64 + Math.sin(t * 1.3 + layer * 1.2 + gx * 0.02) * 8;
          const yawD = 0.45 + Math.sin(t * 0.32) * 0.12;
          const cD = Math.cos(yawD);
          const sD = Math.sin(yawD);
          const rx = gx * cD + gz * sD;
          const rz = gz * cD - gx * sD;
          const ry = gy * 0.88 - rz * 0.42;
          const fz = gy * 0.42 + rz * 0.88;
          vx += rx * w8;
          vy += ry * w8;
          vz += fz * w8;
          if (layer === 1) lit += 0.22 * w8;
        }

        // 9. Hafıza / Not (çift sarmal DNA)
        if (w9 > 0.001) {
          const turns = p.u * TAU * 2.6 + t * 0.88;
          const yPos = (p.u - 0.5) * 310;
          let lx, lz;
          if (i % 7 === 0) {
            const bridge = p.sa;
            lx = Math.cos(turns) * 92 * bridge;
            lz = Math.sin(turns) * 92 * bridge;
            lit += 0.36 * w9;
          } else {
            const strand = i % 2 === 0 ? 0 : Math.PI;
            lx = Math.cos(turns + strand) * 92 + p.ca * 7;
            lz = Math.sin(turns + strand) * 92 + p.sa * 7;
          }
          vx += (lx * Math.cos(0.25) - yPos * Math.sin(0.25)) * w9;
          vy += (lx * Math.sin(0.25) + yPos * Math.cos(0.25)) * w9;
          vz += lz * w9;
        }

        // 10. Zamanlayıcı / Pomodoro / Hatırlatıcı (kum saati)
        if (w10 > 0.001) {
          let lx, ly, lz;
          if (i < count * 0.86) {
            const half = i % 2 === 0 ? 1 : -1;
            const hFrac = p.u;
            const coneR = 16 + hFrac * 124;
            const q = p.a + t * 0.38;
            lx = Math.cos(q) * coneR;
            lz = Math.sin(q) * coneR;
            ly = half * (14 + hFrac * 145);
          } else {
            const drop = (p.u + t * 0.4) % 1;
            lx = p.ca * 7;
            lz = p.sa * 7;
            ly = -20 + drop * 155;
            lit += 0.72 * w10;
          }
          vx += lx * w10;
          vy += ly * w10;
          vz += lz * w10;
        }

        // 11. Onay / Güç / Güvenlik (3B koruma kalkanı)
        if (w11 > 0.001) {
          let lx, ly, lz;
          if (i < count * 0.72) {
            const q = (i / (count * 0.72)) * TAU;
            const sx = Math.sin(q);
            const cy = Math.cos(q);
            lx = sx * 158 + p.ca * 7;
            ly = (cy >= 0 ? -155 + (1 - cy) * 32 : -123 + Math.pow(-cy, 0.85) * 285) + p.sa * 6;
            lz = 14 * Math.sin(q * 2 + t * 1.15);
          } else {
            const pulse = 54 + 6 * Math.sin(t * 2.6);
            lx = p.x * pulse;
            ly = p.y * pulse;
            lz = p.z * pulse + 22;
            lit += 0.65 * w11;
          }
          const sway = Math.sin(t * 0.8) * 0.16;
          const cSw = Math.cos(sway);
          const sSw = Math.sin(sway);
          vx += (lx * cSw + lz * sSw) * w11;
          vy += ly * w11;
          vz += (lz * cSw - lx * sSw) * w11;
        }

        // Şekil değiştirirken doğrusal kesme yerine zarif yörüngesel kıvrım
        if (morphSwirl > 0.01) {
          const sa = morphSwirl * 0.55 * (0.4 + p.u * 0.6);
          const csSw = Math.cos(sa);
          const snSw = Math.sin(sa);
          const svx = vx * csSw - vz * snSw;
          const svz = vz * csSw + vx * snSw;
          vx = svx;
          vz = svz;
        }

        // İmleç paralaks eğimi
        if (Math.abs(this._gazeX) > 0.005 || Math.abs(this._gazeY) > 0.005) {
          const gx = vx * cGazeX + vz * sGazeX;
          const gz = vz * cGazeX - vx * sGazeX;
          const gy = vy * cGazeY - gz * sGazeY;
          const fz = vy * sGazeY + gz * cGazeY;
          vx = gx;
          vy = gy;
          vz = fz;
        }

        const depth = (vz + 240) / 480;
        const persp = 850 / (850 - vz);
        const alpha = 0.16 + 0.62 * depth + 0.28 * env * ws;
        const r =
          (0.8 + depth * 1.35) *
          (0.78 + 0.22 * Math.sin(p.a + t * 1.1)) *
          fine *
          (1 + 0.42 * Math.min(1, lit));
        const o = i * 5;
        buf[o] = (HALF + vx * persp) * unit;
        buf[o + 1] = (HALF + vy * persp) * unit;
        buf[o + 2] = r * 6.8 * unit;
        buf[o + 3] = Math.min(1, (alpha + 1.05 * lit) * light);
        buf[o + 4] = vz > 85 || lit > 0.3 ? (Math.max(alpha - 0.52, 0) + lit * 0.65) * 0.62 * light : 0;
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
