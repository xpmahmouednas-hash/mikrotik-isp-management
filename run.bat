@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ====================================
echo   نظام إدارة الهوت سبوت - MikroTik
echo ====================================

where python >nul 2>nul
if errorlevel 1 (
    echo لم يتم العثور على Python. ثبّته من python.org وفعّل Add Python to PATH
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo إنشاء البيئة الافتراضية...
    python -m venv .venv
    if errorlevel 1 ( echo فشل إنشاء البيئة الافتراضية & pause & exit /b 1 )
)

echo تثبيت/تحديث المكتبات...
".venv\Scripts\python.exe" -m pip install -q -r requirements.txt
if errorlevel 1 ( echo فشل تثبيت المكتبات، تحقق من الاتصال بالإنترنت & pause & exit /b 1 )

echo.
echo افتح المتصفح على: http://127.0.0.1:5000
echo لإيقاف البرنامج اضغط Ctrl+C
echo.
".venv\Scripts\python.exe" app.py
pause
