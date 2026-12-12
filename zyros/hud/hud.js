// Zyros Komuta Merkezi: Python tarafı window.zyros.on(olay, veri) çağırır; eylemler pywebview.api'ye gider.
(() => {
  const $ = (id) => document.getElementById(id);
  const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const api = (name, ...args) => window.pywebview && window.pywebview.api && window.pywebview.api[name]?.(...args);

  const CONFIRM_SECONDS = 45;
  const HEADLINES = {
    booting: "Başlatılıyor",
    idle: "Beklemede",
    listening: "Dinliyorum",
    thinking: "Düşünüyorum",
    speaking: "Konuşuyor",
    confirm: "Onayın bekleniyor",
  };
  const MODE_DESC = {
    approval: "Kritik işlemlerde onay istenir",
    live: "Adımlar anlık olarak doğrudan uygulanır",
    plan: "Önce tüm plan sunulur, sonra başlar",
  };
  const TOOL_LABELS = {
    run_powershell: "PowerShell komutu",
    run_python: "Python kodu",
    open_app: "Uygulama aç",
    open_url: "Adres aç",
    web_search: "Web araması",
    fetch_page: "Sayfa oku",
    list_dir: "Klasörü listele",
    read_file: "Dosya oku",
    write_file: "Dosya yaz",
    move_path: "Taşı / yeniden adlandır",
    delete_path: "Geri dönüşüme gönder",
    screenshot: "Ekran görüntüsü",
    type_text: "Yazı yaz",
    press_keys: "Tuşa bas",
    mouse_click: "Tıkla",
    wait: "Bekle",
    scroll: "Kaydır",
    click_element: "Öğeye tıkla",
    type_into: "Alana yaz",
    set_volume: "Ses seviyesi",
    media_key: "Medya tuşu",
    list_windows: "Pencereleri listele",
    focus_window: "Pencereye geç",
    clipboard: "Pano",
    system_info: "Sistem bilgisi",
    get_datetime: "Tarih ve saat",
    lock_screen: "Ekranı kilitle",
    remember: "Hafızaya kaydet",
    forget: "Hafızadan sil",
    recall: "Hafızada ara",
    conversation_history: "Konuşma geçmişi",
    create_skill: "Yeni yetenek yaz",
    list_skills: "Yetenekleri listele",
    show_skill: "Yetenek kodunu göster",
    delete_skill: "Yeteneği kaldır",
    install_package: "Paket kur",
    look_at_screen: "Ekranı gör",
    list_screen_elements: "Arayüz öğelerini tara",
    read_screen_text: "Ekrandaki metni oku (OCR)",
    locate_on_screen: "Ekranda konum bul",
    skill_spotify_play: "Spotify'da çal",
    skill_youtube_play: "YouTube'da aç",
    skill_hatirlatici_kur: "Hatırlatıcı",
    skill_ekran_parlaklik: "Ekran & tema",
    skill_bluetooth_wifi: "Wi-Fi & Bluetooth",
    skill_indirilenler_duzenle: "Klasör düzenle",
    skill_pdf_oku_ozetle: "Belge / PDF oku",
    skill_hizli_dosya_bul: "Hızlı dosya ara",
    skill_hava_durumu: "Hava durumu",
    skill_doviz_altin: "Döviz & altın",
    skill_gunluk_not: "Günlük notlar",
    skill_sistem_saglik: "Sistem sağlığı",
    skill_pencere_duzeni: "Pencere düzenle",
    skill_git_ozet: "Git özeti",
  };
  const SLASH_COMMANDS = [
    { cmd: "/yeni", desc: "Konuşma geçmişini sıfırla", action: () => submitCommand("yeni konuşma") },
    { cmd: "/ekran", desc: "Ekranda ne açık, özetle", action: () => submitCommand("Ekranda ne açık, kısaca özetle") },
    { cmd: "/oku", desc: "Ekrandaki yazıları OCR ile oku", action: () => submitCommand("Ekrandaki yazıları oku ve kısaca özetle") },
    { cmd: "/sistem", desc: "CPU, RAM, disk ve pil durumu", action: () => submitCommand("Sistem durumunu kısaca özetle") },
    { cmd: "/hafıza", desc: "Kalıcı hafıza sekmesini aç", action: () => switchRightTab("memory") },
    { cmd: "/yetenekler", desc: "Öğrenilmiş yetenekler sekmesini aç", action: () => switchRightTab("skills") },
    { cmd: "/ayarlar", desc: "Beyin ve model ayarlarını aç", action: () => openSettings() },
  ];

  const SEARCH_TOOLS = new Set([
    "web_search", "fetch_page", "look_at_screen", "read_screen_text",
    "list_screen_elements", "locate_on_screen", "skill_hizli_dosya_bul",
    "skill_hava_durumu", "skill_doviz_altin",
  ]);
  const orb = window.SpeakingOrbEngine ? new window.SpeakingOrbEngine($("voice-core")) : null;
  orb?.mount();

  let state = "booting";
  let mode = "approval";
  let mic = 0;
  let voice = 0;
  let orbDoneTimer = null;
  let micPaused = false;
  let ttsMuted = false;
  let pinned = false;
  let voiceEnabled = true;
  let confirmTimer = null;
  let lastGpu = null;
  let currentTurnTools = [];
  let streamLi = null;
  let streamText = "";
  let memoryCache = [];
  let cmdHistory = [];
  let histIndex = -1;
  let slashIndex = 0;

  function syncOrbState(nextState, prevState) {
    if (!orb) return;
    clearTimeout(orbDoneTimer);
    if (nextState === "speaking") {
      orb.setState("speaking");
    } else if (nextState === "thinking" || nextState === "confirm") {
      orb.setState("thinking");
    } else if (nextState === "idle" && (prevState === "speaking" || prevState === "thinking")) {
      orb.setState("done");
      orbDoneTimer = setTimeout(() => {
        if (state === "idle" || state === "listening") orb.setState("listening");
      }, 1600);
    } else {
      orb.setState("listening");
    }
  }

  // --- DOM yardımcıları -----------------------------------------------------
  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };
  const icon = (id, cls = "ic") => {
    const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    s.setAttribute("class", cls);
    s.setAttribute("aria-hidden", "true");
    const u = document.createElementNS("http://www.w3.org/2000/svg", "use");
    u.setAttribute("href", "#" + id);
    s.append(u);
    return s;
  };
  const clock = () => new Date().toLocaleTimeString("tr-TR", { hour: "2-digit", minute: "2-digit" });
  const short = (v, n = 84) => {
    const s = typeof v === "string" ? v : JSON.stringify(v ?? "");
    return s.length > n ? s.slice(0, n) + "…" : s;
  };
  const gb = (v) => Number(v || 0).toFixed(1);
  const toolLabel = (name) => (name?.startsWith("skill_") ? "Yetenek: " + name.slice(6).replace(/_/g, " ") : TOOL_LABELS[name] || name || "Araç");

  function toast(text) {
    const t = el("div", "toast", text);
    $("toasts").append(t);
    setTimeout(() => t.remove(), 2500);
  }

  async function copyText(text) {
    try {
      if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(text);
      else {
        const ta = el("textarea");
        ta.value = text;
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.append(ta);
        ta.select();
        document.execCommand("copy");
        ta.remove();
      }
      toast("Panoya kopyalandı.");
    } catch {
      toast("Kopyalanamadı.");
    }
  }

  // --- Güvenli zengin metin işleyici (innerHTML yok) ------------------------
  function appendInline(parent, line) {
    const tokenRe = /(`[^`\n]+`|\*\*[^*\n]+\*\*)/g;
    let last = 0;
    let m;
    while ((m = tokenRe.exec(line)) !== null) {
      if (m.index > last) parent.append(document.createTextNode(line.slice(last, m.index)));
      const tok = m[0];
      if (tok.startsWith("`")) parent.append(el("code", "inline-code", tok.slice(1, -1)));
      else parent.append(el("strong", null, tok.slice(2, -2)));
      last = tokenRe.lastIndex;
    }
    if (last < line.length) parent.append(document.createTextNode(line.slice(last)));
  }

  function renderRichText(raw) {
    const box = el("div", "msg-body body-md");
    const text = String(raw || "");
    const fenceRe = /```([a-zA-Z0-9_-]*)\n?([\s\S]*?)```/g;
    let last = 0;
    let m;
    const addProse = (chunk) => {
      const trimmed = chunk.trim();
      if (!trimmed) return;
      for (const para of trimmed.split(/\n{2,}/)) {
        const p = el("p");
        const lines = para.split("\n");
        lines.forEach((ln, idx) => {
          appendInline(p, ln);
          if (idx < lines.length - 1) p.append(document.createElement("br"));
        });
        box.append(p);
      }
    };
    while ((m = fenceRe.exec(text)) !== null) {
      if (m.index > last) addProse(text.slice(last, m.index));
      const lang = (m[1] || "kod").trim();
      const code = (m[2] || "").replace(/\n$/, "");
      const block = el("div", "code-block");
      const head = el("div", "code-head");
      head.append(el("span", null, lang));
      const cp = el("button", "copy-btn");
      cp.type = "button";
      cp.append(icon("i-copy", "ic-sm"), el("span", null, "Kopyala"));
      cp.onclick = () => copyText(code);
      head.append(cp);
      const pre = el("pre");
      pre.textContent = code;
      block.append(head, pre);
      box.append(block);
      last = fenceRe.lastIndex;
    }
    if (last < text.length) addProse(text.slice(last));
    if (!box.childNodes.length) box.append(el("p", null, text));
    return box;
  }

  // --- Konuşma Dökümü -------------------------------------------------------
  function isNearBottom() {
    const w = $("feed-wrap");
    return w.scrollHeight - w.scrollTop - w.clientHeight < 64;
  }
  function scrollToBottom(force = false) {
    const w = $("feed-wrap");
    if (force || isNearBottom()) {
      w.scrollTo({ top: w.scrollHeight, behavior: reduceMotion || force ? "auto" : "smooth" });
      $("scroll-bottom").hidden = true;
    } else {
      $("scroll-bottom").hidden = false;
    }
  }
  $("feed-wrap").addEventListener("scroll", () => {
    if (isNearBottom()) $("scroll-bottom").hidden = true;
  });
  $("scroll-bottom").onclick = () => scrollToBottom(true);

  function buildMessage(kind, who, text, extra = {}) {
    const li = el("li", `msg ${kind}${extra.history ? " history" : ""}`);
    const head = el("div", "msg-head");
    head.append(el("span", "label-sm who", who), el("span", "mono-sm muted", extra.time || clock()));
    li.append(head, renderRichText(text));

    const actions = el("div", "msg-actions");
    if (extra.tools && extra.tools.length) {
      const tp = el("button", "tool-pill");
      tp.type = "button";
      tp.append(icon("i-terminal", "ic-sm"), el("span", null, `${extra.tools.length} araç`));
      tp.onclick = () => switchRightTab("steps");
      actions.append(tp);
    }
    const cp = el("button", "copy-btn");
    cp.type = "button";
    cp.append(icon("i-copy", "ic-sm"), el("span", null, "Kopyala"));
    cp.onclick = () => copyText(text);
    actions.append(cp);
    li.append(actions);
    return li;
  }

  function addMessage(kind, who, text, extra = {}) {
    const near = isNearBottom();
    $("log").append(buildMessage(kind, who, text, extra));
    while ($("log").children.length > 200) $("log").firstChild.remove();
    if (near) scrollToBottom(true);
    else $("scroll-bottom").hidden = false;
  }

  function addSys(text, cls = "") {
    const near = isNearBottom();
    $("log").append(el("li", "sys" + (cls ? " " + cls : ""), text));
    while ($("log").children.length > 200) $("log").firstChild.remove();
    if (near) scrollToBottom(true);
  }

  function renderHistory(messages) {
    if (!messages || !messages.length) return;
    $("log").querySelector(".history-drawer")?.remove();
    const wrap = el("li", "history-drawer");
    const details = document.createElement("details");
    const summary = el("summary", "sys", `Önceki konuşma geçmişi (${messages.length} mesaj)`);
    summary.style.cursor = "pointer";
    const list = el("ol", "feed");
    list.style.marginTop = "8px";
    for (const m of messages) {
      const kind = m.role === "user" ? "user" : "reply";
      const who = m.role === "user" ? "Sen" : "Zyros";
      list.append(buildMessage(kind, who, m.text, { history: true, time: (m.created || "").slice(11, 16) }));
    }
    details.append(summary, list);
    wrap.append(details);
    $("log").prepend(wrap);
  }

  // --- Çalışma Modu (Kritik Onay / Canlı Uygula / Önce Planla) --------------
  function renderMode(m) {
    mode = MODE_DESC[m] ? m : "approval";
    const map = { approval: $("mode-approval"), live: $("mode-live"), plan: $("mode-plan") };
    for (const [key, btn] of Object.entries(map)) {
      const active = key === mode;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", String(active));
      btn.tabIndex = active ? 0 : -1;
    }
    $("mode-summary").textContent = MODE_DESC[mode];
  }
  for (const id of ["mode-approval", "mode-live", "mode-plan"]) {
    $(id).onclick = () => {
      const next = $(id).dataset.mode;
      renderMode(next);
      api("set_mode", next);
    };
  }

  // --- Sağ Sütun Sekmeleri (Akış / Hafıza / Yetenekler) ---------------------
  function switchRightTab(name) {
    for (const t of [$("tab-steps"), $("tab-memory"), $("tab-skills")]) {
      const active = t.dataset.tab === name;
      t.classList.toggle("active", active);
      t.setAttribute("aria-selected", String(active));
    }
    for (const p of [$("pane-steps"), $("pane-memory"), $("pane-skills")]) {
      const active = p.id === "pane-" + name;
      p.classList.toggle("active", active);
      p.hidden = !active;
    }
    if (name === "memory") loadMemory();
    if (name === "skills") loadSkills();
  }
  $("tab-steps").onclick = () => switchRightTab("steps");
  $("tab-memory").onclick = () => switchRightTab("memory");
  $("tab-skills").onclick = () => switchRightTab("skills");

  // --- İşlem Akışı ----------------------------------------------------------
  function updateCounter() {
    const all = $("steps").querySelectorAll(".step");
    const finished = $("steps").querySelectorAll(".step.done, .step.failed").length;
    $("step-counter").textContent = `${finished}/${all.length}`;
  }
  function clearSteps() {
    $("steps").replaceChildren(el("li", "step-empty body-md muted", "Henüz işlem yok. Bir görev verdiğinde adımlar burada görünür."));
    updateCounter();
  }
  $("clear-steps").onclick = clearSteps;

  function addStep(name, args) {
    $("steps").querySelector(".step-empty")?.remove();
    currentTurnTools.push(name);
    $("thinking-text").textContent = `${toolLabel(name)}…`;

    const li = el("li", "step running");
    li.dataset.started = String(performance.now());
    const btn = el("button", "step-btn");
    btn.type = "button";
    const main = el("div", "step-main");
    const text = el("div", "step-text");
    text.append(el("span", "label-lg", toolLabel(name)), el("span", "mono-sm", short(args)));
    main.append(icon("i-pending"), text);
    btn.append(main, el("span", "step-state", "Çalışıyor"));

    const detail = el("div", "step-detail");
    detail.hidden = true;
    const argsPre = el("pre");
    argsPre.textContent = "Argümanlar:\n" + JSON.stringify(args ?? {}, null, 2);
    const resPre = el("pre");
    resPre.textContent = "Sonuç bekleniyor…";
    detail.append(argsPre, resPre);

    btn.onclick = () => { detail.hidden = !detail.hidden; };
    li.append(btn, detail);
    $("steps").append(li);
    updateCounter();
    li.scrollIntoView({ block: "nearest", behavior: reduceMotion ? "auto" : "smooth" });
  }

  function finishStep(result) {
    const li = [...$("steps").querySelectorAll(".step.running")].pop();
    if (!li) return;
    const r = String(result || "");
    const failed = r.startsWith("HATA") || r.includes("ONAYLAMADI") || r.startsWith("TEST BAŞARISIZ");
    const ms = Math.max(0, Math.round(performance.now() - Number(li.dataset.started || performance.now())));
    const dur = ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${ms}ms`;
    li.className = "step " + (failed ? "failed" : "done");
    li.querySelector(".step-main svg").replaceWith(icon(failed ? "i-error" : "i-check"));
    li.querySelector(".step-state").textContent = (r.includes("ONAYLAMADI") ? "Reddedildi" : failed ? "Hata" : "Tamam") + ` · ${dur}`;
    const pres = li.querySelectorAll(".step-detail pre");
    if (pres[1]) pres[1].textContent = "Sonuç:\n" + r;
    updateCounter();
  }

  // --- Hafıza & Yetenekler --------------------------------------------------
  function renderMemoryList(items) {
    memoryCache = items || [];
    $("mem-badge").textContent = String(memoryCache.length);
    const q = ($("mem-search").value || "").trim().toLowerCase();
    const filtered = q ? memoryCache.filter((m) => m.text.toLowerCase().includes(q)) : memoryCache;
    $("mem-list").replaceChildren();
    if (!filtered.length) {
      $("mem-list").append(el("li", "step-empty body-md muted", memoryCache.length ? "Eşleşen kayıt yok." : "Henüz kayıtlı bilgi yok."));
      return;
    }
    for (const item of filtered) {
      const li = el("li", "list-card");
      const row = el("div", "list-row");
      row.append(el("span", "list-text", item.text));
      const del = el("button", "icon-btn sm");
      del.type = "button";
      del.title = "Sil";
      del.append(icon("i-trash", "ic-sm"));
      del.onclick = async () => renderMemoryList((await api("memory_delete", item.id)) || []);
      row.append(del);
      li.append(row);
      $("mem-list").append(li);
    }
  }
  async function loadMemory() { renderMemoryList((await api("memory_list")) || []); }
  $("mem-search").addEventListener("input", () => renderMemoryList(memoryCache));
  $("mem-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const val = $("mem-input").value.trim();
    if (!val) return;
    $("mem-input").value = "";
    renderMemoryList((await api("memory_add", val)) || []);
    toast("Hafızaya eklendi.");
  });

  function renderSkillsList(items) {
    const list = items || [];
    $("skill-badge").textContent = String(list.length);
    $("skill-list").replaceChildren();
    if (!list.length) {
      $("skill-list").append(el("li", "step-empty body-md muted", "Henüz öğrenilmiş yetenek yok."));
      return;
    }
    for (const sk of list) {
      const li = el("li", "list-card");
      const row = el("div", "list-row");
      const info = el("div", "step-text");
      info.append(el("span", "label-lg", `${sk.tool} (v${sk.version || 1})`), el("span", "body-md muted", sk.description || ""));
      const btns = el("div", "row");
      const codeBtn = el("button", "text-btn", "Kod");
      codeBtn.type = "button";
      const delBtn = el("button", "icon-btn sm");
      delBtn.type = "button";
      delBtn.title = "Kaldır";
      delBtn.append(icon("i-trash", "ic-sm"));
      const codePre = el("pre", "skill-code");
      codePre.hidden = true;
      codeBtn.onclick = async () => {
        if (!codePre.hidden) { codePre.hidden = true; return; }
        codePre.textContent = (await api("skill_code", sk.tool)) || "Kod okunamadı.";
        codePre.hidden = false;
      };
      delBtn.onclick = async () => renderSkillsList((await api("skill_delete", sk.tool)) || []);
      btns.append(codeBtn, delBtn);
      row.append(info, btns);
      li.append(row, codePre);
      $("skill-list").append(li);
    }
  }
  async function loadSkills() { renderSkillsList((await api("skills_list")) || []); }
  $("skill-refresh").onclick = loadSkills;

  // --- Onay Kapısı ----------------------------------------------------------
  function showApproval(question) {
    switchRightTab("steps");
    $("approval-q").textContent = question;
    $("approval").hidden = false;
    let left = CONFIRM_SECONDS;
    $("approval-timer").textContent = left + " sn";
    $("approval-progress").style.width = "100%";
    clearInterval(confirmTimer);
    confirmTimer = setInterval(() => {
      left = Math.max(0, left - 1);
      $("approval-timer").textContent = left + " sn";
      $("approval-progress").style.width = `${(left / CONFIRM_SECONDS) * 100}%`;
    }, 1000);
    $("approval").scrollIntoView({ block: "nearest" });
    $("yes").focus();
  }
  function hideApproval() {
    clearInterval(confirmTimer);
    $("approval").hidden = true;
  }

  // --- Ses, Mikrofon ve Eylem Durumları -------------------------------------
  function renderMic() {
    const badge = $("mic-badge");
    const btn = $("mic-toggle");
    if (!voiceEnabled) {
      badge.textContent = "Ses kapalı • Yazılı mod";
      btn.disabled = true;
      btn.setAttribute("aria-pressed", "true");
      $("mic-label").textContent = "Ses kapalı";
      $("mic-icon").setAttribute("href", "#i-mic-off");
      return;
    }
    btn.disabled = false;
    badge.textContent = micPaused ? "Duraklatıldı • Mikrofon kapalı" : "Dinleniyor • Mikrofon açık";
    btn.setAttribute("aria-pressed", String(micPaused));
    $("mic-label").textContent = micPaused ? "Beklemede" : "Dinliyor";
    $("mic-icon").setAttribute("href", micPaused ? "#i-mic-off" : "#i-mic");
  }

  function renderTts() {
    const btn = $("tts-toggle");
    btn.setAttribute("aria-pressed", String(ttsMuted));
    btn.classList.toggle("active", !ttsMuted && voiceEnabled);
    $("tts-icon").setAttribute("href", ttsMuted || !voiceEnabled ? "#i-volume-off" : "#i-volume");
  }

  function renderActionBtn() {
    const speaking = state === "speaking";
    $("action-btn").classList.toggle("speaking", speaking);
    $("action-icon").setAttribute("href", speaking ? "#i-stop" : "#i-send");
    $("stop-icon").setAttribute("href", speaking ? "#i-stop" : "#i-pause");
  }

  // --- Telemetri ------------------------------------------------------------
  function setBar(id, ratio) {
    const bar = $(id);
    bar.style.width = Math.round(Math.min(Math.max(ratio, 0), 1) * 100) + "%";
    bar.classList.toggle("hot", ratio > 0.9);
  }
  function renderTelemetry(d) {
    if (d.gpu !== undefined) lastGpu = d.gpu;
    if (lastGpu) {
      $("vram-text").textContent = `${gb(lastGpu.used_gb)} / ${gb(lastGpu.total_gb)} GB`;
      setBar("vram-bar", lastGpu.used_gb / Math.max(lastGpu.total_gb, 0.1));
      $("gpu-temp").textContent = Math.round(lastGpu.temp) + "°C";
    } else if (d.gpu === null) {
      $("vram-text").textContent = "GPU yok";
      $("gpu-temp").textContent = "—";
    }
    $("ram-text").textContent = `${gb(d.ram_used_gb)} / ${gb(d.ram_total_gb)} GB`;
    setBar("ram-bar", d.ram_used_gb / Math.max(d.ram_total_gb, 0.1));
    $("cpu-text").textContent = `%${Math.round(d.cpu)}`;
    $("active-window").textContent = "Aktif: " + (d.window || "—");
    $("active-window").title = d.window || "";
  }

  // --- Python -> HUD Olayları ----------------------------------------------
  const handlers = {
    state: (d) => {
      const prev = state;
      state = d.state;
      document.body.dataset.state = d.state;
      const head = HEADLINES[d.state] || "";
      $("headline").textContent = head;
      if (d.text) {
        const clean = d.text.trim();
        $("subline").textContent = clean.toLowerCase() === head.trim().toLowerCase() ? "" : d.text;
      }
      if (d.state === "thinking" || d.state === "booting" || d.state === "confirm") {
        orb?.clearCaption();
      }
      syncOrbState(d.state, prev);
      $("thinking-bar").hidden = d.state !== "thinking";
      if (d.state === "thinking") $("thinking-text").textContent = d.text || "Düşünüyorum…";
      renderActionBtn();
    },
    brain: (d) => {
      const cloud = d.kind === "gemini" || d.kind === "claude";
      $("brain-badge").textContent = cloud ? "Bulut • Çevrim içi" : "Yerel • Çevrimdışı";
      $("brain-badge").className = "badge " + (cloud ? "badge-cloud" : "badge-success");
      $("brain-line").textContent = cloud ? `beyin: ${d.label}` : `beyin: ${d.label} • 0 Byte Bulut Aktarımı`;
      $("model-brain").textContent = d.label || "—";
    },
    setup: (d) => {
      voiceEnabled = !!d.voice;
      if (d.mode) renderMode(d.mode);
      if (!voiceEnabled) {
        for (const id of ["model-asr-state", "model-tts-state"]) {
          $(id).textContent = "Kapalı";
          $(id).className = "mono-sm muted";
        }
      }
      $("hotkey-text").textContent = voiceEnabled && d.hotkey ? "Kısayol: " + d.hotkey : "";
      $("tts-toggle").disabled = !voiceEnabled;
      renderMic();
      renderTts();
    },
    mode: (d) => { if (d.mode) renderMode(d.mode); },
    latency: (d) => {
      if (typeof d.ms !== "number") return;
      const txt = d.ms >= 1000 ? `${(d.ms / 1000).toFixed(1)} sn` : `${d.ms} ms`;
      $("model-latency").textContent = txt;
      $("latency-badge").textContent = `Son yanıt: ${txt}`;
      $("latency-badge").hidden = false;
    },
    history: (d) => renderHistory(d.messages || []),
    user: (d) => {
      clearSteps();
      currentTurnTools = [];
      streamLi = null;
      streamText = "";
      addMessage("user", "Sen", d.text);
      orb?.sayText(d.text, { who: "user" });
    },
    heard: (d) => {
      addSys("🎙 " + d.text, "heard");
      orb?.sayText(d.text, { who: "user" });
    },
    reply_delta: (d) => {
      const piece = d.text || "";
      if (!piece) return;
      streamText += piece;
      const near = isNearBottom();
      if (!streamLi || !streamLi.isConnected) {
        streamLi = el("li", "msg reply");
        const head = el("div", "msg-head");
        head.append(el("span", "label-sm who", "Zyros"), el("span", "mono-sm muted", clock()));
        const body = el("div", "msg-body body-md");
        body.append(el("p"));
        streamLi.append(head, body);
        $("log").append(streamLi);
        while ($("log").children.length > 200) $("log").firstChild.remove();
      }
      streamLi.querySelector("p").textContent = streamText;
      if (near) scrollToBottom(true);
    },
    reply_sentence: (d) => {
      if (!d.text) return;
      $("subline").textContent = d.text;
      orb?.sayText(d.text, { who: "ai" });
    },
    reply: (d) => {
      const near = isNearBottom();
      const finalLi = buildMessage("reply", "Zyros", d.text, { tools: currentTurnTools.slice() });
      currentTurnTools = [];
      if (streamLi && streamLi.isConnected) {
        streamLi.replaceWith(finalLi);
      } else {
        $("log").append(finalLi);
        while ($("log").children.length > 200) $("log").firstChild.remove();
      }
      streamLi = null;
      streamText = "";
      if (near) scrollToBottom(true);
      $("subline").textContent = d.text;
      if (!d.streamed) orb?.sayText(d.text, { who: "ai" });
    },
    log: (d) => addSys(d.text),
    tool: (d) => {
      streamLi = null;
      streamText = "";
      addStep(d.name, d.args);
      if (SEARCH_TOOLS.has(d.name)) orb?.setState("searching");
    },
    tool_result: (d) => {
      finishStep(d.result);
      if (state === "thinking") orb?.setState("thinking");
      if (d.name === "remember" || d.name === "forget") loadMemory();
      if (d.name === "create_skill" || d.name === "delete_skill") loadSkills();
    },
    mic: (d) => { mic = d.level || 0; },
    voice: (d) => { voice = d.level || 0; },
    mic_state: (d) => { micPaused = !!d.paused; renderMic(); },
    tts_state: (d) => { ttsMuted = !!d.muted; renderTts(); },
    tts_label: (d) => { if (d.label) $("model-tts-name").textContent = d.label; },
    confirm: (d) => showApproval(d.question),
    confirm_done: (d) => { hideApproval(); addSys(d.approved ? "Onaylandı." : "Onaylanmadı."); },
    telemetry: renderTelemetry,
    lock: (d) => { $("lock-chip").hidden = !d.locked; },
  };
  window.zyros = { on: (event, data) => (handlers[event] || (() => {}))(data || {}) };

  // --- Komut Gönderimi, Geçmiş & Slash Menüsü -------------------------------
  function autoResize() {
    const ta = $("text");
    ta.style.height = "auto";
    ta.style.height = Math.min(ta.scrollHeight, 130) + "px";
  }

  function submitCommand(raw) {
    const text = String(raw || "").trim();
    if (!text) return;
    if (text.startsWith("/")) {
      const hit = SLASH_COMMANDS.find((c) => c.cmd === text.toLowerCase());
      if (hit) { hit.action(); return; }
    }
    cmdHistory.unshift(text);
    if (cmdHistory.length > 50) cmdHistory.pop();
    histIndex = -1;
    api("send_text", text);
  }

  function renderSlashMenu(filter) {
    const q = (filter || "").toLowerCase();
    const matches = SLASH_COMMANDS.filter((c) => c.cmd.startsWith(q) || c.desc.toLowerCase().includes(q.slice(1)));
    if (!matches.length) { $("slash-menu").hidden = true; return; }
    slashIndex = Math.min(slashIndex, matches.length - 1);
    $("slash-menu").replaceChildren();
    matches.forEach((item, idx) => {
      const b = el("button", "slash-item" + (idx === slashIndex ? " active" : ""));
      b.type = "button";
      b.setAttribute("role", "option");
      b.append(el("span", "slash-cmd", item.cmd), el("span", "slash-desc", item.desc));
      b.onclick = () => {
        $("text").value = "";
        autoResize();
        $("slash-menu").hidden = true;
        item.action();
      };
      $("slash-menu").append(b);
    });
    $("slash-menu").hidden = false;
  }

  $("text").addEventListener("input", () => {
    autoResize();
    const val = $("text").value;
    if (val.startsWith("/") && !val.includes("\n")) {
      slashIndex = 0;
      renderSlashMenu(val.trim());
    } else {
      $("slash-menu").hidden = true;
    }
  });

  $("text").addEventListener("keydown", (e) => {
    if (!$("slash-menu").hidden) {
      const items = [...$("slash-menu").querySelectorAll(".slash-item")];
      if (e.key === "ArrowDown" && items.length) { e.preventDefault(); slashIndex = (slashIndex + 1) % items.length; renderSlashMenu($("text").value.trim()); return; }
      if (e.key === "ArrowUp" && items.length) { e.preventDefault(); slashIndex = (slashIndex - 1 + items.length) % items.length; renderSlashMenu($("text").value.trim()); return; }
      if (e.key === "Enter" && !e.shiftKey && items[slashIndex]) { e.preventDefault(); items[slashIndex].click(); return; }
      if (e.key === "Escape") { $("slash-menu").hidden = true; return; }
    }
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      $("prompt").requestSubmit();
      return;
    }
    if (e.key === "ArrowUp" && !$("text").value.includes("\n") && cmdHistory.length && $("text").selectionStart === 0) {
      e.preventDefault();
      histIndex = Math.min(cmdHistory.length - 1, histIndex + 1);
      $("text").value = cmdHistory[histIndex];
      autoResize();
    } else if (e.key === "ArrowDown" && histIndex >= 0) {
      e.preventDefault();
      histIndex -= 1;
      $("text").value = histIndex >= 0 ? cmdHistory[histIndex] : "";
      autoResize();
    }
  });

  $("prompt").addEventListener("submit", (e) => {
    e.preventDefault();
    if (state === "speaking" && !$("text").value.trim()) {
      api("stop_speaking");
      return;
    }
    const text = $("text").value;
    $("text").value = "";
    autoResize();
    $("slash-menu").hidden = true;
    submitCommand(text);
  });

  $("slash-btn").onclick = () => {
    if ($("slash-menu").hidden) {
      slashIndex = 0;
      renderSlashMenu("/");
      $("text").focus();
    } else {
      $("slash-menu").hidden = true;
    }
  };

  // --- Eylem Düğmeleri & Kısayollar -----------------------------------------
  $("hero-orb").onclick = () => { if (state === "speaking") api("stop_speaking"); else api("wake"); };
  $("stop").onclick = () => {
    if (state === "speaking") api("stop_speaking");
    else if (voiceEnabled) api("set_mic_paused", !micPaused);
  };
  $("yes").onclick = () => api("confirm", true);
  $("no").onclick = () => api("confirm", false);
  $("reset").onclick = () => {
    $("log").replaceChildren();
    clearSteps();
    orb?.clearCaption();
    api("send_text", "yeni konuşma");
  };
  $("mic-toggle").onclick = () => api("set_mic_paused", !micPaused);
  $("tts-toggle").onclick = () => api("set_tts_muted", !ttsMuted);
  $("pin-toggle").onclick = async () => {
    pinned = !!(await api("set_on_top", !pinned));
    $("pin-toggle").classList.toggle("active", pinned);
    $("pin-toggle").setAttribute("aria-pressed", String(pinned));
    toast(pinned ? "Pencere üstte sabitlendi." : "Sabitleme kaldırıldı.");
  };
  $("brain-badge").onclick = openSettings;
  $("brain-card-btn").onclick = openSettings;

  for (const b of document.querySelectorAll(".macro")) {
    b.onclick = () => {
      if (b.dataset.macro) submitCommand(b.dataset.macro);
      else if (b.dataset.prefill) {
        $("text").value = b.dataset.prefill;
        autoResize();
        $("text").focus();
        $("text").select();
      }
    };
  }

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (!$("approval").hidden) api("confirm", false);
      else if (!$("settings").hidden) closeSettings();
      else if (!$("slash-menu").hidden) $("slash-menu").hidden = true;
      return;
    }
    if (!e.ctrlKey || e.altKey) return;
    const k = e.key.toLowerCase();
    if (k === "k") { e.preventDefault(); $("text").focus(); }
    else if (k === "m" && voiceEnabled) { e.preventDefault(); $("mic-toggle").click(); }
    else if (k === "l") { e.preventDefault(); $("reset").click(); }
    else if (e.key === ",") { e.preventDefault(); openSettings(); }
  });

  // --- Beyin Ayarları Modalı ------------------------------------------------
  const selectedBrain = () => (document.querySelector('input[name="brain"]:checked') || {}).value;
  const syncFields = () => {
    $("gemini-fields").hidden = selectedBrain() !== "gemini";
    $("local-fields").hidden = selectedBrain() !== "local";
  };
  const modelName = (path) => path.split(/[\\/]/).pop().replace(/\.gguf$/i, "");
  function addModelOption(path, label) {
    const existing = [...$("local-model").options].find((o) => o.value.toLowerCase() === path.toLowerCase());
    if (existing) return existing;
    const opt = el("option", null, label || modelName(path));
    opt.value = path;
    $("local-model").append(opt);
    return opt;
  }
  function renderModels(info) {
    $("local-model").replaceChildren();
    for (const m of info.models || []) addModelOption(m.path, `${m.name} · ${m.size_gb} GB`);
    if (info.local_model) addModelOption(info.local_model).selected = true;
  }
  let lastTtsInfo = null;
  function updateTtsHint(tts) {
    const info = tts || lastTtsInfo || {};
    const eng = $("tts-engine").value;
    if (eng === "zonos3") {
      $("tts-hint").textContent = info.zonos_ready
        ? "ZONOS3-Mini hazır. Erişilemezse otomatik Piper yedeklemesi devreye girer."
        : "ZONOS3-Mini henüz kurulmamış görünüyor (scripts/setup_zonos3.ps1). Sunucu kapalıyken otomatik Piper kullanılır.";
    } else {
      $("tts-hint").textContent = "Piper yerel CPU'da anlık çalışır (~100 ms gecikme).";
    }
  }
  function renderTtsOptions(tts) {
    lastTtsInfo = tts || {};
    $("tts-engine").value = lastTtsInfo.engine === "zonos3" ? "zonos3" : "piper";
    $("tts-voice").replaceChildren();
    for (const v of lastTtsInfo.voices || []) {
      const opt = el("option", null, v.name);
      opt.value = v.path;
      if (lastTtsInfo.voice && v.path.toLowerCase() === lastTtsInfo.voice.toLowerCase()) opt.selected = true;
      $("tts-voice").append(opt);
    }
    if (!$("tts-voice").options.length && lastTtsInfo.voice) {
      const opt = el("option", null, lastTtsInfo.voice.split(/[\\/]/).pop());
      opt.value = lastTtsInfo.voice;
      opt.selected = true;
      $("tts-voice").append(opt);
    }
    updateTtsHint(lastTtsInfo);
  }
  const keyHint = (has) => {
    $("key-hint").textContent = has
      ? "Kayıtlı bir anahtar var. Değiştirmek istersen yenisini yaz, yoksa boş bırak."
      : "Henüz kayıtlı anahtar yok.";
  };
  function closeSettings() {
    $("settings").hidden = true;
    $("gemini-key").value = "";
    $("settings-open").focus();
  }
  async function openSettings() {
    const info = (await api("brain_info")) || { choice: "local", gemini_key: false };
    for (const r of document.querySelectorAll('input[name="brain"]')) r.checked = r.value === (info.choice || "local");
    $("claude-note").hidden = info.choice !== "claude";
    keyHint(info.gemini_key);
    renderModels(info);
    renderTtsOptions(info.tts);
    $("gemini-key").value = "";
    $("settings-status").textContent = "";
    syncFields();
    $("settings").hidden = false;
    (document.querySelector('input[name="brain"]:checked') || document.querySelector('input[name="brain"]'))?.focus();
  }
  $("settings-open").onclick = openSettings;
  $("pick-model").onclick = async () => {
    const path = await api("pick_model");
    if (path) addModelOption(path).selected = true;
  };
  $("settings-cancel").onclick = closeSettings;
  $("settings").addEventListener("click", (e) => { if (e.target === $("settings")) closeSettings(); });
  $("tts-engine").addEventListener("change", () => updateTtsHint());
  $("settings-form").addEventListener("change", syncFields);
  $("settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const choice = selectedBrain();
    const key = $("gemini-key").value.trim();
    const ttsRes = await api("set_tts", $("tts-engine").value, $("tts-voice").value || "");
    if (!choice) {
      $("settings-status").textContent = ttsRes || "Lütfen bir beyin seç.";
      return;
    }
    const model = choice === "local" ? $("local-model").value : "";
    $("settings-save").disabled = true;
    $("settings-status").textContent = choice === "local" ? "Ayarlar kaydediliyor (yerel model yüklenebilir)…" : "Kaydediliyor…";
    try {
      const brainRes = (await api("set_brain", choice, key, model)) || "Arayüz bağlantısı yok.";
      $("settings-status").textContent = ttsRes ? `${brainRes} · ${ttsRes}` : brainRes;
      $("gemini-key").value = "";
      const info = await api("brain_info");
      if (info) {
        keyHint(info.gemini_key);
        if (info.tts) renderTtsOptions(info.tts);
      }
    } catch {
      $("settings-status").textContent = "Kaydedilemedi.";
    } finally {
      $("settings-save").disabled = false;
    }
  });

  // --- Konuşma / Mikrofon Seviyesini Küreye Aktar ---------------------------
  function feedOrbLevels() {
    if (orb) {
      const micLevel = state === "listening" && !micPaused ? Math.max(0.12, Math.min(1, mic * 1.4)) : 0.1;
      orb.setLevel(micLevel);
      orb.setExternalEnv(state === "speaking" ? Math.min(1, voice * 1.6) : 0);
    }
    mic *= 0.9;
    voice *= 0.88;
    requestAnimationFrame(feedOrbLevels);
  }
  if (!reduceMotion) feedOrbLevels();
  renderMode(mode);
  renderMic();
  renderTts();
  renderActionBtn();
})();
