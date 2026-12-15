// Mağaza çevrimdışı çalışır. Paketlerden gelen her değer düz metin olarak gösterilir.
(() => {
  const { pages, api, note } = window.ZyrosLab;
  const root = document.getElementById("lab-store");
  const find = selector => root.querySelector(selector);
  const labels = {
    "Günlük yaşam": {
      hava_durumu: "Hava durumu", doviz_altin: "Döviz ve altın", haber_rss_ozet: "Haberler ve RSS",
      cevirmen_sozluk: "Çeviri ve sözlük", hesap_birim_donustur: "Hesap ve birim dönüşümü",
      akilli_ev: "Akıllı ev", tarayici_asistan: "Tarayıcı asistanı",
    },
    "Planlama": {
      gunluk_brifing_rutin: "Günlük brifing", gunluk_not: "Günlük notlar", hatirlatici_kur: "Hatırlatıcı",
      pomodoro_odak: "Pomodoro", takvim_etkinlik: "Takvim ve ajanda", pano_gecmisi: "Pano geçmişi",
    },
    "Ofis": {
      excel_islem: "Excel", word_belge: "Word", pdf_oku_ozetle: "Belge ve PDF okuma",
      toplanti_asistan: "Toplantı asistanı", eposta_asistan: "E-posta asistanı", ekran_ceviri: "Ekran çevirisi",
    },
    "Dosyalar": {
      akilli_yedek: "Akıllı yedekleme", arsiv_islem: "Arşiv işlemleri", hizli_dosya_bul: "Dosya arama",
      indirilenler_duzenle: "Klasör düzenleme", kopya_dosya: "Yinelenen dosyalar",
    },
    "Medya": {
      spotify_play: "Spotify", youtube_play: "YouTube", gorsel_islem: "Görsel düzenleme",
      medya_donustur: "Medya dönüştürme", ekran_kayit_ocr: "Ekran yakalama ve OCR",
      ses_ve_cihaz: "Ses ve mikrofon", oyun_modu: "Oyun modu",
    },
    "Sistem ve ağ": {
      ag_hiz_testi: "Ağ ve hız testi", ag_tanilama: "Ağ tanılama", bluetooth_wifi: "Wi-Fi ve Bluetooth",
      ekran_parlaklik: "Parlaklık ve tema", guc_ve_zamanlayici: "Güç ve zamanlayıcı",
      pencere_duzeni: "Pencere düzeni", sistem_saglik: "Sistem sağlığı", uygulama_yonet: "Uygulama yönetimi",
    },
    "Geliştirme": {
      git_ozet: "Git özeti", github_proje: "GitHub projeleri", kod_incele: "Kod inceleme",
      kod_proje_araci: "Proje analizi", model_3d: "3B model ve yazıcı", qr_kod: "QR kod",
      veri_donusturucu: "Veri dönüştürme",
    },
  };
  const catalog = new Map();
  for (const [category, names] of Object.entries(labels)) {
    for (const [name, title] of Object.entries(names)) catalog.set(name, { category, title });
  }
  const fold = text => text.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/ı/g, "i");
  const el = (tag, text = "", cls = "") => {
    const node = document.createElement(tag);
    node.className = cls;
    node.textContent = text;
    return node;
  };
  const button = (label, handler, cls = "") => {
    const node = el("button", label, cls);
    node.type = "button";
    node.onclick = handler;
    return node;
  };
  let items = [], busy = false, inspected = null;

  function init() {
    root.innerHTML = `
      <style>
        #lab-store .st-grow { flex: 1 1 145px; min-width: 0 }
        #lab-store .st-grid { display: grid; gap: 10px; grid-template-columns: repeat(auto-fill, minmax(min(100%, 265px), 1fr)) }
        #lab-store article { display: flex; flex-direction: column; gap: 8px; min-width: 0; overflow-wrap: anywhere }
        #lab-store article p { flex: 1; margin: 0 }
        #lab-store article strong { font: 600 15px/1.3 var(--font-display) }
        #lab-store .st-meta { font-size: 12px; color: var(--on-surface-variant) }
        #lab-store .st-switch { display: inline-flex; align-items: center; gap: 7px; margin-left: auto }
        #lab-store .st-switch::before { content: ""; width: 7px; height: 7px; border-radius: 50%; background: var(--outline) }
        #lab-store .st-switch[aria-checked=true]::before { background: var(--success) }
        #lab-store .st-warn { color: var(--secondary); overflow-wrap: anywhere }
        #lab-store .st-error { color: var(--error); overflow-wrap: anywhere }
        #lab-store [role=status]:empty { display: none }
        #lab-store summary { cursor: pointer; color: var(--primary); width: fit-content }
        #lab-store select { max-width: 100% }
        #lab-store pre { font: 12px/1.5 var(--font-mono); margin: 8px 0 0; padding: 12px; overflow: auto;
          background: var(--surface-lowest); border-radius: var(--r); max-height: 32vh; user-select: text; white-space: pre }
        #lab-store [data-detail] { min-width: 0; overflow-wrap: anywhere; user-select: text }
        #lab-store svg { vertical-align: -3px; margin-right: 4px }
      </style>
      <div class="lab-row">
        <h3 class="st-grow">Yetenek mağazası</h3>
        <button type="button" data-pick class="primary"><svg aria-hidden="true" class="ic-sm"><use href="#i-plus"/></svg>ZIP’ten kur veya güncelle</button>
      </div>
      <div role="status" aria-live="polite"></div>
      <div data-browser class="lab-list">
        <p class="lab-muted">Yerleşik yetenekler Zyros ile güncellenir. Kendi yetenekleriniz için yerel bir ZIP seçin.</p>
        <details class="lab-muted">
          <summary>ZIP nasıl hazırlanır?</summary>
          <p>Örneğin selam klasörüne yalnızca UTF-8 kodlu skill.py ve meta.json dosyalarını koyup klasörü sıkıştırın.
          Dosyalar ZIP’in kökündeyse meta.json içinde name alanı zorunludur.
          Güncellemek için aynı adı kullanın ve sürüm numarasını artırın.</p>
          <pre>def run(**kwargs):\n    return "Merhaba"</pre>
          <pre>{"name":"selam", "version":1, "description":"Selam verir.",\n "parameters":{"type":"object", "properties":{}, "required":[]}}</pre>
        </details>
        <div class="lab-row" role="search">
          <input type="search" class="st-grow" placeholder="Yetenek ara" aria-label="Yetenek ara" autocomplete="off">
          <select data-category aria-label="Kategori"><option value="">Tüm kategoriler</option></select>
          <select data-filter aria-label="Yetenek durumu">
            <option value="">Tümü</option><option value="on">Etkin</option><option value="off">Devre dışı</option>
            <option value="builtin">Yerleşik</option><option value="user">Kişisel</option>
          </select>
          <button type="button" data-refresh><svg aria-hidden="true" class="ic-sm"><use href="#i-refresh"/></svg>Yenile</button>
        </div>
        <div data-count class="st-meta" aria-live="polite"></div>
        <div class="st-grid"></div>
      </div>
      <div data-detail hidden class="lab-list"></div>`;
    find("[data-pick]").onclick = () => request("pick");
    find("[data-refresh]").onclick = () => request("list");
    find("input").oninput = render;
    find("[data-category]").onchange = render;
    find("[data-filter]").onchange = render;
  }

  function render() {
    const query = fold(find("input").value.trim());
    const category = find("[data-category]").value;
    const filter = find("[data-filter]").value;
    const list = find(".st-grid");
    list.replaceChildren();
    for (const item of items) {
      if (category && item.category !== category) continue;
      if (filter && filter !== (item.disabled ? "off" : "on") && filter !== (item.builtin ? "builtin" : "user")) continue;
      if (!fold([item.title, item.name.replaceAll("_", " "), item.tool, item.description].join(" ")).includes(query)) continue;
      const card = el("article", "", "lab-card");
      card.dataset.name = item.name;
      const row = el("div", "", "lab-row");
      const info = button("İncele", () => request("inspect", { name: item.name }));
      info.setAttribute("aria-label", item.title + " ayrıntılarını incele");
      const toggle = button(item.disabled ? "Kapalı" : "Etkin",
        () => request(item.disabled ? "enable" : "disable", { name: item.name }), "st-switch");
      toggle.setAttribute("role", "switch");
      toggle.setAttribute("aria-label", item.title);
      toggle.setAttribute("aria-checked", String(!item.disabled));
      row.append(info, toggle);
      card.append(el("div", item.category + " · v" + item.version, "st-meta"), el("strong", item.title),
        el("p", item.description, "lab-muted"), row);
      list.append(card);
    }
    const count = list.childElementCount;
    find("[data-count]").textContent = count + " / " + items.length + " yetenek · " +
      items.filter(i => !i.disabled).length + " etkin";
    if (!count) {
      const reset = button("Filtreleri temizle", () => {
        find("input").value = find("[data-filter]").value = find("[data-category]").value = "";
        render();
      });
      list.append(el("p", "Eşleşen yetenek bulunamadı.", "lab-muted"), reset);
    }
  }

  function disclosure(title, content, open = false) {
    const panel = el("details", "", "lab-card");
    panel.open = open;
    panel.append(el("summary", title), el("pre", content));
    return panel;
  }

  function showDetail(detail, history = []) {
    const { name, meta, token, current, rollback } = detail;
    const item = items.find(i => i.name === name);
    const pane = find("[data-detail]");
    find("[data-browser]").hidden = true;
    pane.hidden = false;
    find("[data-pick]").hidden = !!token;
    const back = button(token ? "Vazgeç" : "Mağazaya dön", () => {
      if (token) request("cancel");
      else listView();
    });
    const title = token ? (rollback ? "Sürümü geri yükle" : current ? "Güncellemeyi incele" : "Kurulumu incele") : item.title;
    const row = el("div", "", "lab-row");
    row.append(el("h3", title, "st-grow"), back);
    const version = (current ? "v" + current + " → " : "") + "v" + (meta.version || 1);
    pane.replaceChildren(row, el("strong", name + " · " + version), el("p", meta.description));
    if (token) {
      pane.append(el("p", "Paket kodu kurulumda çalışmaz. Yetenek çağrıldığında Python kodu hesabınızın izinleriyle çalışır. Yalnızca güvendiğiniz kaynaklardan kurun.", "st-warn"));
      if (current) pane.append(el("p", "Kurulu sürüm yedeklenecek." + (detail.disabled ? " Yetenek kapalı kalacak." : ""), "lab-muted"));
    }
    const risks = (Array.isArray(meta.risks) ? meta.risks : []).map(r => ({ delete: "silme", payment: "ödeme" })[r] || r);
    if (risks.length) pane.append(el("p", "Çalıştırırken onay gerekir · " + risks.join(", "), "st-warn"));
    if (detail.input) pane.append(el("p", "Klavye veya fare denetimi kullanabilir.", "st-warn"));
    pane.append(disclosure("Kaynak kodu · skill.py", detail.code, !!token),
      disclosure("Parametreler ve paket bilgileri · meta.json", JSON.stringify(meta, null, 2)),
      el("div", "Kodun SHA-256 özeti · " + detail.sha256, "st-meta"));
    if (token) {
      const verb = rollback ? "Geri yükle" : current ? "Güncelle" : "Kur";
      pane.append(button(verb + " · " + version, () => request("install", { token, name }), "primary"));
    } else if (!item.builtin) {
      if (history.length) {
        const restore = el("div", "", "lab-row");
        const select = el("select");
        select.setAttribute("aria-label", "Sürüm geçmişi");
        for (const h of history) select.add(new Option("v" + h.version + (h.revision.split("-")[2] ? " · " + h.revision.slice(-6) : ""), h.revision));
        restore.append(el("strong", "Sürüm geçmişi"), select,
          button("Geri yüklemeyi incele", () => request("rollback", { name, revision: select.value })));
        pane.append(restore);
      }
      const remove = el("details", "", "lab-card");
      remove.append(el("summary", "Yeteneği kaldır"), el("p", "Yetenek devreden çıkarılır. Klasörü .history altında saklanır."),
        button("Kaldırmayı onayla", () => request("remove", { name, version: item.version }), "st-error"));
      pane.append(remove);
    }
    back.focus();
    root.scrollIntoView({ block: "start" });
  }

  function listView() {
    find("[data-detail]").hidden = true;
    find("[data-detail]").replaceChildren();
    find("[data-browser]").hidden = find("[data-pick]").hidden = false;
    const previous = inspected;
    inspected = null;
    if (previous?.isConnected) previous.focus();
  }

  async function request(action, payload = {}) {
    if (busy) return;
    busy = true;
    if (action === "inspect") inspected = document.activeElement;
    const status = find("[role=status]");
    const disable = flag => root.querySelectorAll("button, input, select").forEach(n => { n.disabled = flag; });
    disable(true);
    status.className = "lab-muted";
    status.textContent = action === "pick" ? "ZIP dosyasını seçin…" : "İşleniyor…";
    try {
      const result = await api("store_action", action, payload);
      status.textContent = "";
      if (result?.cancelled) return;
      if (!result || result.ok === false) throw new Error(result?.message || result?.error || "Mağazaya erişilemedi.");
      if (result.preview) return showDetail(result.preview);
      if (result.detail) return showDetail(result.detail, result.history);
      if (result.items) {
        items = result.items.map(i => {
          const label = i.builtin && catalog.get(i.name);
          return { ...i, title: label?.title || i.name.replaceAll("_", " "),
            category: label?.category || (i.builtin ? "Diğer" : "Kişisel") };
        });
        items.sort((a, b) => a.title.localeCompare(b.title, "tr"));
        const select = find("[data-category]");
        const previous = select.value;
        const categories = [...new Set(items.map(i => i.category))].sort((a, b) => a.localeCompare(b, "tr"));
        select.replaceChildren(new Option("Tüm kategoriler", ""), ...categories.map(c => new Option(c, c)));
        select.value = categories.includes(previous) ? previous : "";
        if (action === "install") {
          select.value = find("[data-filter]").value = "";
          find("input").value = payload.name;
        }
        render();
        if (action !== "list") document.getElementById("skill-refresh")?.click();
      }
      listView();
      if (action === "enable" || action === "disable") {
        find('[data-name="' + payload.name + '"] [role=switch]')?.focus({ preventScroll: true });
      }
      if (result.message) note(result.message);
    } catch (error) {
      status.className = "st-error";
      status.textContent = error.message || "İşlem tamamlanamadı.";
      status.scrollIntoView({ block: "nearest" });
    } finally {
      busy = false;
      disable(false);
    }
  }

  pages.store = () => {
    if (!find("[data-browser]")) init();
    return request("list");
  };
})();
