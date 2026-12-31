# KartAI BRS Asistanı: kararlar

KARTAI'den ayrı bir uygulama (kullanıcı kararı, 2026-12-29).

## Girdiler
- Model: sunucu adresi, model adı, API anahtarı.
- KARTAI şematik analiz JSON'u, datasheet JSON klasörü.
- İyi / kötü örnek listesi (.xlsx: Arayüz, Bölüm, Kötü Örnek, İyi Örnek, Ek Bilgi, BRS Generation; sütun sırası önemsiz,
  Arayüz ile son ikisi isteğe bağlı). Arayüz (Power, Ethernet…) kuralın hangi devre ailesiyle ilgili olduğunu modele söyler.
  Arayüzü yazılı, bölümü boş ya da "-" olan satırın bölümü arayüzün adıdır. Ek Bilgi açıklama ya da koşul olabilir ("Kart üzerinde
  akıllı bir komponent bulunuyor/bulunmuyor": FPGA, CPLD, MCU, işlemci, SoC). Yalnız kötü örneği olan satır da kuraldır; doğrusu yazılır.
  "BRS Generation" o maddeyi yazarken dikkat edilecekleri söyler ve modele o bölümün talimatı olarak verilir. Koda gömülmez, uygulamada yüklenir.
- Dolu örnek BRS isteğe bağlı; yalnız yapı ve cümle kalıbı alınır, değerleri yeni karta kopyalanmaz.

## Kararlar
- Çıktı, kullanıcının boş BRS'sindeki başlıkların altının doldurulmasıdır (`outline.py`).
- 3. bölümün başlıkları (3.2 ve sonrası) kartın bloklarından gelir; yazmadan önce kullanıcı onaylar.
- Çıktı biçimi: Excel (şablondaki 17 sütun) ve Word.
- Dil uygulamada seçilir: İngilizce ("The board shall…") ya da Türkçe.
- Güç arayüzü değerleri dönüştürücü datasheet JSON'undan gelir. Akım maddesine entegrenin kapasitesi pay düşülmeden
  yazılır, "kapasiteden türetildi, onayla" işaretiyle kullanıcıya sunulur; kaynağı Notes sütununda durur.
- Hesap ve tabloları kod, cümleleri model yazar. Dayanağı olmayan sayı TBD.

Excel sütunları: ReqID, metin, ExportType, Feature, Source, Safety, HwSwCommon, VerMethodLevel, AccTestCriteria,
Rationale, Status, Priority, RiskLvl, Risk, KeyParam, Notes, Links.

## Modelle yazım (kullanıcı kararları, 2026-12-29) (`writer.py`, `prompts.py`, `facts.py`)
- Excel'deki her satır bir kuraldır. Önce kartta karşılığı var mı diye sorulur (8'erli gruplar, kartın özeti, raylar, konnektöre
  çıkan hatlar, hesaplar); model dayanak gösterir, kod dayanağın gerçek olduğunu denetler. Karşılığı yoksa madde yazılmaz ve
  nedeni Yazım ekranındaki "Kurallar" tablosunda görünür. Bölümü "Genel" ya da boş satır kural değil, genel yazım talimatıdır.
- Datasheet incelemesi bütün arayüzler içindir, yalnız güç için değil (kullanıcı kararı, 2026-12-31). Özetten "karşılığı yok" denen kural,
  o arayüzün parçalarının bütün datasheet bilgisiyle yeniden sorulur (parçalar kodla bulunur, `_FAMILY`; kartta o arayüzün parçası yoksa
  sorulmaz) ve incelenen parçalar nedende yazar. Yazarken bloktaki öbür parçaların ve hattın öbür ucundaki entegrelerin datasheet'i de
  gider (`related_datasheets`); asıl parçaların tam bilgisi sığmıyorsa önce kurallar ve hedefler bölünür, kısaltma son çaredir.
- Yer: Excel'deki bölüm bir BRS başlığıysa orası; konnektörden giren güç 2.2; kalanı devrenin bloğunun bulunduğu 3.x başlığı.
- Dış konnektöre çıkan rayda gerilim + tolerans + akım, çıkmayanda gerilim + tolerans yazılır. Konnektöre ulaşma kodla bulunur
  (ferrit, bobin, sigorta, 0 Ω ve en fazla 1 kΩ seri dirençten geçilir).
