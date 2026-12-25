---
name: english-short-video
description: Generate and render 9:16 vertical English learning short videos (Reels/TikTok/Shorts) from a brief, following a Hook -> Problem/Solution -> CTA structure and rendering directly to output/*.mp4.
---

# English Short Video Generator Skill

Use this skill whenever the user provides a brief or topic to create an English learning short video.

## 1. Narrative Structure (Hook → Penyelesaian Masalah → CTA)

Every video script must follow this 3-part flow in casual, engaging Indonesian ("gue/lo" or "kamu/aku" matching the brief):

1. **Hook (Scene 1, ~3-4s):**
   - Call out a common mistake, relatable struggle, or curiosity gap.
   - Example: *"STOP bilang 'I'm fine' terus! Ini bikin bahasa Inggris lo terdengar kaku."*
2. **Penyelesaian Masalah (Scenes 2..N-1, ~3.5-5s each):**
   - Break down the solution into clear numbered steps (`LANGKAH 1/X`, `LANGKAH 2/X`, ...).
   - Use `comparison` cards (Hindari vs Pakai Ini), `example` cards (Phrase + Meaning + Example sentence), or `list` cards.
3. **CTA (Final Scene, ~3-4s):**
   - Summarize the takeaway and give a clear call-to-action (Save, Share, Follow, or comment).

## 2. Script JSON Schema

Save the generated script to `output/<slug>.json`:

```json
{
  "title": "Video Title",
  "scenes": [
    {
      "duration": 3.5,
      "step_num": 0,
      "total_steps": 0,
      "step_label": "",
      "headline_top": "STOP BILANG",
      "headline_accent": "\"I'M FINE\" TERUS!",
      "narration": "Masih sering jawab I'm fine? Ini alternatif yang lebih natural!",
      "card": {
        "type": "comparison",
        "header": "Speaking Tips",
        "bad": "I'm fine, thank you. And you?",
        "good": "I'm doing great, thanks! How about you?"
      }
    }
  ]
}
```

### Supported `card.type` values:
- `comparison`: `header`, `bad`, `good`
- `example`: `header`, `phrase`, `meaning`, `example`
- `list`: `header`, `items` (up to 4 strings), `active_index` (0-based int)
- `cta`: `header`, `title`, `subtitle`

## 3. Rendering the Video

Run the renderer using the project's virtual environment:

```bash
.venv/bin/python generator/render_video.py output/<slug>.json output/<slug>.mp4
```

Verify the output `.mp4` exists in `output/` and report the file path to the user.
