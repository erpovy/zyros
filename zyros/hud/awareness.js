// Ekran izinleri oturuma özeldir. Durum sorgusu ekran görüntüsü almaz.
(() => {
  const { pages, api, note } = window.ZyrosLab;
  const root = document.getElementById("lab-awareness");
  const find = selector => root.querySelector(selector);
  let request = 0;
  let timer;
  let busy = false;
  const meters = { asr: "Tanıma", first: "İlk yanıt", audio: "İlk ses", complete: "Tamamlanma" };

  function init() {
    root.innerHTML = `
      <style>
        #lab-awareness [hidden], #lab-awareness [role=status]:empty { display: none }
        #lab-awareness .aw-stack { display: grid; gap: 10px; min-width: 0 }
        #lab-awareness label { display: flex; gap: 8px; align-items: center }
        #lab-awareness input[type=checkbox] { width: 16px; height: 16px; flex: none; accent-color: var(--primary) }
        #lab-awareness .aw-fill { flex: 1 1 130px; min-width: 0 }
        #lab-awareness .aw-range { display: grid; grid-template-columns: 88px 1fr 56px }
        #lab-awareness input[type=range] { padding: 0; width: 100%; min-width: 0; accent-color: var(--primary) }
        #lab-awareness output, #lab-awareness kbd { color: var(--primary); font-variant-numeric: tabular-nums; text-align: right }
        #lab-awareness .aw-command { display: flex; justify-content: space-between; gap: 8px }
        #lab-awareness .aw-preview { white-space: pre-wrap; overflow-wrap: anywhere; user-select: text; max-height: 165px; overflow: auto }
        #lab-awareness .aw-meters { display: grid; grid-template-columns: repeat(auto-fit, minmax(115px, 1fr)); gap: 12px }
        #lab-awareness .aw-meters label { display: grid; gap: 4px }
        #lab-awareness .aw-meters output { font-size: 16px; text-align: left }
        #lab-awareness .aw-meters progress { accent-color: var(--primary); width: 100%; height: 6px }
      </style>
      <div class="lab-row"><h3 class="aw-fill">Ekran yardımı</h3><span data-mode class="lab-muted"></span></div>
      <div class="lab-card aw-stack">
        <label><input type="checkbox" data-permission="enabled">Bu oturumda ekran yardımına izin ver</label>
        <p class="lab-muted">Zyros dışındaki öndeki pencereyi inceler. Görüntü ve metin bu özellikte yerel olarak işlenir. Uygulama kapanınca izinler sıfırlanır.</p>
        <label><input type="checkbox" data-permission="live" disabled>Olası hataları izle ve bildir</label>
        <p class="lab-muted">Yaklaşık 6 saniyede bir öndeki pencereyi kontrol eder. “Ekran takibini kapat” diyerek durdurabilirsiniz.</p>
        <label><input type="checkbox" data-permission="share" disabled>Uygulama bağlamını modelle paylaş</label>
        <p class="lab-muted">Desteklenen uygulamanın adı ve komutları seçili modele iletilir. Model bir öğeyi işaretleyebilir. Bulut modeli kullanıyorsanız bu bilgiler bilgisayardan çıkar.</p>
      </div>
      <div data-actions class="aw-stack" hidden>
        <div class="lab-row">
          <button data-action="app">Uygulamayı tanı</button>
          <button data-action="inspect" class="primary">Hatayı açıkla</button>
          <button data-action="select">Alan seç ve açıkla</button>
        </div>
        <form class="lab-row" data-target>
          <input class="aw-fill" required minlength="2" maxlength="120" placeholder="Öğe adı, ör. Kaydet" aria-label="İşaretlenecek öğe" autocomplete="off">
          <button type="submit">İşaretle</button>
        </form>
        <p class="lab-muted">Alan seçmek için sürükleyin, iptal için Esc’ye basın. İşaretleme öğeye tıklamaz.</p>
        <div class="lab-card aw-stack" data-result hidden>
          <strong data-app></strong>
          <div data-advice></div>
          <div data-commands class="aw-stack"></div>
        </div>
        <details data-excerpt hidden>
          <summary></summary>
          <div class="aw-preview lab-card"></div>
        </details>
      </div>
      <div role="status" class="lab-muted"></div>
      <h3>Konuşma</h3>
      <form class="lab-card aw-stack" data-profile>
        <label>Ses tarzı
          <select class="aw-fill" name="style">
            <option value="calm">Sakin</option>
            <option value="balanced">Dengeli</option>
            <option value="lively">Canlı</option>
          </select>
        </label>
        <label class="aw-range">Hız<input type="range" name="speed" min="75" max="135"><output></output></label>
        <label class="aw-range">Ses düzeyi<input type="range" name="volume" min="10" max="100"><output></output></label>
        <p class="lab-muted">Tarz, hız ve ses düzeyi Piper ile seslendirmede uygulanır.</p>
        <label class="aw-range">Duraklama<input type="range" name="pause_ms" min="360" max="1200" step="30"><output></output></label>
        <p class="lab-muted">Kısa duraklama, komutun bittiğini daha çabuk algılar. Sözünüz kesiliyorsa süreyi artırın.</p>
        <label><input type="checkbox" name="echo">Hoparlör yankısını azalt</label>
        <p class="lab-muted">Ayarlarda Kulaklık Modu açıksa “Dur” veya “Zyros” diyerek araya girebilirsiniz.</p>
        <div class="lab-row"><button type="submit" class="primary">Ses ayarlarını kaydet</button></div>
      </form>
      <h3>Yanıt süreleri</h3>
      <div class="lab-card aw-stack">
        <div class="aw-meters"></div>
        <p class="lab-muted">Tanıma, son konuşmayı yazıya çevirme süresidir. Diğer süreler son komutun başlangıcından itibaren ölçülür.</p>
      </div>`;
    for (const [id, label] of Object.entries(meters)) {
      const item = document.createElement("label");
      item.textContent = label;
      item.dataset.meter = id;
      const meter = document.createElement("progress");
      meter.setAttribute("aria-label", label);
      item.append(document.createElement("output"), meter);
      find(".aw-meters").append(item);
    }
    root.querySelectorAll("[data-permission]").forEach(input => {
      input.onchange = () => run("configure", { [input.dataset.permission]: input.checked });
    });
    root.querySelectorAll("[data-action]").forEach(button => {
      button.onclick = () => run(button.dataset.action);
    });
    find("[data-target]").onsubmit = event => {
      event.preventDefault();
      run("highlight", { target: find("[data-target] input").value.trim() });
    };
    find("[data-profile]").oninput = updateSliders;
    find("[data-profile]").onsubmit = event => {
      event.preventDefault();
      const fields = event.target.elements;
      run("profile", {
        style: fields.namedItem("style").value, speed: +fields.speed.value, volume: +fields.volume.value,
        pause_ms: +fields.pause_ms.value, echo: fields.echo.checked,
      });
    };
  }

  function updateSliders() {
    root.querySelectorAll("input[type=range]").forEach(input => {
      input.nextElementSibling.value = input.name === "pause_ms" ? input.value + " ms" : "%" + input.value;
    });
  }

  function showExcerpt(text = "", app = "") {
    const details = find("[data-excerpt]");
    details.open = false;
    details.hidden = !text;
    details.querySelector("summary").textContent = text ? app + " · Okunan ilk satırlar" : "";
    find(".aw-preview").textContent = text;
  }

  function render(data, loadProfile) {
    root.querySelectorAll("[data-permission]").forEach(input => {
      const key = input.dataset.permission;
      input.checked = !!data[key];
      input.disabled = key !== "enabled" && !data.enabled;
    });
    find("[data-mode]").textContent = !data.enabled ? "Kapalı" : data.live ? "Canlı izleme açık" : "İstek üzerine";
    find("[data-actions]").hidden = !data.enabled;
    if (!data.enabled) {
      showExcerpt();
      find("[data-target] input").value = "";
    }
    const last = data.last || {};
    find("[data-result]").hidden = !last.app && !last.result;
    find("[data-app]").textContent = last.app || "";
    find("[data-advice]").textContent = last.result || "";
    const commands = find("[data-commands]");
    commands.replaceChildren();
    if (last.app) {
      const hint = document.createElement("span");
      hint.className = "lab-muted";
      hint.textContent = Object.keys(last.commands).length
        ? "Pencere öndeyken “Zyros, burada …” deyin." : "Bu uygulamanın kayıtlı komutu yok.";
      commands.append(hint);
      for (const [name, keys] of Object.entries(last.commands)) {
        const row = document.createElement("div");
        const shortcut = document.createElement("kbd");
        row.className = "aw-command";
        shortcut.textContent = keys;
        row.append(name, shortcut);
        commands.append(row);
      }
    }
    if (loadProfile) {
      const fields = find("[data-profile]").elements;
      for (const [key, value] of Object.entries(data.profile)) {
        if (key === "echo") fields.echo.checked = value;
        else fields.namedItem(key).value = value;
      }
      updateSliders();
    }
    const times = data.timings;
    const max = Math.max(1000, ...Object.values(times));
    for (const key of Object.keys(meters)) {
      const meter = find(`[data-meter="${key}"]`);
      meter.querySelector("output").value = times[key] == null ? "—" : times[key] + " ms";
      meter.querySelector("progress").max = max;
      meter.querySelector("progress").value = times[key] || 0;
    }
  }

  async function run(action, payload = {}, refresh = false) {
    const id = ++request;
    clearTimeout(timer);
    const status = find("[role=status]");
    const master = find("[data-permission=enabled]");
    if (!refresh) {
      busy = true;
      root.querySelectorAll("button,[data-permission]").forEach(node => { node.disabled = true; });
      // Bir okuma sürerken de kullanıcı izni geri çekebilir.
      master.disabled = action === "configure" || action === "status";
      status.textContent = action === "select" ? "Alan seçimi bekleniyor…" : "İşleniyor…";
      if (action !== "profile") showExcerpt();
    }
    try {
      const data = await api("awareness_action", action, payload);
      if (id !== request) return;
      if (!data?.profile) throw new Error();
      render(data, !refresh && (action === "status" || action === "profile"));
      if (data.excerpt && data.enabled && root.getClientRects().length) showExcerpt(data.excerpt, data.last.app);
      if (!refresh) status.textContent = data.message || "";
      if (action === "profile" && data.ok) note(data.message);
    } catch {
      if (id === request) status.textContent = "Ayarlar doğrulanamadı. Lütfen yeniden deneyin.";
    } finally {
      if (id === request) {
        busy = false;
        master.disabled = false;
        root.querySelectorAll("button").forEach(button => { button.disabled = false; });
        timer = setTimeout(() => {
          if (root.getClientRects().length) run("status", {}, true);
          else showExcerpt();
        }, 2000);
      }
    }
  }

  pages.awareness = () => {
    if (busy) return;
    if (!find("[data-profile]")) init();
    return run("status");
  };
})();
