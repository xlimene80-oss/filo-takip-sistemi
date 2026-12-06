# Filo ve Araç Takip Sistemi - Mimari ve Veritabanı Planı (`PLAN.md`)

Bu doküman, Arvento benzeri gerçek zamanlı Filo ve Araç Takip Sistemi'nin mimari yapısını, klasör organizasyonunu ve veritabanı şemasını detaylandırmaktadır.

---

## 1. Klasör Yapısı (Folder Structure)

Proje, yerel Windows ortamında Docker kullanılmaksızın çalışacak şekilde tek kök dizin altında frontend ve backend olarak ayrılmıştır:

```text
filo-takip/
├── CLAUDE.md
├── .agent/
│   └── rules/
│       └── project-rules.md
├── backend/
│   ├── main.py                  # FastAPI uygulama başlangıcı ve WebSocket router
│   ├── database.py              # SQLAlchemy DB bağlantı ve oturum yönetimi
│   ├── models.py                # SQLAlchemy veritabanı modelleri
│   ├── schemas.py               # Pydantic veri doğrulama ve şemaları
│   ├── crud.py                  # Veritabanı işlem fonksiyonları
│   ├── routers/
│       ├── auth.py              # JWT Kimlik doğrulama ve Rol yönetimi
│       ├── vehicles.py          # Araç CRUD ve durum yönetimi
│       ├── drivers.py           # Sürücü CRUD ve araç atama
│       ├── tracking.py          # Canlı konum ve geçmiş rota sorguları
│       └── geofence.py          # Geofence bölge tanımları ve ihlal kontrolü
│   ├── requirements.txt         # Python bağımlılıkları
│   └── fleet.db                 # SQLite veritabanı dosyası (çalışma zamanında oluşur)
└── frontend/
    ├── index.html
    ├── package.json
    ├── vite.config.js
    ├── tailwind.config.js
    └── src/
        ├── App.jsx              # Ana uygulama yönlendiricisi ve düzeni
        ├── main.jsx
        ├── index.css
        ├── components/
        │   ├── Navbar.jsx       # Üst bilgi çubuğu ve kullanıcı rolleri
        │   ├── Sidebar.jsx      # Menü navigasyonu
        │   ├── MapView.jsx      # Leaflet harita entegrasyonu ve canlı markerlar
        │   ├── VehicleList.jsx  # Araç durum göstergeleri (yüksek kontrastlı)
        │   ├── GeofenceMap.jsx  # Geofence çizeri ve yönetimi
        │   └── Reports.jsx      # Geçmiş rota ve alarm raporları
        ├── context/
        │   └── AuthContext.jsx  # Kimlik doğrulama ve rol state yönetimi
        └── services/
            ├── api.js           # REST API istemcisi (Axios/Fetch)
            └── websocket.js     # Gerçek zamanlı WebSocket bağlantı yöneticisi
```

---

## 2. Veritabanı Şeması ve Tablolar (SQLAlchemy Models)

Sistem SQLite üzerinde çalışacak olup, ilişkisel tablolar şu şekildedir:

### A. `users` (Kullanıcılar ve Roller)
- `id`: Integer (PK)
- `username`: String (Unique)
- `hashed_password`: String
- `role`: Enum / String (`admin`, `fleet_manager`, `viewer`)
- `created_at`: DateTime

### B. `vehicles` (Araçlar)
- `id`: Integer (PK)
- `plate`: String (Unique, Örn: 34 ABC 123)
- `brand`: String (Marka, Örn: Ford, Mercedes)
- `model`: String (Model, Örn: Transit, Sprinter)
- `year`: Integer
- `status`: String (`active`, `idle`, `offline`, `alarm`) - *Yüksek kontrastlı göstergeler için*
- `created_at`: DateTime

### C. `drivers` (Sürücüler)
- `id`: Integer (PK)
- `full_name`: String
- `phone`: String
- `license_no`: String
- `vehicle_id`: Integer (FK -> `vehicles.id`, Nullable)

### D. `live_locations` (Canlı Konumlar)
- `id`: Integer (PK)
- `vehicle_id`: Integer (FK -> `vehicles.id`, Unique)
- `latitude`: Float
- `longitude`: Float
- `speed`: Float (km/s)
- `heading`: Float (Yön açısı, 0-360 derece)
- `ignition`: Boolean (Kontak açık/kapalı)
- `last_updated`: DateTime

### E. `history_routes` (Geçmiş Rotalar / Konum Geçmişi)
- `id`: Integer (PK)
- `vehicle_id`: Integer (FK -> `vehicles.id`)
- `latitude`: Float
- `longitude`: Float
- `speed`: Float
- `recorded_at`: DateTime

### F. `geofences` (Bölge Sınırları / Geofence)
- `id`: Integer (PK)
- `name`: String (Bölge Adı, Örn: Merkez Depo)
- `coordinates`: Text / JSON (Poligon koordinat dizisi)
- `is_active`: Boolean
- `created_at`: DateTime

---

## 3. Gerçek Zamanlı İletişim & WebSocket Mimarisi
- **WebSocket Endpoint**: `/ws/tracking`
- **Çalışma Prensibi**: 
  1. Backend, simüle edilmiş veya GPS cihazlarından gelen konum verilerini saniyede bir `live_locations` tablosuna yazar.
  2. Bağlı olan tüm frontend istemcilerine (`MapView` ve `VehicleList`) WebSocket üzerinden güncel filo JSON verisi broadcast edilir.
  3. Frontend, yüksek kontrastlı renk kodlarıyla (Yeşil: Aktif, Sarı: Rölanti, Gri: Kapalı, Kırmızı: Alarm/Geofence İhlali) harita üzerinde araç markerlarını anlık günceller.
