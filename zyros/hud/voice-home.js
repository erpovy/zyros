(() => {
  const $ = id => document.getElementById(id);
  const home = $("voice-home"), panel = $("vh-panel"), approval = $("approval");
  const approvalParent = approval.parentNode;
  const confirmHint = document.createElement("p");
  confirmHint.id = "vh-confirm-hint";
  $("approval-q").after(confirmHint);
  const tr = (turkish, english) => document.documentElement.lang === "en" ? english : turkish;
  let enabled = false, preferred = true, paused = false, media = false, muted = false;
  let micError = false, reconnecting = false, ready = true, configured = true, phrase = "Zyros", caption = "";
  let history = [], panelKind = "", phase = "", timer;
  const state = () => document.body.dataset.state;
  function label(id, text) {
    $(id).title = text;
    $(id).setAttribute("aria-label", text);
  }
  function clock() {
    const now = new Date(), locale = tr("tr-TR","en-GB");
    $("vh-clock").textContent = now.toLocaleTimeString(locale,{hour:"2-digit",minute:"2-digit"});
    $("vh-date").textContent = now.toLocaleDateString(locale,{day:"numeric",month:"long",weekday:"long"});
  }
  function render() {
    if (home.hidden) return;
    const s = state(), active = s === "speaking" || s === "thinking";
    const unavailable = !ready || micError;
    const quiet = paused || unavailable || (media && s === "idle");
    home.toggleAttribute("data-quiet",quiet && !active);
    const mic = $("vh-mic");
    mic.setAttribute("aria-pressed", String(!quiet));
    mic.querySelector("use").setAttribute("href",active ? "#i-stop" : quiet ? "#i-mic-off" : "#i-mic");
    $("vh-volume").querySelector("use").setAttribute("href",muted ? "#i-volume-off" : "#i-volume");
    $("vh-volume").setAttribute("aria-pressed", String(!muted));
    label("vh-volume",muted ? tr("Sesli yanıtı aç","Enable speech") : tr("Sesli yanıtı kapat","Mute speech"));
    label("vh-cockpit",tr("Kokpiti aç","Open cockpit"));
    $("vh-cockpit").querySelector("span").textContent = tr("Kokpit","Cockpit");
    label("vh-settings",tr("Ayarlar","Settings"));
    label("vh-history",tr("Sohbet geçmişi","Chat history"));
    label("vh-help",tr("Sesli komutlar","Voice commands"));
    label("vh-tasks",tr("Görevler","Tasks"));
    label("vh-close",tr("Kapat","Close"));
    const action = active ? tr("Durdur","Stop") : unavailable ? tr("Mikrofon ayarlarını aç","Open microphone settings")
      : paused ? tr("Mikrofonu aç","Resume microphone") : tr("Mikrofonu duraklat","Pause microphone");
    label("vh-mic",action);
    label("vh-orb",active || unavailable || paused ? action : tr("Komut dinle","Listen for a command"));
    $("vh-input-label").textContent = unavailable ? tr("Mikrofon kullanılamıyor","Microphone unavailable")
      : paused ? tr("Mikrofon kapalı","Microphone paused") : media && s === "idle" ? tr("Medya oynatılıyor","Media playing")
      : tr("Mikrofon açık","Microphone on");
    let title = tr("Seni dinliyorum","Listening"), hint = caption;
    if (!approval.hidden) {
      title = tr("Onay bekliyorum","Waiting for confirmation");
      hint = quiet ? tr("Onayla veya reddet.","Approve or reject.") : tr("“Evet” veya “Hayır” de.","Say “Yes” or “No”.");
    } else if (s === "speaking") title = tr("Konuşuyorum","Speaking");
    else if (s === "thinking") title = tr("Düşünüyorum","Thinking");
    else if (reconnecting) {
      title = tr("Mikrofon bağlanıyor","Reconnecting microphone");
      hint = tr("Ses girişi otomatik olarak yeniden deneniyor.","Retrying audio input automatically.");
    } else if (unavailable) {
      title = tr("Mikrofon hazır değil","Microphone unavailable");
      hint = tr("Aygıtı ve ses tanıma ayarlarını kontrol et.","Check the input device and speech recognition settings.");
    } else if (paused) {
      title = tr("Mikrofon kapalı","Microphone paused");
      hint = tr("Devam etmek için mikrofona dokun.","Tap the microphone to resume.");
    } else if (media && s === "idle") {
      title = tr("Medya oynatılıyor","Media playing");
      hint = tr("Konuşmak için küreye dokun.","Tap the sphere to speak.");
    } else if (s === "listening") {
      title = phase === "transcribing" ? tr("Çözümlüyorum","Transcribing") : tr("Dinliyorum","Listening");
      hint = tr("Şimdi konuşabilirsin.","Go ahead.");
    } else if (!configured) {
      title = tr("Model seçimi gerekli","Choose a model");
      hint = tr("Ayarlar üzerinden bir model seç.","Choose a model in Settings.");
    } else if (caption) title = tr("Zyros","Zyros");
    $("vh-title").textContent = title;
    const line = $("vh-caption");
    $("vh-confirm-hint").textContent = approval.hidden ? "" : hint;
    if (hint) line.textContent = hint;
    else {
      const word = document.createElement("b");
      word.textContent = "“" + phrase + "”";
      line.replaceChildren(tr("", "Say "), word, tr(" diyerek konuşmaya başla.", " to start talking."));
    }
  }
  function setView(voice) {
    preferred = voice;
    const show = enabled && preferred && document.body.dataset.compact !== "1";
    if (!show) panel.close();
    home.hidden = !show;
    document.body.classList.toggle("voice-mode",show);
    (show ? $("vh-approval") : approvalParent).append(approval);
    $("vh-approval").hidden = approval.hidden;
    $("voice-home-open").hidden = !enabled;
    if (show) { clock(); render(); }
  }
  function showPanel(kind) {
    if (!approval.hidden || !$("settings").hidden || !$("setup-modal").hidden) return;
    window.ZyrosLab?.close();
    if (home.hidden) setView(true);
    if (home.hidden) return;
    panelKind = kind;
    const content = $("vh-content");
    content.replaceChildren();
    $("vh-panel-title").textContent = $(kind === "history" ? "vh-history" : "vh-help").title;
    const rows = kind === "history" ? history.map(m => [m.role === "user" ? tr("Sen","You") : "Zyros", m.text])
      : [[tr("Görevler","Tasks"), tr("Görevleri aç","Open tasks")],
         [tr("Gezinme","Navigation"),tr("Paneli aşağı kaydır","Scroll panel down")],
         [tr("Gezinme","Navigation"),tr("Paneli yukarı kaydır","Scroll panel up")],
         [tr("Gezinme","Navigation"),tr("Panelin başına git","Go to panel start")],
         [tr("Gezinme","Navigation"),tr("Panelin sonuna git","Go to panel end")],
         [tr("Sesli yanıt","Speech"),tr("Tekrar söyle","Say that again")],
         [tr("Yanıtı dinle","Read reply"),tr("Yanıtı bölüm bölüm oku","Read first section")],
         [tr("İleri","Next"),tr("Sonraki bölümü oku","Read next section")],
         [tr("Geri","Previous"),tr("Önceki bölümü oku","Read previous section")],
         [tr("Tekrar","Repeat"),tr("Bu bölümü tekrarla","Repeat this section")],
         [tr("Son bölüm","Last section"),tr("Son bölümü oku","Read last section")],
         [tr("Yardım","Help"),tr("Sesli komutları aç","Show voice commands")],
         [tr("Geçmiş","History"),tr("Sohbet geçmişini aç","Open chat history")],
         [tr("Ayarlar","Settings"),tr("Ayarları aç","Open settings")],
         [tr("Sesli yanıt","Speech"),muted ? tr("Sesli yanıtı aç","Enable speech") : tr("Sesli yanıtı kapat","Mute speech")],
         [tr("Görünüm","View"),tr("Kokpiti aç","Open cockpit")],
         [tr("Ana ekran","Home"),tr("Sesli moda geç","Voice mode")],
         [tr("Kapat","Close"),tr("Paneli kapat","Close panel")]];
    for (const [who,text] of rows) {
      const p = document.createElement("p"), name = document.createElement("small");
      name.textContent = who;
      p.append(name,kind === "history" ? text : "“" + phrase + ", " + text + "”");
      content.append(p);
    }
    if (!rows.length) content.textContent = tr("Henüz mesaj yok.","No messages yet.");
    if (!panel.open) panel.showModal();
    panel.scrollTop = kind === "history" ? panel.scrollHeight : 0;
  }
  function action(orb) {
    if (["speaking","thinking"].includes(state())) $("stop").click();
    else if (micError || !ready) $("settings-open").click();
    else if (paused || !orb) $("mic-toggle").click();
    else $("hero-orb").click();
  }
  $("vh-mic").onclick = () => action(false);
  $("vh-orb").onclick = () => action(true);
  $("vh-volume").onclick = () => $("tts-toggle").click();
  $("vh-settings").onclick = () => $("settings-open").click();
  $("vh-cockpit").onclick = () => setView(false);
  $("voice-home-open").onclick = () => setView(true);
  $("vh-tasks").onclick = () => window.ZyrosLab.open("tasks");
  $("vh-close").onclick = () => panel.close();
  $("vh-history").onclick = () => showPanel("history");
  $("vh-help").onclick = () => showPanel("help");
  setInterval(() => { if (!home.hidden && !document.hidden) clock(); }, 10000);
  new MutationObserver(() => {clock();render();}).observe(document.documentElement,{attributes:true,attributeFilter:["lang"]});
  function on(event,d) {
    switch(event) {
      case "setup":
        enabled = !!d.voice;
        phrase = d.wake_word || "Zyros";
        ready = d.mic_ready !== false;
        setView(preferred);
        return;
      case "compact_mode": setView(preferred); return;
      case "voice_scroll": {
        if (!approval.hidden) return;
        caption = "";
        if (!panel.open) break;
        const step = Math.max(32, panel.clientHeight - panel.querySelector("header").offsetHeight - 54);
        if (d.direction === "start") panel.scrollTop = 0;
        if (d.direction === "end") panel.scrollTop = panel.scrollHeight;
        if (d.direction === "up") panel.scrollTop -= step;
        if (d.direction === "down") panel.scrollTop += step;
        return;
      }
      case "voice_view":
        if (!approval.hidden) return;
        caption = "";
        panel.close();
        window.ZyrosLab?.close();
        if (d.view === "close" && !$("settings").hidden) $("settings-cancel").click();
        if (d.view === "settings" && $("settings").hidden) $("settings-open").click();
        if (d.view === "home" || d.view === "cockpit") setView(d.view === "home");
        if (["history","help"].includes(d.view)) showPanel(d.view);
        break;
      case "open_page": caption = ""; panel.close(); break;
      case "mic": if (!home.hidden && !paused && !micError && state() !== "speaking") window.voiceLevel?.(d.level); return;
      case "voice": if (!home.hidden && !muted) window.voiceLevel?.(d.level); return;
      case "mic_health": reconnecting = !!d.reconnecting; micError = !d.ready; ready = !!d.ready; break;
      case "mic_state": paused = !!d.paused; media = !!d.media_paused; break;
      case "tts_state": muted = !!d.muted; break;
      case "brain": configured = d.configured !== false; break;
      case "history":
        history = (d.messages || []).slice(-50);
        caption = "";
        panel.close();
        break;
      case "user": case "reply":
        history.push({role:event,text:d.text});
        if (history.length > 50) history.shift();
        if (panel.open && panelKind === "history") {
          const top = panel.scrollTop;
          const reading = panel.scrollHeight - panel.clientHeight - top > 8;
          showPanel("history");
          if (reading) panel.scrollTop = top;
        }
        // Show the final answer even when speech is muted.
      case "heard": case "reply_sentence":
        caption = d.text || "";
        clearTimeout(timer);
        timer = setTimeout(() => { caption = ""; render(); },15000);
        break;
      case "dictation": phase = d.phase; if (state() !== "listening") return; break;
      case "confirm": panel.close(); $("vh-approval").hidden = false; $("no").focus(); break;
      case "confirm_done": $("vh-approval").hidden = true; break;
      case "state": if (d.state !== "listening") phase = ""; break;
      default: return;
    }
    render();
  }
  window.voiceHome = {on, cockpit: () => setView(false)};
})();
