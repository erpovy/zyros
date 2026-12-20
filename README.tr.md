[English](README.md) · **Türkçe**

<p align="center">
  <img src="zyros/hud/zyros-logo.svg" alt="Zyros" width="260">
</p>

# Zyros

### Dil ve ses seçimi

Kaynak sürümünde Ayarlar → Language / Dil seçeneğinden Windows, Türkçe veya English seçip Zyros’u yeniden başlatın. İngilizce konuşma için çok dilli Whisper ve Piper Lessac sesini kurun. Bazı gelişmiş paneller ve araç yanıtları henüz Türkçedir.

### Spotify masaüstü denetimi (kaynak sürümü)

Windows'ta Spotify masaüstü uygulamasına giriş yap ve arama sonuçlarının görünebilmesi için pencereyi açık tut. “Spotify'da Linkin Park Numb çal”, “Spotify'ı duraklat”, “Spotify'da devam et” veya “Spotify'da ne çalıyor?” komutlarını dene.

Zyros aramada eşleşen oynat düğmesini kullanır. Windows medya hizmeti çalışmıyorsa oynatmayı doğrulayamaz. Komutu tekrarlamadan önce Spotify'ı kontrol et. Doğrudan Spotify bağlantıları yalnızca ilgili sayfayı açar.

### 3.0 çalışma alanı

Saatten veya `/merkez` ile açılır. Sesli kullanımda “Zyros çalışma alanını aç” veya “Zyros görevleri aç” diyebilirsin. Mini görünümde 25 dakikalık sayaca tekrar basarak sıfırlayabilirsin.

- Proje notları sohbetle saklanır ve o sohbetin model bağlamına girer. Gizli bilgi ekleme. Planla sekmesinde adımları göndermeden önce incele.
- Dosyalar sekmesinde en fazla 6 dosya (her biri 50 MB) seçip incelemeyi başlat. İki dosya aynı anda okunabilir. Ek onay gerektiren işlemler arka planda reddedilir. Görsel içerik için yerel görsel model gerekir. Model yoksa yalnızca piksel dağılımından tahmin yapılır. Sonuçlar geçicidir. Word raporuna aktarılabilir.
- Web sekmesi en fazla beş sorgu gönderir. Gmail, Google Takvim ve Outlook seçenekleri tarayıcıda taslak açar. Bilgiler URL içinde iletilir ve geçmişte kalabilir. Gönderme ve kaydetme sağlayıcının ekranında yapılır.
- Model seçimindeki aylık sınırlar yerel sayaç, bildirilen token ve girilen fiyatlara dayanır. Devam eden istek sınırı aşabilir. Bu değerler sağlayıcı faturası yerine geçmez.
- Görünüm sekmesinden kartları ve dört yerleşik temayı seçebilirsin. Ekran izleme isteğe bağlıdır.

Windows bilgisayarını sesle yöneten, görevleri araçlarla gerçekten yapan ve kendine yeni yetenekler yazabilen kişisel yapay zekâ asistanı.

## Başlatma

- `baslat.bat`: HUD penceresi + mikrofon + ses. (Başka bir bilgisayarda `.venv` yoksa veya uyumsuzsa Python 3.10+ ile `.venv` ortamını otomatik oluşturup `requirements.txt` paketlerini kurar.)
- `.venv\Scripts\python.exe -m zyros --text`: yalnız terminalde yazılı sohbet (test için).
- `.venv\Scripts\python.exe -m zyros --no-voice`: pencere açılır, mikrofon ve ses kapalı.

### Başka bilgisayarda çalıştırma

1. Hedef bilgisayarda **Python 3.10+** (önerilen 3.11) kurulu olduğundan emin olun.
2. Proje klasöründe `baslat.bat` dosyasını çalıştırın; `.venv` otomatik oluşturulup bağımlılıklar kurulur. (Eski bilgisayardan kopyalanan `.venv` klasörünü taşımayın.)
3. `E:\QairaData` modelleri bu bilgisayarda yoksa Zyros yine de açılır; sağ üstteki **Ayarlar** simgesinden **Gemini** API anahtarı girebilir veya o bilgisayardaki yerel `.gguf` model dosyasını seçebilirsiniz.