- TBD en aza indirilir (kullanıcı kararı, 2026-12-30). Datasheet'in tamamı (özellikler, pinler, notlar) kullanılır. Kod, eşiklerin
  toleranslı değerini, girişin çalışma aralığını, akım ve güç üst sınırını, ortak ortam sıcaklığını (4. bölüm) hesaplar (`derive.py`).
  Yazımdan sonra TBD kalan maddeler için arama turu yapılır: her doldurulan değerin kaynağı kodla denetlenir ve onaya sunulur; verisi
  olmayan isteğe bağlı koşul cümleden çıkarılıp notta söylenir. Kalan TBD'nin nedeni (sistem kararı / datasheet'te yok) işarette
  yazar. Değer uydurulmaz.
- Hesap kodda: gerilim bölücüden koruma/etkinleştirme seviyesi, akım algılama direncinden akım sınırı ("hesaplandı, onaylayın").
- Denetim: birimli her sayı verilen kart verisinde olmalı; örnekten kopyalanan değer, kalan yer tutucu, belirsiz ifade, kartta
  olmayan parça ya da sinyal aralığı (`AD_[0:5]`), örnekteki kart/konnektör adı, İngilizce maddede Türkçe metin düzeltme turuna gider (en fazla 3), düzelmezse maddede "Düzeltin: …" işareti kalır, metin değiştirilmez.
- Kart seviyesi denetimler (`limits.py`): dayanım maddesi hattaki bütün parçaların gerilim sınırına uymalı; konnektörle entegre
  arasında seri direnç varsa giriş eşiği, dönüştürücü başka dönüştürücüyü de besliyorsa akım, verisi olmayan LED/kesme davranışı ve
  aynı başlıktaki benzer madde işaretlenir. Hiçbir maddede geçmeyen konnektör hatları Yazım ekranında ve Günlük'te listelenir.
- Datasheet yazımı değişebilir: eşik "UV eşik", "VUV(th)", "Undervoltage…", gerilim sınırı "Absolute Maximum > VCC", "VDS" gibi
  adlardan da tanınır; başka pinin sınırı alınmaz. Bölücü ray listesinde olmayan MOSFET arkası nette de hesaplanır. Analizde
  nominal gerilim yoksa regülatör hesabından, o da yoksa net adından (5VDC_PRI → 5 V) alınır ve onaya sunulur.
- Her TBD'nin nedeni maddenin notunda durur: datasheet'te eksik değer ya da sistem kararı (gerçek kart denemesinden, 2026-12-30).
- JTAG/debug konnektöründeki ve LED'li RJ45'teki besleme pini çıkış sayılmaz; yük akımı yazılmaz.
- Kuralı olmayan fonksiyonel başlıklar kart verisinden genel kalıpla yazılır ve işaretlenir. Kuralı olan başlıkta da kuralların
  değinmediği işlevler (enable, kesme, uyarı hattı…) aynı yolla sorulur; yalnız güç başlıkları bunun dışındadır. 1.1, 1.2, 3.1 metinleri ve 1.4
  kısaltmaları da modelle yazılır. 1.3, 4, 5, 7, 8 bölümleri örnek BRS okununca gelecek.
- Dayanıklılık: istek girdi bütçesine göre kısalır ya da parça gruplarına bölünür; kesilen cevap sürdürülür, tekrar kırpılır;
  düşünmede sınırı dolduran iş ikiye bölünür; başarısız iş 20 ve 60 sn sonra yeniden denenir; 401/403/404 hemen durdurur.
- Biten her model cevabı ve taslak (başlık, madde, onay) ayar klasöründe `calisma/<kart özeti>/` altında saklanır.

## Çıktı (`export.py`)
- Excel ve Word aynı satır listesinden üretilir. Dosya adı `<kart>_BRS_<tarih_saat>`; var olan dosyanın üzerine yazılmaz.
- Otomatik kayıt (kullanıcı kararı, 2026-12-31): yazım bitince seçili biçimler, gözden geçirme bitince raporu çıktı klasörüne kaydedilir.
  Klasör seçilmemişse Belgeler'de "KartAI BRS" açılır. Başarısız iş varsa ve "Hızlı kontrol"de otomatik kayıt yapılmaz.
- Çıkarılmayan her madde yazılır; onaylanmayan Excel'de Status "Draft", Word'de "(Draft)" / "(Taslak)" işaretlidir.
- Madde no `BRS-001`… belge sırasıyla; çıkarılan madde de numara tüketir, kalanların numarası kaymaz.
- Excel: başlıklar da satırdır (ExportType "Heading"). Notes: dayanak, kural satırı, onaysızsa kontrol nedeni. Tablolar
  "Tables" sayfasında, yeri Notes'ta. Kaynağı olmayan sütunlar maddelerde TBD (Feature, Source, Safety, HwSwCommon…).
