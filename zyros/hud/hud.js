// Zyros HUD: Python tarafı window.zyros.on(olay, veri) çağırır; kullanıcı eylemleri pywebview.api'ye gider.
(() => {
  const $ = (id) => document.getElementById(id);
  const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const api = (name, ...args) => window.pywebview && window.pywebview.api[name](...args);
  const CONFIRM_SECONDS = 45;
  const HEADLINES = { booting: "Başlatılıyor", idle: "Beklemede", listening: "Dinliyorum",
                      thinking: "Düşünüyorum", speaking: "Konuşuyor", confirm: "Onayın bekleniyor" };
  const TOOL_LABELS = {
    run_powershell: "PowerShell komutu", run_python: "Python kodu", open_app: "Uygulama aç", open_url: "Adres aç",
    web_search: "Web araması", fetch_page: "Sayfa oku", list_dir: "Klasörü listele", read_file: "Dosya oku",
    write_file: "Dosya yaz", move_path: "Taşı / yeniden adlandır", delete_path: "Geri dönüşüme gönder",
    screenshot: "Ekran görüntüsü", type_text: "Yazı yaz", press_keys: "Tuşa bas", mouse_click: "Tıkla",
    set_volume: "Ses seviyesi", media_key: "Medya tuşu", list_windows: "Pencereleri listele",
    focus_window: "Pencereye geç", clipboard: "Pano", system_info: "Sistem bilgisi", get_datetime: "Tarih ve saat",
    lock_screen: "Ekranı kilitle", remember: "Hafızaya kaydet", forget: "Hafızadan sil", recall: "Hafızada ara",
    conversation_history: "Konuşma geçmişi", create_skill: "Yeni yetenek yaz", list_skills: "Yetenekleri listele",
    show_skill: "Yetenek kodunu göster", delete_skill: "Yeteneği kaldır", install_package: "Paket kur",
    look_at_screen: "Ekranı gör", locate_on_screen: "Ekranda konum bul",
  };

  let state = "booting", mic = 0, voice = 0, t = 0, micPaused = false, voiceEnabled = true;
  let confirmTimer = null, lastGpu = null;

  // --- yardımcılar ---------------------------------------------------------
  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; };
  const icon = (id, cls = "ic") => {
    const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    s.setAttribute("class", cls); s.setAttribute("aria-hidden", "true");
    const u = document.createElementNS("http://www.w3.org/2000/svg", "use"); u.setAttribute("href", "#" + id);
    s.append(u); return s;
  };
  const clock = () => new Date().toLocaleTimeString("tr-TR", { hour: "2-digit", minute: "2-digit" });
  const short = (v, n = 90) => { const s = typeof v === "string" ? v : JSON.stringify(v ?? ""); return s.length > n ? s.slice(0, n) + "…" : s; };
  const gb = (v) => v.toFixed(1);

  // --- konuşma dökümü ------------------------------------------------------
  function scrollFeed(node) { node.scrollIntoView({ block: "end", behavior: reduceMotion ? "auto" : "smooth" }); }
  function trimFeed() { while ($("log").children.length > 200) $("log").firstChild.remove(); }
  function addMessage(kind, who, text) {
    const li = el("li", "msg " + kind);
    const head = el("div", "msg-head");
    head.append(el("span", "label-sm who", who), el("span", "mono-sm muted", clock()));
    li.append(head, el("p", "body-md", text));
    $("log").append(li); trimFeed(); scrollFeed(li);
  }
  function addSys(text) { const li = el("li", "sys", text); $("log").append(li); trimFeed(); scrollFeed(li); }

  // --- işlem akışı -----------------------------------------------------------
  function clearSteps() { $("steps").replaceChildren(); updateCounter(); }
  function updateCounter() {
    const all = $("steps").querySelectorAll(".step");
    const finished = $("steps").querySelectorAll(".step.done, .step.failed").length;
    $("step-counter").textContent = `${finished}/${all.length}`;
  }
  function toolLabel(name) {
    if (name.startsWith("skill_")) return "Yetenek: " + name.slice(6).replace(/_/g, " ");
    return TOOL_LABELS[name] || name;
  }
  function addStep(name, args) {
    $("steps").querySelector(".step-empty")?.remove();
    const li = el("li", "step running");
    const main = el("div", "step-main");
    const text = el("div", "step-text");
    text.append(el("span", "label-lg", toolLabel(name)), el("span", "mono-sm", short(args)));
    main.append(icon("i-pending"), text);
    li.append(main, el("span", "step-state", "Çalışıyor"));
    $("steps").append(li); updateCounter();
    li.scrollIntoView({ block: "nearest", behavior: reduceMotion ? "auto" : "smooth" });
  }
  function finishStep(result) {
    const li = [...$("steps").querySelectorAll(".step.running")].pop();
    if (!li) return;
    const r = String(result || "");
    const failed = r.startsWith("HATA") || r.includes("ONAYLAMADI") || r.startsWith("TEST BAŞARISIZ");
    li.className = "step " + (failed ? "failed" : "done");
    li.querySelector("svg").replaceWith(icon(failed ? "i-error" : "i-check"));
    li.querySelector(".step-state").textContent = r.includes("ONAYLAMADI") ? "Reddedildi" : failed ? "Hata" : "Tamam";
    li.title = short(r, 400);
    updateCounter();
  }

  // --- onay kapısı -----------------------------------------------------------
  function showApproval(question) {
    $("approval-q").textContent = question;
    $("approval").hidden = false;
    let left = CONFIRM_SECONDS;
    $("approval-timer").textContent = left + " sn";
    clearInterval(confirmTimer);
    confirmTimer = setInterval(() => { left -= 1; $("approval-timer").textContent = Math.max(left, 0) + " sn"; }, 1000);
    $("approval").scrollIntoView({ block: "nearest" });
    $("yes").focus();
  }
  function hideApproval() { clearInterval(confirmTimer); $("approval").hidden = true; }

  // --- mikrofon durumu -------------------------------------------------------
  function renderMic() {
    const badge = $("mic-badge"), btn = $("mic-toggle");
    if (!voiceEnabled) {
      badge.textContent = "Ses kapalı • Yazılı mod";
      btn.disabled = true; $("mic-label").textContent = "Ses kapalı"; $("mic-icon").setAttribute("href", "#i-mic-off");
      return;
    }
    badge.textContent = micPaused ? "Duraklatıldı • Mikrofon kapalı" : "Dinleniyor • Mikrofon açık";
    btn.setAttribute("aria-pressed", String(micPaused));
    $("mic-label").textContent = micPaused ? "Beklemede" : "Dinliyor";
    $("mic-icon").setAttribute("href", micPaused ? "#i-mic-off" : "#i-mic");
  }

  // --- telemetri ---------------------------------------------------------------
  function setBar(id, ratio) {
    const bar = $(id); bar.style.width = Math.round(Math.min(Math.max(ratio, 0), 1) * 100) + "%";
    bar.classList.toggle("hot", ratio > 0.9);
  }
  function renderTelemetry(d) {
    if (d.gpu !== undefined) lastGpu = d.gpu;
    if (lastGpu) {
      $("vram-text").textContent = `${gb(lastGpu.used_gb)} / ${gb(lastGpu.total_gb)} GB`;
      setBar("vram-bar", lastGpu.used_gb / lastGpu.total_gb);
      $("gpu-temp").textContent = Math.round(lastGpu.temp) + "°C";
    } else if (d.gpu === null) {
      $("vram-text").textContent = "GPU yok"; $("gpu-temp").textContent = "—";
    }
    $("ram-text").textContent = `${gb(d.ram_used_gb)} / ${gb(d.ram_total_gb)} GB`;
    setBar("ram-bar", d.ram_used_gb / d.ram_total_gb);
    $("cpu-text").textContent = `%${Math.round(d.cpu)}`;
    $("active-window").textContent = "Aktif: " + (d.window || "—");
    $("active-window").title = d.window || "";
  }

  // --- olaylar -----------------------------------------------------------------
  const handlers = {
    state: (d) => {
      state = d.state; document.body.dataset.state = d.state;
      $("headline").textContent = HEADLINES[d.state] || "";
      if (d.text) $("subline").textContent = d.text;
    },
    brain: (d) => {
      const cloud = d.kind === "gemini" || d.kind === "claude";
      $("brain-badge").textContent = cloud ? "Bulut • Çevrim içi" : "Yerel • Çevrimdışı";
      $("brain-badge").className = "badge " + (cloud ? "badge-cloud" : "badge-success");
      $("brain-line").textContent = "beyin: " + d.label;
      $("model-brain").textContent = d.label;
    },
    setup: (d) => {
      voiceEnabled = !!d.voice;
      if (!voiceEnabled) for (const id of ["model-asr-state", "model-tts-state"]) {
        $(id).textContent = "Kapalı"; $(id).className = "mono-sm muted";
      }
      $("hotkey-text").textContent = voiceEnabled && d.hotkey ? "Kısayol: " + d.hotkey : "";
      renderMic();
    },
    user: (d) => { clearSteps(); addMessage("user", "Sen", d.text); },
    heard: (d) => addSys("🎙 " + d.text),
    reply: (d) => { addMessage("reply", "Zyros", d.text); $("subline").textContent = d.text; },
    log: (d) => addSys(d.text),
    tool: (d) => addStep(d.name, d.args),
    tool_result: (d) => finishStep(d.result),
    mic: (d) => { mic = d.level; },
    voice: (d) => { voice = d.level; },
    mic_state: (d) => { micPaused = !!d.paused; renderMic(); },
    confirm: (d) => showApproval(d.question),
    confirm_done: (d) => { hideApproval(); addSys(d.approved ? "Onaylandı." : "Onaylanmadı."); },
    telemetry: renderTelemetry,
    lock: (d) => { $("lock-chip").hidden = !d.locked; },
  };
  window.zyros = { on: (event, data) => (handlers[event] || (() => {}))(data || {}) };

  // --- kullanıcı eylemleri -------------------------------------------------------
  $("prompt").addEventListener("submit", (e) => {
    e.preventDefault();
    const text = $("text").value.trim();
    if (text) { api("send_text", text); $("text").value = ""; }
  });
  $("yes").onclick = () => api("confirm", true);
  $("no").onclick = () => api("confirm", false);
  $("stop").onclick = () => api("stop_speaking");
  $("reset").onclick = () => api("send_text", "yeni konuşma");
  $("mic-toggle").onclick = () => api("set_mic_paused", !micPaused);
  for (const b of document.querySelectorAll(".macro")) b.onclick = () => api("send_text", b.dataset.macro);
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (!$("approval").hidden) api("confirm", false);
    else if (!$("settings").hidden) closeSettings();
  });

  // --- beyin ayarları --------------------------------------------------------------
  const selectedBrain = () => (document.querySelector('input[name="brain"]:checked') || {}).value;
  const syncFields = () => {
    $("gemini-fields").hidden = selectedBrain() !== "gemini";
    $("local-fields").hidden = selectedBrain() !== "local";
  };
  const modelName = (path) => path.split(/[\\/]/).pop().replace(/\.gguf$/i, "");
  function addModelOption(path, label) {
    const existing = [...$("local-model").options].find((o) => o.value.toLowerCase() === path.toLowerCase());
    if (existing) return existing;
    const opt = el("option", null, label || modelName(path)); opt.value = path;
    $("local-model").append(opt); return opt;
  }
  function renderModels(info) {
    $("local-model").replaceChildren();
    for (const m of info.models || []) addModelOption(m.path, `${m.name} · ${m.size_gb} GB`);
    if (info.local_model) addModelOption(info.local_model).selected = true;
  }
  const keyHint = (has) => { $("key-hint").textContent = has
    ? "Kayıtlı bir anahtar var. Değiştirmek istersen yenisini yaz, yoksa boş bırak."
    : "Henüz kayıtlı anahtar yok."; };
  function closeSettings() { $("settings").hidden = true; $("gemini-key").value = ""; $("settings-open").focus(); }
  async function openSettings() {
    const info = (await api("brain_info")) || { choice: "local", gemini_key: false };
    for (const r of document.querySelectorAll('input[name="brain"]')) r.checked = r.value === (info.choice || "local");
    keyHint(info.gemini_key);
    renderModels(info);
    $("gemini-key").value = ""; $("settings-status").textContent = "";
    syncFields(); $("settings").hidden = false;
    (document.querySelector('input[name="brain"]:checked') || document.querySelector('input[name="brain"]'))?.focus();
  }
  $("settings-open").onclick = openSettings;
  $("pick-model").onclick = async () => {
    const path = await api("pick_model");
    if (path) addModelOption(path).selected = true;
  };
  $("settings-cancel").onclick = closeSettings;
  $("settings").addEventListener("click", (e) => { if (e.target === $("settings")) closeSettings(); });
  $("settings-form").addEventListener("change", syncFields);
  $("settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const choice = selectedBrain(), key = $("gemini-key").value.trim();
    if (!choice) { $("settings-status").textContent = "Lütfen bir beyin seç."; return; }
    const model = choice === "local" ? $("local-model").value : "";
    $("settings-save").disabled = true;
    $("settings-status").textContent = choice === "local" ? "Yerel model yükleniyor, bir dakika sürebilir…" : "Kaydediliyor…";
    try {
      $("settings-status").textContent = (await api("set_brain", choice, key, model)) || "Arayüz bağlantısı yok.";
      $("gemini-key").value = "";
      const info = await api("brain_info");
      if (info) keyHint(info.gemini_key);
    } catch (err) {
      $("settings-status").textContent = "Kaydedilemedi.";
    } finally {
      $("settings-save").disabled = false;
    }
  });

  // --- ses çubukları: gerçek mikrofon / konuşma seviyesi ------------------------------
  const bars = [...document.querySelectorAll(".voice-bar")];
  function animate() {
    t += 1;
    const level = state === "speaking" ? voice : state === "listening" ? Math.max(mic, 0.08) : 0;
    bars.forEach((bar, i) => {
      let s;
      if (state === "thinking") s = 0.35 + 0.3 * (0.5 + 0.5 * Math.sin(t / 9 - i * 0.7));
      else if (level > 0) s = 0.25 + Math.min(level * 1.6, 0.75) * (0.55 + 0.45 * Math.sin(t / 4 + i * 1.3));
      else s = 0.28 + 0.04 * Math.sin(t / 40 + i);
      bar.style.transform = `scaleY(${s.toFixed(3)})`;
      bar.style.opacity = (0.45 + s * 0.55).toFixed(2);
    });
    mic *= 0.92; voice *= 0.9;
    requestAnimationFrame(animate);
  }
  if (reduceMotion) bars.forEach((b) => { b.style.transform = "scaleY(.6)"; b.style.opacity = ".8"; });
  else animate();
  renderMic();
})();