### Model İndirme Bağlantıları

| Bileşen | Ne işe yarar | İndirme bağlantısı | Not |
|---|---|---|---|
| **Gemini API Anahtarı** | İndirmesiz bulut beyin | https://aistudio.google.com/apikey | Ücretsiz anahtarı **Ayarlar → Gemini** alanına yapıştır. |
| **Gemma 4 E4B (GGUF + mmproj)** | Çevrimdışı yerel beyin | https://huggingface.co/ggml-org/gemma-4-E4B-it-GGUF | `Q4_K_M.gguf` + görsel destek için `mmproj*.gguf` birlikte indirilir. |
| **llama.cpp (`llama-server.exe`)** | Yerel model sunucusu | https://github.com/ggml-org/llama.cpp/releases | Windows CUDA/Vulkan sürümünü indirip `ZYROS_LLAMA_SERVER` ile göster. |
| **Whisper Small** | Ses tanıma (hızlı) | https://huggingface.co/Systran/faster-whisper-small | Klasör içeriğini (`model.bin` dahil) `ZYROS_ASR_DIR` içine koy. |
| **Whisper Large-v3-Turbo** | Ses tanıma (yüksek doğruluk) | https://huggingface.co/deepdml/faster-whisper-large-v3-turbo-ct2 | Türkçe doğruluğu en yüksek model. |
| **Piper Türkçe Sesleri** | Çevrimdışı Türkçe konuşma | https://huggingface.co/rhasspy/piper-voices/tree/main/tr/tr_TR | Seçilen sesin `.onnx` ve `.onnx.json` dosyaları birlikte indirilmelidir. |
| **ZONOS3-Mini** | Doğal Türkçe TTS (isteğe bağlı) | https://huggingface.co/Zyphra/ZONOS3-Mini | Kurulum için `scripts/setup_zonos3.ps1` kullanılabilir. |

## Kullanım

- **"Zyros, …"** diyerek komut ver. Örnekler: "Zyros, Spotify'ı aç", "Zyros sesi yüzde 30 yap", "Zyros masaüstündeki pdf'leri Belgeler'e taşı".
- Yalnızca **"Zyros"** dersen "Efendim?" der ve sonraki cümleni dinler.
- Zyros yanıt verdikten sonra 10 saniye boyunca uyandırma kelimesine gerek kalmadan dinlemeye devam eder.
- **Ctrl+Alt+Z**: konuşmayı keser ve dinlemeye başlar.
- **"dur" / "sus" / "iptal et"** (yazılı/dinlerken), **Ctrl+Alt+Z** veya HUD **İptal/Durdur** düğmesi: hem konuşmayı hem de o an çalışan görevi/model yanıtını iptal eder. **"yeni konuşma"**: konuşma geçmişini sıfırlar. (Zyros konuşurken yankıyı önlemek için mikrofon kapatılır; konuşmayı sesin ortasında kesmek için Ctrl+Alt+Z veya HUD düğmesini kullan.)
- HUD'daki yazı kutusundan yazarak da komut verebilirsin.
- **Önce Planla** modu yalnızca istemle değil araç düzeyinde de kilitlidir: sistem/dosya değiştiren araçlar sen planı onaylayana kadar engellenir.
- **Ayarlar → Sistem ve başlangıç** altından pencere kapatılınca sistem tepsisine küçültme ve Windows açılışında otomatik başlatma açılabilir; ZONOS3-Mini seçiliyse kurulu sunucu (`zonos3-server.exe`) otomatik başlatılır.

## Görev merkezi

