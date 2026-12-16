// Otomasyon düzenleyicisi. Kullanıcı verilerini yalnızca metin veya alan değeri olarak işle.
(() => {
  const { pages, api, note } = window.ZyrosLab;
  const root = document.getElementById("lab-automation");
  const triggers = {
    folder_create: "Yeni dosya eklendiğinde", folder_change: "Dosya eklendiğinde veya değiştiğinde",
    schedule: "Belirli bir saatte", app_start: "Uygulama açıldığında",
    system_threshold: "Sistem eşiği aşıldığında", manual: "Yalnızca elle"
  };
  const metrics = {
    cpu: "İşlemci ≥ %", ram: "Bellek ≥ %", battery_low: "Pil ≤ %",
    disk_high: "Disk doluluğu ≥ %", gpu_temp: "GPU ≥ °C"
  };
  const actions = {
    automation_notify: ["Bildirim göster", {message: ""}],
    skill_gunluk_brifing_rutin: ["Rutin çalıştır", {action: "run_routine", name: "odak"}],
    open_app: ["Uygulama aç", {name: ""}],
    skill_akilli_yedek: ["Klasör yedekle", {action: "backup", path: "", destination: ""}],
    automation_organize: ["Faturaları tarihe göre taşı", {}],
    automation_quiet: ["Bildirimleri sessize al", {minutes: 60}],
    set_volume: ["Ses düzeyini ayarla", {percent: 35}],
    skill_ekran_parlaklik: ["Parlaklığı ayarla", {brightness: 65}],
    skill_pomodoro_odak: ["Pomodoro başlat", {action: "start", minutes: 25}],
    wait: ["Bekle", {seconds: 2}]
  };
  const weekdays = ["Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz"];
  const step = (tool, values = {}) => ({tool, args: {...actions[tool][1], ...values}});
  const templates = {
    "Faturalar": {
      name: "PDF faturalarını tarihe göre ayır", trigger: {kind: "folder_create"},
      conditions: {ext: "pdf", contains: "fatura"}, steps: [step("automation_organize")]
    },
    "Gece yedeği": {
      name: "Her akşam yedekle", trigger: {kind: "schedule", time: "22:00"}, conditions: {},
      steps: [step("skill_akilli_yedek"), step("automation_notify", {message: "Yedekleme tamamlandı."})]
    },
    "Oyun": {
      name: "Oyun açılınca sessize al", trigger: {kind: "app_start"}, conditions: {},
      steps: [step("automation_quiet", {minutes: 120})]
    },
    "Odak": {
      name: "Hafta içi odaklan", trigger: {kind: "schedule", time: "09:00"},
      conditions: {days: [0, 1, 2, 3, 4]}, steps: [step("skill_gunluk_brifing_rutin")]
    }
  };
  let model, draft, busy = false;
  const node = (tag, text = "", cls = "") => {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    el.textContent = text;
    return el;
  };
  const row = (...children) => {
    const el = node("div", "", "lab-row");
    el.append(...children);
    return el;
  };
  const hint = text => node("p", text, "lab-muted");
  const btn = (label, handler, cls) => {
    const el = node("button", label, cls);
    el.type = "button";
    el.onclick = handler;
    return el;
  };
  const choice = (title, options, key, changed) => {
    const field = node("label", title, "au-field");
    const select = node("select");
    for (const [value, title] of Object.entries(options)) select.add(new Option(title, value));
    select.value = key;
    select.onchange = () => changed(select.value);
    field.append(select);
    return field;
  };
  function field(title, obj, key, placeholder = "", type = "text", min = 0, max = 100) {
    const label = node("label", title, "au-field");
    const input = node("input");
    input.type = type;
    input.autocomplete = "off";
    input.value = obj[key] ?? "";
    input.placeholder = placeholder;
    if (type === "number") {
      input.min = min;
      input.max = max;
    }
    input.oninput = () => {
      if (!input.value) delete obj[key];
      else obj[key] = type === "number" ? input.valueAsNumber : input.value;
    };
    label.append(input);
    return label;
  }
  function folder(title, obj, key) {
    const label = field(title, obj, key, "Klasör yolunu girin veya seçin");
    const pick = btn("Seç…", async () => {
      try {
        const path = await api("pick_folder");
        if (typeof path === "string" && path) label.querySelector("input").value = obj[key] = path;
      } catch { note("Klasör seçilemedi. Yolunu elle girebilirsiniz."); }
    });
    pick.setAttribute("aria-label", title + " seç");
    const group = row(label, pick);
    group.classList.add("au-folder");
    return group;
  }
  function summary({tool, args}) {
    const details = {
      automation_notify: args.message, automation_quiet: args.minutes ? args.minutes + " dk" : "Kapat",
      skill_gunluk_brifing_rutin: args.name, open_app: args.name, wait: args.seconds + " sn",
      skill_akilli_yedek: args.path + " → " + args.destination,
      skill_pomodoro_odak: args.minutes + " dk", set_volume: "%" + args.percent,
      skill_ekran_parlaklik: "%" + args.brightness
    }[tool];
    return actions[tool][0] + (details ? " · " + details : "");
  }
  const styles = node("style", [
    "#lab-automation .au-field { display:grid; gap:5px; min-width:0; font-size:12px }",
    "#lab-automation .lab-row > .au-field { flex:1 1 120px }",
    "#lab-automation [role=alert]:empty { display:none }",
    "#lab-automation .au-field :is(input, select) { width:100%; min-width:0; box-sizing:border-box }",
    "#lab-automation .au-folder { align-items:flex-end; width:100% }",
    "#lab-automation .au-stage { border-inline-start:2px solid var(--primary-container); padding:0 0 4px 12px; margin:4px 0 }",
    "#lab-automation .au-stage h4 { color:var(--primary); font-size:13px; margin:0 0 10px }",
    "#lab-automation .au-head { flex:1 1 120px; overflow-wrap:anywhere }",
    "#lab-automation .au-day { padding:5px 7px; min-width:0 }",
    "#lab-automation [aria-pressed=true] { color:var(--primary); border-color:var(--primary-container); background:var(--surface-high) }",
    "#lab-automation .au-bad { color:var(--error, #ffb4ab); overflow-wrap:anywhere }",
    "#lab-automation .au-step { padding:10px 0; border-top:1px solid var(--outline-variant) }",
    "#lab-automation .au-step:first-of-type { padding-top:0; border-top:0 }",
    "#lab-automation .au-step > * + *, #lab-automation .au-stage > * + * { margin-top:8px }",
    "#lab-automation .au-stage button { flex-shrink:0 }",
    "#lab-automation .lab-card { overflow-wrap:anywhere }",
    "#lab-automation .au-split { margin:16px 0 8px }",
    "#lab-automation .au-track { margin:7px 0; line-height:1.5 }"
  ].join("\n"));
  const feedback = node("div", "", "au-bad");
  feedback.setAttribute("role", "alert");
  function report(error) {
    feedback.textContent = error?.message || String(error || "İşlem tamamlanamadı.");
    feedback.scrollIntoView({block: "nearest"});
  }
  async function refresh() {
    const [status, count] = await Promise.all([api("automation_status"), api("watcher_undo_count")]);
    if (!status?.rules) throw new Error("Otomasyonlar yüklenemedi.");
    model = {...status, count};
    home();
  }
  async function submit(name, message, ...args) {
    if (busy) return;
    busy = true;
    root.inert = true;
    feedback.textContent = "";
    try {
      const result = await api(name, ...args);
      if (result?.ok === false || result === false) throw new Error(result?.error || result?.message || "İşlem tamamlanamadı.");
      note(message || result);
      await refresh();
    } catch (err) { report(err); }
    finally { root.inert = false; busy = false; }
  }
  function ruleCard(rule) {
    const card = node("article", "", "lab-card");
    const {id, enabled, trigger: t, conditions: c} = rule;
    const toggle = btn(enabled ? "Açık" : "Kapalı", () =>
      submit("automation_toggle", enabled ? "Otomasyon duraklatıldı." : "Otomasyon etkin.", id));
    toggle.setAttribute("aria-pressed", String(enabled));
    toggle.setAttribute("aria-label", rule.name + " otomasyonunu aç/kapat");
    const details = [triggers[t.kind], t.folder, t.app, t.time,
      t.metric && metrics[t.metric] + " " + t.threshold, c.ext, c.contains && "“" + c.contains + "”",
      c.days?.map(day => weekdays[day]).join(" "), c.start && c.start + "–" + c.end];
    card.append(row(node("strong", rule.name, "au-head"), toggle), hint(details.filter(Boolean).join(" · ")),
      node("div", rule.steps.map(summary).join(" → "), "au-track"));
    if (rule.error) card.append(node("p", rule.error, "au-bad"));
    else if (rule.last_triggered)
      card.append(hint("Son tetikleme · " + new Date(rule.last_triggered * 1000).toLocaleString("tr-TR")));
    const buttons = row();
    if (!rule.steps.some(s => s.tool === "automation_organize"))
      buttons.append(btn("Şimdi çalıştır", () => submit("automation_run", "Görev kuyruğuna eklendi.", id)));
    buttons.append(btn("Düzenle", () => edit(rule)), btn("Sil", () => {
      buttons.replaceChildren(node("span", "Bu otomasyon silinsin mi?"),
        btn("Vazgeç", home), btn("Evet, sil", () => submit("automation_delete", "Otomasyon silindi.", id), "au-bad"));
    }));
    card.append(buttons);
    return card;
  }
  function home() {
    if (draft) root.scrollIntoView({block: "start"});
    draft = null;
    feedback.textContent = "";
    const {rules, suggestions, learning, count, quiet_until} = model;
    const add = () => edit({name: "", trigger: {kind: "folder_create"}, conditions: {}, steps: [step("automation_notify")]});
    root.replaceChildren(styles, row(node("h3", "Otomasyonlar", "au-head"), btn("+ Yeni akış", add, "primary")),
      hint("Zyros açıkken seçtiğiniz olaylar izlenir. Adımları görev merkezinden takip edebilirsiniz."), feedback);
    if (quiet_until * 1000 > Date.now())
      root.append(hint("Zyros bildirimleri " + new Date(quiet_until * 1000).toLocaleString("tr-TR") + " tarihine kadar sessizde."));
    root.append(row(node("span", "Şablonlar", "lab-muted"),
      ...Object.entries(templates).map(([title, data]) => btn(title, () => edit(data)))));
    const list = node("div", "", "lab-list");
    list.append(...rules.map(ruleCard));
    root.append(node("h4", "Akışlarım · " + rules.length, "au-split"),
      rules.length ? list : hint("İlk akışınız için bir şablon seçin veya yeni akış oluşturun."));
    const learn = btn(learning ? "Öğrenmeyi kapat ve temizle" : "Öğrenmeyi aç", () =>
      submit("automation_learning", learning ? "Öğrenilen tekrarlar silindi." : "Rutin önerileri açıldı.", !learning));
    learn.setAttribute("aria-pressed", String(learning));
    root.append(row(node("h4", "Rutin önerileri", "au-head au-split"), learn),
      hint("İzin verirseniz sık kullandığınız belirli uygulama, ses, parlaklık, odak ve hazır rutin işlemleri yerel olarak sayılır. " +
        "Tuşlar ve yazdıklarınız kaydedilmez. Bir öneri ancak inceleyip kaydederseniz akışa dönüşür."));
    if (learning && !suggestions.length) root.append(hint("Üç kez tekrarlanan işlemler burada görünecek."));
    if (learning) for (const suggestion of suggestions) {
      const title = suggestion.steps.map(summary).join(" → ");
      root.append(row(node("span", title + " · " + suggestion.count + " kez", "au-head"),
        btn("İncele", () => edit({name: title.slice(0, 120), trigger: {kind: "manual"}, conditions: {}, steps: suggestion.steps}))));
    }
    root.append(node("h4", "Dosya taşımaları", "au-split"),
      count ? btn("Son taşımayı geri al (" + count + ")", () => submit("watcher_undo", "")) :
        hint("Gözcülerin ve akışların geri alınabilecek taşıması yok."));
  }
  function stage(title) {
    const part = node("div", "", "au-stage");
    part.append(node("h4", title));
    return part;
  }
  function eventStage() {
    const part = stage("1 · Ne zaman?");
    const t = draft.trigger;
    part.append(choice("Tetikleyici", triggers, t.kind, kind => {
      draft.trigger = {kind};
      if (kind === "schedule") draft.trigger.time = "09:00";
      if (kind === "system_threshold") Object.assign(draft.trigger, {metric: "cpu", threshold: 90});
      if (kind === "manual") draft.conditions = {};
      if (!kind.startsWith("folder_")) {
        delete draft.conditions.ext;
        delete draft.conditions.contains;
      }
      render();
    }));
    if (t.kind.startsWith("folder_"))
      part.append(folder("İzlenecek klasör", t, "folder"), hint("Yalnızca doğrudan bu klasördeki dosyalar izlenir."));
    if (t.kind === "app_start") part.append(field("İşlem adı", t, "app", "Ör. Code.exe"));
    if (t.kind === "schedule") part.append(field("Yerel saat", t, "time", "", "time"));
    if (t.kind === "system_threshold")
      part.append(row(choice("Ölçüm", metrics, t.metric, key => { t.metric = key; render(); }),
        field("Eşik", t, "threshold", "", "number", 0, t.metric === "gpu_temp" ? 150 : 100)),
        hint("Eşiğe ulaşınca bir kez çalışır. Değer normale döndüğünde yeniden hazır olur."));
    return part;
  }
  function conditionStage() {
    const part = stage("2 · Hangi koşullarda?");
    const c = draft.conditions;
    if (draft.trigger.kind === "manual") {
      part.append(hint("Elle çalıştırılan akışlar için koşul gerekmez."));
      return part;
    }
    if (draft.trigger.kind.startsWith("folder_")) {
      part.append(row(field("Uzantılar", c, "ext", "pdf, docx"), field("Dosya adında geçen metin", c, "contains", "fatura")),
        hint("Boş bırakırsanız tüm dosyalar eşleşir."));
    }
    const days = row();
    weekdays.forEach((label, day) => {
      const active = !c.days || c.days.includes(day);
      const toggle = btn(label, () => {
        const chosen = new Set(c.days || weekdays.map((_, i) => i));
        if (active) chosen.delete(day); else chosen.add(day);
        if (chosen.size === 7) delete c.days; else c.days = [...chosen];
        render();
        root.querySelectorAll(".au-day")[day].focus();
      }, "au-day");
      toggle.setAttribute("aria-pressed", String(active));
      days.append(toggle);
    });
    part.append(hint("Etkin günler"), days);
    if (draft.trigger.kind !== "schedule")
      part.append(row(field("Başlangıç (isteğe bağlı)", c, "start", "", "time"),
        field("Bitiş (isteğe bağlı)", c, "end", "", "time")));
    return part;
  }
  function actionCard(item, index) {
    const box = node("div", "", "au-step");
    const {steps} = draft;
    const {tool, args} = item;
    const options = Object.fromEntries(Object.entries(actions)
      .filter(([key]) => key !== "automation_organize" || draft.trigger.kind === "folder_create" || key === tool)
      .map(([key, [title]]) => [key, title]));
    box.append(choice("Adım " + (index + 1), options, tool, name => { steps[index] = step(name); render(); }));
    if (tool === "automation_notify") box.append(field("Bildirim metni", args, "message", "Yeni belge geldi."));
    if (tool === "open_app") box.append(field("Uygulama", args, "name", "Ör. Spotify"));
    if (tool === "skill_gunluk_brifing_rutin") {
      const names = new Set([...model.routines, args.name]);
      box.append(choice("Hazır veya özel rutin", Object.fromEntries([...names].map(n => [n, n])), args.name, n => args.name = n));
    }
    if (tool === "skill_akilli_yedek")
      box.append(folder("Kaynak klasör", args, "path"), folder("Yedeklerin kaydedileceği klasör", args, "destination"));
    if (tool === "automation_organize") box.append(draft.trigger.kind === "folder_create" ?
      hint("Eşleşen her yeni dosya aynı klasörde Faturalar/Yıl-Ay-Gün altına taşınır. Son taşımayı geri alabilirsiniz.") :
      node("p", "Bu adım için “Yeni dosya eklendiğinde” tetikleyicisini seçin.", "au-bad"));
    if (tool === "automation_quiet")
      box.append(field("Sessiz kalma süresi (dk)", args, "minutes", "", "number", 0, 1440),
        hint("Yalnızca Zyros bildirimlerini etkiler. Yeniden açmak için 0 girin."));
    if (tool === "set_volume") box.append(field("Ses (%)", args, "percent", "", "number"));
    if (tool === "skill_ekran_parlaklik") box.append(field("Parlaklık (%)", args, "brightness", "", "number"));
    if (tool === "skill_pomodoro_odak") box.append(field("Odak süresi (dk)", args, "minutes", "", "number", 1, 180));
    if (tool === "wait") box.append(field("Süre (sn)", args, "seconds", "", "number", 1, 15));
    if (steps.length > 1) {
      const move = to => { steps.splice(to, 0, steps.splice(index, 1)[0]); render(); };
      const controls = row();
      const grip = node("span", "⠿ Sürükle", "lab-muted");
      grip.draggable = true;
      grip.style.cursor = "grab";
      grip.ondragstart = e => e.dataTransfer.setData("application/x-zyros-step", String(index));
      box.ondragover = e => {
        if (!e.dataTransfer.types.includes("application/x-zyros-step")) return;
        e.preventDefault();
        box.style.outline = "2px solid var(--primary)";
      };
      box.ondragleave = () => box.style.outline = "";
      box.ondrop = e => {
        box.style.outline = "";
        const source = e.dataTransfer.getData("application/x-zyros-step");
        if (!/^\d+$/.test(source) || Number(source) >= steps.length) return;
        e.preventDefault();
        steps.splice(index, 0, steps.splice(Number(source), 1)[0]);
        render();
      };
      controls.append(grip);
      if (steps.length < 25 && tool !== "automation_organize") controls.append(btn("Çoğalt", () => {
        steps.splice(index + 1, 0, step(tool, args));
        render();
      }));
      if (index) controls.append(btn("↑ Yukarı", () => move(index - 1)));
      if (index + 1 < steps.length) controls.append(btn("↓ Aşağı", () => move(index + 1)));
      controls.append(btn("Kaldır", () => { steps.splice(index, 1); render(); }));
      box.append(controls);
    }
    return box;
  }
  function render() {
    const actions = stage("3 · Sırayla ne yapılsın?");
    actions.append(...draft.steps.map(actionCard));
    if (draft.steps.length < 25) actions.append(btn("+ Adım ekle", () => {
      draft.steps.push(step("automation_notify"));
      render();
      root.querySelector(".au-step:last-of-type select").focus();
    }));
    feedback.textContent = "";
    root.replaceChildren(styles, row(node("h3", draft.id ? "Akışı düzenle" : "Yeni akış", "au-head"), btn("Vazgeç", home)),
      field("Akış adı", draft, "name", "Ör. Belgeleri yedekle"), eventStage(), conditionStage(), actions, feedback,
      row(btn(draft.id ? "Değişiklikleri kaydet" : "Kaydet ve etkinleştir", () =>
        submit("automation_save", "Otomasyon kaydedildi.", draft), "primary"), btn("Vazgeç", home)));
  }
  function edit(data) {
    draft = JSON.parse(JSON.stringify(data));
    render();
    root.querySelector("input").focus();
  }
  pages.automation = async () => {
    if (busy || draft) return;
    root.replaceChildren(styles, hint("Otomasyonlar yükleniyor…"), feedback);
    try { await refresh(); } catch (err) { report(err); }
  };
})();

