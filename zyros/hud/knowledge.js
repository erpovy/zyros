// Yerel bilgi tabanı. Dosya adları ve alıntılar yalnızca düz metin olarak gösterilir.
(() => {
  const { pages, api, note } = window.ZyrosLab;
  const root = document.getElementById("lab-knowledge");
  const find = (selector) => root.querySelector(selector);
  const el = (tag, text, cls = "") => {
    const node = document.createElement(tag);
    node.className = cls;
    node.textContent = text;
    return node;
  };
  let busy = false;

  function init() {
    root.innerHTML = `
      <style>
        #lab-knowledge .kb-grow { flex: 1 1 130px; min-width: 0 }
        #lab-knowledge .kb-path { overflow-wrap: anywhere; user-select: text; line-height: 1.45 }
        #lab-knowledge button svg { vertical-align: -3px; margin-right: 4px }
        #lab-knowledge summary { cursor: pointer; overflow-wrap: anywhere }
        #lab-knowledge summary strong { color: var(--primary); font-weight: 600 }
        #lab-knowledge .kb-hit { white-space: pre-wrap; overflow-wrap: anywhere; user-select: text; margin-top: 8px }
        #lab-knowledge mark { background: var(--primary); color: var(--on-primary); border-radius: 2px }
        #lab-knowledge .kb-alert { color: var(--secondary); overflow-wrap: anywhere }
        #lab-knowledge [role=status]:empty, #lab-knowledge .lab-list:empty { display: none }
      </style>
      <h3>Bilgi tabanı</h3>
      <p class="lab-muted">Seçtiğiniz klasörlerdeki belgeleri ve kodları bu bilgisayarda arayın.
        Sohbette bulut modeli kullanırsanız ilgili alıntılar ve kaynak yolları modele gönderilebilir.</p>
      <div class="lab-row">
        <button type="button" class="primary" data-add><svg class="ic-sm" aria-hidden="true"><use href="#i-plus"/></svg>Klasör ekle</button>
        <button type="button" data-refresh hidden><svg class="ic-sm" aria-hidden="true"><use href="#i-refresh"/></svg>Dizini yenile</button>
      </div>
      <div role="status" aria-live="polite"></div>
      <div class="lab-muted" data-count></div>
      <form class="lab-row" role="search" hidden>
        <input type="search" aria-label="Bilgi tabanında ara" class="kb-grow" maxlength="256"
          placeholder="Dosya adı veya anahtar sözcük" autocomplete="off" required>
        <button type="submit" class="primary"><svg class="ic-sm" aria-hidden="true"><use href="#i-search"/></svg>Ara</button>
      </form>
      <div class="lab-list" data-results></div>
      <details class="kb-alert" hidden><summary>Tarama uyarıları</summary><div></div></details>
      <div class="lab-list" data-folders></div>
      <p class="lab-muted" data-hint></p>
      <details class="lab-muted"><summary>Hangi dosyalar taranır?</summary>
        <p>Metin içeren PDF’ler, Office belgeleri, Markdown, metin ve desteklenen kod dosyaları taranır.
          Gizli dosyalar, bağlantılar ve yaygın parola veya anahtar dosyaları atlanır.
          Özel bilgiler içeren klasörleri eklemeyin.</p>
        <p>Klasör başına en fazla 3.000 dosya, dosya başına 12 MB ve 160 bölüm işlenir.
          PDF’lerde ilk 240 sayfa taranır.</p>
      </details>`;
    find("[data-add]").onclick = () => run("knowledge_add", "Klasör seçin. Ardından tarama başlayacak…");
    find("[data-refresh]").onclick = () => run("knowledge_reindex", "Değişen dosyalar taranıyor…");
    find("form").onsubmit = (event) => {
      event.preventDefault();
      const query = find("input").value.trim();
      if (query) run("knowledge_search", "Aranıyor…", query);
    };
    find("input").oninput = () => {
      find("[data-results]").replaceChildren();
      find("[role=status]").textContent = "";
    };
  }

  function render(state) {
    const folders = find("[data-folders]");
    folders.replaceChildren();
    find("[data-results]").replaceChildren();
    find("[data-refresh]").hidden = !state.folders.length;
    find("form").hidden = !state.files;
    find("[data-count]").textContent = state.folders.length
      ? `${state.folders.length} klasör · ${state.files} dosya · ${state.chunks} bölüm`
      : "Aramaya başlamak için bir belge veya proje klasörü ekleyin.";
    find("[data-hint]").textContent = state.folders.length
      ? "Dosyalar değiştiğinde dizini yenileyin. Klasörü kaldırmak yalnızca dizindeki kayıtları siler."
      : "";
    for (const folder of state.folders) {
      const line = el("div", "", "lab-row lab-card");
      const info = el("div", "", "kb-grow");
      info.append(el("div", folder.path, "kb-path"),
        el("div", `${folder.files} dosya · ${folder.chunks} bölüm`, "lab-muted"));
      const remove = el("button", "Kaldır");
      remove.setAttribute("aria-label", `${folder.path} klasörünü dizinden kaldır`);
      remove.onclick = () => run("knowledge_remove", "Dizinden kaldırılıyor…", folder.path);
      line.append(info, remove);
      folders.append(line);
    }
    const warnings = find(".kb-alert");
    warnings.hidden = !state.errors?.length;
    warnings.querySelector("div").replaceChildren(...(state.errors || []).map(msg => el("p", msg)));
  }

  function renderHits(hits, query) {
    const list = find("[data-results]");
    list.replaceChildren();
    const fold = text => text.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/ı/g, "i");
    const words = fold(query).match(/[\p{L}\p{N}]+/gu) || [];
    const pattern = words.length ? new RegExp(words.slice(0, 8).join("|"), "gu") : null;
    hits.forEach((hit, i) => {
      const entry = el("details", "", "lab-card");
      entry.open = i === 0;
      const label = el("summary", "");
      const position = hit.page ? `Sayfa ${hit.page}` : `Bölüm ${hit.chunk}`;
      label.append(el("strong", hit.name), el("span", " · " + position, "lab-muted"));
      const quote = el("div", "", "kb-hit");
      let offset = 0;
      const normalized = fold(hit.text);
      if (pattern && normalized.length === hit.text.length) {
        for (const match of normalized.matchAll(pattern)) {
          const end = match.index + match[0].length;
          quote.append(hit.text.slice(offset, match.index), el("mark", hit.text.slice(match.index, end)));
          offset = end;
        }
      }
      quote.append(hit.text.slice(offset));
      entry.append(label, el("div", hit.path, "lab-muted kb-path"), quote);
      list.append(entry);
    });
    return hits.length ? `${hits.length} sonuç gösteriliyor.` : "Sonuç bulunamadı. Daha kısa bir sözcük deneyin.";
  }

  async function run(name, progress, ...args) {
    if (busy) return;
    busy = true;
    const status = find("[role=status]");
    const disable = flag => root.querySelectorAll("button,input").forEach(node => { node.disabled = flag; });
    disable(true);
    status.className = "lab-muted";
    status.textContent = progress;
    try {
      const data = await api(name, ...args);
      status.textContent = "";
      if (!data || data.cancelled) return;
      if (data.ok === false) {
        status.className = "kb-alert";
        status.textContent = data.message || data.error || "İşlem tamamlanamadı.";
      } else if (name === "knowledge_search") {
        status.textContent = renderHits(data, args[0]);
      } else {
        render(data);
        if (data.message) note(data.message);
        if (data.indexed != null) {
          status.textContent = `${data.indexed} güncellendi · ${data.unchanged} değişmedi · ${data.removed} kaldırıldı · ${data.skipped} atlandı`;
        }
      }
    } catch {
      status.className = "kb-alert";
      status.textContent = "Bilgi tabanına erişilemedi. Lütfen tekrar deneyin.";
    } finally {
      busy = false;
      disable(false);
    }
  }

  pages.knowledge = () => {
    if (busy) return;
    if (!find("form")) init();
    return run("knowledge_status", "Kaynaklar yükleniyor…");
  };
})();
