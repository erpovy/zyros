// Model tercihleri ve son görevin yalnızca sayısal kullanım bilgileri.
(() => {
  const { pages, api, note } = window.ZyrosLab;
  const root = document.getElementById("lab-routing");
  const find = selector => root.querySelector(selector);
  const descriptions = {
    manual: "Tüm model istekleri Ayarlar’da seçtiğiniz modele gider. Bulut seçiliyse ekler, kişisel bellek ve araç sonuçları da gönderilebilir.",
    auto: "Kısa görevler, ekler ve hassas olduğu saptanan içerikler yerelde kalır. Kapsamlı görevler için yalnızca Ayarlar’da seçtiğiniz bulut modeli kullanılır. Hassas içerik her zaman saptanamayabilir.",
    private: "Model istekleri yalnızca bu bilgisayardaki sunucuya gider. Yerel model kullanılamazsa işlem durur. Web araması gibi araçların internet izinleri ayrıca yönetilir."
  };
  const money = new Intl.NumberFormat("tr-TR", { style: "currency", currency: "USD", maximumFractionDigits: 8 });
  const number = value => value.toLocaleString("tr-TR");
  let busy = false;
  let profiles;

  function updateHelp() {
    find("[data-mode]").textContent = descriptions[find("[name=mode]").value];
    find("[data-profile]").textContent = profiles[find("[name=profile]").value]?.guide || "Varsayılan yanıt tarzı kullanılır.";
  }

  function init() {
    root.innerHTML = `
      <style>
        #lab-routing .rt-grid { display:grid; gap:10px; grid-template-columns:repeat(auto-fit,minmax(min(165px,100%),1fr)) }
        #lab-routing label { display:grid; min-width:0; gap:5px }
        #lab-routing select, #lab-routing input { min-width:0; max-width:100%; width:100%; box-sizing:border-box }
        #lab-routing .rt-toggle { display:flex; align-items:center; gap:8px }
        #lab-routing input[type=checkbox] { width:16px; height:16px; flex-shrink:0; accent-color:var(--primary) }
        #lab-routing p { overflow-wrap:anywhere; line-height:1.5 }
        #lab-routing summary { cursor:pointer }
        #lab-routing .rt-title { flex:1; min-width:120px }
        #lab-routing [role=status]:empty, #lab-routing [hidden] { display:none }
        #lab-routing [data-tip] { color:var(--primary) }
      </style>
      <div class="lab-row">
        <h3 class="rt-title">Model yönlendirme</h3>
        <button type="button" data-refresh>Ölçümleri yenile</button>
      </div>
      <p role="status" aria-live="polite"></p>
      <form class="lab-list" hidden>
        <div class="rt-grid">
          <label>Model seçimi
            <select name="mode">
              <option value="manual">Ayarlar’daki modeli kullan</option>
              <option value="auto">Göreve göre seç</option>
              <option value="private">Yalnızca yerel model</option>
            </select>
          </label>
          <label>Yanıt profili<select name="profile"></select></label>
        </div>
        <p data-mode class="lab-muted"></p>
        <div class="rt-grid">
          <label>Aylık bulut token sınırı<input name="monthly_tokens" type="number" min="0" max="10000000000" required></label>
          <label>Aylık USD sınırı<input name="monthly_usd" type="number" min="0" max="1000000" step="any" required></label>
        </div>
        <p class="lab-muted">0 sınırı kapatır. Sınır sonraki çağrıyı durdurur. Son istek limiti aşabilir. USD hesabı yalnızca tarifesi girilmiş çağrıları kapsar.</p>
        <label>Otomatik seçimde bulut için en az kelime
          <input type="number" name="cloud_min_words" min="0" max="500" step="1" required>
        </label>
        <p class="lab-muted">Daha kısa komutlar karmaşık olsa bile yerelde kalır. 0 ek sınırı kaldırır.</p>
        <p data-profile class="lab-muted"></p>
        <div class="lab-card">
          <strong>Yerel model ve donanım</strong>
          <p data-tip></p>
          <p data-cpu class="lab-muted"></p>
          <p data-gpu class="lab-muted"></p>
          <label class="rt-toggle"><input type="checkbox" name="adaptive"> Kaynak kullanımını yüke göre ayarla</label>
          <p data-limits class="lab-muted"></p>
          <p class="lab-muted">Yanıt sınırı her görevde değerlendirilir. Diğer sınırlar model yeniden yüklenince uygulanır.</p>
          <label>Boşta kalma süresi (dakika)
            <input type="number" name="idle_minutes" min="0" max="1440" step="1" required>
          </label>
          <p class="lab-muted">0 ile kapatılır. Süre dolunca Zyros’un başlattığı yerel model bellekten çıkarılır ve bir sonraki istekte yeniden yüklenir.</p>
        </div>
        <details class="lab-card">
          <summary>Bulut maliyeti tahmini</summary>
          <p class="lab-muted">Kullandığınız model için bir milyon token başına ücreti ABD doları olarak girin. Boş bırakılan tarifelerde tahmin yapılmaz. Önbellek indirimleri ve ek ücretler hesaba katılmaz.</p>
          <div class="rt-grid" data-rates></div>
        </details>
        <div class="lab-row"><button type="submit" class="primary">Tercihleri kaydet</button></div>
      </form>
      <div class="lab-card" data-last hidden>
        <strong>Son görev</strong>
        <p data-usage></p>
        <p data-cache class="lab-muted"></p>
      </div>`;

    for (const provider of ["Gemini", "Claude"]) {
      for (const [side, label] of [["input", "girdi"], ["output", "çıktı"]]) {
        const field = document.createElement("label");
        field.textContent = provider + " · " + label;
        const input = document.createElement("input");
        Object.assign(input, { type: "number", name: provider.toLowerCase() + "_" + side,
          min: "0", max: "1000000", step: "any", placeholder: "USD / 1 milyon" });
        field.append(input);
        find("[data-rates]").append(field);
      }
    }
    find("[name=mode]").onchange = find("[name=profile]").onchange = updateHelp;
    find("[data-refresh]").onclick = () => run("state", true, { refresh: true });
    find("form").onsubmit = event => {
      event.preventDefault();
      const payload = {};
      for (const field of find("form").elements) {
        if (!field.name) continue;
        if (field.type === "checkbox") payload[field.name] = field.checked;
        else if (field.type === "number") payload[field.name] = field.value === "" ? null : field.valueAsNumber;
        else payload[field.name] = field.value;
      }
      run("save", false, payload);
    };
  }

  function render({ settings, hardware: hw, usage, cache, profiles: choices }, refresh) {
    const form = find("form");
    if (!refresh || form.hidden) {
      profiles = choices;
      form.elements.profile.replaceChildren(...Object.entries(profiles).map(([id, profile]) => new Option(profile.name, id)));
      for (const [key, value] of Object.entries(settings)) {
        const field = form.elements.namedItem(key);
        if (!field) continue;
        if (field.type === "checkbox") field.checked = value;
        else field.value = value ?? "";
      }
      updateHelp();
      form.hidden = false;
    }
    find("[data-tip]").textContent = "Donanıma göre öneri · " + hw.model;
    find("[data-cpu]").textContent = `CPU %${number(hw.cpu)} · ${hw.cores} çekirdek · ${number(hw.free)} / ${number(hw.ram)} GB RAM boş`;
    find("[data-gpu]").textContent = hw.gpu?.name
      ? `${hw.gpu.name} · GPU %${hw.gpu.load} · ${number(hw.gpu.free)} / ${number(hw.gpu.vram)} GB VRAM boş`
      : "GPU ölçümü alınamadı. Öneri işlemciye ve RAM’e göre hesaplandı.";
    find("[data-limits]").textContent = `Önerilen sınırlar · ${hw.level} · ${hw.threads} iş parçacığı · ${number(hw.context)} bağlam tokenı · ${number(hw.tokens)} yanıt tokenı`;
    const parts = [];
    if (usage.model) {
      parts.push(usage.model, usage.reason, number(usage.ms) + " ms");
      if (usage.calls) {
        parts.push(usage.calls + " çağrı", (usage.estimated ? "Yaklaşık " : "") +
          number(usage.input_tokens) + " girdi / " + number(usage.output_tokens) + " çıktı tokenı");
        parts.push(usage.cost == null ? "Ücret girilmedi" : "Tahmini maliyet " + money.format(usage.cost));
      }
    }
    find("[data-usage]").textContent = parts.join(" · ") || "Henüz görev çalıştırılmadı.";
    find("[data-cache]").textContent = `Hızlı komut önbelleği · ${cache.size} / ${cache.limit} komut · ${number(cache.hits)} eşleşme`;
    find("[data-last]").hidden = false;
  }

  async function run(action, refresh = false, payload = {}) {
    if (busy) return;
    busy = true;
    const status = find("[role=status]");
    const disable = value => root.querySelectorAll("button, input, select").forEach(field => { field.disabled = value; });
    disable(true);
    status.textContent = action === "save" ? "Kaydediliyor…" : "Ölçümler alınıyor…";
    try {
      const result = await api("routing_action", action, payload);
      if (!result?.ok) {
        status.textContent = result?.message || "Model tercihlerine erişilemedi.";
        return;
      }
      render(result, refresh);
      status.textContent = "";
      if (result.message) note(result.message);
    } catch {
      status.textContent = "Model tercihleri yüklenemedi. Lütfen tekrar deneyin.";
    } finally {
      disable(false);
      busy = false;
    }
  }

  pages.routing = () => {
    if (!find("form")) init();
    return run("state");
  };
})();