Üst çubuktaki saat simgesini kullan, **Ctrl+Shift+J** tuşlarına bas veya sohbete `/görevler` yaz.

| Bölüm | Ne yapabilirsin? |
|---|---|
| Görevler | Geçerli sohbetteki son 100 kaydı, adımları, süreyi ve varsa tahmini ücreti gör. Sıradaki işleri iptal et, çok adımlı akışları adımlar arasında duraklat ve devam ettir. |
| İş akışları (`/akış`) | Yeni dosya, dosya değişikliği, saat, uygulama açılışı veya sistem eşiği seç. Gün, saat ve dosya adına göre koşul ekle. Gece yedeği ve fatura ayırma şablonlarıyla başlayabilirsin. |
| Bilgi tabanı (`/belgeler`) | Sadece seçtiğin klasörleri dizine ekle. Belge, kod ve metin içeren PDF sonuçlarındaki kaynak yoluna, sayfaya veya bölüme bak. Değişikliklerden sonra dizini yenile. |
| Ekran ve ses | Oturum için pencere bağlamını, yerel OCR ve hata açıklamasını aç. “Burada ne yapabilirim?” veya “Ekrandaki hatayı açıkla” diye sor. Piper ses profilini, hızını ve yankı azaltmayı ayarla. |
| Model seçimi | İş, oyun, tasarım, yazılım veya kişisel profili seç. Donanım önerilerini incele, uyarlamayı ve boşta kalınca modeli bellekten çıkarmayı ayarla. Fiyatları milyon token başına USD girersen görev ücreti tahmin edilir. |
| Yetenek mağazası (`/mağaza`) | 46 yerleşik yeteneği ara, devre dışı bırak veya aç. Yerel ZIP paketinin kodunu, izinlerini ve sürümünü incele. Daha yeni sürümü kur veya kayıtlı sürüme dön. |
| Mobil kontrol | Güvendiğin yerel ağdaki telefonla tek kullanımlık kod üzerinden eşleş. Görevleri bilgisayarda onayla. Sonucu paylaşmak ayrıca onay ister. Seçtiğin günlük notlarını iki yönde aktar. |
| İzinler ve sürüm | Araç, MCP bağlantısı ve uygulama için sor, izin ver veya engelle seçeneklerini kullan. Uygulama içi güncelleme sırasında yedek alınmışsa önceki sürüme dönebilirsin. |

Windows paketinde güncelleme veya geri alma sonrasında Zyros, `Zyros.exe --version` çıktısını beklenen sürümle karşılaştırır. Komut 30 saniyede tamamlanmazsa, hata verirse veya sürüm eşleşmezse önceki `Zyros.exe` ve `_internal` klasörünü geri yüklemeyi dener. Bu kontrol arayüzün açılmasını sınamaz. Sonuç yeniden açılışta gösterilir.

### Hafıza ve yarım kalan işler

- Zyros, modele yanıt hazırlarken eski kayıtlar dahil komutla ortak sözcükleri olan bilgileri öne çıkarır. Eşitlikte tercihlere, isme ve etkin projeye öncelik verir. Her komutta en fazla 12 kayıt ve toplam 3.000 karakter kullanır. Bu sınır kayıtları silmez.
- Bir adımın sonucu ve ilerleme bilgisi birlikte kaydedilir. Dosya yazma gibi bir işlem sırasında uygulama kapanır ve sonuç kaydedilemezse aynı işlemin tekrarlanmasını önlemek için **Devam et** kapatılır. İşlemin sonucunu kontrol edip kalan adımları yeni bir görev olarak başlatabilirsin.

