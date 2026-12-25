#!/usr/bin/env python3
"""
Vertical 9:16 (1080x1920) Short Video Renderer for English Learning Videos.
Features entrance animations, active-element pulse/highlights, word-by-word
subtitles, and Pa Apep cut-to-cut avatar in the bottom-left corner.
"""

import asyncio
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import textwrap

import edge_tts
import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont

WIDTH = 1080
HEIGHT = 1920
FPS = 24

BG_COLOR = (11, 11, 14)
CARD_BG = (24, 24, 28)
CARD_BORDER = (46, 46, 54)
WHITE = (255, 255, 255)
GRAY = (161, 161, 170)
YELLOW = (250, 204, 21)
DARK_TEXT = (15, 15, 18)
GREEN = (34, 197, 94)
RED = (239, 68, 68)
SUBTITLE_BG = (28, 28, 34)

ASSETS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "pa_apep")
DEFAULT_EXPRESSIONS = ["surprised", "focused", "thinking", "smirk", "laughing", "determined"]


def ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


def load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        ]
    )
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


FONT_STEP = load_font(28, bold=True)
FONT_HEAD_TOP = load_font(64, bold=True)
FONT_HEAD_ACCENT = load_font(64, bold=True)
FONT_CARD_TITLE = load_font(44, bold=True)
FONT_CARD_BODY = load_font(36, bold=False)
FONT_CARD_BOLD = load_font(38, bold=True)
FONT_CARD_SMALL = load_font(28, bold=False)
FONT_SUBTITLE = load_font(40, bold=True)


def load_avatar(expression: str) -> Image.Image | None:
    path = os.path.join(ASSETS_DIR, f"{expression}.png")
    if not os.path.exists(path):
        path = os.path.join(ASSETS_DIR, "neutral.png")
    if os.path.exists(path):
        return Image.open(path).convert("RGBA")
    return None


def draw_rounded_rect(draw: ImageDraw.ImageDraw, xy, radius: int, fill, outline=None, width: int = 2):
    draw.rounded_rectangle(xy, radius=radius, fill=fill, outline=outline, width=width)


