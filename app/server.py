#!/usr/bin/env python3
"""
Local Web App Server for Short Video Generator (OpenRouter + Local Renderer).
Zero external dependencies beyond Python stdlib + project .venv.
"""

import json
import base64
import mimetypes
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT_DIR = Path(__file__).resolve().parent.parent
APP_DIR = ROOT_DIR / "app"
OUTPUT_DIR = ROOT_DIR / "output"
UPLOADS_DIR = OUTPUT_DIR / "uploads"
CONFIG_PATH = ROOT_DIR / "config.json"
RENDER_SCRIPT = ROOT_DIR / "generator" / "render_video.py"
VENV_PYTHON = ROOT_DIR / ".venv" / "bin" / "python"
WINDOWS_VENV_PYTHON = ROOT_DIR / ".venv" / "Scripts" / "python.exe"

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)

DEFAULT_CONFIG = {
    "openrouter_api_key": "",
    "elevenlabs_api_key": "",
    "script_model": "google/gemini-3.8-flash",
    "render_mode": "local",  # "local" | "openrouter_video"
    "video_model": "google/veo-3.1-fast",
    "video_duration": 8,
    "video_clip_mode": "single",  # "single" | "per_scene"
    "video_generate_audio": True,
    "video_audio_mode": "video_model",  # "video_model" | OpenRouter TTS modes | "none"
    "video_audio_model": "elevenlabs/eleven-v4",
    "video_audio_voice": "Ayu",
    "audio_mode": "openrouter_tts",  # "openrouter_tts" | "openrouter_elevenlabs" | "upload" | "gtts" | "none"
    "audio_model": "elevenlabs/eleven-flash-v2.5",
    "audio_voice": "sarah",
    "video_style": "english_explainer",
}


