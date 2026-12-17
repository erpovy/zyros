(() => {
  "use strict";
  const {pages, api, note, open, close} = window.ZyrosLab;
  const clock = document.getElementById("mini-clock");
  let countdown;
  clock.onclick = () => {
    if (countdown) {
      clearInterval(countdown);
      countdown = null;
      clock.textContent = "25:00";
      return;
    }
    const end = Date.now() + 1500000;
    clock.textContent = "▶ 25:00";
    countdown = setInterval(() => {
      const left = Math.ceil((end - Date.now()) / 1000);
      if (left <= 0) {
        clearInterval(countdown);
        countdown = null;
        clock.textContent = "Mola";
      } else {
        clock.textContent = [Math.floor(left / 60), left % 60].map(x => String(x).padStart(2,"0")).join(":");
      }
    }, 1000);
  };
  document.getElementById("mini-jobs").onclick = async () => {
    await api("set_compact_mode", false);
    await open("tasks");
  };
  const root = document.getElementById("lab-studio");
  const call = (op, data = {}) => api("studio_action", op, data);
  const $ = id => root.querySelector("#st-" + id);
  const el = (tag, text, cls = "") => {
    const item = document.createElement(tag);
    item.textContent = ["button","label","small","p","h4","div"].includes(tag) ? window.zyrosLabel(text) : text;
    item.className = cls;
    return item;
  };
  const btn = (label, action) => {
    const b = el("button", label);
    b.type = "button";
    b.onclick = async () => {
      b.disabled = true;
      try { await action(); } catch (e) { note(e.message || String(e)); }
      finally { b.disabled = false; }
    };
    return b;
  };
  const themes = {gold:"Gece • altın", sea:"Okyanus", plum:"Erik", pine:"Orman"};
  const storage = key => "zyros.studio." + key;
  function read(key) { try { return localStorage.getItem(storage(key)); } catch { return null; } }
  function save(key, value) { try { localStorage.setItem(storage(key), value); } catch { note("Görünüm kalıcı olarak kaydedilemedi."); } }
  function theme(id) { document.documentElement.dataset.palette = Object.hasOwn(themes, id) ? id : "gold"; }
  theme(read("theme"));
  root.innerHTML = `
    <div class="st-heading"><div><small>ZYROS / 03</small><h3>Çalışma alanı</h3></div><div id="st-controls" class="lab-row"></div></div>
    <div id="st-metrics"></div>
    <div id="st-advice" class="lab-row"></div>
    <div id="st-tabs" class="lab-row"></div>
    <div class="lab-card" id="st-panel"></div>
    <div id="st-reports" class="lab-list"></div>`;
  let timer, session, generation = 0;
  const panel = $("panel");
  const tabs = {
    project: "Proje", preferences: "Proje hafızası", plan: "Planla", files: "Dosyalar", web: "Web", connect: "Posta ve takvim", style: "Görünüm"
  };
  function input(label, type = "text", value = "") {
    const l = el("label", label);
    const f = el(type === "area" ? "textarea" : "input", "");
    if (type !== "area") f.type = type;
    else f.rows = 4;
    f.value = value;
    l.append(f);
    panel.append(l);
    return f;
  }
  function actions(...buttons) {
    const line = el("div", "", "lab-row");
    line.append(...buttons);
    panel.append(line);
  }
  function show(key) {
    save("tab", key);
    panel.replaceChildren();
    for (const b of $("tabs").children) b.setAttribute("aria-pressed", String(b.dataset.tab === key));
    if (key === "project") {
      const notes = input("Bu sohbete özel hedefler, kararlar ve sonraki adım", "area", session.notes);
      notes.maxLength = 2400;
      panel.append(el("div", "Notlar bu sohbette modele iletilir. Gizli anahtar veya parola yazmayın.", "lab-muted"));
      actions(btn("Notları kaydet", async () => {
        session = await call("project", {session: session.session, notes: notes.value});
        note("Proje notları kaydedildi.");
      }), btn("Ses ve ekran", () => open("awareness")), btn("İş akışları", () => open("automation")));
    } else if (key === "preferences") {
      const sid = session.session;
      panel.append(el("div", "Bu tercihler yalnız bu sohbette modele iletilir. Parola veya anahtar yazmayın.", "lab-muted"));
      const name = input("Tercih adı (ör. Dosya biçimi)");
      const value = input("Tercih (ör. Tabloları Excel olarak kaydet)");
      name.maxLength = 60;
      value.maxLength = 300;
      const list = el("div", "", "lab-list");
      let request = 0;
      async function refresh(operation, key, text) {
        const seq = ++request;
        const data = await call("preferences", {session:sid, operation, key, value:text});
        if (!list.isConnected || session.session !== sid || seq !== request) return;
        list.replaceChildren();
        if (operation === "save") name.value = value.value = "";
        for (const line of data.summary.split("\n").filter(Boolean)) {
          list.append(el("p", line, "lab-muted"));
        }
        if (!data.items.length) list.append(el("p", "Henüz proje tercihi yok.", "lab-muted"));
        for (const item of data.items) {
          const row = el("div", "", "lab-row");
          row.append(el("span", item.key + " • " + item.value),
            btn("Düzenle", () => { name.value = item.key; value.value = item.value; value.focus(); }),
            btn("Sil", () => refresh("remove", item.key)));
          list.append(row);
        }
      }
      actions(btn("Kaydet", () => refresh("save", name.value, value.value)),
              btn("Görev Merkezi", () => open("tasks")), btn("Otomasyonlar", () => open("automation")));
      panel.append(list);
      refresh("list").catch(e => note(e.message || String(e)));
    } else if (key === "plan") {
      const text = input("Hedefini yaz. Adımları satır, noktalı virgül veya “sonra” ile ayırabilirsin.", "area");
      const list = el("ol", "");
      actions(btn("Plan oluştur", async () => {
        panel.querySelector(".run-plan")?.remove();
        const steps = await call("split", {text: text.value});
        list.replaceChildren(...steps.map(s => el("li", s)));
        const run = btn("Planı asistana gönder", async () => {
          await api("send_text", window.zyrosLabel("Sırayla uygula. Başarısız adımda nedeni belirt ve güvenli alternatif öner.") + "\n" +
            steps.map((s,i) => (i+1) + ". " + s).join("\n"));
          close();
        });
        list.after(run);
        run.className = "primary run-plan";
        text.oninput = () => { list.replaceChildren(); run.remove(); };
      }));
      panel.append(list);
    } else if (key === "files") {
      const query = input("PDF ve belge araması (isteğe bağlı)");
      const preview = el("div", "");
      const pick = btn("Dosyaları seç", async () => {
        const selected = await api("studio_pick");
        if (!selected) return;
        const data = {token: selected.token, query: query.value};
        const plan = await call("plan", data);
        preview.replaceChildren(...plan.map(i => el("p", i.name + " · " + i.steps.join(" → "))));
        preview.append(btn("Arka planda çalıştır", async () => {
          await call("run", data);
          preview.replaceChildren();
          await reports();
        }));
        query.oninput = () => preview.replaceChildren();
      });
      panel.append(el("p", "En fazla 6 dosya seç. İki inceleme eş zamanlı çalışabilir. Görsel sınıflandırma yereldir.", "lab-muted"));
      actions(pick, btn("Word raporu", async () => {
        const items = (await call("list")).filter(x => !x.busy);
        if (!items.length) return note("Henüz tamamlanmış inceleme yok.");
        const content = items.map(i => i.name + "\n" + i.result).join("\n\n");
        if (content.length > 60000) return note("Rapor çok uzun. Daha az belge seçin.");
        if (await api("studio_export", "Belge incelemesi", content)) await open("tasks");
      }), btn("Bitenleri temizle", async () => { await call("clear"); await reports(); }));
      panel.append(preview);
    } else if (key === "web") {
      const q = input("Web aramaları · her satıra bir sorgu", "area");
      actions(btn("Web’de araştır", async () => {
        if (!confirm(window.zyrosLabel("Bu sorgular web aramasına gönderilecek. Devam edilsin mi?"))) return;
        await call("browser", {queries:q.value});
        await open("tasks");
      }));
    } else if (key === "connect") {
      const subject = input("Konu veya etkinlik adı");
      const body = input("Açıklama", "area");
      const to = input("Posta alıcısı", "email");
      const start = input("Etkinlik başlangıcı", "datetime-local");
      const end = input("Etkinlik bitişi", "datetime-local");
      panel.append(el("p", "Seçtiğin sağlayıcıya form bilgileri adres üzerinden aktarılır ve tarayıcı geçmişinde kalabilir. Gönderme ve kaydetme sana ait.", "lab-muted"));
      const launch = async (url, params) => {
        if (!subject.value.trim()) return note("Konu girin.");
        if (!await api("open_external", url + "?" + new URLSearchParams(params))) note("Bağlantı açılamadı.");
      };
      const calendar = google => {
        const a = new Date(start.value), b = new Date(end.value);
        if (!(a < b)) return note("Başlangıç ve bitiş saatini kontrol edin.");
        const iso = d => d.toISOString().split(".")[0] + "Z";
        const compact = d => iso(d).replace(/[-:]/g, "");
        return google ? launch("https://calendar.google.com/calendar/render", {action:"TEMPLATE",text:subject.value,
          details:body.value,dates:compact(a)+"/"+compact(b)}) :
          launch("https://outlook.live.com/calendar/0/deeplink/compose", {subject:subject.value,
            body:body.value,startdt:iso(a),enddt:iso(b)});
      };
      actions(btn("Gmail taslağı", () => launch("https://mail.google.com/mail/", {view:"cm",fs:1,to:to.value,su:subject.value,body:body.value})),
        btn("Outlook taslağı", () => launch("https://outlook.live.com/mail/0/deeplink/compose", {to:to.value,subject:subject.value,body:body.value})),
        btn("Google Takvim", () => calendar(true)), btn("Outlook Takvim", () => calendar(false)));
    } else {
      panel.append(el("h4", "Tema galerisi"));
      actions(...Object.entries(themes).map(([id,label]) => btn(label, () => { theme(id); save("theme",id); })));
      panel.append(el("h4","Ana ekran kartları"));
      for (const [key,label] of Object.entries(widgets)) {
        const check = input(label, "checkbox");
        check.checked = read(key) !== "off";
        check.onchange = () => { save(key, check.checked ? "on" : "off"); $("card-" + key).hidden = !check.checked; };
      }
    }
  }
  const widgets = {tasks:"İşlem sorunları",ram:"Bellek",tokens:"Aylık token",cost:"Aylık USD"};
  async function reports() {
    clearTimeout(timer);
    const n = ++generation;
    const items = await call("list");
    if (n !== generation || root.hidden || !document.getElementById("lab").open) return;
    const reports = $("reports");
    const expanded = [...reports.children].map(x=>x.open);
    reports.replaceChildren(...items.map((i,index) => {
      const card = el("details", "", "lab-card");
      card.open = expanded[index] || false;
      card.append(el("summary", i.name + (i.busy ? " · işleniyor" : " · tamamlandı")), el("pre",i.result));
      return card;
    }));
    if (items.some(i => i.busy)) timer = setTimeout(() => reports().catch(e=>note(e.message)), 1700);
  }
  for (const [key,label] of Object.entries(tabs)) {
    const b = btn(label, () => show(key));
    b.dataset.tab = key;
    $("tabs").append(b);
  }
  $("controls").append(btn("Tanılama", () => open("diagnostics")),btn("Görünüm", () => show("style")));
  pages.studio = async () => {
    panel.replaceChildren();
    $("reports").replaceChildren();
    const [project, d, usage] = await Promise.all([call("project"),api("diagnostics"),call("budget")]);
    session = project;
    const errors = (d.tasks.failed||0)+(d.tasks.interrupted||0);
    const values = {tasks: errors, ram:d.memory_mb+" MB", tokens:usage.tokens.toLocaleString("tr-TR"),
      cost:usage.usd.toFixed(4)+(usage.unknown ? " + ?" : "")};
    $("metrics").replaceChildren(...Object.entries(widgets).map(([key,label]) => {
      const b = btn("", () => open(key === "tasks" ? "tasks" : key === "ram" ? "diagnostics" : "routing"));
      b.id = "st-card-"+key;
      b.hidden = read(key) === "off";
      b.append(el("small", label),el("strong",String(values[key])));
      return b;
    }));
    $("advice").replaceChildren(errors ? btn(errors+" görevi incele",()=>open("tasks")) :
      d.ram_percent >= 85 ? btn("Bellek yüksek · Model ayarları",()=>open("routing")) :
      project.notes ? btn("Proje notlarından devam et",()=>show("project")) : btn("İlk proje notunu oluştur",()=>show("project")));
    if (usage.unknown) $("advice").append(btn("Eksik fiyatları tanımla",()=>open("routing")));
    show(Object.hasOwn(tabs, read("tab")) ? read("tab") : "project");
    await reports();
  };
})();