def draw_centered_text(draw: ImageDraw.ImageDraw, y: int, text: str, font, fill):
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    draw.text(((WIDTH - tw) // 2, y), text, font=font, fill=fill)
    return bbox[3] - bbox[1]


def draw_step_bar(draw: ImageDraw.ImageDraw, step_num: int, total_steps: int, step_label: str, y_offset: int = 0):
    if not step_num or not total_steps:
        return
    y = 110 + y_offset
    pill_text = f"LANGKAH {step_num}/{total_steps}"
    bbox = draw.textbbox((0, 0), pill_text, font=FONT_STEP)
    pw = (bbox[2] - bbox[0]) + 40
    ph = (bbox[3] - bbox[1]) + 24

    total_w = pw + 24 + (draw.textbbox((0, 0), step_label, font=FONT_STEP)[2]) + 24 + total_steps * 22
    start_x = max(60, (WIDTH - total_w) // 2)

    draw_rounded_rect(draw, [start_x, y, start_x + pw, y + ph], radius=20, fill=YELLOW)
    draw.text((start_x + 20, y + 10), pill_text, font=FONT_STEP, fill=DARK_TEXT)

    label_x = start_x + pw + 20
    draw.text((label_x, y + 10), step_label, font=FONT_STEP, fill=WHITE)

    dots_x = label_x + draw.textbbox((0, 0), step_label, font=FONT_STEP)[2] + 20
    dot_y = y + ph // 2
    for i in range(1, total_steps + 1):
        color = YELLOW if i <= step_num else (82, 82, 91)
        r = 8 if i == step_num else 6
        draw.ellipse([dots_x - r, dot_y - r, dots_x + r, dot_y + r], fill=color)
        dots_x += 22


def wrap_text_px(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> list[str]:
    """Wrap text into lines that fit within max_width pixels."""
    words = (text or "").split()
    if not words:
        return []
    lines = []
    cur = words[0]
    for w in words[1:]:
        cand = f"{cur} {w}"
        if draw.textbbox((0, 0), cand, font=font)[2] <= max_width:
            cur = cand
        else:
            lines.append(cur)
            cur = w
    lines.append(cur)
    return lines


def draw_headline(draw: ImageDraw.ImageDraw, top_text: str, accent_text: str, y_offset: int = 0):
    y = 220 + y_offset
    if top_text:
        for line in wrap_text_px(draw, top_text.upper(), FONT_HEAD_TOP, WIDTH - 100)[:2]:
            h = draw_centered_text(draw, y, line, FONT_HEAD_TOP, WHITE)
            y += h + 16

    if accent_text:
        y += 8
        for line in wrap_text_px(draw, accent_text.upper(), FONT_HEAD_ACCENT, WIDTH - 150)[:2]:
            bbox = draw.textbbox((0, 0), line, font=FONT_HEAD_ACCENT)
            tw = bbox[2] - bbox[0]
            th = bbox[3] - bbox[1]
            pad_x, pad_y = 32, 16
            x0 = (WIDTH - tw) // 2 - pad_x
            x1 = (WIDTH + tw) // 2 + pad_x
            draw_rounded_rect(draw, [x0, y, x1, y + th + pad_y * 2], radius=20, fill=YELLOW)
            draw.text(((WIDTH - tw) // 2, y + pad_y - 4), line, font=FONT_HEAD_ACCENT, fill=DARK_TEXT)
            y += th + pad_y * 2 + 14


def draw_card(draw: ImageDraw.ImageDraw, card: dict, t_sec: float, y_offset: int = 0):
    if not card:
        return
    x0, y0, x1, y1 = 80, 560 + y_offset, WIDTH - 80, 1340 + y_offset
    draw_rounded_rect(draw, [x0, y0, x1, y1], radius=36, fill=CARD_BG, outline=CARD_BORDER, width=3)

    # Top browser-like bar
    draw.line([(x0, y0 + 70), (x1, y0 + 70)], fill=CARD_BORDER, width=2)
    for idx, c in enumerate([(239, 68, 68), (250, 204, 21), (34, 197, 94)]):
        cx = x0 + 40 + idx * 28
        cy = y0 + 35
        draw.ellipse([cx - 8, cy - 8, cx + 8, cy + 8], fill=c)

    header = card.get("header", "English Tips")
    draw.text((x0 + 140, y0 + 20), header, font=FONT_CARD_SMALL, fill=GRAY)

    cy = y0 + 115
    inner_max_w = (x1 - 50) - (x0 + 80) - 24
    card_type = card.get("type", "example")
    pulse = 0.5 + 0.5 * math.sin(t_sec * 6.0)  # 0..1 smooth pulse

    if card_type == "comparison":
        bad = card.get("bad", "")
        good = card.get("good", "")

        # Bad box
        draw_rounded_rect(draw, [x0 + 50, cy, x1 - 50, cy + 225], radius=24, fill=(38, 22, 24), outline=RED, width=2)
        draw.text((x0 + 80, cy + 22), "HINDARI (Kaku / Kurang Natural):", font=FONT_CARD_SMALL, fill=RED)
        by = cy + 70
        for line in wrap_text_px(draw, bad, FONT_CARD_BOLD, inner_max_w)[:3]:
            draw.text((x0 + 80, by), line, font=FONT_CARD_BOLD, fill=WHITE)
            by += 46

        cy += 255
        # Good box with animated highlight pulse
        good_outline = YELLOW if pulse > 0.5 else GREEN
        good_width = 4 if pulse > 0.5 else 2
        draw_rounded_rect(draw, [x0 + 50, cy, x1 - 50, cy + 245], radius=24, fill=(20, 38, 28), outline=good_outline, width=good_width)
        draw.text((x0 + 80, cy + 22), "PAKAI INI (Lebih Natural):", font=FONT_CARD_SMALL, fill=GREEN)
        gy = cy + 70
        for line in wrap_text_px(draw, good, FONT_CARD_BOLD, inner_max_w)[:3]:
            draw.text((x0 + 80, gy), line, font=FONT_CARD_BOLD, fill=YELLOW)
            gy += 46

    elif card_type == "list":
        items = card.get("items", [])[:4]
        active_idx = card.get("active_index", -1)
        avail_h = (y1 - 30) - cy
        gap = 20
        box_h = min(135, (avail_h - gap * max(0, len(items) - 1)) // max(1, len(items)))
        for i, item in enumerate(items):
            is_active = i == active_idx
            nudge = int(8 * pulse) if is_active else 0
            box_fill = (48, 42, 20) if is_active else (32, 32, 38)
            box_outline = YELLOW if is_active else CARD_BORDER
            border_w = 4 if is_active else 2
            draw_rounded_rect(
                draw,
                [x0 + 50 + nudge, cy, x1 - 50 + nudge, cy + box_h],
                radius=20,
                fill=box_fill,
                outline=box_outline,
                width=border_w,
            )
            text_color = YELLOW if is_active else WHITE
            item_font = FONT_CARD_BOLD
            wrapped = wrap_text_px(draw, item, item_font, inner_max_w)
            if len(wrapped) > 1:
                item_font = FONT_CARD_BODY
                wrapped = wrap_text_px(draw, item, item_font, inner_max_w)[:2]
            line_h = 42
            total_th = len(wrapped) * line_h
            ty = cy + max(14, (box_h - total_th) // 2)
            for line in wrapped:
                draw.text((x0 + 80 + nudge, ty), line, font=item_font, fill=text_color)
                ty += line_h
            cy += box_h + gap

    elif card_type == "cta":
        title = card.get("title", "Follow untuk Tips Lainnya!")
        subtitle = card.get("subtitle", "Save & Share video ini")
        ty = cy + 90
        for line in wrap_text_px(draw, title, FONT_CARD_TITLE, (x1 - x0) - 120)[:3]:
            h = draw_centered_text(draw, ty, line, FONT_CARD_TITLE, WHITE)
            ty += h + 16
        ty += 30
        pad = int(6 * pulse)
        draw_rounded_rect(
            draw,
            [x0 + 140 - pad, ty - pad // 2, x1 - 140 + pad, ty + 90 + pad // 2],
            radius=45,
            fill=YELLOW,
            outline=WHITE,
            width=3,
        )
        draw_centered_text(draw, ty + 24, subtitle, FONT_CARD_BOLD, DARK_TEXT)

    else:  # example
        phrase = card.get("phrase", "")
        meaning = card.get("meaning", "")
        example = card.get("example", "")
        for line in wrap_text_px(draw, phrase, FONT_CARD_TITLE, (x1 - x0) - 100)[:3]:
            h = draw_centered_text(draw, cy, line, FONT_CARD_TITLE, YELLOW)
            cy += h + 14
        cy += 18
        if meaning:
            for line in wrap_text_px(draw, f"Arti: {meaning}", FONT_CARD_BODY, (x1 - x0) - 100)[:3]:
                h = draw_centered_text(draw, cy, line, FONT_CARD_BODY, GRAY)
                cy += h + 10
            cy += 24
        if example:
            ex_lines = wrap_text_px(draw, f'"{example}"', FONT_CARD_BODY, inner_max_w)[:3]
            ex_h = max(160, 48 * len(ex_lines) + 54)
            ex_outline = YELLOW if pulse > 0.5 else CARD_BORDER
            draw_rounded_rect(draw, [x0 + 50, cy, x1 - 50, min(y1 - 24, cy + ex_h)], radius=24, fill=(32, 32, 38), outline=ex_outline, width=3)
            ey = cy + 28
            for line in ex_lines:
                draw.text((x0 + 80, ey), line, font=FONT_CARD_BODY, fill=WHITE)
                ey += 48


def draw_subtitle(draw: ImageDraw.ImageDraw, words: list[str], active_word_idx: int):
    if not words:
        return

    # Wrap words into lines that fit comfortably inside 940px (and max 5 words per line)
    max_line_w = WIDTH - 140
    space_w = 14
    lines = []
    cur_chunk = []
    cur_start = 0
    cur_w = 0
    for idx, w in enumerate(words):
        ww = draw.textbbox((0, 0), w, font=FONT_SUBTITLE)[2]
        next_w = ww if not cur_chunk else cur_w + space_w + ww
        if cur_chunk and (len(cur_chunk) >= 5 or next_w > max_line_w):
            lines.append((cur_start, cur_chunk))
            cur_chunk = [w]
            cur_start = idx
            cur_w = ww
        else:
            cur_chunk.append(w)
            cur_w = next_w
    if cur_chunk:
        lines.append((cur_start, cur_chunk))

    # Paginate into 2-line pages and display the page containing active_word_idx
    pages = [lines[i : i + 2] for i in range(0, len(lines), 2)]
    active_page = pages[0]
    for page in pages:
        p_start = page[0][0]
        p_end = page[-1][0] + len(page[-1][1]) - 1
        if p_start <= active_word_idx <= p_end:
            active_page = page
            break
    else:
        if pages and active_word_idx > pages[-1][-1][0]:
            active_page = pages[-1]

    y = 1440
    for start_idx, chunk in active_page:
        word_widths = [draw.textbbox((0, 0), w, font=FONT_SUBTITLE)[2] for w in chunk]
        total_w = sum(word_widths) + space_w * (len(chunk) - 1)
        x = (WIDTH - total_w) // 2

        draw_rounded_rect(draw, [x - 24, y - 12, x + total_w + 24, y + 58], radius=18, fill=SUBTITLE_BG)

        for offset, w in enumerate(chunk):
            is_active = (start_idx + offset) == active_word_idx
            ww = word_widths[offset]
            if is_active:
                draw_rounded_rect(draw, [x - 8, y - 6, x + ww + 8, y + 52], radius=10, fill=YELLOW)
                draw.text((x, y), w, font=FONT_SUBTITLE, fill=DARK_TEXT)
            else:
                draw.text((x, y), w, font=FONT_SUBTITLE, fill=WHITE)
            x += ww + space_w
        y += 80


def paste_avatar(img: Image.Image, avatar: Image.Image | None, ent_progress: float):
    if avatar is None:
        return
    # Pop-in scale + subtle bounce
    scale = 0.7 + 0.3 * ease_out_cubic(ent_progress)
    size = int(170 * scale)
    resized = avatar.resize((size, size), Image.Resampling.LANCZOS)
    x = 55 + (170 - size) // 2
    y = 1650 + (170 - size) // 2
    img.paste(resized, (x, y), resized)


_COQUI_TTS = None


def get_coqui_tts(model_name: str = "tts_models/en/ljspeech/tacotron2-DDC"):
    global _COQUI_TTS
    if _COQUI_TTS is None:
        from TTS.api import TTS
        _COQUI_TTS = TTS(model_name=model_name, progress_bar=False, gpu=False)
    return _COQUI_TTS


def split_bilingual_segments(text: str) -> list[tuple[str, str]]:
    """Split text into ('id'|'en', segment) pairs.
    Supports explicit [en]...[/en] tags, or auto-detects quoted English phrases.
    """
    if "[en]" in text:
        parts = re.split(r"(\[en\].*?\[/en\])", text, flags=re.IGNORECASE)
        res = []
        for p in parts:
            p = p.strip()
            if not p:
                continue
            if p.lower().startswith("[en]") and p.lower().endswith("[/en]"):
                res.append(("en", p[4:-5].strip()))
            else:
                res.append(("id", p))
        return res

    # Auto-detect common English phrases / contractions
    en_pattern = r"((?:[A-Za-z]+'[A-Za-z]+|[A-Za-z]+)(?:\s+(?:[A-Za-z]+'[A-Za-z]+|[A-Za-z]+))*)"
    en_vocab = {
        "i'm", "fine", "doing", "great", "thanks", "thank", "you", "can't",
        "complain", "not", "bad", "pretty", "good", "how", "about", "hey",
        "follow", "save", "share", "english", "speaking", "tips", "hanging",
    }
    tokens = text.split()
    segments = []
    cur_lang = None
    cur_words = []
    for tok in tokens:
        clean = re.sub(r"[^a-zA-Z']", "", tok).lower()
        lang = "en" if clean in en_vocab else "id"
        if cur_lang is None:
            cur_lang = lang
        if lang != cur_lang:
            segments.append((cur_lang, " ".join(cur_words)))
            cur_words = [tok]
            cur_lang = lang
        else:
            cur_words.append(tok)
    if cur_words:
        segments.append((cur_lang, " ".join(cur_words)))
    return segments


async def _tts_to_file(text: str, out_path: str, voice: str = "id-ID-ArdiNeural", rate: str = "+5%", coqui_model: str = "tts_models/en/ljspeech/tacotron2-DDC"):
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    segments = split_bilingual_segments(text)
    if len(segments) <= 1 and segments and segments[0][0] == "id":
        from gtts import gTTS
        tts = gTTS(text=text, lang="id", slow=False)
        tts.save(out_path)
        return

    with tempfile.TemporaryDirectory() as seg_dir:
        wav_files = []
        for idx, (lang, seg_text) in enumerate(segments):
            seg_wav = os.path.join(seg_dir, f"seg_{idx:03d}.wav")
            if lang == "en":
                tts = get_coqui_tts(coqui_model)
                tts.tts_to_file(text=seg_text, file_path=seg_wav)
            else:
                from gtts import gTTS
                seg_mp3 = os.path.join(seg_dir, f"seg_{idx:03d}.mp3")
                gTTS(text=seg_text, lang="id", slow=False).save(seg_mp3)
                subprocess.run(
                    [ffmpeg_exe, "-y", "-i", seg_mp3, "-ar", "22050", "-ac", "1", seg_wav],
                    check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                )
            # Normalize sample rate/channels for clean concat
            norm_wav = os.path.join(seg_dir, f"norm_{idx:03d}.wav")
            subprocess.run(
                [ffmpeg_exe, "-y", "-i", seg_wav, "-ar", "22050", "-ac", "1", norm_wav],
                check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
            wav_files.append(norm_wav)

        concat_txt = os.path.join(seg_dir, "concat.txt")
        with open(concat_txt, "w") as cf:
            for wf in wav_files:
                cf.write(f"file '{wf}'\n")
        merged_wav = os.path.join(seg_dir, "merged.wav")
        subprocess.run(
            [ffmpeg_exe, "-y", "-f", "concat", "-safe", "0", "-i", concat_txt, "-c", "copy", merged_wav],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        subprocess.run(
            [ffmpeg_exe, "-y", "-i", merged_wav, out_path],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )


def get_audio_duration(ffmpeg_exe: str, audio_path: str) -> float:
    res = subprocess.run(
        [ffmpeg_exe, "-i", audio_path],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", res.stderr)
    if not m:
        return 3.5
    h, mn, s = int(m.group(1)), int(m.group(2)), float(m.group(3))
    return h * 3600 + mn * 60 + s


def render_video(script_path: str, output_path: str):
    with open(script_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    scenes = data.get("scenes", [])
    if not scenes:
        raise ValueError("Script JSON must contain a non-empty 'scenes' list.")

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    voice = data.get("voice", "id-ID-ArdiNeural")
    use_tts = data.get("tts", True) and not data.get("audio_path")

    with tempfile.TemporaryDirectory() as tmpdir:
        frame_idx = 0
        scene_audio_files = []

        for s_idx, scene in enumerate(scenes):
            narration = scene.get("narration", "")
            words = narration.split()

            scene_audio = None
            duration = float(scene.get("duration", 3.5))
            num_scenes = len(scenes)
            if use_tts and narration.strip():
                print(f"PROGRESS: {int(5 + (s_idx / max(1, num_scenes)) * 25)}|Membuat audio lokal scene {s_idx + 1}/{num_scenes}...", flush=True)
                scene_audio = os.path.join(tmpdir, f"scene_{s_idx:03d}.mp3")
                asyncio.run(_tts_to_file(narration, scene_audio, voice=voice))
                audio_dur = get_audio_duration(ffmpeg_exe, scene_audio)
                duration = max(duration, audio_dur + 0.35)
                scene_audio_files.append((scene_audio, duration))
            elif use_tts:
                # Silent placeholder if a scene has no narration
                sil = os.path.join(tmpdir, f"sil_{s_idx:03d}.mp3")
                subprocess.run(
                    [ffmpeg_exe, "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono", "-t", str(duration), sil],
                    check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                )
                scene_audio_files.append((sil, duration))

            total_frames = max(1, int(duration * FPS))
            expr = scene.get("avatar") or DEFAULT_EXPRESSIONS[s_idx % len(DEFAULT_EXPRESSIONS)]
            avatar_img = load_avatar(expr)

            base_pct = 30 if use_tts else 5
            span_pct = 55 if use_tts else 80
            for f_i in range(total_frames):
                if f_i % 12 == 0 or f_i == total_frames - 1:
                    scene_frac = (s_idx + (f_i + 1) / total_frames) / max(1, num_scenes)
                    pct = int(base_pct + scene_frac * span_pct)
                    print(f"PROGRESS: {pct}|Merender frame scene {s_idx + 1}/{num_scenes} ({f_i + 1}/{total_frames})...", flush=True)
                t_sec = f_i / FPS
                ent_p = min(1.0, t_sec / 0.4)
                eased = ease_out_cubic(ent_p)

                head_y_off = int((1.0 - eased) * -45)
                card_y_off = int((1.0 - eased) * 70)

                img = Image.new("RGB", (WIDTH, HEIGHT), BG_COLOR)
                draw = ImageDraw.Draw(img)

                draw_step_bar(
                    draw,
                    scene.get("step_num", 0),
                    scene.get("total_steps", 0),
                    scene.get("step_label", ""),
                    y_offset=head_y_off // 2,
                )
                draw_headline(
                    draw,
                    scene.get("headline_top", ""),
                    scene.get("headline_accent", ""),
                    y_offset=head_y_off,
                )
                draw_card(draw, scene.get("card"), t_sec=t_sec, y_offset=card_y_off)

                if words:
                    active_idx = min(len(words) - 1, int((f_i / total_frames) * len(words)))
                    draw_subtitle(draw, words, active_idx)

                paste_avatar(img, avatar_img, ent_p)

                frame_path = os.path.join(tmpdir, f"frame_{frame_idx:05d}.png")
                img.save(frame_path)
                frame_idx += 1

        final_audio = data.get("audio_path")
        if use_tts and scene_audio_files:
            # Pad each scene audio to its exact scene duration and concatenate
            padded_files = []
            for idx, (af, dur) in enumerate(scene_audio_files):
                padded = os.path.join(tmpdir, f"pad_{idx:03d}.wav")
                subprocess.run(
                    [
                        ffmpeg_exe, "-y", "-i", af,
                        "-af", f"apad=whole_dur={dur:.3f}",
                        "-ar", "24000", "-ac", "1",
                        padded,
                    ],
                    check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                )
                padded_files.append(padded)

            concat_list = os.path.join(tmpdir, "concat.txt")
            with open(concat_list, "w") as cf:
                for pf in padded_files:
                    cf.write(f"file '{pf}'\n")
            final_audio = os.path.join(tmpdir, "full_audio.wav")
            subprocess.run(
                [ffmpeg_exe, "-y", "-f", "concat", "-safe", "0", "-i", concat_list, "-c", "copy", final_audio],
                check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )

        cmd = [
            ffmpeg_exe,
            "-y",
            "-framerate",
            str(FPS),
            "-i",
            os.path.join(tmpdir, "frame_%05d.png"),
        ]

        if final_audio and os.path.exists(final_audio):
            cmd.extend(["-i", final_audio, "-c:a", "aac", "-b:a", "192k", "-shortest"])

        cmd.extend([
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            output_path,
        ])

        print("PROGRESS: 90|Menggabungkan video & audio (FFmpeg)...", flush=True)
        subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    print("PROGRESS: 100|Render selesai!", flush=True)
    print(f"Rendered video saved to: {output_path}")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: render_video.py <script.json> <output.mp4>")
        sys.exit(1)
    render_video(sys.argv[1], sys.argv[2])
