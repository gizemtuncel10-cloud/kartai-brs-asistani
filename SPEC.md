# KartAI BRS Asistanı: kararlar

KARTAI'den ayrı bir uygulama (kullanıcı kararı, 2026-12-29).

## Girdiler
- Model: sunucu adresi, model adı, API anahtarı.
- KARTAI şematik analiz JSON'u, datasheet JSON klasörü.
- İyi / kötü örnek listesi (.xlsx: Bölüm, İyi Örnek, Kötü Örnek, Ek Bilgi, BRS Generation; son ikisi isteğe bağlı).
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
- Yer: Excel'deki bölüm bir BRS başlığıysa orası; konnektörden giren güç 2.2; kalanı devrenin bloğunun bulunduğu 3.x başlığı.
- Dış konnektöre çıkan rayda gerilim + tolerans + akım, çıkmayanda gerilim + tolerans yazılır. Konnektöre ulaşma kodla bulunur
  (ferrit, bobin, sigorta, 0 Ω ve en fazla 1 kΩ seri dirençten geçilir).
- Süreler ve verisi olmayan değerler TBD yazılır, "TBD değeri tamamlayın" işaretiyle gelir.
- Hesap kodda: gerilim bölücüden koruma/etkinleştirme seviyesi, akım algılama direncinden akım sınırı ("hesaplandı, onaylayın").
- Denetim: birimli her sayı verilen kart verisinde olmalı; örnekten kopyalanan değer, kalan yer tutucu, belirsiz ifade, kartta
  olmayan parça düzeltme turuna gider (en fazla 3), düzelmezse maddede "Düzeltin: …" işareti kalır, metin değiştirilmez.
- Kuralı olmayan fonksiyonel başlıklar kart verisinden genel kalıpla yazılır ve işaretlenir. 1.1, 1.2, 3.1 metinleri ve 1.4
  kısaltmaları da modelle yazılır. 1.3, 4, 5, 7, 8 bölümleri örnek BRS okununca gelecek.
- Dayanıklılık: istek girdi bütçesine göre kısalır ya da parça gruplarına bölünür; kesilen cevap sürdürülür, tekrar kırpılır;
  düşünmede sınırı dolduran iş ikiye bölünür; başarısız iş 20 ve 60 sn sonra yeniden denenir; 401/403/404 hemen durdurur.
- Biten her model cevabı ve taslak (başlık, madde, onay) ayar klasöründe `calisma/<kart özeti>/` altında saklanır.

## Açık sorular
- Madde sayısı şablondaki boş satırlara uydurulsun mu? (öneri: hayır)
- Kartta karşılığı olmayan metinler (çevre, emniyet) örnekten işaretli mi gelsin? (öneri: evet, sayılar TBD)

## Durum
- Hazır: ayarlar, girdi, başlıklar, kart tabloları, modelle yazım, inceleme, taslağın saklanması.
- Sırada: Excel ve Word çıktısı, örnek BRS'nin okunması.
