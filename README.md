# Zyros

Windows bilgisayarını sesle yöneten, görevleri araçlarla gerçekten yapan ve kendine yeni yetenekler yazabilen kişisel yapay zekâ asistanı.

## Başlatma

- `baslat.bat`: HUD penceresi + mikrofon + ses.
- `.venv\Scripts\python.exe -m zyros --text`: yalnız terminalde yazılı sohbet (test için).
- `.venv\Scripts\python.exe -m zyros --no-voice`: pencere açılır, mikrofon ve ses kapalı.

## Kullanım

- **"Zyros, …"** diyerek komut ver. Örnekler: "Zyros, Spotify'ı aç", "Zyros sesi yüzde 30 yap", "Zyros masaüstündeki pdf'leri Belgeler'e taşı".
- Yalnızca **"Zyros"** dersen "Efendim?" der ve sonraki cümleni dinler.
- Zyros yanıt verdikten sonra 10 saniye boyunca uyandırma kelimesine gerek kalmadan dinlemeye devam eder.
- **Ctrl+Alt+Z**: konuşmayı keser ve dinlemeye başlar.
- **"dur" / "sus"** (yazılı/dinlerken), **Ctrl+Alt+Z** veya HUD durdur düğmesi: konuşmayı keser. **"yeni konuşma"**: konuşma geçmişini sıfırlar. (Zyros konuşurken yankıyı önlemek için mikrofon kapatılır; konuşmayı sesin ortasında kesmek için Ctrl+Alt+Z veya HUD düğmesini kullan.)
- HUD'daki yazı kutusundan yazarak da komut verebilirsin.

## Ekranı görme

- `list_screen_elements`: Windows UI Automation ile penceredeki tıklanabilir/yazılabilir öğeleri (`düğme`, `sekme`, `metin kutusu`, `bağlantı`) kesin `(x, y)` koordinatlarıyla anında listeler.
- `read_screen_text`: Windows'un yerleşik çevrimdışı OCR motoruyla (`Windows.Media.Ocr`) ekrandaki yazıları birebir metin ve koordinat olarak okur; görsel desteği olmayan yerel modellerde de çalışır.
- `locate_on_screen`: sırasıyla UIA adı, OCR metni, Set-of-Mark numaralı kutular ve gerekirse 2 aşamalı yakınlaştırmalı görüntü algılama (`box_2d` crop & zoom) ile hedef koordinatı bulur.
- `look_at_screen`: ekran görüntüsü alıp görsel durumu sorar veya tıklama sonrası doğrular. Varsayılan alan Zyros dışındaki en öndeki penceredir (`area: "screen"` tüm ekran). Zyros'un kendi penceresi yakalamaya girmez. Görsel modeller (Gemini, Claude veya `mmproj-*.gguf` bulunan yerel model) JPEG ile hızlandırılır.

## Yerel model seçimi

**Ayarlar → Yerel model** listesi `E:\QairaData\models` ve `E:\QairaData\EXMODELS` klasörlerindeki `.gguf`
modellerini gösterir (klasörler `ZYROS_MODEL_DIRS` ile değiştirilebilir, `;` ile ayrılır). Başka bir yerdeki model
**Dosya seç…** ile eklenir. Seçim `data/prefs.json`'a kaydedilir; model değişince llama-server yeni modelle yeniden
başlar. `--fit` modelin GPU belleğine sığmayan kısmını RAM'e koyar. Araç çağırmayı destekleyen modeller
(Qwen 3, Qwen 2.5, Llama 3.x, Gemma, Phi-4) en iyi sonucu verir.

## Ekran kilidi

Zyros fare, klavye veya pencere odağıyla iş yaparken (uygulama/adres açma, yazma, tuşa basma, tıklama,
pencere değiştirme ve bunları kullanan öğrenilmiş yetenekler) senin fiziksel fare ve klavyen geçici olarak
kilitlenir; böylece araya girip işi bozamazsın. Zyros'un kendi tuş ve tıklamaları çalışmaya devam eder.

