# Filo Takip Sistemi Proje Kuralları

Bu belge, Arvento benzeri gerçek zamanlı Filo ve Araç Takip Sistemi projesi için hem Nimbalyst/Claude hem de Antigravity ajanları ve geliştiricileri bağlayıcı mimari ve teknoloji kurallarını tanımlar.

## 1. Teknoloji Stack (Yığın)
- **Backend**: Python FastAPI, SQLAlchemy, WebSockets, SQLite (yerel veritabanı).
- **Frontend**: React, Vite, TailwindCSS, Leaflet (harita bileşenleri için).
- **Çalışma Ortamı**: Kesinlikle **Docker KULLANILMAYACAK**. Tüm servisler doğrudan yerel Windows ortamında çalıştırılacaktır.

## 2. Yetkilendirme Rolleri
Sistemde katı bir şekilde şu üç rol bulunacaktır:
1. **Admin**: Tam yetki (kullanıcı yönetimi, sistem ayarları, tüm filo ve geçmiş verilerine erişim).
2. **Filo Yöneticisi (Fleet Manager)**: Araç atama, sürücü yönetimi, geofence tanımlama, canlı takip ve raporlama.
3. **İzleyici (Viewer)**: Sadece canlı araç konumlarını ve temel durum göstergelerini salt okunur (read-only) izleme yetkisi.

## 3. UI/UX ve Görsel Standartlar
- **Canlı ve Yüksek Kontrastlı Arayüz**: Araç durum göstergeleri (Aktif, Rölanti, Kontak Kapalı, Arıza/Alarm) çok net renk kodlarına ve yüksek kontrastlı rozetlere sahip olmalıdır.
- **Harita**: Leaflet kullanılarak gerçek zamanlı marker animasyonları, rota çizgileri ve geofence sınırları çizilecektir.
- **Canlı Akış**: WebSockets üzerinden anlık konum güncellemeleri ve uyarı bildirimleri arayüze yansıtılacaktır.

## 4. Geliştirme ve Kodlama Kuralları
- Dosya ve modül adları snake_case (Python) ve camelCase/PascalCase (React) standartlarına uygun olacaktır.
- Kod tekrarlarından kaçınılacak, temiz ve modüler bir klasör yapısı korunacaktır.
- Her yeni özellik eklenirken bu kurallara kesinlikle riayet edilecektir.
