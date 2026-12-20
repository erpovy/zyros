/* Yalnızca masaüstündeki Zyros panelinde çalışır. */
(() => {
  const {pages, api, note} = window.ZyrosLab;
  const panel = document.getElementById('lab-mobile');
  const find = id => panel.querySelector('#mob-' + id);
  const labels = {
    queued: 'Sırada', running: 'Çalışıyor', paused: 'Duraklatıldı', done: 'Tamamlandı', failed: 'Başarısız',
    cancelled: 'İptal edildi', saved: 'Günlüğe eklendi', rejected: 'Reddedildi',
    pending: 'Onay bekliyor', sent: 'Telefona gönderildi'
  };
  let session, previous, timer, revision = 0;

  function setup() {
    panel.innerHTML = `
      <h3>Mobil kontrol</h3>
      <p>Telefon ve bilgisayar aynı güvenilir yerel ağda olmalı. Her görev ve sonuç için buradan ayrı onay verirsin.</p>
      <p role="alert" id="mob-warning" hidden></p>
      <div class="lab-card" id="mob-start" hidden>
        <div class="lab-row">
          <select id="mob-host" aria-label="Bilgisayarın yerel IP adresi"></select>
          <button id="mob-open" class="primary">Eşleştirmeyi başlat</button>
        </div>
        <p class="lab-muted">Wi-Fi veya Ethernet adresini seç. Bağlantı 30 dakika sonra kapanır.</p>
      </div>
      <div class="lab-card" id="mob-active" hidden>
        <div class="lab-row">
          <strong id="mob-peer"></strong><span class="lab-muted" id="mob-time"></span>
          <button id="mob-stop">Erişimi kapat</button>
        </div>
        <div id="mob-pair">
          <p id="mob-browser-verified" role="status" hidden>WebView2, bu oturumun Zyros sertifikasını doğruladı. Bağlanacağın tarayıcıdaki parmak izini de kontrol et.</p>
          <p>QR kodunu tara veya telefonun tarayıcısında bu adresi aç.</p>
          <div class="lab-row">
            <img width="145" height="145" id="mob-qr" alt="Telefon bağlantısı için QR kodu">
            <div>
              <strong id="mob-url" style="user-select:text"></strong>
              <p>Tek kullanımlık kod</p>
              <strong id="mob-code" style="font:600 22px var(--font-mono);color:var(--primary)"></strong>
            </div>
          </div>
          <p>Geçici sertifika için uyarı çıkabilir. Kodu girmeden önce telefon tarayıcısının sertifika ayrıntılarındaki SHA-256 parmak izini doğrula. Sayfa içindeki metni kullanma. Doğrulayamıyorsan bağlantıyı kapat.</p>
          <div id="mob-verify" hidden>
            <label for="mob-observed">Telefon tarayıcısında gördüğün SHA-256 parmak izini gir</label>
            <input id="mob-observed" type="text" maxlength="128" autocomplete="off" spellcheck="false">
            <button id="mob-compare" type="button">Karşılaştır</button>
            <p id="mob-result" role="status"></p>
          </div>
          <code id="mob-cert" style="overflow-wrap:anywhere;user-select:text"></code>
        </div>
      </div>
      <div id="mob-paired" hidden>
        <h3>Oturum hareketleri</h3>
        <p>Yalnızca tanıdığın görevleri çalıştır. Sonuçları göndermeden önce özel bilgi içermediğini kontrol et.</p>
        <div id="mob-items" class="lab-list"></div>
        <h3>Günlük notlarını eşitle</h3>
        <p>Seçtiğin satır telefona kopyalanır. Telefondan gelen notlar, onayladığında bugünkü günlüğe eklenir. Mevcut notlar değişmez.</p>
        <div class="lab-row">
          <input id="mob-date" type="date" aria-label="Notların tarihi">
          <button id="mob-load">Notları listele</button>
        </div>
        <div id="mob-notes" class="lab-list"></div>
      </div>`;
    const today = new Date();
    today.setMinutes(today.getMinutes() - today.getTimezoneOffset());
    find('date').value = today.toISOString().slice(0, 10);
    find('date').onchange = () => find('notes').replaceChildren();
    find('open').onclick = async () => {
      find('open').disabled = true;
      try { await update('start', {host: find('host').value}); }
      finally { find('open').disabled = false; }
    };
    find('compare').onclick = () => update('verify_phone', {fingerprint: find('observed').value});
    find('stop').onclick = () => update('stop');
    find('load').onclick = () => update('notes', {day: find('date').value});
  }

  function card(list, label, text) {
    const row = document.createElement('div');
    row.className = 'lab-card';
    const heading = document.createElement('strong');
    heading.textContent = label;
    const body = document.createElement('p');
    body.style.cssText = 'white-space:pre-wrap;overflow-wrap:anywhere;user-select:text';
    body.textContent = text;
    const actions = document.createElement('div');
    actions.className = 'lab-row';
    row.append(heading, body, actions);
    list.append(row);
    return (name, action, payload, primary = false) => {
      const button = document.createElement('button');
      button.textContent = name;
      if (primary) button.className = 'primary';
      button.onclick = async () => {
        button.disabled = true;
        try { await update(action, payload); }
        finally { button.disabled = false; }
      };
      actions.append(button);
    };
  }

  function renderItems(items) {
    const list = find('items');
    list.textContent = items.length ? '' : 'Henüz istek yok.';
    for (const item of [...items].reverse()) {
      const task = item.kind === 'task';
      const name = task ? 'Görev' : 'Not';
      let state = labels[item.status];
      if (task && item.shared) state = 'Sonuç gönderildi';
      if (item.blocked) state = 'Hassas bilgi olabilir, paylaşım engellendi';
      const text = item.result ? item.text + '\n\n' + item.result : item.text;
      const add = card(list, name + ' · ' + state, text);
      const payload = {id: item.id};
      if (item.status === 'pending') {
        add(task ? 'Görevi çalıştır' : 'Günlüğe ekle', 'approve', payload, true);
        add('Reddet', 'reject', payload);
      } else if (item.result && !item.shared && !item.blocked) {
        add('Sonucu telefona gönder', 'share_result', payload, true);
      }
    }
  }

  function render(data) {
    find('warning').hidden = !data.tls_warning || !!data.peer;
    find('warning').textContent = data.tls_warning
      ? data.tls_warning + ' Telefonun bağlantısı farklı olabilir. Parmak izi uyuşmuyorsa kod girme.'
      : '';
    find('browser-verified').hidden = !data.browser_verified;
    find('verify').hidden = !data.needs_verification;
    find('cert').hidden = !!data.needs_verification;
    find('start').hidden = data.active;
    find('active').hidden = !data.active;
    find('pair').hidden = !data.code && !data.needs_verification;
    find('paired').hidden = !data.peer;
    if (session !== data.session) {
      find('observed').value = '';
      find('result').textContent = '';
      find('notes').replaceChildren();
      find('items').replaceChildren();
      previous = null;
    }
    session = data.session;
    find('code').textContent = data.code || (data.needs_verification ? 'Doğrulama bekleniyor' : '');
    if (!data.active) {
      find('host').replaceChildren(...data.hosts.map(host => new Option(
        host === '127.0.0.1' ? 'Yalnızca bu bilgisayar' : host, host
      )));
      return;
    }
    find('peer').textContent = data.peer ? 'Bağlı · ' + data.peer : 'Eşleştirme bekleniyor';
    find('time').textContent = Math.floor(data.seconds / 60) + ':' + String(data.seconds % 60).padStart(2, '0') + ' kaldı';
    if (data.code || data.needs_verification) {
      find('url').textContent = data.url;
      find('cert').textContent = data.needs_verification ? '' : data.fingerprint;
      if (find('qr').src !== data.qr) find('qr').src = data.qr;
    }
    const current = JSON.stringify(data.items);
    if (previous !== current) renderItems(data.items);
    previous = current;
  }

  async function update(action = 'state', payload = {}) {
    clearTimeout(timer);
    const request = ++revision;
    try {
      const data = await api('mobile_action', action, {...payload, session});
      if (request !== revision) return;
      if (!data?.ok) {
        if (action === 'start') {
          find('warning').hidden = false;
          find('warning').textContent = data?.error || 'Mobil bağlantıya erişilemedi.';
        }
        if (action === 'verify_phone') find('result').textContent = data?.error || 'Doğrulanamadı.';
        note(data?.error || 'Mobil bağlantıya erişilemedi.');
        return;
      }
      if (action === 'notes') {
        if (payload.day !== find('date').value) return;
        const list = find('notes');
        list.textContent = data.notes.length ? '' : 'Bu gün için paylaşılabilir not bulunamadı.';
        for (const text of data.notes) {
          card(list, payload.day, text)('Telefona gönder', 'share_note', {...payload, text});
        }
      } else {
        render(data);
        if (action === 'share_note') note('Not telefona gönderildi.');
      }
    } catch {
      note('Mobil bağlantıya erişilemedi.');
    } finally {
      if (request === revision && session) {
        timer = setTimeout(() => {
          if (panel.getClientRects().length) update();
        }, 2500);
      }
    }
  }

  pages.mobile = () => {
    if (!find('host')) setup();
    return update();
  };
})();