- Görev bitince, onay sorulurken veya son ekran işleminden 2 dakika sonra kilit kendiliğinden açılır.
- Acil durumda **Esc'ye art arda 3 kez** bas; kilit açılır ve o görev boyunca yeniden kilitlenmez.
- Ctrl+Alt+Del her zaman çalışır. Yönetici izni gerekmez.

## Onay kuralı

Silme ve ödeme işlemleri onayın olmadan çalışmaz. Zyros soruyu sesli sorar. "Evet" ya da "hayır" diyerek veya HUD'daki düğmeyle yanıt verebilirsin. 45 saniye içinde yanıt gelmezse işlem iptal edilir.

- Dosya silme, dosyaları geri dönüşüm kutusuna gönderir; kalıcı olarak silmez.
- PowerShell ve Python komutları, web adresleri ve yazdırılan metinler silme/ödeme işaretleri için taranır (`zyros/safety.py`).
- Öğrenilmiş bir yeteneğin kodunda silme veya ödeme adımı varsa, kaydedilmeden önce ve her çalıştırmada onay istenir.

Diğer her işi (uygulama açma, komut çalıştırma, dosya yazma, paket kurma vb.) Zyros sormadan yapar.

## Kendini geliştirme

1. **Hafıza** (`data/zyros.db`): Zyros, ona kendinden veya tercihlerinden bahsettiğinde bunu kendiliğinden kaydeder ve sonraki konuşmalarda kullanır.
2. **Yetenek üretme** (`skills/`): Mevcut araçlarla yapamadığı bir işle karşılaşınca:
   1. Gerekirse paket kurar (`install_package`).
   2. Kendi Python kodunu yazar (`create_skill`).
   3. Kodu ayrı bir süreçte dener; test başarısız olursa kodu düzeltip tekrar dener.
   4. Çalışan kodu `skill_<ad>` adıyla kalıcı bir araç olarak kaydeder.

   Yetenekleri güncellerken eski sürüm `skills/.history/` klasörüne yedeklenir. Zyros kendi çekirdek kodunu değiştirmez.

## Beyin

| Seçenek | Ne zaman | Not |
|---|---|---|
| Claude (`claude-opus-5-5`) | Yalnızca `ZYROS_BRAIN=claude` ile | En akıllı seçenek; kendi kodunu yazmada en başarılısı. Kullanım başına ücretlidir. |
| Gemini 4 Hydrogen | HUD'da **Ayarlar** → Gemini, anahtarı orada gir | Ücretsiz katmanda çalışır (hız sınırlı). Yerelden hızlı ve akıllı; internet ister. Ücretsiz katmanda istemler Google tarafından ürün geliştirmede kullanılabilir. |
| Yerel model (varsayılan gemma-4 E4B) | Varsayılan; **Ayarlar**'dan istediğin `.gguf` modeli seç | Ücretsiz ve çevrimdışı çalışır. Daha yavaştır (yanıt başına yaklaşık 7–40 sn) ve karmaşık işlerde daha zayıftır. |

Varsayılan beyin ücretsiz yerel modeldir. HUD'daki **Ayarlar** düğmesiyle yerel ve Gemini arasında geçiş yapılır; seçim `data/prefs.json`'a, Gemini anahtarı Windows Kimlik Bilgisi Yöneticisi'ne ("Zyros" adıyla) kaydedilir, `.env`'e yazılmaz. Claude ancak `.env` içinde `ZYROS_BRAIN=claude` yazılırsa kullanılır. Ayarlar için `.env.example` dosyasına bak.

Model ve ses dosyaları Qaira'dan (`E:\QairaData`) okunur, kopyalanmaz:
- **Yerel model:** llama.cpp ve gemma-4.
- **Konuşma tanıma:** faster-whisper small.
- **Ses:** Piper Fahrettin.

## Geliştirme

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Proje yapısı:
- `zyros/app.py`: orkestratör.
- `zyros/brain/`: Claude, Gemini ve yerel model.
- `zyros/tools/`: araçlar.
- `zyros/skills.py`: yetenek üretme.
- `zyros/voice/`: konuşma tanıma, seslendirme, uyandırma kelimesi.
- `zyros/hud/`: arayüz.
