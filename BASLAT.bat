@echo off
setlocal

:: BASLAT.bat - Filo Takip Sistemi Tüm Servisleri Ayağa Kaldır
:: Bu dosya: Eski işlemleri sonlandır, veritabanı sıfırla ve tüm servisleri başlatır

cd /d "C:\Users\CASPER\Desktop\Filo takip"

echo [1/5] Eski Python/uvicorn/Node işlemleri sonlandırılıyor...
taskkill /F /IM python.exe 2>nul
taskkill /F /IM uvicorn.exe 2>nul
taskkill /F /IM node.exe 2>nul
taskkill /F /IM cmd.exe 2>nul
timeout /t 2 /nobreak >nul

echo [2/5] Eski veritabanı dosyası siliniyor...
if exist backend\fleet.db del /F /Q backend\fleet.db
echo Veritabanı dosyası silindi.

echo [3/5] Yeni veritabanı oluşturuluyor...
C:\Users\CASPER\AppData\Local\Python\bin\python.exe backend\seed.py
if not exist backend\fleet.db (
    echo HATA: Veritabanı oluşturulamadı!
    pause
    exit /b 1
)
echo Veritabanı başarıyla oluşturuldu.

echo [4/5] Backend (uvicorn) başlatılıyor...
cd backend
start /B uvicorn main:app --host 0.0.0.0 --port 8000 --reload
cd ..
timeout /t 3 /nobreak >nul

echo [5/5] Frontend (vite) başlatılıyor...
cd frontend
start /B npm run dev -- --port 5173
cd ..

echo.
echo === TÜM SERVİSler AYRACA AKTİF ==="
echo - Backend:  http://localhost:8000
echo - API Docs: http://localhost:8000/docs
echo - Frontend: http://localhost:5173
echo.
echo "Servisler 3 saniye içinde hazır olacak..."
timeout /t 3 /nobreak >nul

echo.
echo Sistem tamamıyla ayağa kaldırıldı!
pause