- 1.3.1 ve 1.3.3'e maddelerde anılan standartlar (MIL-STD, IEEE, ARINC, USB…) kodla listelenir; başlık ve revizyon TBD.
- İçeriği olmayan bölüme TBD yazılır. 10. bölümün matrisi maddelerden çıkar; yöntem ve ölçüt TBD.
- Başlığı belgede olmayan madde yazılmaz, Çıktı ekranı bunu söyler.

## Blok şeması (`diagram.py`, kullanıcı isteği)
- 3.1'e konur: konnektörler, seçili 3.x blokları ve aralarındaki arayüzler. Netlistten kodla çizilir, model karışmaz.
- Arayüz adı net adından (CAN, SPI, RS-422…); tanınmayan tek sinyal kendi adıyla, çoğu "n signals" diye yazılır.
- Seri direnç/ferrit/sigortadan geçilir (`facts.py` kuralı). Kuplaj kondansatörü, trafo ve ortak mod bobininden yalnız
  Ethernet, USB, PCIe, SGMII gibi hızlı hatlarda geçilir. Adsız hat, entegre pininin datasheet adından ya da USB konnektöründen tanınır.
- "interface" türü blok Başlıklar'da işaretli olmasa da bağlantısı varsa numarasız çizilir (kullanıcı isteği).
- Kart özeti kullanılır (kullanıcı isteği): sinyal okunun yönü blokların `signal_flow` metnindeki "J1 → U3" zincirinden, adsız
  konnektör hatlarının arayüz adı bloğun adından/işlevinden gelir. Özet yeni bağlantı ekleyemez; bağlantı netlistte olmalı.
- Karta giren, karttan çıkan ve bir güç bloğundan öbürüne giden besleme kırmızı okludur; tüketici blokların beslemesi gösterilmez.
  Hattı yalnız ESD koruması olarak tutan blok, konnektörle asıl blok arasında çizilir.

## Gözden geçirme (kullanıcı isteği, 2026-12-29) (`checks.py`, `brs_html.py`, `reviewer.py`)
- Girdi: hazır BRS (HTML) ya da uygulamada yazılan BRS; şematik analiz (Girdi ekranı); kural listesi (Sınıflandırma, Kötü Örnek,
  İyi Örnek, BRS Check Requirement, BRS Check Design, BRS Generation, Doğrulama Yöntemi, doğrulama ölçütü).
- Yazma ve gözden geçirme aynı Excel'i kullanır, Girdi ekranında bir kez seçilir (kullanıcı kararı). Bölüm ile Sınıflandırma aynı sütun sayılır.
- Asıl kontrol "BRS Check Requirement" ile yapılır. Kart yüklüyse "BRS Check Design" ile şematik ve datasheet karşılaştırması da
  yapılır (kapatılabilir); model dayanak gösterir, kod dayanağı denetler. Veri yetmiyorsa "doğrulanamadı" denir.
- Şematik analiz ve datasheet birlikte değerlendirilir (kullanıcı kararı, 2026-12-31): hat adı geçmeyen maddede kuralın arayüzündeki
  parçalar incelenir, veri sığmıyorsa maddeler bölünür, eksik gereksinim araması da datasheet'lerle ikinci kez yapılır.
- Her maddeye en çok 5 kural eşlenir (kullanıcı onayı); hangi Excel satırlarına göre kontrol edildiği ekranda ve raporda görünür.
- Kod kontrolleri modelsiz de çalışır ("Hızlı kontrol"). Maddeye eşlenmeyen ama kartta karşılığı olan kural "eksik gereksinim
  olabilir" diye, hiçbir maddede geçmeyen konnektör hatları ayrıca listelenir.
- BRS değiştirilmez; önerilen metin özgün maddede olmayan değer içeremez (TBD). Sonuç Excel raporuna yazılır; her madde tek
  satırdır, bulguları aynı hücrede numaralıdır (kullanıcı isteği). Toprak hatları (şasi dahil) konnektör pinleriyle modele verilir.

## Açık sorular
- Kural Excel'inin son sütununun tam adı ve dışa aktarılan HTML BRS'nin düzeni nedir? (genel düzenler tanınıyor)
- Şablonun gerçek sütun adları (metin sütunu şimdilik "Text"), sabit değerleri ve madde no biçimi nedir?
- Madde sayısı şablondaki boş satırlara uydurulsun mu? (öneri: hayır)
- Kartta karşılığı olmayan metinler (çevre, emniyet) örnekten işaretli mi gelsin? (öneri: evet, sayılar TBD)

## Durum
- Hazır: ayarlar, girdi, başlıklar, kart tabloları, modelle yazım, inceleme, taslağın saklanması, Excel ve Word çıktısı, gözden geçirme.
- Sırada: örnek BRS'nin okunması.
