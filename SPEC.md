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

## Açık sorular
- Madde sayısı şablondaki boş satırlara uydurulsun mu? (öneri: hayır)
- Kartta karşılığı olmayan metinler (çevre, emniyet) örnekten işaretli mi gelsin? (öneri: evet, sayılar TBD)

## Durum
- Hazır: ayarlar ve bağlantı testi, girdi okuma, başlık düzenleme/onay, konnektör listesi ve pin tabloları, inceleme ekranı.
- Sırada: modelle madde yazımı ve kural denetimi, güç hesapları, Excel ve Word çıktısı.