def get_python_bin() -> str:
    """Return a runnable project interpreter on both WSL/Linux and native Windows."""
    if os.name == "nt":
        if WINDOWS_VENV_PYTHON.exists():
            return str(WINDOWS_VENV_PYTHON)
        # Verify the Windows interpreter actually has project dependencies (imageio_ffmpeg)
        chk = subprocess.run(
            [sys.executable, "-c", "import imageio_ffmpeg"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        if chk.returncode != 0:
            raise RuntimeError(
                "Server dijalankan dengan Python Windows yang tidak memiliki library proyek (.venv ada di WSL). "
                "Jalankan server lewat WSL: `./start_app.sh` (bukan `python app/server.py` di Windows)."
            )
        return sys.executable
    if VENV_PYTHON.exists():
        return str(VENV_PYTHON)
    return sys.executable

BRIEF_SYSTEM_PROMPT = """Kamu adalah penulis skrip video vertikal 9:16 (Reels/TikTok/Shorts) profesional untuk konten edukasi & explainer (khususnya pembelajaran bahasa Inggris).
Buat skrip terstruktur dalam format JSON MURNI (tanpa markdown code fence) mengikuti alur:
1. Hook (Scene 1): masalah umum / kalimat kaku / rasa penasaran.
2. Penyelesaian Masalah (Scene 2..N-1): langkah-langkah bernomor (step_num 1..total_steps).
3. CTA (Scene terakhir): ajakan save/share/follow.

Aturan schema JSON:
{
  "title": "Judul singkat video",
  "scenes": [
    {
      "duration": 4.5,
      "step_num": 0,
      "total_steps": 3,
      "step_label": "",
      "avatar": "surprised",
      "headline_top": "STOP BILANG",
      "headline_accent": "\\"I'M FINE\\" TERUS!",
      "narration": "Teks voiceover bahasa Indonesia santai dengan frasa Inggris natural.",
      "card": {
        "type": "comparison",
        "header": "Speaking Tips",
        "bad": "I'm fine, thank you.",
        "good": "I'm doing great, thanks!"
      }
    }
  ]
}

Pilihan card.type:
- "comparison": { "type": "comparison", "header": "...", "bad": "...", "good": "..." }
- "example": { "type": "example", "header": "...", "phrase": "...", "meaning": "...", "example": "..." }
- "list": { "type": "list", "header": "...", "items": ["1. ...", "2. ...", "3. ...", "4. ..."], "active_index": 0 }
- "cta": { "type": "cta", "header": "English Daily", "title": "...", "subtitle": "Save & Share Video Ini" }

Pilihan avatar Pa Apep: "surprised", "focused", "thinking", "smirk", "laughing", "determined", "neutral", "serious".
Buat 4 sampai 6 scene saja agar durasi total sekitar 20-35 detik. Kembalikan HANYA JSON valid."""


def load_config() -> dict:
    if CONFIG_PATH.exists():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            merged = dict(DEFAULT_CONFIG)
            merged.update(data)
            return merged
        except Exception:
            pass
    return dict(DEFAULT_CONFIG)


def save_config(cfg: dict) -> dict:
    current = load_config()
    for k in DEFAULT_CONFIG:
        if k in cfg:
            val = cfg[k]
            if k in ("openrouter_api_key", "elevenlabs_api_key") and isinstance(val, str) and val.startswith("••"):
                continue
            current[k] = val
    CONFIG_PATH.write_text(json.dumps(current, indent=2), encoding="utf-8")
    return current


def mask_key(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 8:
        return "••••••••"
    return "••••••••" + key[-4:]


def slugify(text: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "_", text.lower()).strip("_")
    return s[:40] or "video"


def call_openrouter_brief(brief: str, cfg: dict, video_type: str = "english_explainer") -> dict:
    api_key = cfg.get("openrouter_api_key", "").strip()
    if not api_key:
        raise ValueError("OpenRouter API Key belum diisi. Silakan buka menu Settings.")

    model = cfg.get("script_model", "google/gemini-2.0-flash-001").strip()
    user_prompt = f"Jenis video: {video_type}\nBrief dari user:\n{brief}\n\nBuat skrip JSON lengkap untuk video tersebut."

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": BRIEF_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.7,
    }

    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "http://localhost:8765",
            "X-Title": "English Short Video Generator",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err_text = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"OpenRouter API error ({e.code}): {err_text[:300]}")

    content = body["choices"][0]["message"]["content"].strip()
    # Strip markdown code fences if model included them
    content = re.sub(r"^```(?:json)?\s*", "", content)
    content = re.sub(r"\s*```$", "", content)
    return json.loads(content)


def call_openrouter_tts(text: str, out_path: Path, cfg: dict, model: str = "", voice: str = "") -> float:
    """Generate speech via OpenRouter /api/v1/audio/speech and return its duration."""
    api_key = cfg.get("openrouter_api_key", "").strip()
    if not api_key:
        raise ValueError("OpenRouter API Key belum diisi. Silakan buka menu Settings.")

    tts_model = (model or cfg.get("audio_model") or "google/gemini-3.8-flash-tts").strip()
    tts_voice = (voice or cfg.get("audio_voice") or "Kore").strip()

    # Keep the old UI value (for example id-ID-ArdiNeural) from being sent to
    # OpenRouter as a model slug. The legacy ElevenLabs mode now resolves to a
    # real OpenRouter model while still allowing a custom voice ID.
    if cfg.get("audio_mode") == "openrouter_elevenlabs" and "/" not in tts_model:
        tts_model = "elevenlabs/eleven-v4"
    elif cfg.get("audio_mode") == "openrouter_tts" and "/" not in tts_model:
        # A previous local-TTS setting may still contain a voice name. Do not
        # send that value as a model slug when the user switches to OpenRouter.
        if tts_model.lower().endswith("neural") or tts_model.lower() in {"kore", "puck", "aoede", "charon", "fenrir", "leda", "zephyr"}:
            tts_model = "google/gemini-3.8-flash-tts"

    if "/" not in tts_model:
        raise ValueError(
            f"Model TTS '{tts_model}' bukan slug OpenRouter yang valid (contoh: 'google/gemini-3.8-flash-tts' atau 'elevenlabs/eleven-v4')."
        )

    # Gemini TTS endpoints advertise WAV/PCM rather than MP3; ElevenLabs
    # supports MP3. Match the requested format to the selected provider.
    response_format = "wav" if "gemini" in tts_model.lower() else "mp3"
    payload = {
        "model": tts_model,
        "input": text,
        "voice": tts_voice,
        "response_format": response_format,
    }
    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/audio/speech",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "http://localhost:8765",
            "X-Title": "English Short Video Generator",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            ctype = resp.headers.get("Content-Type", "")
            raw = resp.read()
            if "application/json" in ctype:
                j = json.loads(raw.decode("utf-8"))
                audio_url = j.get("url") or j.get("audio_url")
                if audio_url:
                    with urllib.request.urlopen(audio_url, timeout=90) as dl:
                        raw = dl.read()
                elif j.get("audio"):
                    encoded = j["audio"]
                    if isinstance(encoded, str) and "," in encoded and encoded.startswith("data:"):
                        encoded = encoded.split(",", 1)[1]
                    raw = base64.b64decode(encoded)
                else:
                    raise RuntimeError(f"OpenRouter audio response unexpected: {j}")
            out_path.write_bytes(raw)
    except urllib.error.HTTPError as e:
        err_text = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"OpenRouter TTS error ({e.code}): {err_text[:350]}")

    # Measure duration via ffmpeg from project .venv
    python_bin = get_python_bin()
    probe = subprocess.run(
        [
            python_bin, "-c",
            "import subprocess, imageio_ffmpeg, re, sys; "
            "r = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-i', sys.argv[1]], stderr=subprocess.PIPE, text=True); "
            "m = re.search(r'Duration:\\s*(\\d+):(\\d+):(\\d+\\.\\d+)', r.stderr); "
            "print(int(m.group(1))*3600 + int(m.group(2))*60 + float(m.group(3)) if m else 3.5)",
            str(out_path),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        return float(probe.stdout.strip().splitlines()[-1])
    except Exception:
        return 3.5


def _measure_audio_duration(out_path: Path) -> float:
    python_bin = get_python_bin()
    probe = subprocess.run(
        [
            python_bin, "-c",
            "import subprocess, imageio_ffmpeg, re, sys; "
            "r = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-i', sys.argv[1]], stderr=subprocess.PIPE, text=True); "
            "m = re.search(r'Duration:\\s*(\\d+):(\\d+):(\\d+\\.\\d+)', r.stderr); "
            "print(int(m.group(1))*3600 + int(m.group(2))*60 + float(m.group(3)) if m else 3.5)",
            str(out_path),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        return float(probe.stdout.strip().splitlines()[-1])
    except Exception:
        return 3.5


def call_elevenlabs_direct_tts(text: str, out_path: Path, cfg: dict, model: str = "", voice: str = "") -> float:
    """Generate speech directly via ElevenLabs /v1/text-to-speech/{voice_id} (supports all Indonesian library voices)."""
    el_key = cfg.get("elevenlabs_api_key", "").strip()
    if not el_key:
        raise ValueError("ElevenLabs API Key belum diisi. Silakan isi di menu Settings.")

    raw_voice = (voice or cfg.get("audio_voice") or "").strip()
    if not raw_voice:
        raise ValueError("Voice ID ElevenLabs belum dipilih.")

    # Map OpenRouter model slug to ElevenLabs API model_id
    m = (model or cfg.get("audio_model") or "eleven_flash_v2_5").strip()
    model_map = {
        "elevenlabs/eleven-flash-v2.5": "eleven_flash_v2_5",
        "elevenlabs/eleven-multilingual-v2": "eleven_multilingual_v2",
        "elevenlabs/eleven-v4-turbo": "eleven_turbo_v2_5",
        "elevenlabs/eleven-v4": "eleven_multilingual_v2",
    }
    el_model_id = model_map.get(m, m if "/" not in m else "eleven_flash_v2_5")

    payload = {
        "text": text,
        "model_id": el_model_id,
        "voice_settings": {
            "stability": 0.5,
            "similarity_boost": 0.75,
        },
    }
    url = f"https://api.elevenlabs.io/v1/text-to-speech/{urllib.parse.quote(raw_voice)}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "xi-api-key": el_key,
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            out_path.write_bytes(resp.read())
    except urllib.error.HTTPError as e:
        err_text = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"ElevenLabs API error ({e.code}): {err_text[:350]}")

    return _measure_audio_duration(out_path)


def fetch_elevenlabs_voices(cfg: dict, scope: str = "shared", language: str = "id", search: str = "", gender: str = "") -> dict:
    el_key = cfg.get("elevenlabs_api_key", "").strip()
    if not el_key:
        return {
            "source": "fallback",
            "needs_key": True,
            "voices": [
                {"voice_id": "sarah", "name": "sarah (Bawaan OpenRouter)", "gender": "female", "age": "young", "descriptive": "soft & natural", "preview_url": ""},
                {"voice_id": "bella", "name": "bella (Bawaan OpenRouter)", "gender": "female", "age": "young", "descriptive": "warm", "preview_url": ""},
                {"voice_id": "lily", "name": "lily (Bawaan OpenRouter)", "gender": "female", "age": "middle_aged", "descriptive": "warm", "preview_url": ""},
                {"voice_id": "liam", "name": "liam (Bawaan OpenRouter)", "gender": "male", "age": "young", "descriptive": "soft & clear", "preview_url": ""},
                {"voice_id": "chris", "name": "chris (Bawaan OpenRouter)", "gender": "male", "age": "young", "descriptive": "casual & soft", "preview_url": ""},
                {"voice_id": "will", "name": "will (Bawaan OpenRouter)", "gender": "male", "age": "young", "descriptive": "friendly & warm", "preview_url": ""},
            ],
        }

    if scope == "mine":
        req = urllib.request.Request("https://api.elevenlabs.io/v1/voices", headers={"xi-api-key": el_key}, method="GET")
        with urllib.request.urlopen(req, timeout=25) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        items = []
        q = search.lower().strip()
        for v in data.get("voices", []):
            labels = v.get("labels") or {}
            g = (labels.get("gender") or "").lower()
            name = v.get("name") or ""
            desc = labels.get("description") or labels.get("descriptive") or v.get("description") or ""
            if q and q not in name.lower() and q not in desc.lower():
                continue
            if gender and g and gender.lower() != g:
                continue
            items.append({
                "voice_id": v.get("voice_id", ""),
                "name": name,
                "gender": g,
                "age": labels.get("age", ""),
                "accent": labels.get("accent", ""),
                "descriptive": desc,
                "preview_url": v.get("preview_url", ""),
            })
        return {"source": "elevenlabs_mine", "needs_key": False, "voices": items}

    params = {"page_size": "50"}
    if language:
        params["language"] = language
    if search.strip():
        params["search"] = search.strip()
    if gender.strip():
        params["gender"] = gender.strip()
    qs = urllib.parse.urlencode(params)
    req = urllib.request.Request(f"https://api.elevenlabs.io/v1/shared-voices?{qs}", headers={"xi-api-key": el_key}, method="GET")
    with urllib.request.urlopen(req, timeout=25) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    items = []
    for v in data.get("voices", []):
        items.append({
            "voice_id": v.get("voice_id", ""),
            "name": v.get("name", ""),
            "gender": v.get("gender", ""),
            "age": v.get("age", ""),
            "accent": v.get("accent", ""),
            "descriptive": v.get("descriptive") or v.get("description") or "",
            "preview_url": v.get("preview_url", ""),
            "free_users_allowed": bool(v.get("free_users_allowed", True)),
        })
    return {"source": "elevenlabs_shared", "needs_key": False, "voices": items}


def fetch_openrouter_models_list(endpoint: str, cfg: dict) -> list[dict]:
    """Fetch model catalog from OpenRouter endpoints like /api/v1/videos/models or /api/v1/audio/speech/models."""
    api_key = cfg.get("openrouter_api_key", "").strip()
    headers = {
        "HTTP-Referer": "http://localhost:8765",
        "X-Title": "English Short Video Generator",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(f"https://openrouter.ai{endpoint}", headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=25) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        return data.get("data") or data.get("models") or []
    return []


def build_scene_video_prompt(scene: dict, title: str = "") -> str:
    top = (scene.get("headline_top") or "").strip()
    accent = (scene.get("headline_accent") or "").strip()
    narr = (scene.get("narration") or "").strip()
    avatar = (scene.get("avatar") or "focused").strip()
    card = scene.get("card") or {}

    card_desc = ""
    ctype = card.get("type", "")
    if ctype == "comparison":
        card_desc = f"On-screen dark card compares avoid '{card.get('bad', '')}' in red vs better '{card.get('good', '')}' in green/yellow."
    elif ctype == "example":
        card_desc = f"On-screen card highlights English phrase '{card.get('phrase', '')}', meaning '{card.get('meaning', '')}', example '{card.get('example', '')}'."
    elif ctype == "list":
        items = "; ".join((card.get("items") or [])[:4])
        card_desc = f"On-screen card lists: {items}."
    elif ctype == "cta":
        card_desc = f"On-screen call-to-action card: '{card.get('title', '')}' with button '{card.get('subtitle', '')}'."

    headline = f"{top} {accent}".strip()
    parts = [
        "Vertical 9:16 modern educational short-form video (Reels/TikTok/Shorts style), dark charcoal background #0b0b0e with crisp yellow #facc15 accent graphics and clean smooth motion.",
        f"Topic: {title}." if title else "",
        f"Headline visual: {headline}." if headline else "",
        card_desc,
        f"A friendly Indonesian presenter ({avatar} expression) delivers natural bilingual Indonesian-English voiceover clearly.",
        f'Spoken narration: "{narr}"' if narr else "",
    ]
    return " ".join(p for p in parts if p)


def build_full_video_prompt(script: dict) -> str:
    title = (script.get("title") or "English Learning Short").strip()
    scenes = script.get("scenes") or []
    summary_lines = []
    narration_lines = []
    for i, sc in enumerate(scenes, start=1):
        hl = f"{sc.get('headline_top', '')} {sc.get('headline_accent', '')}".strip()
        if hl:
            summary_lines.append(f"Part {i}: {hl}")
        narr = (sc.get("narration") or "").strip()
        if narr:
            narration_lines.append(narr)
    combined_narr = " ".join(narration_lines)[:500]
    visual_beats = " -> ".join(summary_lines[:4])
    return (
        f"Vertical 9:16 fast-paced educational short video (TikTok/Reels/Shorts), dark modern studio background #0b0b0e "
        f"with bright yellow #facc15 kinetic typography and clean explainer graphics. "
        f"Topic: {title}. Visual flow: {visual_beats}. "
        f"Friendly Indonesian presenter speaks naturally in Indonesian mixed with clear English phrases. "
        f'Voiceover script: "{combined_narr}"'
    )


def snap_video_duration(dur: float, model: str) -> int:
    d = int(round(float(dur or 8)))
    if "veo" in model.lower():
        if d <= 5:
            return 4
        if d <= 7:
            return 6
        return 8
    return max(4, min(12, d))


def call_openrouter_video(
    prompt: str,
    out_path: Path,
    cfg: dict,
    model: str = "",
    duration: int = 8,
    aspect_ratio: str = "9:16",
    generate_audio: bool = True,
    max_wait_sec: int = 420,
    cancel_event: threading.Event | None = None,
    on_progress=None,
) -> dict:
    """Generate MP4 video directly via OpenRouter asynchronous /api/v1/videos API."""
    api_key = cfg.get("openrouter_api_key", "").strip()
    if not api_key:
        raise ValueError("OpenRouter API Key belum diisi. Silakan buka menu Settings.")

    video_model = (model or cfg.get("video_model") or "google/veo-3.1-fast").strip()
    # Guard against text-only Gemini models being passed to /api/v1/videos
    lower_m = video_model.lower()
    if "gemini" in lower_m and "veo" not in lower_m and "video" not in lower_m:
        raise ValueError(
            f"Model '{video_model}' adalah model teks/multimodal-input (output hanya teks), tidak bisa me-render MP4 langsung. "
            "Pilih model video seperti 'google/veo-3.1-fast', 'google/veo-3.1', atau 'google/veo-3.1-lite'."
        )

    snapped_dur = snap_video_duration(duration, video_model)
    payload = {
        "model": video_model,
        "prompt": prompt,
        "duration": snapped_dur,
        "aspect_ratio": aspect_ratio,
        "generate_audio": bool(generate_audio),
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "http://localhost:8765",
        "X-Title": "English Short Video Generator",
    }

    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/videos",
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            job = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err_text = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"OpenRouter Video submit error ({e.code}): {err_text[:400]}")

    job_id = job.get("id")
    polling_url = job.get("polling_url") or (f"https://openrouter.ai/api/v1/videos/{job_id}" if job_id else "")
    if not polling_url:
        raise RuntimeError(f"Response /api/v1/videos tidak mengembalikan job id / polling_url: {job}")

    deadline = time.time() + max_wait_sec
    last_status = job.get("status", "pending")
    poll_data = job
    poll_count = 0
    while time.time() < deadline:
        if cancel_event and cancel_event.is_set():
            raise RenderCancelledError("Render dibatalkan oleh user.")
        status = (poll_data.get("status") or "").lower()
        if status == "completed":
            break
        if status in ("failed", "error", "cancelled", "expired"):
            raise RuntimeError(f"OpenRouter Video job gagal ({status}): {poll_data.get('error') or poll_data}")
        if on_progress:
            pct = min(85, 20 + poll_count * 5)
            on_progress(pct, f"Menunggu OpenRouter Video ({status or 'processing'})...")
        poll_count += 1
        if cancel_event:
            if cancel_event.wait(8):
                raise RenderCancelledError("Render dibatalkan oleh user.")
        else:
            time.sleep(8)
        poll_req = urllib.request.Request(polling_url, headers={"Authorization": f"Bearer {api_key}"}, method="GET")
        try:
            with urllib.request.urlopen(poll_req, timeout=45) as resp:
                poll_data = json.loads(resp.read().decode("utf-8"))
                last_status = poll_data.get("status", last_status)
        except urllib.error.HTTPError as e:
            err_text = e.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"OpenRouter Video polling error ({e.code}): {err_text[:350]}")
    else:
        raise RuntimeError(f"OpenRouter Video timeout setelah {max_wait_sec}s (status terakhir: {last_status}, job_id: {job_id}).")

    # Prefer the authenticated unsigned URL for server-side download, but use
    # the signed URL when a provider only returns `urls`.
    urls = poll_data.get("unsigned_urls") or poll_data.get("urls") or []
    download_url = urls[0] if urls else f"https://openrouter.ai/api/v1/videos/{job_id}/content"
    if isinstance(download_url, dict):
        download_url = download_url.get("url") or download_url.get("href")
    if not download_url:
        download_url = f"https://openrouter.ai/api/v1/videos/{job_id}/content"
    dl_req = urllib.request.Request(download_url, headers={"Authorization": f"Bearer {api_key}"}, method="GET")
    try:
        with urllib.request.urlopen(dl_req, timeout=180) as resp:
            out_path.write_bytes(resp.read())
    except urllib.error.HTTPError as e:
        err_text = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"OpenRouter Video download error ({e.code}): {err_text[:350]}")

    return {
        "job_id": job_id,
        "model": video_model,
        "duration": snapped_dur,
        "usage": poll_data.get("usage"),
    }


def concat_video_clips(clip_paths: list[Path], out_path: Path):
    """Normalize and concatenate multiple MP4 clips (with or without audio) into one 1080x1920 24fps MP4."""
    python_bin = get_python_bin()
    concat_script = (
        "import json, os, re, subprocess, sys, tempfile, imageio_ffmpeg\n"
        "ff = imageio_ffmpeg.get_ffmpeg_exe()\n"
        "clips = json.loads(sys.argv[1])\n"
        "out = sys.argv[2]\n"
        "def has_audio(p):\n"
        "  r = subprocess.run([ff, '-i', p], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)\n"
        "  return 'Audio:' in r.stderr\n"
        "with tempfile.TemporaryDirectory() as td:\n"
        "  normed = []\n"
        "  for i, p in enumerate(clips):\n"
        "    np = os.path.join(td, f'n{i:02d}.mp4')\n"
        "    cmd = [ff, '-y', '-i', p]\n"
        "    if not has_audio(p):\n"
        "      cmd += ['-f', 'lavfi', '-i', 'anullsrc=channel_layout=stereo:sample_rate=44100', '-shortest']\n"
        "    cmd += [\n"
        "      '-vf', 'scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2,fps=24,format=yuv420p',\n"
        "      '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '21',\n"
        "      '-c:a', 'aac', '-ar', '44100', '-ac', '2', '-b:a', '160k', np\n"
        "    ]\n"
        "    subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)\n"
        "    normed.append(np)\n"
        "  cl = os.path.join(td, 'list.txt')\n"
        "  with open(cl, 'w') as f:\n"
        "    for np in normed: f.write(f\"file '{np}'\\n\")\n"
        "  subprocess.run([ff, '-y', '-f', 'concat', '-safe', '0', '-i', cl, '-c', 'copy', '-movflags', '+faststart', out], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)\n"
    )
    res = subprocess.run(
        [python_bin, "-c", concat_script, json.dumps([str(p) for p in clip_paths]), str(out_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if res.returncode != 0:
        raise RuntimeError(f"Gagal menggabungkan klip video: {res.stderr[-500:] or res.stdout[-500:]}")


def mux_audio_video(video_path: Path, audio_path: Path, out_path: Path):
    """Replace a generated video's audio track with a supplied narration track."""
    ffmpeg_python = get_python_bin()
    temp_path = out_path.with_name(f"{out_path.stem}.muxing{out_path.suffix}")
    mux_script = (
        "import subprocess, sys, imageio_ffmpeg\n"
        "ff = imageio_ffmpeg.get_ffmpeg_exe()\n"
        "video, audio, out = sys.argv[1:4]\n"
        "cmd = [ff, '-y', '-i', video, '-i', audio, '-map', '0:v:0', '-map', '1:a:0',\n"
        "       '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k', '-shortest',\n"
        "       '-movflags', '+faststart', out]\n"
        "subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)\n"
    )
    res = subprocess.run(
        [ffmpeg_python, "-c", mux_script, str(video_path), str(audio_path), str(temp_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if res.returncode != 0:
        temp_path.unlink(missing_ok=True)
        raise RuntimeError(f"Gagal memasang audio ke video: {res.stderr[-500:] or res.stdout[-500:]}")
    temp_path.replace(out_path)


def build_openrouter_audio(
    script: dict,
    base: str,
    cfg: dict,
    model: str,
    voice: str,
) -> Path:
    """Synthesize each scene through OpenRouter and return one padded narration file."""
    python_bin = get_python_bin()
    seg_files: list[tuple[Path, float]] = []
    scenes = script.get("scenes", [])
    for i, sc in enumerate(scenes):
        narr = (sc.get("narration") or "").strip()
        seg_mp3 = UPLOADS_DIR / f"{base}_sc{i:02d}.mp3"
        if narr:
            # Pass the selected mode to the resolver without mutating the saved config.
            tts_cfg = dict(cfg)
            tts_cfg["audio_mode"] = cfg.get("_requested_audio_mode", cfg.get("audio_mode", "openrouter_tts"))
            dur = call_openrouter_tts(narr, seg_mp3, tts_cfg, model=model, voice=voice)
            sc["duration"] = round(max(float(sc.get("duration", 2.0)), dur + 0.25), 2)
        else:
            dur = float(sc.get("duration", 2.5))
            subprocess.run(
                [
                    python_bin, "-c",
                    "import subprocess, imageio_ffmpeg, sys; "
                    "subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-y', '-f', 'lavfi', '-i', 'anullsrc=r=44100:cl=mono', '-t', sys.argv[1], sys.argv[2]], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)",
                    str(dur), str(seg_mp3),
                ],
                check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
        seg_files.append((seg_mp3, float(sc.get("duration", dur))))

    merged_audio = UPLOADS_DIR / f"{base}_full.wav"
    pad_script = (
        "import json, os, subprocess, sys, tempfile, imageio_ffmpeg\n"
        "ff = imageio_ffmpeg.get_ffmpeg_exe()\n"
        "items = json.loads(sys.argv[1])\n"
        "out = sys.argv[2]\n"
        "with tempfile.TemporaryDirectory() as td:\n"
        "  pads = []\n"
        "  for idx, (p, d) in enumerate(items):\n"
        "    pw = os.path.join(td, f'p{idx:02d}.wav')\n"
        "    subprocess.run([ff, '-y', '-i', p, '-af', f'apad=whole_dur={d:.3f}', '-t', f'{d:.3f}', '-ar', '44100', '-ac', '1', pw], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)\n"
        "    pads.append(pw)\n"
        "  cl = os.path.join(td, 'c.txt')\n"
        "  with open(cl, 'w') as f:\n"
        "    for pw in pads:\n"
        "      safe_pw = pw.replace('\\\\', '/')\n"
        "      f.write(f\"file '{safe_pw}'\\n\")\n"
        "  subprocess.run([ff, '-y', '-f', 'concat', '-safe', '0', '-i', cl, '-c', 'copy', out], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)\n"
    )
    try:
        subprocess.run(
            [python_bin, "-c", pad_script, json.dumps([[str(p), d] for p, d in seg_files]), str(merged_audio)],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
    except subprocess.CalledProcessError as e:
        raise RuntimeError(f"Gagal menggabungkan audio TTS: {(e.stderr or e.stdout or str(e))[-400:]}")
    return merged_audio


def list_outputs() -> list[dict]:
    items = []
    for p in sorted(OUTPUT_DIR.glob("*.mp4"), key=lambda x: x.stat().st_mtime, reverse=True):
        items.append({
            "name": p.name,
            "url": f"/output/{p.name}",
            "size_kb": round(p.stat().st_size / 1024, 1),
            "mtime": int(p.stat().st_mtime),
        })
    return items


class RenderCancelledError(Exception):
    pass


RENDER_JOBS: dict[str, dict] = {}
RENDER_JOBS_LOCK = threading.Lock()


def _set_job_progress(job: dict | None, pct: int, msg: str):
    if not job:
        return
    with RENDER_JOBS_LOCK:
        job["progress"] = max(0, min(100, int(pct)))
        job["message"] = msg


def _check_cancel(job: dict | None):
    if job and job["cancel_event"].is_set():
        raise RenderCancelledError("Render dibatalkan oleh user.")


def run_render_pipeline(body: dict, job: dict | None = None) -> dict:
    script = body.get("script")
    if not script or not script.get("scenes"):
        raise ValueError("Skrip JSON tidak valid atau scenes kosong.")

    cfg = load_config()
    render_mode = (body.get("render_mode") or cfg.get("render_mode", "local")).strip()
    video_model = (body.get("video_model") or cfg.get("video_model", "google/veo-3.1-fast")).strip()
    video_duration = int(body.get("video_duration") or cfg.get("video_duration", 8))
    video_clip_mode = (body.get("video_clip_mode") or cfg.get("video_clip_mode", "single")).strip()
    video_generate_audio = body.get("video_generate_audio")
    if video_generate_audio is None:
        video_generate_audio = cfg.get("video_generate_audio", True)

    audio_mode = body.get("audio_mode") or cfg.get("audio_mode", "openrouter_elevenlabs")
    audio_path = body.get("audio_path", "").strip()
    audio_model = body.get("audio_model") or cfg.get("audio_model", "elevenlabs/eleven-flash-v2.5")
    audio_voice = body.get("audio_voice") or cfg.get("audio_voice", "sarah")
    cfg["audio_mode"] = audio_mode
    video_audio_mode = body.get("video_audio_mode") or cfg.get("video_audio_mode") or ("video_model" if video_generate_audio else "none")
    video_audio_model = body.get("video_audio_model") or cfg.get("video_audio_model") or audio_model
    video_audio_voice = body.get("video_audio_voice") or cfg.get("video_audio_voice") or audio_voice
    video_audio_path = body.get("video_audio_path", "").strip() or audio_path

    slug = slugify(script.get("title", "video"))
    stamp = time.strftime("%Y%m%d_%H%M%S")
    base = f"{slug}_{stamp}"
    json_path = OUTPUT_DIR / f"{base}.json"
    mp4_path = OUTPUT_DIR / f"{base}.mp4"

    vo_lines = [s.get("narration", "").strip() for s in script.get("scenes", []) if s.get("narration", "").strip()]
    vo_txt_path = OUTPUT_DIR / f"{base}_vo.txt"
    vo_txt_path.write_text("\n\n".join(vo_lines), encoding="utf-8")

    cancel_ev = job["cancel_event"] if job else None

    if render_mode == "openrouter_video":
        _check_cancel(job)
        external_audio = None
        native_video_audio = video_audio_mode == "video_model"
        if video_audio_mode in ("openrouter_elevenlabs", "openrouter_tts"):
            _set_job_progress(job, 8, "Membuat audio TTS via OpenRouter...")
            audio_cfg = dict(cfg)
            audio_cfg["_requested_audio_mode"] = video_audio_mode
            audio_cfg["audio_mode"] = video_audio_mode
            external_audio = build_openrouter_audio(
                script,
                base,
                audio_cfg,
                model=video_audio_model,
                voice=video_audio_voice,
            )
        elif video_audio_mode == "upload":
            if not video_audio_path or not os.path.exists(video_audio_path):
                raise ValueError("File audio untuk video AI belum diupload atau tidak ditemukan.")
            external_audio = Path(video_audio_path)
        elif video_audio_mode not in ("none", "video_model"):
            raise ValueError(f"Mode audio video tidak dikenal: {video_audio_mode}")

        _check_cancel(job)
        generate_native_audio = native_video_audio and bool(video_generate_audio)
        meta_jobs = []
        if video_clip_mode == "per_scene":
            clips = []
            scenes_list = script.get("scenes", [])
            total_sc = len(scenes_list)
            for i, sc in enumerate(scenes_list):
                _check_cancel(job)
                _set_job_progress(job, 15 + int((i / max(1, total_sc)) * 70), f"Render AI Video scene {i + 1}/{total_sc}...")
                clip_path = UPLOADS_DIR / f"{base}_clip{i:02d}.mp4"
                prompt = build_scene_video_prompt(sc, title=script.get("title", ""))
                sc_dur = sc.get("duration") or video_duration
                info = call_openrouter_video(
                    prompt=prompt,
                    out_path=clip_path,
                    cfg=cfg,
                    model=video_model,
                    duration=sc_dur,
                    aspect_ratio="9:16",
                    generate_audio=generate_native_audio,
                    cancel_event=cancel_ev,
                    on_progress=lambda p, m, idx=i, n=total_sc: _set_job_progress(
                        job, 15 + int(((idx + p / 100.0) / max(1, n)) * 70), f"Scene {idx + 1}/{n}: {m}"
                    ),
                )
                info["prompt"] = prompt
                meta_jobs.append(info)
                clips.append(clip_path)
            _check_cancel(job)
            _set_job_progress(job, 88, "Menggabungkan klip video (FFmpeg)...")
            if len(clips) == 1:
                mp4_path.write_bytes(clips[0].read_bytes())
            else:
                concat_video_clips(clips, mp4_path)
        else:
            _set_job_progress(job, 15, f"Mengirim job video ke {video_model}...")
            prompt = build_full_video_prompt(script)
            info = call_openrouter_video(
                prompt=prompt,
                out_path=mp4_path,
                cfg=cfg,
                model=video_model,
                duration=video_duration,
                aspect_ratio="9:16",
                generate_audio=generate_native_audio,
                cancel_event=cancel_ev,
                on_progress=lambda p, m: _set_job_progress(job, p, m),
            )
            info["prompt"] = prompt
            meta_jobs.append(info)

        if external_audio:
            _check_cancel(job)
            _set_job_progress(job, 92, "Menggabungkan audio narasi ke video...")
            mux_audio_video(mp4_path, external_audio, mp4_path)

        script["render_mode"] = "openrouter_video"
        script["video_model"] = video_model
        script["video_audio_mode"] = video_audio_mode
        script["video_generate_audio"] = generate_native_audio
        script["video_jobs"] = meta_jobs
        json_path.write_text(json.dumps(script, indent=2, ensure_ascii=False), encoding="utf-8")
        _set_job_progress(job, 100, "Render selesai!")

        return {
            "ok": True,
            "render_mode": "openrouter_video",
            "video_model": video_model,
            "video_url": f"/output/{mp4_path.name}",
            "video_name": mp4_path.name,
            "vo_text_url": f"/output/{vo_txt_path.name}",
            "files": list_outputs(),
        }

    # LOCAL RENDERER PATH
    has_or_tts = audio_mode in ("openrouter_elevenlabs", "openrouter_tts", "elevenlabs_direct")
    if has_or_tts:
        python_bin = get_python_bin()
        seg_files = []
        scenes_list = script.get("scenes", [])
        total_sc = len(scenes_list)
        for i, sc in enumerate(scenes_list):
            _check_cancel(job)
            _set_job_progress(job, 5 + int((i / max(1, total_sc)) * 35), f"Membuat audio TTS scene {i + 1}/{total_sc}...")
            narr = (sc.get("narration") or "").strip()
            seg_mp3 = UPLOADS_DIR / f"{base}_sc{i:02d}.mp3"
            if narr:
                if audio_mode == "elevenlabs_direct":
                    dur = call_elevenlabs_direct_tts(narr, seg_mp3, cfg, model=audio_model, voice=audio_voice)
                else:
                    dur = call_openrouter_tts(narr, seg_mp3, cfg, model=audio_model, voice=audio_voice)
                sc["duration"] = round(max(float(sc.get("duration", 2.0)), dur + 0.25), 2)
                seg_files.append((seg_mp3, sc["duration"]))
            else:
                dur = float(sc.get("duration", 2.5))
                subprocess.run(
                    [
                        python_bin, "-c",
                        "import subprocess, imageio_ffmpeg, sys; "
                        "subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-y', '-f', 'lavfi', '-i', 'anullsrc=r=44100:cl=mono', '-t', sys.argv[1], sys.argv[2]], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)",
                        str(dur), str(seg_mp3),
                    ],
                    check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                )
                seg_files.append((seg_mp3, dur))

        _check_cancel(job)
        _set_job_progress(job, 42, "Menyusun track audio...")
        merged_audio = UPLOADS_DIR / f"{base}_full.wav"
        pad_script = (
            "import json, os, subprocess, sys, tempfile, imageio_ffmpeg\n"
            "ff = imageio_ffmpeg.get_ffmpeg_exe()\n"
            "items = json.loads(sys.argv[1])\n"
            "out = sys.argv[2]\n"
            "with tempfile.TemporaryDirectory() as td:\n"
            "  pads = []\n"
            "  for idx, (p, d) in enumerate(items):\n"
            "    pw = os.path.join(td, f'p{idx:02d}.wav')\n"
            "    subprocess.run([ff, '-y', '-i', p, '-af', f'apad=whole_dur={d:.3f}', '-ar', '44100', '-ac', '1', pw], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)\n"
            "    pads.append(pw)\n"
            "  cl = os.path.join(td, 'c.txt')\n"
            "  with open(cl, 'w') as f:\n"
            "    for pw in pads:\n"
            "      safe_pw = pw.replace('\\\\', '/')\n"
            "      f.write(f\"file '{safe_pw}'\\n\")\n"
            "  subprocess.run([ff, '-y', '-f', 'concat', '-safe', '0', '-i', cl, '-c', 'copy', out], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)\n"
        )
        try:
            subprocess.run(
                [python_bin, "-c", pad_script, json.dumps([[str(p), d] for p, d in seg_files]), str(merged_audio)],
                check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
        except subprocess.CalledProcessError as e:
            raise RuntimeError(f"Gagal menggabungkan audio TTS: {(e.stderr or e.stdout or str(e))[-400:]}")
        script["audio_path"] = str(merged_audio)
        script["tts"] = False
    elif audio_path and os.path.exists(audio_path):
        script["audio_path"] = audio_path
        script["tts"] = False
    elif audio_mode == "none":
        script.pop("audio_path", None)
        script["tts"] = False
    else:
        script.pop("audio_path", None)
        script["tts"] = True
        script["voice"] = audio_voice or "id-ID-ArdiNeural"

    _check_cancel(job)
    json_path.write_text(json.dumps(script, indent=2, ensure_ascii=False), encoding="utf-8")

    python_bin = get_python_bin()
    base_pct = 45 if has_or_tts else 5
    span_pct = 53 if has_or_tts else 93
    _set_job_progress(job, base_pct, "Menjalankan renderer lokal...")

    proc = subprocess.Popen(
        [python_bin, "-u", str(RENDER_SCRIPT), str(json_path), str(mp4_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    if job is not None:
        with RENDER_JOBS_LOCK:
            job["proc"] = proc

    tail_lines = []
    assert proc.stdout is not None
    for raw_line in proc.stdout:
        line = raw_line.strip()
        if line:
            tail_lines.append(line)
            if len(tail_lines) > 25:
                tail_lines.pop(0)
        if line.startswith("PROGRESS:"):
            try:
                rest = line[len("PROGRESS:"):].strip()
                pct_s, msg = rest.split("|", 1)
                sub_pct = max(0, min(100, int(pct_s.strip())))
                mapped = base_pct + int((sub_pct / 100.0) * span_pct)
                _set_job_progress(job, mapped, msg.strip())
            except Exception:
                pass
        if job and job["cancel_event"].is_set():
            proc.terminate()
            break

    ret = proc.wait()
    if job is not None:
        with RENDER_JOBS_LOCK:
            job["proc"] = None

    _check_cancel(job)
    if ret != 0:
        raise RuntimeError(f"Render gagal: {' | '.join(tail_lines[-5:])}")

    _set_job_progress(job, 100, "Render selesai!")
    return {
        "ok": True,
        "video_url": f"/output/{mp4_path.name}",
        "video_name": mp4_path.name,
        "vo_text_url": f"/output/{vo_txt_path.name}",
        "files": list_outputs(),
    }


def _render_worker(body: dict, job: dict):
    try:
        res = run_render_pipeline(body, job=job)
        with RENDER_JOBS_LOCK:
            if job["cancel_event"].is_set():
                job["status"] = "cancelled"
                job["message"] = "Render dibatalkan."
            else:
                job["status"] = "done"
                job["progress"] = 100
                job["message"] = "Render selesai!"
                job["result"] = res
    except RenderCancelledError:
        with RENDER_JOBS_LOCK:
            job["status"] = "cancelled"
            job["message"] = "Render dibatalkan."
    except Exception as e:
        with RENDER_JOBS_LOCK:
            if job["cancel_event"].is_set():
                job["status"] = "cancelled"
                job["message"] = "Render dibatalkan."
            else:
                job["status"] = "error"
                job["error"] = str(e)
                job["message"] = f"Error: {e}"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        sys.stderr.write(f"[app] {format % args}\n")

    def _send_json(self, data, status=200):
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", 0))
        if length == 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path in ("/", "/home", "/home.html"):
            page_file = APP_DIR / "home.html"
        elif path in ("/index.html", "/app", "/app/", "/explainer", "/explainer/"):
            page_file = APP_DIR / "index.html"
        else:
            page_file = None

        if page_file is not None:
            if not page_file.exists():
                self.send_error(404, f"{page_file.name} not found")
                return
            data = page_file.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        if path == "/api/settings":
            cfg = load_config()
            safe = dict(cfg)
            safe["has_api_key"] = bool(cfg.get("openrouter_api_key"))
            safe["openrouter_api_key"] = mask_key(cfg.get("openrouter_api_key", ""))
            safe["has_elevenlabs_key"] = bool(cfg.get("elevenlabs_api_key"))
            safe["elevenlabs_api_key"] = mask_key(cfg.get("elevenlabs_api_key", ""))
            self._send_json(safe)
            return

        if path == "/api/elevenlabs/voices":
            try:
                qs = parse_qs(parsed.query)
                scope = (qs.get("scope") or ["shared"])[0]
                language = (qs.get("language") or ["id"])[0]
                search = (qs.get("search") or [""])[0]
                gender = (qs.get("gender") or [""])[0]
                cfg = load_config()
                res = fetch_elevenlabs_voices(cfg, scope=scope, language=language, search=search, gender=gender)
                self._send_json(res)
            except Exception as e:
                self._send_json({"error": str(e), "voices": []}, 500)
            return

        if path == "/api/outputs":
            self._send_json({"files": list_outputs()})
            return

        if path == "/api/render/status":
            qs = parse_qs(parsed.query)
            job_id = (qs.get("id") or [""])[0]
            with RENDER_JOBS_LOCK:
                job = RENDER_JOBS.get(job_id)
                if not job:
                    self._send_json({"error": "Job render tidak ditemukan."}, 404)
                    return
                snapshot = {
                    "id": job["id"],
                    "status": job["status"],
                    "progress": job["progress"],
                    "message": job["message"],
                    "result": job.get("result"),
                    "error": job.get("error"),
                }
            self._send_json(snapshot)
            return

        if path == "/api/video-models":
            try:
                cfg = load_config()
                models = fetch_openrouter_models_list("/api/v1/videos/models", cfg)
                simplified = [
                    {
                        "id": m.get("id") or m.get("slug") or "",
                        "name": m.get("name") or m.get("id") or "",
                    }
                    for m in models
                    if isinstance(m, dict) and (m.get("id") or m.get("slug"))
                ]
                self._send_json({"models": simplified, "source": "openrouter"})
            except Exception as e:
                self._send_json({
                    "models": [
                        {"id": "google/veo-3.1-fast", "name": "Google Veo 3.1 Fast (Audio + 9:16)"},
                        {"id": "google/veo-3.1", "name": "Google Veo 3.1 (Kualitas Tinggi, Audio + 9:16)"},
                        {"id": "google/veo-3.1-lite", "name": "Google Veo 3.1 Lite (Hemat Kredit)"},
                    ],
                    "source": "fallback",
                    "warning": str(e),
                })
            return

        if path == "/api/speech-models":
            try:
                cfg = load_config()
                models = fetch_openrouter_models_list("/api/v1/audio/speech/models", cfg)
                simplified = [
                    {
                        "id": m.get("id") or m.get("slug") or "",
                        "name": m.get("name") or m.get("id") or "",
                    }
                    for m in models
                    if isinstance(m, dict) and (m.get("id") or m.get("slug"))
                ]
                self._send_json({"models": simplified, "source": "openrouter"})
            except Exception as e:
                self._send_json({
                    "models": [
                        {"id": "google/gemini-3.8-flash-tts", "name": "Google Gemini 3.8 Flash TTS"},
                        {"id": "google/gemini-3.8-flash-lite-tts", "name": "Google Gemini 3.8 Flash Lite TTS"},
                        {"id": "google/gemini-2.5-pro-tts", "name": "Google Gemini 2.5 Pro TTS"},
                        {"id": "elevenlabs/eleven-v4", "name": "ElevenLabs v4"},
                    ],
                    "source": "fallback",
                    "warning": str(e),
                })
            return

        if path == "/api/avatars":
            avatar_dir = ROOT_DIR / "generator" / "assets" / "pa_apep"
            names = sorted(p.stem for p in avatar_dir.glob("*.png")) if avatar_dir.exists() else []
            self._send_json({"avatars": names})
            return

        if path.startswith("/output/"):
            rel = path[len("/output/"):]
            if ".." in rel or rel.startswith("/"):
                self.send_error(403)
                return
            target = OUTPUT_DIR / rel
            if not target.exists() or not target.is_file():
                self.send_error(404)
                return
            mime, _ = mimetypes.guess_type(str(target))
            file_size = target.stat().st_size
            range_hdr = self.headers.get("Range")
            if range_hdr and range_hdr.startswith("bytes="):
                rng = range_hdr[6:].split("-")
                start = int(rng[0]) if rng[0] else 0
                end = int(rng[1]) if len(rng) > 1 and rng[1] else file_size - 1
                end = min(end, file_size - 1)
                self.send_response(206)
                self.send_header("Content-Type", mime or "application/octet-stream")
                self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(end - start + 1))
                self.end_headers()
                with open(target, "rb") as f:
                    f.seek(start)
                    self.wfile.write(f.read(end - start + 1))
                return
            self.send_response(200)
            self.send_header("Content-Type", mime or "application/octet-stream")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(file_size))
            self.end_headers()
            with open(target, "rb") as f:
                self.wfile.write(f.read())
            return

        self.send_error(404)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/settings":
            body = self._read_json()
            cfg = save_config(body)
            safe = dict(cfg)
            safe["has_api_key"] = bool(cfg.get("openrouter_api_key"))
            safe["openrouter_api_key"] = mask_key(cfg.get("openrouter_api_key", ""))
            safe["has_elevenlabs_key"] = bool(cfg.get("elevenlabs_api_key"))
            safe["elevenlabs_api_key"] = mask_key(cfg.get("elevenlabs_api_key", ""))
            self._send_json({"ok": True, "settings": safe})
            return

        if path == "/api/generate-brief":
            try:
                body = self._read_json()
                brief_text = body.get("brief", "").strip()
                video_type = body.get("video_type", "english_explainer")
                if not brief_text:
                    self._send_json({"error": "Brief tidak boleh kosong."}, 400)
                    return
                cfg = load_config()
                if body.get("script_model"):
                    cfg["script_model"] = body["script_model"]
                script = call_openrouter_brief(brief_text, cfg, video_type=video_type)
                self._send_json({"ok": True, "script": script})
            except Exception as e:
                self._send_json({"error": str(e)}, 500)
            return

        if path == "/api/upload-audio":
            try:
                qs = parse_qs(parsed.query)
                orig_name = qs.get("name", ["voiceover.mp3"])[0]
                safe_name = f"{int(time.time())}_{re.sub(r'[^a-zA-Z0-9._-]', '_', orig_name)}"
                length = int(self.headers.get("Content-Length", 0))
                if length <= 0:
                    self._send_json({"error": "File kosong."}, 400)
                    return
                dest = UPLOADS_DIR / safe_name
                dest.write_bytes(self.rfile.read(length))
                self._send_json({"ok": True, "audio_path": str(dest), "filename": safe_name})
            except Exception as e:
                self._send_json({"error": str(e)}, 500)
            return

        if path == "/api/render/cancel":
            try:
                body = self._read_json()
                job_id = (body.get("job_id") or "").strip()
                with RENDER_JOBS_LOCK:
                    job = RENDER_JOBS.get(job_id)
                    if not job:
                        self._send_json({"error": "Job render tidak ditemukan."}, 404)
                        return
                    job["cancel_event"].set()
                    if job["status"] == "running":
                        job["message"] = "Membatalkan render..."
                    proc = job.get("proc")
                if proc and proc.poll() is None:
                    try:
                        proc.terminate()
                        proc.wait(timeout=3)
                    except Exception:
                        try:
                            proc.kill()
                        except Exception:
                            pass
                self._send_json({"ok": True})
            except Exception as e:
                self._send_json({"error": str(e)}, 500)
            return

        if path == "/api/render/start":
            try:
                body = self._read_json()
                script = body.get("script")
                if not script or not script.get("scenes"):
                    self._send_json({"error": "Skrip JSON tidak valid atau scenes kosong."}, 400)
                    return
                job_id = uuid.uuid4().hex[:12]
                job = {
                    "id": job_id,
                    "status": "running",
                    "progress": 2,
                    "message": "Menyiapkan render...",
                    "cancel_event": threading.Event(),
                    "proc": None,
                    "result": None,
                    "error": None,
                }
                with RENDER_JOBS_LOCK:
                    RENDER_JOBS[job_id] = job
                t = threading.Thread(target=_render_worker, args=(body, job), daemon=True)
                t.start()
                self._send_json({"ok": True, "job_id": job_id})
            except Exception as e:
                self._send_json({"error": str(e)}, 500)
            return

        if path == "/api/render":
            try:
                body = self._read_json()
                result = run_render_pipeline(body)
                self._send_json(result)
            except Exception as e:
                self._send_json({"error": str(e)}, 500)
            return

        self.send_error(404)


def main():
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8765"))
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"Short Video Generator App running at http://127.0.0.1:{port} (bind {host})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
