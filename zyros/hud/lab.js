(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const modal = $("lab");
  const pages = Object.create(null);
  const links = [
    ["studio", "Çalışma alanı", "sparkle"],
    ["tasks", "Görevler", "pending"], ["automation", "İş akışları", "terminal"],
    ["knowledge", "Bilgi tabanı", "file"], ["awareness", "Ekran ve ses", "eye"],
    ["routing", "Model seçimi", "brain"], ["store", "Yetenek mağazası", "sparkle"],
    ["mobile", "Mobil kontrol", "desktop"], ["permissions", "İzinler ve sürüm", "shield"],
    ["diagnostics", "Tanılama", "eye"]
  ];
  const elem = (tag, text = "", cls = "") => {
    const el = document.createElement(tag);
    el.textContent = text;
    el.className = cls;
    return el;
  };
  let section, notice, timer;
  function note(message) {
    const status = $("lab-note");
    clearTimeout(notice);
    status.textContent = message;
    status.hidden = !message;
    notice = setTimeout(() => { status.hidden = true; }, 5000);
  }
  function error(e) { note(e?.message || String(e) || "İşlem tamamlanamadı."); }
  async function api(name, ...args) {
    const bridge = window.pywebview?.api;
    if (!bridge?.[name]) throw Error("Zyros henüz hazır değil.");
    return bridge[name](...args);
  }
  function button(text, click, cls = "") {
    const el = elem("button", text, cls);
    el.type = "button";
    el.onclick = async () => {
      el.disabled = true;
      try { await click(); } catch (e) { error(e); }
      finally { el.disabled = false; }
    };
    return el;
  }
  async function open(id = "studio") {
    if (!pages[id] || !$("approval").hidden || !$("setup-modal").hidden || !$("settings").hidden) return;
    clearTimeout(timer);
    note("");
    section = id;
    for (const [key] of links) {
      $("lab-" + key).hidden = key !== id;
      const link = $("go-" + key);
      if (key === id) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    }
    if (!modal.open) modal.showModal();
    $("go-" + id).focus();
    modal.querySelector(".lab-content").scrollTop = 0;
    try { await pages[id](); } catch (e) { error(e); }
  }
  function close() { if (modal.open) modal.close(); }
  window.ZyrosLab = {open, close, pages, api, note};
  for (const [id, label, icon] of links) {
    const link = button(label, () => open(id));
    link.id = "go-" + id;
    link.insertAdjacentHTML("afterbegin", '<svg class="ic" aria-hidden="true"><use href="#i-' + icon + '"/></svg>');
    modal.querySelector("nav").append(link);
  }
  $("lab-close").onclick = close;
  $("lab-open").onclick = () => open();
  modal.addEventListener("close", () => { section = null; clearTimeout(timer); });
  document.addEventListener("keydown", e => {
    if (e.ctrlKey && e.shiftKey && e.key.toLowerCase() === "j") {
      e.preventDefault();
      modal.open ? close() : open();
    }
  });

  const states = {
    queued: "Sırada", running: "Çalışıyor", paused: "Duraklatıldı", interrupted: "Yarım kaldı",
    cancelled: "İptal edildi", done: "Tamamlandı", failed: "Başarısız"
  };
  const secs = s => s.toLocaleString("tr-TR", {maximumFractionDigits: 1}) + " sn";
  const active = job => ["running", "queued"].includes(job.status);
  const retry = job => ["paused", "interrupted", "failed", "cancelled"].includes(job.status);
  let jobs = [], request = 0;
  async function act(job, op, event = null) {
    if (op === "undo" && !confirm("Bu değişiklik geri alınsın mı?\n" + event.detail)) return;
    if (op === "resume" && ["interrupted", "failed"].includes(job.status) &&
        !confirm("Son adım kısmen uygulanmış olabilir. Sonucu kontrol ettiniz mi?")) return;
    const result = await api("task_action", op, job.id, event?.id || 0);
    if (op === "undo") note(result);
    if (op === "pause" && job.status === "running") note(result ? "Adım bittiğinde görev duraklayacak." : "Görev durumu değişti.");
    await refreshTasks();
  }
  function taskCard(job, expanded) {
    const card = elem("article", "", "lab-card lab-task");
    card.dataset.job = job.id;
    const row = elem("div", "", "lab-row");
    const stateColor = {done:"success", failed:"error", running:"primary"}[job.status] || "lab-muted";
    row.append(elem("strong", job.title), elem("span", states[job.status], "task-state " + stateColor));
    const u = job.usage;
    const metrics = [new Date(job.created * 1000).toLocaleString("tr-TR", {dateStyle:"short", timeStyle:"short"}), secs(job.elapsed)];
    if (u.model) {
      metrics.push(u.model);
      if (u.input_tokens || u.output_tokens) metrics.push((u.estimated ? "≈ " : "") + u.input_tokens + " giriş / " + u.output_tokens + " çıkış tokeni");
      metrics.push(u.cost == null ? "Ücret belirsiz" : u.cost.toLocaleString("tr-TR", {style:"currency", currency:"USD", maximumFractionDigits:6}));
    }
    card.append(row, elem("div", metrics.join(" · "), "lab-muted"));
    if (job.steps.length) {
      const bar = elem("progress");
      bar.max = job.steps.length;
      bar.value = job.cursor;
      bar.setAttribute("aria-label", "Tamamlanan adımlar");
      const next = job.steps[job.cursor];
      card.append(bar, elem("div", job.cursor + "/" + job.steps.length + " adım" + (next ? " · " + next : "")));
    }
    if (job.result || job.events.length) {
      const log = elem("details");
      log.open = expanded ?? (job.status === "failed" || job.status === "interrupted");
      log.append(elem("summary", job.events.length ? "Sonuç ve işlemler (" + job.events.length + ")" : "Sonuç"));
      if (job.result) log.append(elem("div", job.result, "task-result"));
      for (const event of job.events) {
        const line = elem("div", "", "lab-row task-event");
        const prefix = event.step_no ? event.step_no + ". adım · " : "";
        const title = prefix + event.tool + " · " + secs(event.elapsed) + (event.detail ? " · " + event.detail : "");
        line.append(elem("span", title, event.ok ? "lab-muted" : "error"));
        if (event.undone) line.append(elem("span", "Geri alındı", "success"));
        else if (event.reversible && !active(job)) line.append(button("Geri al", () => act(job, "undo", event)));
        log.append(line);
      }
      card.append(log);
    }
    const actions = elem("div", "", "lab-row");
    if (job.steps.length && retry(job) && !job.retryable)
      card.append(elem("div", "Tekrarı önlemek için devam kapalı. Son işlemi kontrol edin.", "lab-muted"));
    if (active(job) && !job.pause && (job.steps.length || (job.status === "queued" && job.retryable)))
      actions.append(button("Duraklat", () => act(job, "pause")));
    if (retry(job) && job.retryable)
      actions.append(button(job.status === "failed" ? "Yeniden dene" : "Devam et", () => act(job, "resume"), "primary"));
    if (active(job) || job.status === "paused" || job.status === "interrupted")
      actions.append(button("İptal et", () => act(job, "cancel")));
    if (actions.childElementCount) card.append(actions);
    return card;
  }
  const foldTask = text => String(text ?? "").toLowerCase().replaceAll("ı", "i")
    .normalize("NFD").replace(/\p{M}/gu, "");
  function matchesTask(job, filter, terms) {
    const matches = filter === "all" || job.status === filter ||
      (filter === "issues" && ["failed", "interrupted"].includes(job.status)) ||
      (filter === "retry" && retry(job)) || (filter === "active" && active(job)) ||
      (filter === "undo" && job.events.some(e => e.reversible && !e.undone));
    if (!matches || !terms.length) return matches;
    const text = foldTask([job.title, job.result, ...job.steps,
      ...job.events.flatMap(e => [e.tool, e.detail])].join(" "));
    return terms.every(term => text.includes(term));
  }
  function renderTasks() {
    const list = $("task-list");
    const filter = $("task-filter").value;
    const terms = foldTask($("task-search").value).trim().split(/\s+/).filter(Boolean);
    const subset = jobs.filter(job => matchesTask(job, filter, terms));
    switch ($("task-sort").value) {
      case "newest": subset.sort((a, b) => b.created - a.created); break;
      case "oldest": subset.sort((a, b) => a.created - b.created); break;
      case "duration": subset.sort((a, b) => b.elapsed - a.elapsed || b.created - a.created); break;
    }
    const en = document.documentElement.lang === "en";
    $("task-count").textContent = subset.length + " / " + jobs.length +
      (en ? " tasks shown · " : " görev gösteriliyor · ") + jobs.filter(active).length + (en ? " active" : " etkin");
    const expanded = new Map([...list.children].map(el => [el.dataset.job, el.querySelector("details")?.open]));
    list.replaceChildren(...subset.map(job => taskCard(job, expanded.get(job.id))));
    if (!subset.length) list.append(elem("div", jobs.length
      ? (en ? "No tasks match your filters." : "Bu filtreye uyan görev yok.")
      : (en ? "Your commands and workflows will appear here." : "Sohbette verdiğiniz komutlar ve iş akışları burada görünür."), "lab-card lab-muted"));
  }
  async function refreshTasks() {
    clearTimeout(timer);
    const current = ++request;
    const updated = await api("task_action", "list");
    if (section !== "tasks" || current !== request) return;
    if (!updated || JSON.stringify(jobs) !== JSON.stringify(updated) || !$("task-list").childElementCount) {
      jobs = updated || [];
      renderTasks();
    }
    timer = setTimeout(() => refreshTasks().catch(error), jobs.some(active) ? 1200 : 4500);
  }
  pages.tasks = refreshTasks;
  function startupReport(data) {
    const en = document.documentElement.lang === "en";
    const names = en
      ? {initialization: "Initialization", tools: "Tools and memory", model: "Model",
         speech: "Speech synthesis", microphone: "Microphone", interface: "Interface"}
      : {initialization: "Başlangıç", tools: "Araçlar ve hafıza", model: "Model",
         speech: "Konuşma sentezi", microphone: "Mikrofon", interface: "Arayüz"};
    const format = new Intl.NumberFormat(en ? "en" : "tr", {maximumFractionDigits: 2});
    const duration = ms => ms < 1000 ? ms + " ms" : format.format(ms / 1000) + (en ? " s" : " sn");
    const card = elem("section", "", "lab-card startup-report");
    const title = elem("div", "", "lab-row");
    const status = data.status === "failed" ? (en ? "Startup failed" : "Başlatma hatası")
      : data.status === "running" ? (en ? "Starting…" : "Başlatılıyor…")
      : (en ? "Startup time" : "Açılış süresi");
    title.append(elem("h3", status), elem("strong", duration(data.total_ms)));
    card.append(title);
    const longest = data.stages.reduce((a, b) => b.ms > a.ms ? b : a);
    for (const step of data.stages) {
      const row = elem("div", "", "startup-step");
      const bar = elem("progress");
      bar.max = Math.max(data.total_ms, 1);
      bar.value = step.ms;
      bar.setAttribute("aria-hidden", "true");
      row.append(elem("span", names[step.stage]), bar, elem("span", duration(step.ms)));
      card.append(row);
    }
    if (data.status === "ready" && longest.ms > 0) {
      card.append(elem("strong", (en ? "Longest step: " : "En uzun adım: ") + names[longest.stage]));
    }
    card.append(elem("small", en
      ? "Time spent waiting at each step. Voice services can load alongside the model."
      : "Her adımda geçen süre gösterilir. Ses hizmetleri modelle aynı anda yüklenebilir.", "lab-muted"));
    return card;
  }

  function voiceReport(d, issues) {
    const en = document.documentElement.lang === "en";
    const labels = en
      ? {disabled: "Disabled", pending: "Loading", unavailable: "Unavailable", error: "Input error",
         paused: "Paused", waiting: "On standby", loaded: "Loaded", muted: "Muted"}
      : {disabled: "Kapalı", pending: "Yükleniyor", unavailable: "Kullanılamıyor", error: "Giriş hatası",
         paused: "Duraklatıldı", waiting: "Beklemede", loaded: "Yüklendi", muted: "Sessizde"};
    const state = key => Object.hasOwn(labels, key) ? labels[key] : "—";
    const mic = d.voice.microphone;
    const input = (en ? "Microphone: " : "Mikrofon: ") + state(mic);
    const output = (en ? "Speech synthesis: " : "Konuşma sentezi: ") + state(d.voice.speech);
    const card = elem("section", "", "lab-card voice-report");
    card.append(elem("h3", en ? "Voice services" : "Ses hizmetleri"), elem("div", input), elem("div", output));
    if (mic === "error") card.append(elem("p", en
      ? "Check the Windows input device and microphone permissions for desktop apps."
      : "Windows giriş aygıtını ve masaüstü uygulamalarının mikrofon izinlerini kontrol edin.", "error"));
    if (mic === "paused") card.append(elem("p", en
      ? "Resume the microphone on the home screen."
      : "Ana ekrandan mikrofonu yeniden etkinleştirin.", "lab-muted"));

    // Only include fixed labels and numeric measurements. Never serialize the bridge response.
    const lines = [
      "Zyros " + d.version + (d.packaged ? " (Windows)" : " (source)"),
      input, output, "RAM: " + d.ram_percent + "% · Zyros: " + d.memory_mb + " MB",
      (en ? "Free disk space: " : "Boş alan: ") + d.free_gb + " GB",
      (en ? "Failed or interrupted tasks: " : "Hatalı veya kesilen görev: ") + issues,
    ];
    if (d.startup?.status === "ready") {
      lines.push((en ? "Startup: " : "Açılış: ") + d.startup.total_ms + " ms");
    }
    const details = elem("details");
    const title = en ? "Support summary" : "Destek özeti";
    const preview = elem("textarea");
    preview.readOnly = true;
    preview.rows = lines.length + 1;
    preview.setAttribute("aria-label", title);
    preview.value = lines.join("\n");
    const feedback = elem("span", "", "lab-muted");
    feedback.setAttribute("role", "status");
    const copy = button(en ? "Copy summary" : "Özeti kopyala", async () => {
      try {
        await navigator.clipboard.writeText(preview.value);
        feedback.textContent = en ? "Copied." : "Kopyalandı.";
      } catch {
        preview.focus();
        preview.select();
        feedback.textContent = en ? "Press Ctrl+C to copy." : "Kopyalamak için Ctrl+C tuşlarına basın.";
      }
    });
    details.append(elem("summary", title), preview, copy, feedback);
    card.append(details);
    return card;
  }

  pages.diagnostics = async () => {
    const root = $("lab-diagnostics");
    const d = await api("diagnostics");
    const head = elem("div", "", "lab-row");
    head.append(elem("h3", "Zyros v" + d.version + (d.packaged ? " · Windows" : " · Kaynak")),
      button("Yenile", pages.diagnostics));
    const grid = elem("div", "", "health-grid");
    const issues = (d.tasks.failed || 0) + (d.tasks.interrupted || 0);
    for (const [label, value] of [["Zyros belleği", d.memory_mb + " MB"],
      ["Sistem belleği", "%" + d.ram_percent], ["Boş alan", d.free_gb + " GB"],
      ["Hatalı veya kesilen görev", issues]]) {
      const card = elem("div", "", "lab-card");
      card.append(elem("span", label, "lab-muted"), elem("strong", String(value)));
      grid.append(card);
    }
    root.replaceChildren(head, grid, elem("p", "Görev sayıları bu sohbetin son 100 kaydını kapsar.", "lab-muted"));
    if (d.voice) root.append(voiceReport(d, issues));
    if (d.startup?.stages?.length) root.append(startupReport(d.startup));
    if (issues) root.append(button(document.documentElement.lang === "en"
      ? "Review failed or interrupted tasks" : "Hatalı veya kesilen görevleri incele", () => {
      resetTaskFilters();
      $("task-filter").value = "issues";
      $("task-list").replaceChildren();
      return open("tasks");
    }, "primary"));
    if (d.ram_percent >= 85) root.append(button("Bellek kullanımını azaltmak için model ayarlarını aç", () => open("routing")));
    if (d.free_gb < 2) root.append(elem("p", "Güncellemeden önce diskte yer açın.", "error"));
    root.append(elem("h3", "Geri alma"), elem("div", d.rollback, "lab-card"),
      button("İzinler ve sürüm", () => open("permissions")));
  };
  $("task-sort").onchange = renderTasks;
  $("task-filter").onchange = renderTasks;
  $("task-search").oninput = renderTasks;
  function resetTaskFilters() {
    $("task-search").value = "";
    $("task-filter").value = "all";
    $("task-sort").value = "priority";
  }
  $("task-reset").onclick = () => {
    resetTaskFilters();
    renderTasks();
    $("task-search").focus();
  };
  modal.addEventListener("close", () => {
    resetTaskFilters();
    jobs = [];
    $("task-list").replaceChildren();
    $("task-count").textContent = "";
  });
  $("task-create").onclick = () => open("automation");

  let permissions;
  function rule(key, name, description, defaultMode) {
    const row = elem("div", "", "lab-rule lab-row");
    const title = elem("div");
    title.append(elem("strong", name), elem("p", description, "lab-muted"));
    const select = elem("select");
    select.setAttribute("aria-label", name);
    const modes = {default: defaultMode === "ask" ? "Varsayılan (sor)" : "Varsayılan", ask: "Her seferinde sor", deny: "Engelle", allow: "İzin ver"};
    for (const [value, label] of Object.entries(modes)) select.add(new Option(label, value));
    select.value = permissions.rules[key] || "default";
    select.onchange = async () => {
      select.disabled = true;
      try {
        permissions = await api("permission_set", key, select.value);
        if (key.startsWith("app:") && select.value === "default") row.remove();
        note("İzin kaydedildi.");
      } catch (e) { select.value = permissions.rules[key] || "default"; error(e); }
      finally { select.disabled = false; }
    };
    row.append(title, select);
    return row;
  }
  function renderPermissions() {
    if (!permissions) return;
    const query = $("permission-filter").value.trim().toLocaleLowerCase("tr");
    const apps = Object.keys(permissions.rules).filter(k => k.startsWith("app:"));
    $("app-list").replaceChildren(...apps.map(k => rule(k, k.slice(4), "Uygulama")));
    const tools = permissions.tools.filter(t => (t.name + " " + t.description).toLocaleLowerCase("tr").includes(query));
    $("permission-list").replaceChildren(...tools.map(t => rule(t.id, t.name, t.description, t.default)));
  }
  $("permission-filter").oninput = renderPermissions;
  $("app-permission").onsubmit = async e => {
    e.preventDefault();
    const input = e.target.querySelector("input");
    try {
      permissions = await api("permission_set", "app:" + input.value.trim(), e.target.querySelector("select").value);
      input.value = "";
      renderPermissions();
    } catch (err) { error(err); }
  };
  $("lab-rollback").onclick = async e => {
    if (!confirm("Zyros kapanacak ve önceki sürüm geri yüklenecek. Devam edilsin mi?")) return;
    const btn = e.currentTarget;
    btn.disabled = true;
    try {
      const result = await api("rollback_update");
      note(result.message);
      btn.disabled = result.ok;
    } catch (err) { btn.disabled = false; error(err); }
  };
  pages.permissions = async () => {
    const [view, info] = await Promise.all([api("permissions_view"), api("rollback_info")]);
    permissions = view;
    renderPermissions();
    $("rollback-info").textContent = info.message;
    $("lab-rollback").disabled = !info.available;
    $("lab-rollback").textContent = info.available ? "v" + info.version + " sürümüne dön" : "Geri dön";
  };
})();
