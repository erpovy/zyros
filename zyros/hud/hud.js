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
    skill_excel_islem: "Excel", skill_word_belge: "Word", skill_eposta_asistan: "E-posta",
    skill_toplanti_asistan: "Toplantı", skill_github_proje: "GitHub", skill_kod_incele: "Kod inceleme",
    skill_tarayici_asistan: "Tarayıcı", skill_akilli_yedek: "Yedekleme", skill_medya_donustur: "Video",
    skill_ag_tanilama: "Ağ tanılama", skill_akilli_ev: "Akıllı ev", skill_kopya_dosya: "Yinelenen dosyalar",
    skill_ekran_ceviri: "Ekran çevirisi", skill_oyun_modu: "Oyun modu", skill_model_3d: "3D baskı",
    search_knowledge: "Belgelerde ara", run_workflow: "Görev planı", manage_automations: "İş akışları",
    load_tool: "Araç seçimi",
    replace_selection: "Seçimi değiştir",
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
    wait_for_element: "Ekran öğesini bekle",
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
    skill_guc_ve_zamanlayici: "Güç & kapatma",
    skill_uygulama_yonet: "Uygulama & port",
    skill_pomodoro_odak: "Pomodoro odak",
    skill_arsiv_islem: "ZIP arşiv",
    skill_ag_hiz_testi: "Ağ & hız testi",
    skill_pano_gecmisi: "Pano geçmişi",
    skill_cevirmen_sozluk: "Çevirmen & sözlük",
    skill_hesap_birim_donustur: "Hesap & birim",
    skill_gorsel_islem: "Görsel işleme",
    skill_ses_ve_cihaz: "Ses & cihazlar",
    skill_ekran_kayit_ocr: "Ekran yakala & OCR",
    skill_veri_donusturucu: "Veri dönüştürücü",
    skill_haber_rss_ozet: "Haber & RSS",
    skill_takvim_etkinlik: "Takvim & ajanda",
    skill_gunluk_brifing_rutin: "Brifing & rutin",
    skill_kod_proje_araci: "Kod & proje analizi",
    skill_qr_kod: "QR kod üret",
    manage_watchers: "Arka plan gözcüleri",
    manage_mcp: "MCP sunucuları",
    replace_selection: "Seçili metni değiştir",
  };
  const SLASH_COMMANDS = [
    { cmd: "/workspace", desc: "Open the workspace", action: () => window.ZyrosLab.open("studio") },
    { cmd: "/tasks", desc: "Open the task center", action: () => window.ZyrosLab.open("tasks") },
    { cmd: "/workflows", desc: "Build a workflow", action: () => window.ZyrosLab.open("automation") },
    { cmd: "/documents", desc: "Search the knowledge base", action: () => window.ZyrosLab.open("knowledge") },
    { cmd: "/merkez", desc: "Çalışma alanını aç", action: () => window.ZyrosLab.open("studio") },
    { cmd: "/görevler", desc: "Görev merkezini aç", action: () => window.ZyrosLab.open("tasks") },
    { cmd: "/belgeler", desc: "Bilgi tabanında ara", action: () => window.ZyrosLab.open("knowledge") },
    { cmd: "/mağaza", desc: "Yetenek mağazasını aç", action: () => window.ZyrosLab.open("store") },
    { cmd: "/akış", desc: "İş akışı oluştur", action: () => window.ZyrosLab.open("automation") },
    { cmd: "/yeni", desc: "Konuşma geçmişini sıfırla", action: () => submitCommand("yeni konuşma") },
    { cmd: "/ekran", desc: "Ekranda ne açık, özetle", action: () => submitCommand("Ekranda ne açık, kısaca özetle") },
    { cmd: "/oku", desc: "Ekrandaki yazıları OCR ile oku", action: () => submitCommand("Ekrandaki yazıları oku ve kısaca özetle") },
    { cmd: "/sistem", desc: "CPU, RAM, disk ve pil durumu", action: () => submitCommand("Sistem durumunu kısaca özetle") },
    { cmd: "/hafıza", desc: "Kalıcı hafıza sekmesini aç", action: () => switchRightTab("memory") },
    { cmd: "/yetenekler", desc: "Öğrenilmiş yetenekler sekmesini aç", action: () => switchRightTab("skills") },
    { cmd: "/otomasyon", desc: "Gözcüler ve MCP sekmesini aç", action: () => switchRightTab("auto") },
    { cmd: "/mini", desc: "Mini Kayan Asistan modunu aç/kapat", action: () => api("toggle_compact_mode") },
    { cmd: "/ayarlar", desc: "Beyin ve model ayarlarını aç", action: () => openSettings() },
  ];

  const SEARCH_TOOLS = new Set([
    "web_search", "fetch_page", "look_at_screen", "read_screen_text",
    "list_screen_elements", "wait_for_element", "locate_on_screen", "skill_hizli_dosya_bul",
    "skill_hava_durumu", "skill_doviz_altin", "skill_ag_hiz_testi",
    "skill_cevirmen_sozluk", "skill_haber_rss_ozet",
  ]);
  const flux = window.ProgressiveFluxLoader && $("boot-splash")
    ? new window.ProgressiveFluxLoader($("boot-splash"))
    : null;
  const orb = window.SpeakingOrbEngine ? new window.SpeakingOrbEngine($("voice-core")) : null;
  orb?.mount();
  const dune = window.DictationDuneEngine && $("dune-box")
    ? new window.DictationDuneEngine($("dune-box"), {
        onStop: () => api("set_mic_paused", true),
        onStart: () => api("wake"),
      })
    : null;

  let state = "booting";
  let mode = "approval";
  let mic = 0;
  let voice = 0;
  let orbDoneTimer = null;
  let orbToolTimer = null;
  let thinkingClockTimer = null;
  let thinkingStartedAt = 0;
  let micPaused = false;
  let mediaPaused = false;
  let ttsMuted = false;
  let pinned = false;
  let voiceEnabled = true;
  let confirmTimer = null;
  let lastGpu = null;
  let currentTurnTools = [];
  let streamLi = null;
  let streamText = "";
  let activeTrace = null;
  let memoryCache = [];
  let cmdHistory = [];
  let histIndex = -1;
  let slashIndex = 0;
  let pendingAttachments = [];
  let capturedSelection = null;

  function orbStateForTool(name) {
    if (!name) return "thinking";
    if (name === "look_at_screen" || name === "read_screen_text" || name === "list_screen_elements" || name === "wait_for_element" || name === "locate_on_screen" || name === "screenshot" || name === "skill_ekran_parlaklik" || name === "skill_ekran_kayit_ocr" || name === "skill_gorsel_islem") {
      return "vision";
    }
    if (name === "skill_spotify_play" || name === "skill_youtube_play" || name === "media_key" || name === "set_volume" || name === "skill_ses_ve_cihaz") {
      return "music";
    }
    if (name === "delete_path" || name === "lock_screen" || name === "skill_guc_ve_zamanlayici" || name === "delete_skill") {
      return "shield";
    }
    if (name === "skill_hatirlatici_kur" || name === "skill_pomodoro_odak" || name === "wait" || name === "get_datetime" || name === "skill_takvim_etkinlik") {
      return "timer";
    }
    if (name === "remember" || name === "forget" || name === "recall" || name === "conversation_history" || name === "skill_gunluk_not" || name === "skill_gunluk_brifing_rutin") {
      return "memory";
    }
    if (name === "read_file" || name === "write_file" || name === "move_path" || name === "list_dir" || name === "clipboard" || name === "skill_pdf_oku_ozetle" || name === "skill_indirilenler_duzenle" || name === "skill_arsiv_islem" || name === "skill_pano_gecmisi" || name === "skill_veri_donusturucu" || name === "skill_qr_kod") {
      return "files";
    }
    if (name === "run_powershell" || name === "run_python" || name === "create_skill" || name === "install_package" || name === "skill_git_ozet" || name === "skill_uygulama_yonet" || name === "skill_sistem_saglik" || name === "system_info" || name === "skill_pencere_duzeni" || name === "skill_kod_proje_araci" || name === "skill_hesap_birim_donustur" || name === "open_app" || name === "focus_window" || name === "type_text" || name === "type_into" || name === "press_keys" || name === "mouse_click" || name === "click_element" || name === "scroll") {
      return "coding";
    }
    if (SEARCH_TOOLS.has(name) || name === "open_url" || name === "skill_bluetooth_wifi") {
      return "searching";
    }
    return name.startsWith("skill_") ? "coding" : "thinking";
  }

  function syncOrbState(nextState, prevState) {
    if (!orb) return;
    clearTimeout(orbDoneTimer);
    clearTimeout(orbToolTimer);
    if (nextState === "speaking") {
      orb.setIdle?.(false);
      orb.setState("speaking");
    } else if (nextState === "confirm") {
      orb.setIdle?.(false);
      orb.setState("shield");
    } else if (nextState === "thinking") {
      orb.setIdle?.(false);
      orb.setState("thinking");
    } else if (nextState === "idle" && (prevState === "speaking" || prevState === "thinking" || prevState === "confirm")) {
      orb.setIdle?.(false);
      orb.setState("done");
      orbDoneTimer = setTimeout(() => {
        if (state === "idle" || state === "listening") {
          orb.setState("listening");
          orb.setIdle?.(state === "idle");
        }
      }, 2400);
    } else {
      orb.setState("listening");
      orb.setIdle?.(nextState === "idle");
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
  const clock = () => new Date().toLocaleTimeString(document.documentElement.lang, { hour: "2-digit", minute: "2-digit" });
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

  function buildWho(kind, who) {
    if (kind === "reply") {
      const wrap = el("span", "who-wrap");
      const av = document.createElement("img");
      av.src = "zyros-icon.svg";
      av.alt = "";
      av.className = "zyros-avatar";
      av.setAttribute("aria-hidden", "true");
      wrap.append(av, el("span", "label-sm who", who));
      return wrap;
    }
    return el("span", "label-sm who", who);
  }

  function buildMessage(kind, who, text, extra = {}) {
    const li = el("li", `msg ${kind}${extra.history ? " history" : ""}`);
    const head = el("div", "msg-head");
    head.append(buildWho(kind, who), el("span", "mono-sm muted", extra.time || clock()));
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
    $("mode-summary").textContent = window.zyrosLabel(MODE_DESC[mode]);
  }
  for (const id of ["mode-approval", "mode-live", "mode-plan"]) {
    $(id).onclick = () => {
      const next = $(id).dataset.mode;
      renderMode(next);
      api("set_mode", next);
    };
  }

  // --- Sağ Sütun Sekmeleri (Akış / Hafıza / Yetenekler / Otomasyon) ----------
  function switchRightTab(name) {
    for (const t of [$("tab-steps"), $("tab-memory"), $("tab-skills"), $("tab-auto")]) {
      if (!t) continue;
      const active = t.dataset.tab === name;
      t.classList.toggle("active", active);
      t.setAttribute("aria-selected", String(active));
    }
    for (const p of [$("pane-steps"), $("pane-memory"), $("pane-skills"), $("pane-auto")]) {
      if (!p) continue;
      const active = p.id === "pane-" + name;
      p.classList.toggle("active", active);
      p.hidden = !active;
    }
    if (name === "memory") loadMemory();
    if (name === "skills") loadSkills();
    if (name === "auto") loadAutomation();
  }
  $("tab-steps").onclick = () => switchRightTab("steps");
  $("tab-memory").onclick = () => switchRightTab("memory");
  $("tab-skills").onclick = () => switchRightTab("skills");
  if ($("tab-auto")) $("tab-auto").onclick = () => switchRightTab("auto");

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
    resPre.textContent = window.zyrosLabel("Sonuç bekleniyor…");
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

  // --- Satır İçi AI Düşünme & Araç Ağacı (@jahed stili) -----------------------
  function toolMeta(name, args) {
    const a = args && typeof args === "object" ? args : {};
    const pick = a.path || a.command || a.query || a.city || a.url || a.title || a.target || a.text || a.action || a.name || "";
    const chip = pick ? short(String(pick), 48) : (Object.keys(a).length ? short(a, 44) : "");
    if (name === "read_file" || name === "skill_pdf_oku_ozetle") return { verb: "Oku", chip, iconId: "i-file", kind: "read" };
    if (name === "write_file" || name === "move_path" || name === "delete_path") return { verb: "Düzenle", chip, iconId: "i-file", kind: "write" };
    if (name === "run_powershell" || name === "run_python" || name === "install_package") return { verb: "Çalıştır", chip, iconId: "i-terminal", kind: "cmd" };
    if (name === "web_search" || name === "fetch_page" || name === "list_dir" || name === "skill_hizli_dosya_bul" || name === "skill_hava_durumu" || name === "skill_doviz_altin" || name === "skill_cevirmen_sozluk" || name === "skill_haber_rss_ozet") {
      return { verb: "Ara", chip: chip || toolLabel(name), iconId: "i-search", kind: "search" };
    }
    if (name === "look_at_screen" || name === "read_screen_text" || name === "list_screen_elements" || name === "wait_for_element" || name === "locate_on_screen" || name === "skill_ekran_kayit_ocr") {
      return { verb: "Ekran", chip: chip || toolLabel(name), iconId: "i-eye", kind: "vision" };
    }
    if (name?.startsWith("skill_")) return { verb: toolLabel(name).replace(/^Yetenek:\s*/, ""), chip, iconId: "i-sparkle", kind: "other" };
    return { verb: toolLabel(name), chip, iconId: "i-terminal", kind: "other" };
  }

  function makeRailSvg(isFirst) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "trace-rail");
    svg.setAttribute("width", "28");
    svg.setAttribute("height", "32");
    svg.setAttribute("viewBox", "0 0 28 32");
    svg.setAttribute("aria-hidden", "true");
    const v = document.createElementNS("http://www.w3.org/2000/svg", "line");
    v.setAttribute("x1", "12.5");
    v.setAttribute("y1", isFirst ? "-8" : "0");
    v.setAttribute("x2", "12.5");
    v.setAttribute("y2", "10");
    v.setAttribute("stroke", "currentColor");
    v.setAttribute("stroke-width", "1");
    const curve = document.createElementNS("http://www.w3.org/2000/svg", "path");
    curve.setAttribute("d", "M12.5 10 Q12.5 16 18.5 16 H28");
    curve.setAttribute("fill", "none");
    curve.setAttribute("stroke", "currentColor");
    curve.setAttribute("stroke-width", "1");
    svg.append(v, curve);
    return svg;
  }

  function createTraceGroup() {
    const li = el("li", "trace-group");
    const head = el("button", "trace-head");
    head.type = "button";
    head.setAttribute("aria-expanded", "true");
    const chevWrap = el("span", "trace-chev-wrap");
    chevWrap.append(icon("i-chevron", "trace-chev"));
    const labelEl = el("span", "trace-label shimmer", "Düşünüyor…");
    head.append(chevWrap, labelEl);

    const acc = el("div", "trace-accordion");
    const inner = el("div", "trace-inner");
    acc.append(inner);
    li.append(head, acc);

    let collapsed = false;
    head.onclick = () => {
      collapsed = !collapsed;
      li.classList.toggle("collapsed", collapsed);
      head.setAttribute("aria-expanded", String(!collapsed));
    };

    const startedAt = performance.now();
    let mounted = false;
    let settled = false;
    let thoughtRow = null;
    let thoughtBody = null;
    let thoughtDurEl = null;
    let thoughtIcoEl = null;
    let thoughtTimer = null;
    let thoughtStartedAt = 0;
    let thoughtRaw = "";
    let rowCount = 0;
    const counts = { cmd: 0, read: 0, write: 0, search: 0, vision: 0, other: 0 };
    const toolRows = [];

    function ensureMounted() {
      if (mounted) return;
      mounted = true;
      const near = isNearBottom();
      $("log").append(li);
      while ($("log").children.length > 200) $("log").firstChild.remove();
      if (near) scrollToBottom(true);
    }

    function updateSummary(activeVerb) {
      const parts = [];
      if (counts.cmd) parts.push(`${counts.cmd} komut`);
      if (counts.read) parts.push(`${counts.read} okuma`);
      if (counts.write) parts.push(`${counts.write} düzenleme`);
      if (counts.search) parts.push(`${counts.search} arama`);
      if (counts.vision) parts.push(`${counts.vision} ekran`);
      if (counts.other) parts.push(`${counts.other} işlem`);
      if (!settled) {
        labelEl.classList.add("shimmer");
        labelEl.textContent = activeVerb || (parts.length ? parts.join(" · ") : "Düşünüyor…");
        return;
      }
      labelEl.classList.remove("shimmer");
      const totalS = ((performance.now() - startedAt) / 1000).toFixed(1);
      labelEl.textContent = (parts.length ? parts.join(" · ") : "Düşünüldü") + ` · ${totalS}s`;
    }

    function appendRow(delayMs) {
      ensureMounted();
      const row = el("div", "trace-row");
      row.style.animationDelay = `${Math.min(delayMs, 300)}ms`;
      row.append(makeRailSvg(rowCount === 0), el("span", "trace-rail-down"));
      rowCount += 1;
      inner.append(row);
      return row;
    }

    function finishThinking() {
      if (thoughtTimer) {
        clearInterval(thoughtTimer);
        thoughtTimer = null;
      }
      if (!thoughtRow || thoughtRow.dataset.done === "1") return;
      thoughtRow.dataset.done = "1";
      if (thoughtStartedAt && thoughtDurEl) {
        thoughtDurEl.textContent = `${((performance.now() - thoughtStartedAt) / 1000).toFixed(1)}s`;
      }
      thoughtIcoEl?.replaceChildren(icon("i-brain"));
      thoughtRow.classList.remove("open");
    }

    function appendThinking(delta) {
      if (!delta) return;
      ensureMounted();
      if (!thoughtRow) {
        thoughtStartedAt = performance.now();
        thoughtRow = appendRow(40);
        thoughtRow.classList.add("open");
        thoughtIcoEl = el("span", "trace-ico");
        thoughtIcoEl.append(el("span", "trace-spin"));

        const btn = el("button", "trace-row-btn");
        btn.type = "button";
        const verb = el("span", "trace-verb", "Düşünme süreci");
        thoughtDurEl = el("span", "trace-dur", "0.0s");
        btn.append(verb, thoughtDurEl, icon("i-chevron", "trace-row-chev"));
        btn.onclick = () => thoughtRow.classList.toggle("open");

        const sub = el("div", "trace-sub-accordion");
        const subIn = el("div", "trace-sub-inner");
        thoughtBody = el("div", "trace-thought-box");
        subIn.append(thoughtBody);
        sub.append(subIn);
        thoughtRow.append(thoughtIcoEl, btn, sub);

        thoughtTimer = setInterval(() => {
          if (thoughtDurEl && thoughtRow?.dataset.done !== "1") {
            thoughtDurEl.textContent = `${((performance.now() - thoughtStartedAt) / 1000).toFixed(1)}s`;
          }
        }, 100);
      }

      const near = isNearBottom();
      thoughtRaw += delta;
      const paras = thoughtRaw.trim().split(/\n+/).filter(Boolean).slice(-12);
      thoughtBody.replaceChildren();
      for (const ln of paras) {
        const p = el("p");
        appendInline(p, ln);
        thoughtBody.append(p);
      }
      thoughtBody.scrollTop = thoughtBody.scrollHeight;
      if (near) scrollToBottom(true);
    }

    function addTool(name, args) {
      finishThinking();
      ensureMounted();
      const meta = toolMeta(name, args);
      counts[meta.kind] = (counts[meta.kind] || 0) + 1;
      const row = appendRow(toolRows.length * 65 + 60);
      const ico = el("span", "trace-ico");
      ico.append(el("span", "trace-spin"));

      const btn = el("button", "trace-row-btn");
      btn.type = "button";
      const verb = el("span", "trace-verb", meta.verb);
      btn.append(verb);
      let chipEl = null;
      if (meta.chip) {
        chipEl = el("span", "trace-chip", meta.chip);
        btn.append(chipEl);
      }
      const durEl = el("span", "trace-dur");
      const pillEl = el("span", "trace-pill");
      pillEl.hidden = true;
      btn.append(durEl, pillEl, icon("i-chevron", "trace-row-chev"));
      btn.onclick = () => row.classList.toggle("open");

      const sub = el("div", "trace-sub-accordion");
      const subIn = el("div", "trace-sub-inner");
      const card = el("div", "trace-payload");
      const pHead = el("div", "trace-payload-head");
      pHead.append(el("span", "trace-payload-cmd", `${name}${meta.chip ? " · " + meta.chip : ""}`));
      const cp = el("button", "copy-btn");
      cp.type = "button";
      cp.append(icon("i-copy", "ic-sm"), el("span", null, "Kopyala"));
      const pre = el("pre", null, "Argümanlar:\n" + JSON.stringify(args ?? {}, null, 2) + "\n\nÇalıştırılıyor…");
      cp.onclick = () => copyText(pre.textContent || "");
      pHead.append(cp);
      card.append(pHead, pre);
      subIn.append(card);
      sub.append(subIn);

      row.append(ico, btn, sub);
      toolRows.push({ row, ico, durEl, pillEl, pre, meta, args, startedAt: performance.now(), done: false });
      updateSummary(`${meta.verb}${meta.chip ? ": " + short(meta.chip, 28) : ""}…`);
      if (isNearBottom()) scrollToBottom(true);
    }

    function finishTool(result) {
      const entry = toolRows.find((t) => !t.done);
      if (!entry) return;
      entry.done = true;
      const r = String(result || "");
      const failed = r.startsWith("HATA") || r.includes("ONAYLAMADI") || r.startsWith("TEST BAŞARISIZ");
      const ms = Math.max(0, Math.round(performance.now() - entry.startedAt));
      entry.durEl.textContent = ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${ms}ms`;
      entry.ico.replaceChildren(icon(failed ? "i-error" : entry.meta.iconId));
      entry.pillEl.hidden = false;
      entry.pillEl.className = "trace-pill " + (failed ? "err" : "ok");
      entry.pillEl.textContent = r.includes("ONAYLAMADI") ? "reddedildi" : failed ? "hata" : "tamam";
      entry.pre.textContent = "Argümanlar:\n" + JSON.stringify(entry.args ?? {}, null, 2) + "\n\nSonuç:\n" + r;
      updateSummary();
    }

    function settle(removeIfEmpty = false) {
      finishThinking();
      settled = true;
      if (removeIfEmpty && rowCount === 0) {
        if (li.isConnected) li.remove();
        return;
      }
      if (!mounted) return;
      updateSummary();
      collapsed = true;
      li.classList.add("collapsed");
      head.setAttribute("aria-expanded", "false");
    }

    function dispose() {
      if (thoughtTimer) {
        clearInterval(thoughtTimer);
        thoughtTimer = null;
      }
    }

    return {
      ensureMounted,
      appendThinking,
      finishThinking,
      addTool,
      finishTool,
      settle,
      dispose,
    };
  }

  // --- Hafıza, Yetenekler, Oturumlar, Otomasyon & MCP -----------------------
  function renderMemoryList(items) {
    memoryCache = items || [];
    $("mem-badge").textContent = String(memoryCache.length);
    const q = ($("mem-search").value || "").trim().toLowerCase();
    const cat = ($("mem-filter")?.value || "all").toLowerCase();
    const filtered = memoryCache.filter((m) => {
      const catOk = cat === "all" || (m.category || "genel").toLowerCase() === cat;
      const qOk = !q || m.text.toLowerCase().includes(q) || (m.category || "").toLowerCase().includes(q);
      return catOk && qOk;
    });
    $("mem-list").replaceChildren();
    if (!filtered.length) {
      $("mem-list").append(el("li", "step-empty body-md muted", memoryCache.length ? "Eşleşen kayıt yok." : "Henüz kayıtlı bilgi yok."));
      return;
    }
    for (const item of filtered) {
      const li = el("li", "list-card");
      const row = el("div", "list-row");
      const wrap = el("span", "list-text");
      if (item.category && item.category !== "genel") {
        wrap.append(el("span", "mem-badge", item.category));
      }
      wrap.append(document.createTextNode(item.text));
      row.append(wrap);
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
  $("mem-filter")?.addEventListener("change", () => renderMemoryList(memoryCache));
  $("mem-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const val = $("mem-input").value.trim();
    if (!val) return;
    const cat = $("mem-cat")?.value || "genel";
    $("mem-input").value = "";
    renderMemoryList((await api("memory_add", val, cat)) || []);
    toast("Hafızaya eklendi.");
  });

  function renderSessions(sessions, activeId) {
    const sel = $("session-select");
    if (!sel) return;
    sel.replaceChildren();
    for (const s of sessions || []) {
      const opt = el("option", null, `${s.title} (${s.count || 0})`);
      opt.value = String(s.id);
      if (activeId ? s.id === activeId : s.active) opt.selected = true;
      sel.append(opt);
    }
  }
  async function loadSessions() {
    const list = (await api("sessions_list")) || [];
    renderSessions(list);
  }
  $("session-select")?.addEventListener("change", async () => {
    const sid = Number($("session-select").value);
    if (!sid) return;
    const res = await api("session_switch", sid);
    if (res?.error) {
      toast(res.error);
      await loadSessions();
    }
  });
  $("session-new")?.addEventListener("click", async () => {
    const res = await api("session_new", "");
    if (res?.error) { toast(res.error); return; }
    if (!res?.id) return;
    toast("Yeni sohbet oturumu açıldı.");
  });
  $("session-del")?.addEventListener("click", async () => {
    const sid = Number($("session-select")?.value || 0);
    if (!sid) return;
    const res = await api("session_delete", sid);
    if (res?.error) { toast(res.error); return; }
    if (!res?.sessions) return;
    toast("Oturum silindi.");
  });
  $("session-search")?.addEventListener("keydown", async (e) => {
    if (e.key !== "Enter") return;
    e.preventDefault();
    const q = $("session-search").value.trim();
    $("log").querySelector(".session-search-results")?.remove();
    if (!q) return;
    const hits = (await api("messages_search", q)) || [];
    if (!hits.length) { toast("Eşleşen mesaj bulunamadı."); return; }
    const results = el("li", "session-search-results");
    const details = document.createElement("details");
    details.open = true;
    details.append(el("summary", "sys", `"${q}" için ${hits.length} sonuç`));
    const list = el("ol", "feed");
    for (const h of hits) {
      list.append(buildMessage(h.role === "user" ? "user" : "reply", `${h.title} · ${h.role === "user" ? "Sen" : "Zyros"}`, h.text, { history: true }));
    }
    details.append(list);
    results.append(details);
    $("log").prepend(results);
  });

  function renderWatchers(rules) {
    const ul = $("watcher-list");
    if (!ul) return;
    ul.replaceChildren();
    if (!rules || !rules.length) {
      ul.append(el("li", "step-empty body-md muted", "Aktif gözcü kuralı yok."));
      return;
    }
    for (const r of rules) {
      const li = el("li", "list-card");
      const row = el("div", "list-row");
      let desc = r.kind;
      if (r.kind === "system_threshold") desc = `${r.metric} >= ${r.threshold}`;
      else if (r.kind === "price_alert") desc = `${r.symbol} ${r.direction === "below" ? "<=" : ">="} ${r.target}`;
      else if (r.kind === "folder_watch") desc = `Klasör: ${r.folder}`;
      else if (r.kind === "morning_briefing") desc = "Günlük Sabah Brifingi";
      const info = el("div", "step-text");
      info.append(el("span", "label-lg", `${r.enabled ? "●" : "○"} ${desc}`), el("span", "mono-sm muted", `#${r.id} · ${r.kind}`));
      const btns = el("div", "row");
      const tog = el("button", "text-btn", r.enabled ? "Duraklat" : "Aç");
      tog.type = "button";
      tog.onclick = async () => renderWatchers(await api("watcher_toggle", r.id));
      const del = el("button", "icon-btn sm");
      del.type = "button";
      del.append(icon("i-trash", "ic-sm"));
      del.onclick = async () => renderWatchers(await api("watcher_delete", r.id));
      btns.append(tog, del);
      row.append(info, btns);
      li.append(row);
      ul.append(li);
    }
  }
  function renderMcpList(servers) {
    const ul = $("mcp-list");
    if (!ul) return;
    ul.replaceChildren();
    if (!servers || !servers.length) {
      ul.append(el("li", "step-empty body-md muted", "Kayıtlı MCP sunucusu yok."));
      return;
    }
    for (const s of servers) {
      const li = el("li", "list-card");
      const row = el("div", "list-row");
      const info = el("div", "step-text");
      const stTxt = s.connected ? `Bağlı · ${s.tools} araç` : (s.error ? `Hata: ${short(s.error, 40)}` : "Kapalı");
      info.append(el("span", "label-lg", `${s.name} (${s.transport})`), el("span", "mono-sm muted", `${stTxt} · ${short(s.target, 36)}`));
      const btns = el("div", "row");
      const tog = el("button", "text-btn", s.enabled ? "Kapat" : "Aç");
      tog.type = "button";
      tog.onclick = async () => renderMcpList(await api("mcp_toggle", s.name));
      const del = el("button", "icon-btn sm");
      del.type = "button";
      del.append(icon("i-trash", "ic-sm"));
      del.onclick = async () => renderMcpList(await api("mcp_delete", s.name));
      btns.append(tog, del);
      row.append(info, btns);
      li.append(row);
      ul.append(li);
    }
  }
  async function loadAutomation() {
    const [w, m] = await Promise.all([api("watchers_list"), api("mcp_list")]);
    renderWatchers(w || []);
    renderMcpList(m || []);
  }
  $("watcher-refresh")?.addEventListener("click", loadAutomation);
  $("watcher-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const kind = $("watcher-kind").value;
    const param = $("watcher-param").value.trim();
    const targetRaw = $("watcher-target").value.trim();
    const payload = { kind };
    if (kind === "system_threshold") {
      payload.metric = param || "cpu";
      payload.threshold = Number(targetRaw || 90);
    } else if (kind === "price_alert") {
      payload.symbol = param || "USD";
      payload.target = Number(targetRaw || 40);
      payload.direction = "above";
    } else if (kind === "folder_watch") {
      payload.folder = param;
      payload.auto_sort = false;
    }
    try {
      renderWatchers((await api("watcher_add", payload)) || []);
      $("watcher-param").value = "";
      $("watcher-target").value = "";
      toast("Gözcü eklendi.");
    } catch { toast("Gözcü eklenemedi."); }
  });
  $("mcp-reload")?.addEventListener("click", async () => {
    renderMcpList((await api("mcp_reload")) || []);
    toast("MCP sunucuları yenilendi.");
  });
  $("mcp-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const name = $("mcp-name").value.trim();
    const transport = $("mcp-transport").value;
    const target = $("mcp-target").value.trim();
    if (!name || !target) return;
    const payload = { name, transport };
    if (transport === "http") payload.url = target;
    else {
      const parts = target.split(/\s+/);
      payload.command = parts[0];
      payload.args = parts.slice(1);
    }
    const res = await api("mcp_add", payload);
    renderMcpList(res?.servers || []);
    $("mcp-name").value = "";
    $("mcp-target").value = "";
    toast(res?.status?.connected ? `MCP bağlandı (${res.status.tools} araç).` : "MCP kaydedildi.");
  });

  function renderSkillsList(items, disabledItems = []) {
    const list = items || [];
    const disabled = disabledItems || [];
    $("skill-badge").textContent = String(list.length);
    $("skill-list").replaceChildren();
    if (!list.length && !disabled.length) {
      $("skill-list").append(el("li", "step-empty body-md muted", "Henüz öğrenilmiş yetenek yok."));
      return;
    }
    for (const sk of list) {
      const li = el("li", "list-card");
      const row = el("div", "list-row");
      const info = el("div", "step-text");
      const tag = sk.builtin ? "Yerleşik" : "Öğrenilmiş";
      info.append(el("span", "label-lg", `${sk.tool} (v${sk.version || 1}) · ${tag}`), el("span", "body-md muted", sk.description || ""));
      const btns = el("div", "row");
      const codeBtn = el("button", "text-btn", "Kod");
      codeBtn.type = "button";
      const delBtn = el("button", "icon-btn sm");
      delBtn.type = "button";
      delBtn.title = sk.builtin ? "Devre dışı bırak" : "Kaldır";
      delBtn.append(icon("i-trash", "ic-sm"));
      const codePre = el("pre", "skill-code");
      codePre.hidden = true;
      codeBtn.onclick = async () => {
        if (!codePre.hidden) { codePre.hidden = true; return; }
        codePre.textContent = (await api("skill_code", sk.tool)) || "Kod okunamadı.";
        codePre.hidden = false;
      };
      delBtn.onclick = async () => {
        await api("skill_delete", sk.tool);
        await loadSkills();
      };
      btns.append(codeBtn, delBtn);
      row.append(info, btns);
      li.append(row, codePre);
      $("skill-list").append(li);
    }
    if (disabled.length) {
      $("skill-list").append(el("li", "skill-section-head label-sm muted", `Devre Dışı Yerleşikler (${disabled.length})`));
      for (const sk of disabled) {
        const li = el("li", "list-card disabled-skill");
        const row = el("div", "list-row");
        const info = el("div", "step-text");
        info.append(el("span", "label-lg", sk.tool), el("span", "body-md muted", sk.description || ""));
        const enableBtn = el("button", "text-btn", "Geri Aç");
        enableBtn.type = "button";
        enableBtn.onclick = async () => {
          await api("skill_enable", sk.tool);
          await loadSkills();
          toast(`${sk.tool} yeniden etkinleştirildi.`);
        };
        row.append(info, enableBtn);
        li.append(row);
        $("skill-list").append(li);
      }
    }
  }
  async function loadSkills() {
    const [active, disabled] = await Promise.all([api("skills_list"), api("skills_disabled")]);
    renderSkillsList(active || [], disabled || []);
  }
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
    $(document.body.classList.contains("voice-mode") ? "no" : "yes").focus();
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
      badge.textContent = window.zyrosLabel("Ses kapalı • Yazılı mod");
      btn.disabled = true;
      btn.setAttribute("aria-pressed", "true");
      $("mic-label").textContent = window.zyrosLabel("Ses kapalı");
      $("mic-icon").setAttribute("href", "#i-mic-off");
      return;
    }
    btn.disabled = false;
    if (micPaused) {
      badge.textContent = window.zyrosLabel("Duraklatıldı • Mikrofon kapalı");
      btn.setAttribute("aria-pressed", "true");
      $("mic-label").textContent = window.zyrosLabel("Beklemede");
      $("mic-icon").setAttribute("href", "#i-mic-off");
      return;
    }
    if (mediaPaused) {
      badge.textContent = window.zyrosLabel("Medya çalıyor • Otomatik duraklatıldı");
      btn.setAttribute("aria-pressed", "false");
      $("mic-label").textContent = window.zyrosLabel("Medya");
      $("mic-icon").setAttribute("href", "#i-mic-off");
      return;
    }
    badge.textContent = window.zyrosLabel("Dinleniyor • Mikrofon açık");
    btn.setAttribute("aria-pressed", "false");
    $("mic-label").textContent = window.zyrosLabel("Dinliyor");
    $("mic-icon").setAttribute("href", "#i-mic");
  }

  function renderTts() {
    const btn = $("tts-toggle");
    btn.setAttribute("aria-pressed", String(ttsMuted));
    btn.classList.toggle("active", !ttsMuted && voiceEnabled);
    $("tts-icon").setAttribute("href", ttsMuted || !voiceEnabled ? "#i-volume-off" : "#i-volume");
  }

  function renderQueue(items) {
    const list = items || [];
    if (!list.length) {
      $("queue-bar").hidden = true;
      $("queue-list").replaceChildren();
      return;
    }
    $("queue-count").textContent = `Sırada (${list.length})`;
    $("queue-list").replaceChildren();
    list.forEach((text, idx) => {
      const li = el("li", "queue-item");
      const span = el("span", "queue-text", `${idx + 1}. ${text}`);
      span.title = text;
      const rm = el("button", "queue-rm", "×");
      rm.type = "button";
      rm.setAttribute("aria-label", "Sıradan çıkar");
      rm.onclick = () => api("cancel_queued", idx);
      li.append(span, rm);
      $("queue-list").append(li);
    });
    $("queue-bar").hidden = false;
  }
  $("queue-clear").onclick = () => api("cancel_queued", -1);

  function renderActionBtn() {
    const active = state === "speaking" || state === "thinking";
    const sendMode = !active || !!$("text").value.trim();
    $("action-btn").classList.toggle("speaking", !sendMode);
    $("action-icon").setAttribute("href", sendMode ? "#i-send" : "#i-stop");
    $("stop-icon").setAttribute("href", active ? "#i-stop" : "#i-pause");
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
      $("vram-text").textContent = window.zyrosLabel("GPU yok");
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
    boot_progress: (d) => flux?.setProgress(d),
    state: (d) => {
      const prev = state;
      state = d.state;
      document.body.dataset.state = d.state;
      const head = window.zyrosLabel(HEADLINES[d.state] || "");
      $("headline").textContent = head;
      if (d.text) {
        const clean = d.text.trim();
        $("subline").textContent = clean.toLowerCase() === head.trim().toLowerCase() ? "" : d.text;
      }
      if (d.state === "thinking" || d.state === "booting" || d.state === "confirm") {
        orb?.clearCaption();
      }
      syncOrbState(d.state, prev);
      if (d.state === "thinking") {
        if (!activeTrace) activeTrace = createTraceGroup();
        activeTrace.ensureMounted();
      } else if (d.state === "idle" || d.state === "listening" || d.state === "confirm") {
        if (activeTrace) {
          activeTrace.settle(true);
          activeTrace = null;
        }
      }
      if (d.state === "speaking" && dune?.isListening()) dune.cancel(true);
      if (d.state !== "booting" && flux && !flux.completed) {
        flux.setProgress({ value: 100, label: "zyros hazır" });
      }
      $("thinking-bar").hidden = d.state !== "thinking";
      clearInterval(thinkingClockTimer);
      thinkingClockTimer = null;
      if (d.state === "thinking") {
        thinkingStartedAt = performance.now();
        const baseTxt = d.text || "Düşünüyorum…";
        $("thinking-text").textContent = baseTxt;
        thinkingClockTimer = setInterval(() => {
          if (state !== "thinking") {
            clearInterval(thinkingClockTimer);
            thinkingClockTimer = null;
            return;
          }
          const sec = ((performance.now() - thinkingStartedAt) / 1000).toFixed(1);
          $("thinking-text").textContent = `${baseTxt} (${sec}s)`;
        }, 500);
      }
      renderActionBtn();
    },
    brain: (d) => {
      const configured = d.configured !== false && d.label !== "Yapılandırılmamış";
      const cloud = d.kind === "gemini" || d.kind === "claude";
      if (!configured) {
        $("brain-badge").textContent = "Model Yok";
        $("brain-badge").className = "badge badge-warning";
        $("brain-line").textContent = "beyin: Yapılandırılmamış — Ayarlar'dan seç";
        $("model-brain").textContent = "Yapılandırılmamış";
        return;
      }
      $("brain-badge").textContent = cloud ? "Bulut • Çevrim içi" : "Yerel • Çevrimdışı";
      $("brain-badge").className = "badge " + (cloud ? "badge-cloud" : "badge-success");
      $("brain-line").textContent = cloud ? `beyin: ${d.label}` : `beyin: ${d.label} • 0 Byte Bulut Aktarımı`;
      $("model-brain").textContent = d.label || "—";
    },
    setup: (d) => {
      voiceEnabled = !!d.voice;
      if (d.mode) renderMode(d.mode);
      if (d.version && $("app-version")) $("app-version").textContent = `Zyros v${d.version}`;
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
      loadSessions();
      loadMemory();
    },
    sessions: (d) => renderSessions(d.sessions || [], d.active_id),
    memory_updated: (d) => renderMemoryList(d.items || []),
    selection_captured: (d) => showSelectionBar(d),
    compact_mode: (d) => {
      const on = !!d.compact;
      document.body.dataset.compact = on ? "1" : "0";
      $("compact-toggle")?.classList.toggle("active", on);
      $("compact-toggle")?.setAttribute("aria-pressed", String(on));
    },
    open_setup: (d) => openSetupModal(d.deps),
    setup_progress: (d) => updateSetupProgress(d),
    update_available: (d) => showUpdateBanner(d),
    update_result: (d) => {
      const message = d.verified
        ? `Zyros v${d.version} doğrulandı ve başlatıldı.`
        : `Sürüm değişikliği başarısız oldu. Zyros v${d.version} ile devam ediliyor.`;
      $("settings-status").textContent = message;
      toast(message);
    },
    update_progress: (d) => updateBannerProgress(d),
    mode: (d) => { if (d.mode) renderMode(d.mode); },
    latency: (d) => {
      if (typeof d.ms !== "number") return;
      const txt = d.ms >= 1000 ? `${(d.ms / 1000).toFixed(1)} sn` : `${d.ms} ms`;
      $("model-latency").textContent = txt;
      $("latency-badge").textContent = `Son yanıt: ${txt}`;
      $("latency-badge").hidden = false;
    },
    history: (d) => {
      if (d.replace) {
        $("log").replaceChildren();
        clearSteps();
      }
      renderHistory(d.messages || []);
    },
    user: (d) => {
      clearSteps();
      currentTurnTools = [];
      streamLi = null;
      streamText = "";
      if (activeTrace) {
        activeTrace.settle(true);
        activeTrace = null;
      }
      addMessage("user", "Sen", d.text);
      orb?.sayText(d.text, { who: "user" });
    },
    heard: (d) => {
      addSys("🎙 " + d.text, "heard");
      orb?.sayText(d.text, { who: "user" });
      dune?.reveal(d.text);
    },
    heard_ignored: (d) => {
      if (state === "idle" && d.text) {
        $("subline").textContent = `Duyuldu (uyandırma yok): "${short(d.text, 64)}"`;
      }
    },
    dictation: (d) => {
      if (!dune) return;
      if (d.phase === "listening") dune.startListening();
      else if (d.phase === "transcribing") dune.startProcessing();
      else if (d.phase === "done") dune.reveal(d.text);
      else dune.cancel();
    },
    thinking_delta: (d) => {
      const piece = d.text || "";
      if (!piece) return;
      if (!activeTrace) activeTrace = createTraceGroup();
      activeTrace.appendThinking(piece);
    },
    reply_delta: (d) => {
      const piece = d.text || "";
      if (!piece) return;
      activeTrace?.finishThinking();
      streamText += piece;
      const near = isNearBottom();
      if (!streamLi || !streamLi.isConnected) {
        streamLi = el("li", "msg reply");
        const head = el("div", "msg-head");
        head.append(buildWho("reply", "Zyros"), el("span", "mono-sm muted", clock()));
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
      if (activeTrace) {
        activeTrace.settle(true);
        activeTrace = null;
      }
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
    open_page: async (d) => {
      if (document.body.dataset.compact === "1") await api("set_compact_mode", false);
      window.ZyrosLab.open(d.page);
    },
    log: (d) => addSys(d.text),
    tool: (d) => {
      streamLi = null;
      streamText = "";
      if (!activeTrace) activeTrace = createTraceGroup();
      activeTrace.addTool(d.name, d.args);
      addStep(d.name, d.args);
      clearTimeout(orbToolTimer);
      orb?.setIdle?.(false);
      orb?.setState(orbStateForTool(d.name));
    },
    tool_result: (d) => {
      activeTrace?.finishTool(d.result);
      finishStep(d.result);
      clearTimeout(orbToolTimer);
      if (state === "thinking") {
        orbToolTimer = setTimeout(() => {
          if (state === "thinking") orb?.setState("thinking");
        }, 1150);
      }
      if (d.name === "remember" || d.name === "forget") loadMemory();
      if (d.name === "create_skill" || d.name === "delete_skill") loadSkills();
    },
    mic: (d) => {
      mic = d.level || 0;
      dune?.setLevel(mic);
    },
    voice: (d) => { voice = d.level || 0; },
    mic_state: (d) => {
      micPaused = !!d.paused;
      if (d.media_paused !== undefined) mediaPaused = !!d.media_paused;
      renderMic();
      if (micPaused || (mediaPaused && state === "idle")) dune?.cancel(true);
    },
    tts_state: (d) => { ttsMuted = !!d.muted; renderTts(); },
    tts_label: (d) => { if (d.label) $("model-tts-name").textContent = d.label; },
    tts_download: (d) => {
      const wrap = $("tts-dl-wrap");
      if (wrap) {
        wrap.hidden = false;
        const pct = Math.max(0, Math.min(100, Number(d.percent || 0)));
        $("tts-dl-text").textContent = d.text || "İndiriliyor…";
        $("tts-dl-pct").textContent = `${pct}%`;
        $("tts-dl-bar").style.width = `${pct}%`;
      }
      if (!$("setup-modal").hidden) updateSetupProgress(d);
    },
    asset_download: (d) => {
      const prefix = d.scope === "asr" ? "asr-dl" : "local-dl";
      const wrap = $(`${prefix}-wrap`);
      if (wrap) {
        wrap.hidden = false;
        const pct = Math.max(0, Math.min(100, Number(d.percent || 0)));
        $(`${prefix}-text`).textContent = d.text || "İndiriliyor…";
        $(`${prefix}-pct`).textContent = `${pct}%`;
        $(`${prefix}-bar`).style.width = `${pct}%`;
      }
      if (!$("setup-modal").hidden) updateSetupProgress(d);
    },
    asr_label: (d) => { if (d.label) $("model-asr-name").textContent = d.label; },
    confirm: (d) => {
      window.ZyrosLab?.close();
      showApproval(d.question);
    },
    confirm_done: (d) => { hideApproval(); addSys(d.approved ? "Onaylandı." : "Onaylanmadı."); },
    telemetry: renderTelemetry,
    queue: (d) => renderQueue(d.items || []),
    lock: (d) => { $("lock-chip").hidden = !d.locked; },
  };
  window.zyros = { on(event, data = {}) {
    const result = handlers[event]?.(data || {});
    window.voiceHome?.on(event, data || {});
    return result;
  }};

  // --- Komut Gönderimi, Geçmiş & Slash Menüsü -------------------------------
  function autoResize() {
    const ta = $("text");
    ta.style.height = "auto";
    ta.style.height = Math.min(ta.scrollHeight, 130) + "px";
  }

  // --- Ekler (Sürükle-Bırak / Ctrl+V / Dosya Seç) & Seçili Metin -----------
  function renderAttachments() {
    const bar = $("attach-bar");
    if (!bar) return;
    bar.replaceChildren();
    bar.hidden = !pendingAttachments.length;
    pendingAttachments.forEach((att, idx) => {
      const chip = el("div", "attach-chip");
      chip.append(el("span", null, att.name || "Ek"));
      const rm = el("button", "queue-rm", "×");
      rm.type = "button";
      rm.onclick = () => {
        pendingAttachments.splice(idx, 1);
        renderAttachments();
      };
      chip.append(rm);
      bar.append(chip);
    });
  }
  function addPendingFile(file) {
    if (!file || pendingAttachments.length >= 6) return;
    const reader = new FileReader();
    reader.onload = () => {
      pendingAttachments.push({ name: file.name || "ek", mime: file.type || "", data_b64: String(reader.result || "") });
      renderAttachments();
    };
    reader.readAsDataURL(file);
  }
  $("attach-btn")?.addEventListener("click", async () => {
    const picked = (await api("pick_attachments")) || [];
    for (const item of picked) {
      if (pendingAttachments.length < 6) pendingAttachments.push(item);
    }
    renderAttachments();
  });
  const stageEl = document.querySelector(".stage");
  stageEl?.addEventListener("dragover", (e) => {
    e.preventDefault();
    stageEl.classList.add("drag-over");
  });
  stageEl?.addEventListener("dragleave", () => stageEl.classList.remove("drag-over"));
  stageEl?.addEventListener("drop", (e) => {
    e.preventDefault();
    stageEl.classList.remove("drag-over");
    for (const f of e.dataTransfer?.files || []) addPendingFile(f);
  });
  $("text").addEventListener("paste", (e) => {
    for (const item of e.clipboardData?.items || []) {
      if (item.kind === "file") {
        const f = item.getAsFile();
        if (f) addPendingFile(f);
      }
    }
  });

  function showSelectionBar(d) {
    if (!d || !d.text || !$("selection-bar")) return;
    capturedSelection = d;
    $("selection-win").textContent = `Seçili Metin (${d.window || "Aktif Pencere"})`;
    $("selection-preview").textContent = d.text;
    $("selection-bar").hidden = false;
  }
  $("selection-close")?.addEventListener("click", () => {
    capturedSelection = null;
    if ($("selection-bar")) $("selection-bar").hidden = true;
  });
  for (const btn of document.querySelectorAll(".sel-act[data-act]")) {
    btn.onclick = () => {
      if (!capturedSelection?.text) return;
      const sel = capturedSelection.text;
      const act = btn.dataset.act;
      const prompts = {
        translate: `Şu seçili metni doğal Türkçeye çevir:\n\n${sel}`,
        summarize: `Şu seçili metni maddeler halinde kısaca özetle:\n\n${sel}`,
        rewrite: `Şu seçili metni dilbilgisi ve akıcılık açısından düzeltip yalnızca düzeltilmiş metni ver, ardından replace_selection aracıyla yerine yapıştır:\n\n${sel}`,
        explain: `Şu seçili metni anlaşılır şekilde açıkla:\n\n${sel}`,
      };
      $("selection-bar").hidden = true;
      submitCommand(prompts[act] || sel);
    };
  }

  function submitCommand(raw) {
    const text = String(raw || "").trim();
    if (!text && !pendingAttachments.length) return;
    if (text.startsWith("/")) {
      const hit = SLASH_COMMANDS.find((c) => c.cmd === text.toLowerCase());
      if (hit) { hit.action(); return; }
    }
    if (text) {
      cmdHistory.unshift(text);
      if (cmdHistory.length > 50) cmdHistory.pop();
      histIndex = -1;
    }
    const atts = pendingAttachments.slice();
    pendingAttachments = [];
    renderAttachments();
    if (atts.length) api("send_text", text || "Eklenen dosya/görselleri incele.", atts);
    else api("send_text", text);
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
    renderActionBtn();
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
    if ((state === "speaking" || state === "thinking") && !$("text").value.trim()) {
      api(state === "thinking" ? "cancel_task" : "stop_speaking");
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
  $("cancel-task").onclick = () => api("cancel_task");
  $("hero-orb").onclick = () => { if (state === "speaking") api("stop_speaking"); else api("wake"); };
  $("hero-orb").addEventListener("contextmenu", (e) => {
    e.preventDefault();
    if (state === "idle" || state === "listening") {
      orb?.setIdle?.(true);
      orb?.triggerFunShow?.();
    }
  });
  $("stop").onclick = () => {
    if (state === "thinking") api("cancel_task");
    else if (state === "speaking") api("stop_speaking");
    else if (voiceEnabled) api("set_mic_paused", !micPaused);
  };
  $("yes").onclick = () => api("confirm", true);
  $("no").onclick = () => api("confirm", false);
  $("reset").onclick = () => {
    activeTrace?.dispose();
    activeTrace = null;
    streamLi = null;
    streamText = "";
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
  $("compact-toggle")?.addEventListener("click", () => api("toggle_compact_mode"));
  $("expand-toggle")?.addEventListener("click", () => api("set_compact_mode", false));
  $("brain-badge").onclick = openSettings;
  $("brain-card-btn").onclick = openSettings;

  for (const b of document.querySelectorAll(".macro")) {
    b.onclick = () => {
      if (b.dataset.macro && pendingAttachments.length) {
        toast(document.documentElement.lang === "en" ? "Send or remove attachments first." : "Önce ekleri gönder veya kaldır.");
        return;
      }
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
    if ($("lab")?.open || $("vh-panel")?.open) return;
    if (e.key === "Escape") {
      if (!$("approval").hidden) api("confirm", false);
      else if (!$("setup-modal").hidden) closeSetupModal(false);
      else if (!$("settings").hidden) closeSettings();
      else if (!$("slash-menu").hidden) $("slash-menu").hidden = true;
      return;
    }
    if (!$("approval").hidden || !e.ctrlKey || e.altKey) return;
    const k = e.key.toLowerCase();
    if (k === "k") { e.preventDefault(); window.voiceHome?.cockpit(); $("text").focus(); }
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
  let assetDownloading = false;
  const LOCAL_DL_LABELS = {
    gemma4_e4b: "Gemma 4 E4B + Görsel (~5.1 GB)",
    gemma4_12b: "Gemma 4 12B (~6.7 GB)",
  };
  const ASR_DL_LABELS = {
    whisper_small: "Whisper Small (~490 MB)",
    whisper_turbo: "Whisper Turbo (~1.6 GB)",
  };
  function renderModels(info) {
    $("local-model").replaceChildren();
    for (const m of info.models || []) {
      const tags = [`${m.size_gb} GB`];
      if (m.vision) tags.push("Görsel");
      if (m.vram_warning) tags.push("VRAM aşımı");
      addModelOption(m.path, `${m.name} · ${tags.join(" · ")}`);
    }
    const selectedModel = info.active_model || info.local_model;
    if (selectedModel) addModelOption(selectedModel).selected = true;
    const llamaBtn = $("dl-llama-btn");
    if (llamaBtn) {
      const span = llamaBtn.querySelector("span") || llamaBtn;
      span.textContent = info.llama_server_ready ? "✓ llama-server Kurulu" : "⬇ llama-server Otomatik Kur";
    }
    const modelPaths = (info.models || []).map((m) => String(m.path || "").toLowerCase());
    for (const btn of document.querySelectorAll(".dl-local-btn[data-model]")) {
      const id = btn.dataset.model || "";
      const needle = id === "gemma4_e4b" ? "gemma-4-e4b" : id === "gemma4_12b" ? "gemma-4-12b" : id;
      const installed = modelPaths.some((p) => p.includes(needle));
      const span = btn.querySelector("span") || btn;
      span.textContent = installed ? `✓ ${LOCAL_DL_LABELS[id]?.split(" (")[0] || id} Kurulu` : `⬇ ${LOCAL_DL_LABELS[id] || id}`;
    }
  }
  let lastTtsInfo = null;
  let ttsDownloading = false;
  const VOICE_LABELS = {
    fahrettin: "Fahrettin (TR)",
    fettah: "Fettah (TR)",
    dfki: "DFKI (TR)",
    lessac: "Lessac (EN)",
  };
  function updateTtsHint(tts) {
    const info = tts || lastTtsInfo || {};
    const eng = $("tts-engine").value;
    if (eng === "zonos3") {
      $("tts-hint").textContent = info.zonos_status?.detail || (info.zonos_ready
        ? "ZONOS3-Mini hazır. Erişilemezse otomatik Piper yedeklemesi devreye girer."
        : "ZONOS3-Mini henüz kurulmamış görünüyor (scripts/setup_zonos3.ps1). Sunucu kapalıyken otomatik Piper kullanılır.");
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
    const paths = (lastTtsInfo.voices || []).map((v) => String(v.path || "").toLowerCase());
    for (const btn of document.querySelectorAll(".dl-voice-btn[data-voice]")) {
      const id = (btn.dataset.voice || "").toLowerCase();
      const installed = paths.some((p) => p.includes(`tr_tr-${id}-`));
      const span = btn.querySelector("span") || btn;
      const base = VOICE_LABELS[id] || id.toUpperCase();
      span.textContent = installed ? `✓ ${base} Kurulu` : `⬇ ${base} Otomatik Kur`;
    }
    updateTtsHint(lastTtsInfo);
  }
  function renderAsrOptions(asr) {
    const info = asr || {};
    $("asr-model").replaceChildren();
    for (const m of info.models || []) {
      const opt = el("option", null, m.name);
      opt.value = m.path;
      if (info.model && m.path.toLowerCase() === info.model.toLowerCase()) opt.selected = true;
      $("asr-model").append(opt);
    }
    if (!$("asr-model").options.length && info.model) {
      const opt = el("option", null, info.label || "Whisper");
      opt.value = info.model;
      opt.selected = true;
      $("asr-model").append(opt);
    }
    $("mic-device").replaceChildren();
    const defOpt = el("option", null, "Sistem varsayılanı");
    defOpt.value = "";
    $("mic-device").append(defOpt);
    for (const d of info.mics || []) {
      const opt = el("option", null, `${d.name} (${d.samplerate} Hz)`);
      opt.value = d.name;
      if (info.mic && d.name.toLowerCase() === info.mic.toLowerCase()) opt.selected = true;
      $("mic-device").append(opt);
    }
    $("pref-pause-media").checked = info.pause_on_media !== false;
    $("pref-smart-vad").checked = info.smart_vad !== false;
    if ($("pref-barge-in")) $("pref-barge-in").checked = !!info.barge_in;
    if ($("mic-test-box")) $("mic-test-box").hidden = true;
    const devNote = info.device === "cuda" ? "GPU (CUDA)" : "CPU int8";
    const vadNote = info.smart_vad === false ? "Silero VAD: Kapalı" : (info.vad_active ? "Silero VAD: Etkin" : "Silero VAD: Hazır");
    $("asr-hint").textContent = `Etkin cihaz: ${devNote} · ${vadNote}. NVIDIA Broadcast gürültü azaltması çok yüksekse kısa heceleri kesebilir; doğrudan mikrofonu deneyebilirsin.`;
    const asrPaths = (info.models || []).map((m) => String(m.path || "").toLowerCase());
    for (const btn of document.querySelectorAll(".dl-asr-btn[data-asr]")) {
      const id = btn.dataset.asr || "";
      const installed = asrPaths.some((p) =>
        id === "whisper_small" ? (p.includes("small") || p.endsWith("\\asr")) : p.includes("large-v3-turbo"),
      );
      const span = btn.querySelector("span") || btn;
      span.textContent = installed ? `✓ ${ASR_DL_LABELS[id]?.split(" (")[0] || id} Kurulu` : `⬇ ${ASR_DL_LABELS[id] || id}`;
    }
  }
  const keyHint = (has) => {
    $("key-hint").textContent = has
      ? "Kayıtlı bir anahtar var. Değiştirmek istersen yenisini yaz, yoksa boş bırak."
      : "Henüz kayıtlı anahtar yok.";
  };
  function closeSettings() {
    $("settings").hidden = true;
    $("gemini-key").value = "";
    $(document.body.classList.contains("voice-mode") ? "vh-settings" : "settings-open").focus();
  }
  async function openSettings() {
    const info = (await api("brain_info")) || { choice: "local", gemini_key: false };
    for (const r of document.querySelectorAll('input[name="brain"]')) r.checked = r.value === (info.choice || "local");
    $("claude-note").hidden = info.choice !== "claude";
    keyHint(info.gemini_key);
    renderModels(info);
    renderTtsOptions(info.tts);
    renderAsrOptions(info.asr);
    $("pref-tray").checked = !!info.system?.minimize_to_tray;
    $("pref-autostart").checked = !!info.system?.autostart;
    if ($("pref-select-hotkey")) $("pref-select-hotkey").checked = info.system?.select_hotkey_enabled !== false;
    if (info.version && $("app-version")) $("app-version").textContent = `Zyros v${info.version}`;
    $("gemini-key").value = "";
    $("settings-status").textContent = (info.configured === false && info.error) ? info.error : "";
    if (!ttsDownloading && $("tts-dl-wrap")) $("tts-dl-wrap").hidden = true;
    if (!assetDownloading && $("local-dl-wrap")) $("local-dl-wrap").hidden = true;
    if (!assetDownloading && $("asr-dl-wrap")) $("asr-dl-wrap").hidden = true;
    syncFields();
    $("settings").hidden = false;
    (document.querySelector('input[name="brain"]:checked') || document.querySelector('input[name="brain"]'))?.focus();
  }
  $("settings-open").onclick = openSettings;
  $("pick-model").onclick = async () => {
    const path = await api("pick_model");
    if (path) {
      const localRadio = document.querySelector('input[name="brain"][value="local"]');
      if (localRadio) localRadio.checked = true;
      syncFields();
      addModelOption(path).selected = true;
      $("settings-status").textContent = "Model seçildi — etkinleştirmek için Kaydet'e bas.";
    }
  };
  $("create-shortcut").onclick = async () => {
    const msg = await api("create_shortcut");
    if (msg) toast(msg);
  };

  // --- Güncelleme & Harici Bağımlılık Kurulum Ekranı -------------------------
  let pendingUpdate = null;
  let updateInstalling = false;
  let setupBusy = false;

  function showUpdateBanner(info) {
    if (!info || !info.available) return;
    pendingUpdate = info;
    $("update-title").textContent = `Zyros v${info.latest} hazır (mevcut: v${info.current})`;
    $("update-notes").textContent = (info.notes || "Yeni sürüm yayınlandı.").split(/\r?\n/)[0];
    $("update-link").hidden = !info.html_url;
    $("update-dl-wrap").hidden = true;
    $("update-banner").hidden = false;
  }

  function updateBannerProgress(d) {
    $("update-dl-wrap").hidden = false;
    const pct = Math.max(0, Math.min(100, Number(d.percent || 0)));
    $("update-dl-text").textContent = d.text || "Güncelleniyor…";
    $("update-dl-pct").textContent = `${pct}%`;
    $("update-dl-bar").style.width = `${pct}%`;
  }

  $("update-later").onclick = () => {
    if (!updateInstalling) $("update-banner").hidden = true;
  };
  $("update-link").onclick = () => {
    const url = pendingUpdate?.html_url;
    if (url) {
      if (window.pywebview?.api?.open_external) api("open_external", url);
      else window.open(url, "_blank", "noopener");
    }
  };
  $("update-now").onclick = async () => {
    if (updateInstalling) return;
    updateInstalling = true;
    $("update-now").disabled = true;
    $("update-dl-wrap").hidden = false;
    $("update-dl-text").textContent = "Güncelleme indiriliyor…";
    $("update-dl-pct").textContent = "0%";
    $("update-dl-bar").style.width = "0%";
    try {
      const res = await api("install_update");
      if (res && res.ok) {
        toast(res.message || "Güncelleme başlatıldı.");
      } else {
        const msg = res?.message || "Güncelleme indirilemedi.";
        $("update-dl-text").textContent = msg;
        toast(msg);
      }
    } catch {
      $("update-dl-text").textContent = "Güncelleme sırasında hata oluştu.";
    } finally {
      updateInstalling = false;
      $("update-now").disabled = false;
    }
  };

  $("check-update-btn").onclick = async () => {
    $("check-update-btn").disabled = true;
    $("settings-status").textContent = window.zyrosLabel("Güncellemeler denetleniyor…");
    try {
      const info = await api("check_updates");
      if (info && info.available) {
        showUpdateBanner(info);
        $("settings-status").textContent = `Yeni sürüm bulundu: v${info.latest}`;
        toast(`Yeni sürüm hazır: v${info.latest}`);
      } else {
        const msg = info?.message || (info?.error ? `Denetlenemedi: ${info.error}` : "Zyros güncel.");
        $("settings-status").textContent = msg;
        toast(msg);
      }
    } catch {
      $("settings-status").textContent = window.zyrosLabel("Güncelleme denetimi başarısız.");
    } finally {
      $("check-update-btn").disabled = false;
    }
  };

  function updateSetupProgress(d) {
    $("setup-dl-wrap").hidden = false;
    const pct = Math.max(0, Math.min(100, Number(d.percent || 0)));
    $("setup-dl-text").textContent = d.text || "Kuruluyor…";
    $("setup-dl-pct").textContent = `${pct}%`;
    $("setup-dl-bar").style.width = `${pct}%`;
  }

  function renderSetupDeps(deps) {
    const list = $("setup-list");
    list.replaceChildren();
    for (const dep of deps || []) {
      const li = el("li", "dep-card");
      const meta = el("div", "dep-meta");
      const head = el("div", "dep-head");
      const name = el("span", "label-lg", dep.name);
      const badge = el(
        "span",
        "badge " + (dep.installed ? "badge-success" : dep.required ? "badge-warning" : "badge-cloud"),
        window.zyrosLabel(dep.installed ? "✓ Kurulu" : dep.required ? "Zorunlu" : "Kurulmadı"),
      );
      const size = el("span", "mono-sm muted", `${dep.category} · ${dep.size}`);
      head.append(name, badge);
      const desc = el("p", "body-md muted", dep.description || "");
      desc.style.margin = "0";
      meta.append(head, size, desc);

      const actions = el("div", "dep-actions");
      const btn = el("button", dep.installed ? "btn-secondary" : "btn-primary", window.zyrosLabel(dep.installed ? "✓ Hazır" : "Kur"));
      btn.type = "button";
      btn.disabled = !!dep.installed || setupBusy;
      btn.onclick = () => installOneDep(dep.id);
      actions.append(btn);
      li.append(meta, actions);
      list.append(li);
    }
  }

  async function installOneDep(depId) {
    if (setupBusy) return;
    setupBusy = true;
    $("setup-install-all").disabled = true;
    $("setup-refresh").disabled = true;
    $("setup-status").textContent = window.zyrosLabel("Kurulum başlatılıyor…");
    $("setup-dl-wrap").hidden = false;
    $("setup-dl-pct").textContent = "0%";
    $("setup-dl-bar").style.width = "0%";
    try {
      const res = await api("install_dependency", depId);
      if (res?.deps) renderSetupDeps(res.deps);
      $("setup-status").textContent = res?.message || (res?.ok ? "Kuruldu." : "Kurulamadı.");
      if (res?.ok) toast(res.message || "Kurulum tamamlandı.");
    } catch {
      $("setup-status").textContent = window.zyrosLabel("Kurulum sırasında hata oluştu.");
    } finally {
      setupBusy = false;
      $("setup-install-all").disabled = false;
      $("setup-refresh").disabled = false;
      const latest = await api("dependency_status");
      if (latest) renderSetupDeps(latest);
    }
  }

  async function openSetupModal(initialDeps) {
    $("setup-dl-wrap").hidden = true;
    $("setup-status").textContent = "";
    const deps = initialDeps || (await api("dependency_status")) || [];
    renderSetupDeps(deps);
    $("setup-modal").hidden = false;
  }

  async function closeSetupModal(markDone = true) {
    if (markDone) await api("complete_setup");
    $("setup-modal").hidden = true;
  }

  $("open-setup-btn").onclick = () => {
    closeSettings();
    openSetupModal();
  };
  $("setup-refresh").onclick = async () => {
    const deps = await api("dependency_status");
    renderSetupDeps(deps || []);
    $("setup-status").textContent = "Bağımlılık durumu güncellendi.";
  };
  $("setup-close").onclick = () => closeSetupModal(true);
  $("setup-modal").addEventListener("click", (e) => { if (e.target === $("setup-modal")) closeSetupModal(false); });
  $("setup-install-all").onclick = async () => {
    if (setupBusy) return;
    const deps = (await api("dependency_status")) || [];
    const missing = deps.filter((d) => !d.installed);
    if (!missing.length) {
      $("setup-status").textContent = "Tüm bağımlılıklar zaten kurulu.";
      return;
    }
    for (const dep of missing) {
      await installOneDep(dep.id);
    }
    $("setup-status").textContent = "Eksik bağımlılık kurulumları tamamlandı.";
  };
  $("settings-cancel").onclick = closeSettings;
  $("settings").addEventListener("click", (e) => { if (e.target === $("settings")) closeSettings(); });
  $("settings").addEventListener("click", (e) => {
    const btn = e.target.closest(".ext-link[data-url]");
    if (!btn) return;
    const url = btn.dataset.url;
    if (url) {
      if (window.pywebview?.api?.open_external) api("open_external", url);
      else window.open(url, "_blank", "noopener");
    }
  });
  $("tts-engine").addEventListener("change", () => updateTtsHint());
  for (const btn of document.querySelectorAll(".dl-voice-btn[data-voice]")) {
    btn.onclick = async () => {
      if (ttsDownloading) return;
      const voiceId = btn.dataset.voice || "fettah";
      ttsDownloading = true;
      const allBtns = [...document.querySelectorAll(".dl-voice-btn")];
      allBtns.forEach((b) => { b.disabled = true; });
      $("tts-dl-wrap").hidden = false;
      $("tts-dl-text").textContent = window.zyrosLabel("İndirme başlatılıyor…");
      $("tts-dl-pct").textContent = "0%";
      $("tts-dl-bar").style.width = "0%";
      try {
        const res = await api("download_piper_voice", voiceId);
        if (res && res.ok) {
          if (res.tts) renderTtsOptions(res.tts);
          $("settings-status").textContent = res.message || "Ses kuruldu.";
          $("model-tts-state").textContent = window.zyrosLabel("Hazır");
          $("model-tts-state").className = "mono-sm primary";
          toast(res.message || "Türkçe ses kuruldu.");
        } else {
          const err = res?.message || "Ses indirilemedi.";
          $("settings-status").textContent = err;
          toast(err);
        }
      } catch {
        $("settings-status").textContent = "Ses indirilirken beklenmeyen bir hata oluştu.";
      } finally {
        allBtns.forEach((b) => { b.disabled = false; });
        ttsDownloading = false;
      }
    };
  }
  async function runAssetDownload(scope, apiMethod, arg) {
    if (assetDownloading) return;
    assetDownloading = true;
    const prefix = scope === "asr" ? "asr-dl" : "local-dl";
    const allAssetBtns = [...document.querySelectorAll(".dl-asset-btn, .dl-local-btn, .dl-asr-btn")];
    allAssetBtns.forEach((b) => { b.disabled = true; });
    $(`${prefix}-wrap`).hidden = false;
    $(`${prefix}-text`).textContent = window.zyrosLabel("İndirme başlatılıyor…");
    $(`${prefix}-pct`).textContent = "0%";
    $(`${prefix}-bar`).style.width = "0%";
    try {
      const res = arg !== undefined ? await api(apiMethod, arg) : await api(apiMethod);
      if (res && res.ok) {
        if (res.info) {
          renderModels(res.info);
          if (res.info.asr) renderAsrOptions(res.info.asr);
        }
        if (scope === "asr") {
          $("model-asr-state").textContent = window.zyrosLabel("Hazır");
          $("model-asr-state").className = "mono-sm success";
        }
        $("settings-status").textContent = res.message || "Kurulum tamamlandı.";
        toast(res.message || "Kurulum tamamlandı.");
      } else {
        const msg = res?.message || "İndirilemedi.";
        $("settings-status").textContent = msg;
        toast(msg);
      }
    } catch {
      $("settings-status").textContent = "İndirme sırasında beklenmeyen bir hata oluştu.";
    } finally {
      allAssetBtns.forEach((b) => { b.disabled = false; });
      assetDownloading = false;
    }
  }
  $("dl-llama-btn").onclick = () => runAssetDownload("local", "download_llama_server");
  for (const btn of document.querySelectorAll(".dl-local-btn[data-model]")) {
    btn.onclick = () => runAssetDownload("local", "download_local_model", btn.dataset.model || "gemma4_e4b");
  }
  for (const btn of document.querySelectorAll(".dl-asr-btn[data-asr]")) {
    btn.onclick = () => runAssetDownload("asr", "download_asr_model", btn.dataset.asr || "whisper_small");
  }
  $("local-dl-cancel").onclick = () => api("cancel_asset_download");
  $("asr-dl-cancel").onclick = () => api("cancel_asset_download");
  $("mic-test-btn")?.addEventListener("click", async () => {
    const btn = $("mic-test-btn");
    const box = $("mic-test-box");
    btn.disabled = true;
    box.hidden = false;
    box.textContent = "3 saniye kayıt alınıyor, şimdi konuşun…";
    try {
      const res = await api("test_microphone", 2.8, $("mic-device").value || "", true);
      const parts = [
        `Cihaz: ${res?.device || "—"} (${res?.driver || "-"} · ${res?.samplerate || 0} Hz)`,
        `Seviye: ${res?.db ?? -96} dBFS · Tepe: ${res?.peak ?? 0}`,
        res?.transcript ? `Algılanan: "${res.transcript}"` : "",
        res?.advice || "",
      ].filter(Boolean);
      box.textContent = parts.join(" | ");
    } catch {
      box.textContent = "Mikrofon testi tamamlanamadı.";
    } finally {
      btn.disabled = false;
    }
  });

  $("settings-form").addEventListener("change", syncFields);
  $("settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const choice = selectedBrain();
    const key = $("gemini-key").value.trim();
    const model = choice === "local" ? $("local-model").value : "";
    $("settings-save").disabled = true;
    $("settings-status").textContent = choice === "local" ? "Ayarlar kaydediliyor (yerel model yüklenebilir)…" : "Kaydediliyor…";
    try {
      const ttsRes = await api("set_tts", $("tts-engine").value, $("tts-voice").value || "");
      const asrRes = await api(
        "set_asr",
        $("asr-model").value || "",
        $("mic-device").value || "",
        $("pref-pause-media").checked,
        $("pref-smart-vad").checked,
        $("pref-barge-in") ? $("pref-barge-in").checked : null,
      );
      const sysRes = await api(
        "set_system_prefs",
        $("pref-tray").checked,
        $("pref-autostart").checked,
        $("pref-select-hotkey") ? $("pref-select-hotkey").checked : null,
      );
      if (!choice) {
        $("settings-status").textContent = [ttsRes, asrRes, sysRes].filter(Boolean).join(" · ") || "Lütfen bir beyin seç.";
        return;
      }
      const brainRes = (await api("set_brain", choice, key, model)) || "Arayüz bağlantısı yok.";
      $("settings-status").textContent = [brainRes, ttsRes, asrRes, sysRes].filter(Boolean).join(" · ");
      $("gemini-key").value = "";
      const info = await api("brain_info");
      if (info) {
        keyHint(info.gemini_key);
        renderModels(info);
        if (info.tts) renderTtsOptions(info.tts);
        if (info.asr) renderAsrOptions(info.asr);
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