- Otomasyonlar Zyros açıkken çalışır. Rutin öğrenme kapalı başlar. Açarsan sık tekrarlanan destekli adımları sayar ve önerir. Öneri ancak kaydedince otomasyona dönüşür.
- Bir kesintiden sonra akışı açıp son işlemi kontrol et. **Devam et** ilk tamamlanmamış adımdan başlar. Ekli komutlar ve değişiklik yapan bir aracı başlatmış sohbet komutları otomatik tekrara uygun değildir.
- Sonuç ve işlemler alanından tek dosya taşımalarını ve en fazla 2 MB olan dosyaların üzerine yazma işlemlerini geri alabilirsin. Sonradan değiştirilen dosya korunur. Gözcülerin toplu taşıma kaydına İş akışları bölümünden ulaşabilirsin.
- Görevler ve geri alma için gereken önceki dosya içerikleri yerel veri klasöründe `tasks.sqlite3` içinde saklanır. Sohbeti silmek ilgili görev kayıtlarını da siler. Kurulu sürüm varsayılan olarak `%LOCALAPPDATA%\Zyros\data`, taşınabilir sürüm uygulamanın yanındaki `data` klasörünü kullanır.
- Sürüm geri alma uygulama dosyalarını kapsar. Model, veri, ayar ve kullanıcı yeteneklerini korur. Windows'un kurulum bilgileri son yüklenen kurulum paketinin sürümünü gösterebilir.

### Gizlilik ve bağlantılar

- Elle seçimde istekler seçili modele gider. Bulut modeline ekler, konuşma geçmişi, bellek ve araç sonuçları ulaşabilir. Otomatik seçimde ekler ve hassas olarak algılanan istekler yerelde kalır. Algılama yanılabilir. Özel belgeler için **Yalnızca yerel model** seçeneğini kullan. İnternet kullanan araçların izinlerini ayrıca yönet.
- Ekran yardımının canlı izleme ve modelle bağlam paylaşma izinleri oturum sonunda sıfırlanır. Sohbette çağrılan ekran araçlarının izinlerini ayrıca ayarla. Ekran çevirisi, onayınla OCR metnini Google Çeviri'ye gönderir.
- Mobil erişim kapalı başlar. Telefonun tarayıcısındaki geçici HTTPS sertifikasının SHA-256 parmak izini masaüstündekiyle karşılaştır. Doğrulayamıyorsan oturumu kapat. Eşleşme kodu iki dakika, bağlantı otuz dakika geçerlidir.
- İlk HTTPS kontrolünde sertifika doğrulanamazsa Zyros aynı adresi ayrı bir WebView2 penceresinde denetler. Yalnızca bu oturumda üretilen sertifikanın SHA-256 parmak izi birebir eşleşirse doğrulama başarılı olur. Her iki kontrol de başarısızsa yalnızca bilgisayara açık oturum kapanır. Telefon için Mobil kontrol panelinde Ethernet veya Wi-Fi adresini seç. Yerel denetim uyarı verirse telefonun tarayıcısındaki sertifika ayrıntılarından SHA-256 parmak izini masaüstüne gir. Eşleşene kadar kod gizlenir ve sunucu eşleştirmeyi reddeder. Parmak izini göremiyorsan veya eşleşmiyorsa bağlantıyı kapat. Güvenlik yazılımını kapatma.
- Yetenek ZIP'i en fazla 1 MB olabilir. `meta.json` ve `skill.py` dosyalarını doğrudan köke veya yetenek adını taşıyan bir klasöre koy. Güncellemelerde `version` tam sayısını artır. Yetenek kodu ayrı bir Python sürecinde kullanıcı yetkileriyle çalışır. Yalnızca kaynağına güvendiğin kodu kur.

### Yeni yetenekler

