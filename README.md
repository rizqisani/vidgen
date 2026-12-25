# Short Video Generator (Pa Apep Studio)

Web app lokal untuk membuat video vertikal 9:16 (Reels/TikTok/Shorts) menggunakan skrip JSON dari OpenRouter dan renderer Python (Pillow + FFmpeg), dengan dukungan OpenRouter TTS (ElevenLabs / Gemini TTS), ElevenLabs API langsung, atau TTS lokal.

## Instalasi di Linux / VPS (Ubuntu/Debian)

1. Install sistem dependency & font:
   ```bash
   sudo apt update && sudo apt install -y python3 python3-venv python3-pip fonts-dejavu-core
   ```

2. Clone repo & buat virtual environment:
   ```bash
   git clone <URL_REPO_GITHUB> short-video
   cd short-video
   python3 -m venv .venv
   .venv/bin/pip install --upgrade pip
   .venv/bin/pip install -r requirements.txt
   ```

3. Salin template konfigurasi (opsional, bisa juga diisi lewat menu Settings di web):
   ```bash
   cp config.example.json config.json
   ```

4. Jalankan aplikasi:
   ```bash
   chmod +x start_app.sh
   ./start_app.sh
   ```
   Buka di browser: `http://127.0.0.1:8765/explainer` (atau lewat reverse proxy Nginx + Basic Auth jika dipasang di VPS publik).

## Catatan Keamanan VPS
- Jangan ekspos port `8765` langsung ke internet publik tanpa autentikasi karena API key tersimpan di `config.json`.
- Gunakan **Nginx/Caddy + HTTPS + Basic Auth** (dengan `HOST=127.0.0.1 ./start_app.sh`), atau akses lewat **SSH Tunnel / Tailscale**.
