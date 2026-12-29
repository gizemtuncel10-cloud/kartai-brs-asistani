# KartAI BRS Asistanı

Kararlar: @SPEC.md. Kod yazmadan önce oku.

- Gerçek analiz, datasheet, BRS ve örnek listesi dosyaları gizlidir: açma, yazdırma, repoya koyma. Testler sentetik veriyle.
- Veri yalnız kullanıcının Ayarlar'da girdiği sunucuya gider. Telemetri ve harici API yok.
- API anahtarı düz metin yazılmaz (keyring / DPAPI).
- Uydurma yok: dayanağı olmayan değer "TBD" yazılır. Pin-net verisini kod yazar, model yeniden yazmaz.
- Arayüz metinleri Türkçe, kod İngilizce. Uzun işler arka planda (`ui/workers.py`).
- `llm/client.py`, `keystore.py`, `ui/theme.py`, `ui/workers.py`, `ui/wheel_guard.py`, `datasheets/`, `text.py` KARTAI'den alındı.
