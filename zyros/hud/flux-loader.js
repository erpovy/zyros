// Progressive Flux Loader — @ruixen.ui/progressive-flux-loader bileşeninin Zyros (Obsidian Black & Altın) açılış uyarlaması.
(() => {
  const tr = text => window.zyrosLabel?.(text) ?? text;
  class ProgressiveFluxLoader {
    constructor(root) {
      this.root = root;
      this.stage = root.querySelector("#flux-stage");
      this.track = root.querySelector("#flux-track");
      this.fill = root.querySelector("#flux-fill");
      this.pctEl = root.querySelector("#flux-pct");
      this.detailEl = root.querySelector("#flux-detail");
      this.skipBtn = root.querySelector("#flux-skip");
      this.reduced = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)").matches : false;

      this.current = 4;
      this.target = 8;
      this.ceil = 18;
      this.label = "";
      this.completed = false;
      this.dismissed = false;
      this.hasError = false;
      this.raf = 0;
      this.lastTs = 0;
      this.finishTimer = null;
      this.hideTimer = null;
      this.skipTimer = null;
      this.waitEl = root.querySelector("#flux-wait");
      this.stageStart = performance.now();

      if (this.skipBtn) {
        this.skipBtn.onclick = () => this.dismissNow();
        this.skipTimer = setTimeout(() => {
          if (!this.completed && !this.dismissed && this.skipBtn) {
            const span = this.skipBtn.querySelector("span");
            if (span) span.textContent = tr("Arayüze geç (arka planda yükle)");
            this.showWait();
            this.waitTimer = setInterval(() => this.showWait(), 1000);
            this.skipBtn.hidden = false;
          }
        }, 6000);
      }
      this.setLabel("sistemler başlatılıyor");
      this._kick();
    }

    showWait() {
      const seconds = Math.floor((performance.now() - this.stageStart) / 1000);
      this.waitEl.hidden = seconds < 6;
      if (!this.waitEl.hidden) {
        this.waitEl.textContent = document.documentElement.lang === "en"
          ? `Time on this step: ${seconds}s` : `Bu adımda geçen süre: ${seconds} sn`;
      }
    }

    stopWait() {
      clearTimeout(this.skipTimer);
      clearInterval(this.waitTimer);
      this.waitEl.hidden = true;
    }

    setLabel(nextLabel) {
      const clean = tr(String(nextLabel || "").trim());
      if (!clean || clean === this.label) return;
      this.label = clean;
      this.stageStart = performance.now();
      this.waitEl.hidden = true;

      if (this.reduced) {
        const plain = document.createElement("div");
        plain.className = "flux-label-layer";
        plain.textContent = clean;
        this.stage.replaceChildren(plain);
        return;
      }

      const prev = [...this.stage.querySelectorAll(".flux-label-layer:not(.flux-exit)")];
      for (const old of prev) {
        old.classList.remove("flux-enter");
        old.classList.add("flux-exit");
        setTimeout(() => old.remove(), 460);
      }

      const layer = document.createElement("div");
      layer.className = "flux-label-layer flux-enter";
      const wrap = document.createElement("span");
      wrap.className = "flux-chars";
      Array.from(clean).forEach((ch, idx) => {
        const s = document.createElement("span");
        s.className = "flux-char";
        s.style.setProperty("--ci", String(idx));
        s.textContent = ch === " " ? "\u00A0" : ch;
        wrap.append(s);
      });
      layer.append(wrap);
      this.stage.append(layer);
    }

    setProgress(data) {
      if (this.dismissed || this.completed || !data) return;
      if (data.error) {
        this.stopWait();
        this.hasError = this.completed = true;
        this.root.classList.add("boot-error");
        cancelAnimationFrame(this.raf);
        this.raf = 0;
        this.setLabel(data.label || "başlatma hatası");
        this.detailEl.classList.add("flux-err");
        this.detailEl.setAttribute("role", "alert");
        this.detailEl.textContent = data.detail || this.label;
        this.skipBtn.querySelector("span").textContent = tr("Arayüzü yine de aç");
        this.skipBtn.hidden = false;
        return;
      }
      if (Number.isFinite(data.value) && data.value < this.lastValue) return;
      if (Number.isFinite(data.value)) this.lastValue = data.value;
      const val = Number(data.value);
      if (Number.isFinite(val)) {
        const clamped = Math.max(0, Math.min(100, val));
        this.target = Math.max(this.target, clamped);
      }
      if (Number.isFinite(Number(data.ceil))) {
        this.ceil = Math.max(this.target, Math.min(99, Number(data.ceil)));
      } else {
        this.ceil = Math.max(this.target, this.ceil);
      }
      if (data.label) this.setLabel(data.label);
      if (typeof data.detail === "string" && this.detailEl) {
        this.detailEl.textContent = tr(data.detail);
      }
      if (this.target >= 100) {
        this.stopWait();
        this.skipBtn.hidden = true;
        this.completed = true;
        this.ceil = 100;
      }
      this._kick();
    }

    dismissNow() {
      if (this.dismissed) return;
      this.dismissed = true;
      clearTimeout(this.finishTimer);
      clearTimeout(this.hideTimer);
      this.stopWait();
      this.root.classList.add("done");
      document.body.removeAttribute("data-booting");
      this.hideTimer = setTimeout(() => {
        this.root.hidden = true;
        if (this.raf) {
          cancelAnimationFrame(this.raf);
          this.raf = 0;
        }
      }, this.reduced ? 40 : 540);
    }

    _kick() {
      if (!this.raf && !this.dismissed && !this.root.hidden) {
        this.lastTs = performance.now();
        this.raf = requestAnimationFrame((ts) => this._tick(ts));
      }
    }

    _tick(ts) {
      this.raf = 0;
      if (this.dismissed || this.root.hidden) return;
      const dt = Math.min(0.05, Math.max(0.004, (ts - this.lastTs) / 1000));
      this.lastTs = ts;

      if (this.current < this.target) {
        const k = 1 - Math.exp(-dt * (this.target >= 100 ? 9 : 6));
        this.current += (this.target - this.current) * k;
        if (this.target - this.current < 0.15) this.current = this.target;
      } else if (!this.completed && this.current < this.ceil) {
        this.current += (this.ceil - this.current) * Math.min(1, 0.22 * dt);
      }

      const pct = Math.max(0, Math.min(100, this.current));
      const rounded = Math.round(pct);
      this.fill.style.width = `${pct.toFixed(2)}%`;
      this.track.setAttribute("aria-valuenow", String(rounded));
      this.track.setAttribute("aria-valuetext", this.label ? `${rounded}% – ${this.label}` : `${rounded}%`);
      if (this.pctEl) this.pctEl.textContent = `${rounded}%`;

      if (this.completed && !this.hasError && pct >= 99.5) {
        this.fill.style.width = "100%";
        if (this.pctEl) this.pctEl.textContent = "100%";
        if (!this.finishTimer) {
          this.finishTimer = setTimeout(() => this.dismissNow(), this.reduced ? 80 : 650);
        }
        return;
      }

      if (pct < 99.5) {
        this.raf = requestAnimationFrame((next) => this._tick(next));
      }
    }
  }

  window.ProgressiveFluxLoader = ProgressiveFluxLoader;
})();