| Kullanım | Gereken bileşenler ve kapsam |
|---|---|
| Excel ve Word | XLSX analizi, formül ve grafikler, DOCX oluşturma ve biçimlendirme. Düzenlenen dosyalar yeni kopyaya yazılır. |
| E-posta ve toplantı | EML taslağı oluşturma, yerel EML veya salt okunur IMAP özeti. Yerel Whisper ile kayıt dökümü ve metinden görev çıkarma. Mikrofon kaydı için katılımcıların izni gerekir. |
| GitHub ve kod inceleme | Git ile durum, hazırlanmış değişiklikleri commit etme ve push. GitHub CLI ile mevcut uzak etiketten sürüm yayımlama. Python kodunu çalıştırmadan inceleme ve hata açıklama. |
| Tarayıcı | Web araması ve adres açma. Sekme listesi, sayfa okuma ve boş metin alanlarına yazma için mevcut bir yerel WebDriver oturumu gerekir. Form gönderilmez. |
| Yedek ve kopya dosyalar | İçerik değiştiğinde yeni bir ZIP yedeği oluşturma ve geri yükleme. Yinelenen dosyaları önizleme, ayrı klasöre taşıma ve geri alma. |
| Medya ve ekran çevirisi | Ses ve video kesme, sıkıştırma ve dönüştürmede FFmpeg komutu yoksa paket içindeki PyAV kullanılır. Görsellerde ve ekran bölgelerinde Windows OCR kullanılır. |
| Ağ ve oyun | Ağ bağdaştırıcısı sayaçları ve bağlantı kalitesi. Seçilen oyun işleminin önceliğini geçici yükseltme ve eski değere dönme. |
| Akıllı ev ve 3B baskı | Home Assistant durumları ve onayla ışık, fan veya anahtar kontrolü. STL boyut, alan, hacim analizi ve OctoPrint durum sorgusu. |

İsteğe bağlı bağlantıların değişkenlerini `.env.example` içinde bulabilirsin. Kimlik bilgilerini sohbete veya sürüm kontrolüne ekleme.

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

MCP araçları ilk kullanımda onay ister. Sunucu yapılandırması değişirse önceki araç izni yeni bağlantıya aktarılmaz. Uygulama kuralları adla açma, odaklanma ve etkin pencereyle etkileşimi kapsar. Betik ve sistem komutu izinlerini ayrıca ayarla. Hassas işlemlerdeki zorunlu onaylar araç izninden bağımsızdır.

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

Windows'ta testleri çalıştırmak için

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

PyInstaller ve Inno Setup 6 kuruluysa aşağıdaki komut testleri çalıştırır, uygulamayı derler ve paket kontrollerini yapar. `scripts/verify_release.py` EXE içindeki modülleri kaynak kodla, ZIP içindeki dosyaları derleme çıktısıyla karşılaştırır. Kurulum EXE'si, taşınabilir ZIP ve SHA-256 listesi `dist/release/v<sürüm>/` altında oluşur. Inno Setup yoksa sadece taşınabilir paket ve doğrulama listesi üretilir.

```powershell
.\scripts\build_release.ps1 -Versioned
```

### GitHub Actions ile Windows yayını

**Actions → Windows packages → Run workflow** ile Windows derlemesini elle deneyebilirsin. Akış testleri çalıştırır, paketleri doğrular ve temiz bir Windows çalıştırıcısında kurulum EXE'sini dener. Üç çıktı işin **Artifacts** bölümünde görünür.

Yeni sürüm için `zyros/version.py` içindeki sürümle eşleşen bir etiket gönder. Örneğin sürüm `2.0.1` ise etiket `v2.0.1` olmalı. Etiket gönderimi doğrulanmış dosyalarla bir Release taslağı oluşturur. Taslağı GitHub Releases sayfasında inceleyip yayımlayabilirsin.

Proje yapısı:
- `zyros/app.py`: orkestratör.
- `zyros/brain/`: Claude, Gemini ve yerel model.
- `zyros/tools/`: araçlar.
- `zyros/skills.py`: yetenek üretme.
- `zyros/voice/`: konuşma tanıma, seslendirme, uyandırma kelimesi.
- `zyros/hud/`: arayüz.

## Lisans

Zyros kodu [MIT](LICENSE) lisanslıdır. Üçüncü taraf modeller ve bağımlılıklar kendi lisanslarına tabidir.
