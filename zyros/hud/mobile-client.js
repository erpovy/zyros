(() => {
  const get = id => document.getElementById(id);
  const labels = {
    queued: 'Sırada', running: 'Çalışıyor', paused: 'Duraklatıldı', done: 'Tamamlandı', failed: 'Başarısız',
    cancelled: 'İptal edildi', saved: 'Günlüğe eklendi', rejected: 'Reddedildi',
    pending: 'Masaüstünde onay bekliyor', sent: 'Bilgisayardan'
  };
  let token = '', timer, previous, revision = 0, expires;

  function close(message) {
    clearTimeout(timer);
    ++revision;
    token = '';
    previous = null;
    get('items').replaceChildren();
    get('send').reset();
    get('pair').hidden = true;
    get('connected').hidden = true;
    get('clock').textContent = 'Bağlantı kapalı';
    get('message').textContent = message;
  }

  function render(state) {
    get('pair').hidden = true;
    get('connected').hidden = false;
    expires = Date.now() + state.seconds * 1000;
    get('clock').textContent = Math.ceil(state.seconds / 60) + ' dk kaldı';
    const current = JSON.stringify(state.items);
    if (previous === current) return;
    previous = current;
    const list = get('items');
    list.textContent = state.items.length ? '' : 'Henüz istek yok.';
    for (const item of state.items) {
      const article = document.createElement('article');
      const heading = document.createElement('strong');
      const message = document.createElement('div');
      heading.textContent = (item.kind === 'task' ? 'Görev' : 'Not') + ' · ' + labels[item.status];
      message.textContent = item.text;
      article.append(heading, message);
      if (item.status === 'done') {
        const result = document.createElement('div');
        result.textContent = item.result || 'Masaüstünden henüz sonuç paylaşılmadı.';
        article.append(result);
      }
      if (item.kind === 'outgoing') {
        const button = document.createElement('button');
        button.className = 'secondary';
        button.textContent = 'Notu indir';
        button.onclick = () => {
          const link = document.createElement('a');
          link.href = URL.createObjectURL(new Blob([item.text], {type: 'text/plain;charset=utf-8'}));
          link.download = 'zyros-not-' + Date.now() + '.txt';
          link.click();
          setTimeout(() => URL.revokeObjectURL(link.href), 60000);
        };
        article.append(button);
      }
      list.append(article);
    }
  }

  async function send(action, fields = {}) {
    clearTimeout(timer);
    const request = ++revision;
    const headers = {'Content-Type': 'application/json'};
    if (token) headers.Authorization = 'Bearer ' + token;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 8000);
    try {
      const response = await fetch('/api', {
        method: 'POST', headers, body: JSON.stringify({action, ...fields}),
        credentials: 'omit', redirect: 'error', signal: controller.signal
      });
      const data = await response.json();
      if (request !== revision) return;
      if (response.status === 401 && token) return close('Erişim sona erdi. Masaüstünden tekrar eşleştir.');
      if (!response.ok) {
        get('message').textContent = data.error || 'İstek reddedildi.';
        return;
      }
      if (action === 'pair') {
        token = data.token;
        get('code').value = '';
        get('message').textContent = '';
        return send('state');
      }
      if (!data.active) return close('Bağlantı kapatıldı.');
      if (action !== 'state') {
        get('text').value = '';
        get('message').textContent = 'İstek masaüstüne iletildi.';
      }
      render(data);
    } catch {
      if (request !== revision) return;
      if (token) close('Bilgisayara ulaşılamadı. Masaüstünden bağlantıyı kontrol edip yeniden eşleştir.');
      else get('message').textContent = 'Bağlantı kurulamadı. Masaüstünden tekrar eşleştir.';
    } finally {
      clearTimeout(timeout);
      if (request === revision && token) {
        timer = setTimeout(() => {
          if (Date.now() >= expires) close('Oturum sona erdi.');
          else send('state');
        }, 3000);
      }
    }
  }

  get('pair').onsubmit = async event => {
    event.preventDefault();
    const button = get('pair').querySelector('button');
    button.disabled = true;
    await send('pair', {code: get('code').value});
    button.disabled = false;
  };
  get('send').onchange = () => {
    get('text').placeholder = get('send').elements.kind.value === 'task' ? 'Zyros ne yapsın?' : 'Günlüğe eklenecek not';
  };
  get('send').onsubmit = async event => {
    event.preventDefault();
    const button = get('send').querySelector('button');
    button.disabled = true;
    await send(get('send').elements.kind.value, {text: get('text').value});
    button.disabled = false;
  };
  get('disconnect').onclick = () => send('disconnect');
  window.addEventListener('pagehide', () => close('Bağlantıyı masaüstünden yeniden aç.'));
})();
