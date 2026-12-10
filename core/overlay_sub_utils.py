import datetime
import os
import re
import subprocess
from PIL import Image, ImageColor, ImageDraw, ImageFont

from core.ffmpeg_utils import FFMPEG_BIN, generate_uid, safe_cleanup, t_file

ASPECT_PRESETS = {
    "TikTok (9:16 - Dọc)": (1080, 1920),
    "Facebook (1:1 - Vuông)": (1080, 1080),
    "YouTube (16:9 - Ngang)": (1920, 1080),
}

BG_COLOR_MAP = {
    "Đen": "#000000",
    "Xám Đậm": "#1E1E1E",
    "Trắng": "#FFFFFF",
    "Xanh Đen": "#0D1B2A",
}

TEXT_COLOR_MAP = {
    "Vàng": "#FFD600",
    "Trắng": "#FFFFFF",
    "Đỏ": "#FF3B30",
    "Xanh Cyan": "#00E5FF",
    "Xanh Lá": "#00E676",
    "Cam": "#FF9100",
    "Đen": "#000000",
}

FONT_CANDIDATES = [
    r"C:\Windows\Fonts\arialbd.ttf",
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\tahomabd.ttf",
    r"C:\Windows\Fonts\arial.ttf",
]


def load_vn_font(px_size):
    px_size = max(10, int(round(px_size)))
    for fp in FONT_CANDIDATES:
        if os.path.exists(fp):
            try:
                return ImageFont.truetype(fp, px_size)
            except Exception:
                continue
    return ImageFont.load_default()


def hex_to_rgba(hex_str, alpha=255):
    try:
        rgb = ImageColor.getrgb(hex_str)
        return (rgb[0], rgb[1], rgb[2], alpha)
    except Exception:
        return (255, 255, 255, alpha)


def hex_to_ass_bgr(hex_str, alpha_hex="00"):
    """Chuyển #RRGGBB sang định dạng màu ASS &HAABBGGRR."""
    try:
        r, g, b = ImageColor.getrgb(hex_str)[:3]
    except Exception:
        r, g, b = 255, 255, 0
    return f"&H{alpha_hex}{b:02X}{g:02X}{r:02X}"


def compute_video_box(src_w, src_h, canvas_w, canvas_h, scale_pct=100.0, norm_cx=0.5, norm_cy=0.5):
    """
    Tính kích thước và vị trí (x, y) của video trên khung canvas_w x canvas_h.
    Mặc định scale_pct=100 sẽ fit vừa khít khung, người dùng có thể zoom và kéo tâm (norm_cx, norm_cy).
    """
    src_w = max(2, src_w)
    src_h = max(2, src_h)
    fit_ratio = min(canvas_w / src_w, canvas_h / src_h)
    factor = fit_ratio * max(0.15, float(scale_pct) / 100.0)
    scaled_w = max(2, (int(round(src_w * factor)) // 2) * 2)
    scaled_h = max(2, (int(round(src_h * factor)) // 2) * 2)

    cx = float(norm_cx) * canvas_w
    cy = float(norm_cy) * canvas_h
    x = int(round(cx - scaled_w / 2))
    y = int(round(cy - scaled_h / 2))
    return scaled_w, scaled_h, x, y


def render_text_overlay_png(text_items, canvas_w, canvas_h, out_png_path):
    """
    Vẽ danh sách text_items lên ảnh PNG trong suốt RGBA kích thước (canvas_w, canvas_h).
    Trả về out_png_path nếu có ít nhất 1 text hợp lệ, ngược lại trả về None.
    """
    valid_items = [it for it in (text_items or []) if str(it.get("text", "")).strip()]
    if not valid_items:
        return None

    img = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    for it in valid_items:
        txt = str(it["text"]).strip()
        nx = float(it.get("x", 0.5))
        ny = float(it.get("y", 0.15))
        size_pct = float(it.get("fontsize_pct", 4.5))
        color_hex = TEXT_COLOR_MAP.get(it.get("color_name", "Vàng"), it.get("color_hex", "#FFD600"))
        bg_box = bool(it.get("bg_box", False))

        px_font = max(16, int(round(canvas_h * (size_pct / 100.0))))
        font = load_vn_font(px_font)
        stroke_w = max(2, int(round(px_font * 0.08)))

        cx = nx * canvas_w
        cy = ny * canvas_h

        bbox = draw.multiline_textbbox(
            (cx, cy),
            txt,
            font=font,
            anchor="mm",
            align="center",
            stroke_width=stroke_w,
        )
        if bg_box:
            pad_x = max(12, int(px_font * 0.35))
            pad_y = max(8, int(px_font * 0.22))
            rx1, ry1, rx2, ry2 = (
                bbox[0] - pad_x,
                bbox[1] - pad_y,
                bbox[2] + pad_x,
                bbox[3] + pad_y,
            )
            draw.rounded_rectangle(
                [rx1, ry1, rx2, ry2],
                radius=max(8, int(px_font * 0.25)),
                fill=(0, 0, 0, 175),
            )

        stroke_rgba = (255, 255, 255, 255) if color_hex.upper() == "#000000" else (0, 0, 0, 255)
        draw.multiline_text(
            (cx, cy),
            txt,
            font=font,
            fill=hex_to_rgba(color_hex, 255),
            anchor="mm",
            align="center",
            stroke_width=stroke_w,
            stroke_fill=stroke_rgba,
        )

    img.save(out_png_path, "PNG")
    return out_png_path


def _format_srt_timestamp(seconds):
    seconds = max(0.0, float(seconds))
    td = datetime.timedelta(seconds=seconds)
    total_sec = int(td.total_seconds())
    hours, rem = divmod(total_sec, 3600)
    minutes, secs = divmod(rem, 60)
    ms = int(round((seconds - total_sec) * 1000))
    if ms >= 1000:
        ms = 999
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def _srt_time_to_seconds(t_str):
    t_str = t_str.strip().replace(",", ".")
    parts = t_str.split(":")
    if len(parts) == 3:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    if len(parts) == 2:
        return int(parts[0]) * 60 + float(parts[1])
    return float(parts[0])


def _seconds_to_ass_time(sec):
    sec = max(0.0, float(sec))
    total_cs = int(round(sec * 100))
    h, rem = divmod(total_cs, 360000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _split_text_into_timed_chunks(text, start_sec, end_sec, max_chars=26, max_words=6):
    """
    Chia một câu thoại dài thành các cụm ngắn (tối đa 5-6 từ / 26 ký tự)
    và phân bổ thời gian [start_sec, end_sec] theo tỷ lệ độ dài chữ,
    giúp phụ đề chạy cuốn chiếu từng cụm theo đúng nhịp nói, không bị chèn thành cục to.
    """
    words = str(text).strip().split()
    if not words:
        return []
    if len(words) <= max_words and len(text.strip()) <= max_chars:
        return [(start_sec, end_sec, " ".join(words))]

    chunks = []
    cur = []
    cur_len = 0
    for w in words:
        add_len = len(w) + (1 if cur else 0)
        if cur and (len(cur) >= max_words or (cur_len + add_len) > max_chars):
            chunks.append(" ".join(cur))
            cur = [w]
            cur_len = len(w)
        else:
            cur.append(w)
            cur_len += add_len
        if w.endswith((".", ",", "!", "?", ";", ":")) and len(cur) >= 3:
            chunks.append(" ".join(cur))
            cur = []
            cur_len = 0
    if cur:
        chunks.append(" ".join(cur))

    total_chars = max(1, sum(len(c) for c in chunks))
    total_dur = max(0.1, end_sec - start_sec)
    timed = []
    t_cursor = start_sec
    for i, ch in enumerate(chunks):
        if i == len(chunks) - 1:
            t_end = end_sec
        else:
            frac = len(ch) / total_chars
            t_end = min(end_sec, t_cursor + max(0.25, total_dur * frac))
        if t_end > t_cursor:
            timed.append((t_cursor, t_end, ch))
            t_cursor = t_end
    return timed


def generate_vietsub_srt(
    video_path,
    mode="auto_translate",
    model_name="base",
    whisper_cache=None,
    status_cb=None,
):
    """
    Dùng AI Whisper nhận diện giọng nói và tạo SRT Tiếng Việt dạng cuốn chiếu từng cụm ngắn:
    - Thoại đến đâu sub hiện đến đó (tối đa ~5-6 từ / 1 dòng gọn gàng, không che mất video).
    """
    import whisper
    from deep_translator import GoogleTranslator

    if whisper_cache is None:
        whisper_cache = {}

    if model_name not in whisper_cache:
        import torch
        device = "cuda" if torch.cuda.is_available() else "cpu"
        if device == "cpu":
            torch.set_num_threads(os.cpu_count() or 4)
        if status_cb:
            dev_lbl = "GPU CUDA" if device == "cuda" else "CPU"
            status_cb(f"Đang nạp model AI Whisper ({model_name} - {dev_lbl})...", "orange")
        whisper_cache[model_name] = whisper.load_model(model_name, device=device)

    model = whisper_cache[model_name]
    uid = generate_uid()
    wav_path = t_file(f"vsub_audio_{uid}.wav")

    try:
        if status_cb:
            status_cb(f"Đang trích xuất âm thanh tạo Việt Sub: {os.path.basename(video_path)}...", "blue")
        res = subprocess.run(
            [
                FFMPEG_BIN,
                "-y",
                "-i",
                video_path,
                "-vn",
                "-acodec",
                "pcm_s16le",
                "-ar",
                "16000",
                "-ac",
                "1",
                "-threads",
                "0",
                wav_path,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="ignore",
        )
        if res.returncode != 0 or not os.path.exists(wav_path):
            return "", whisper_cache

        if status_cb:
            status_cb(f"AI Whisper ({model_name}) đang nhận diện lời thoại...", "orange")

        vi_prompt = (
            "Xin chào, đây là video giới thiệu sản phẩm bằng tiếng Việt chuẩn có dấu, "
            "câu văn tự nhiên, rõ ràng, đúng chính tả."
        )
        if mode == "vi_native":
            result = model.transcribe(
                wav_path,
                language="vi",
                word_timestamps=True,
                initial_prompt=vi_prompt,
                temperature=0.0,
                beam_size=1,
                condition_on_previous_text=False,
            )
        else:
            result = model.transcribe(
                wav_path,
                word_timestamps=True,
                temperature=0.0,
                beam_size=1,
                condition_on_previous_text=False,
            )

        detected_lang = result.get("language", "")
        segments = result.get("segments", [])
        if not segments:
            return "", whisper_cache

        need_translate = mode == "auto_translate" and detected_lang != "vi"
        translator = GoogleTranslator(source="auto", target="vi") if need_translate else None

        if need_translate and status_cb:
            status_cb(f"Đang dịch phụ đề ({detected_lang} -> Tiếng Việt)...", "blue")

        blocks = []
        idx_num = 1

        if not need_translate:
            # Dùng trực tiếp word_timestamps để sub chạy khớp từng cụm 4-5 từ theo đúng nhịp nói!
            for seg in segments:
                words = seg.get("words") or []
                if words:
                    cur_words = []
                    cur_len = 0
                    c_start = None
                    last_end = None
                    for w_obj in words:
                        w_txt = str(w_obj.get("word", "")).strip()
                        if not w_txt:
                            continue
                        w_s = float(w_obj.get("start", seg["start"]))
                        w_e = float(w_obj.get("end", w_s + 0.2))
                        if c_start is None:
                            c_start = w_s
                        gap = (w_s - last_end) if last_end is not None else 0.0
                        add_len = len(w_txt) + (1 if cur_words else 0)
                        if cur_words and (
                            gap > 0.35
                            or len(cur_words) >= 5
                            or (cur_len + add_len) > 24
                        ):
                            blocks.append(
                                f"{idx_num}\n{_format_srt_timestamp(c_start)} --> {_format_srt_timestamp(last_end)}\n{' '.join(cur_words)}"
                            )
                            idx_num += 1
                            cur_words = [w_txt]
                            cur_len = len(w_txt)
                            c_start = w_s
                        else:
                            cur_words.append(w_txt)
                            cur_len += add_len
                        last_end = max(w_e, w_s + 0.12)
                        if w_txt.endswith((".", ",", "!", "?", ";", ":")) and len(cur_words) >= 3:
                            blocks.append(
                                f"{idx_num}\n{_format_srt_timestamp(c_start)} --> {_format_srt_timestamp(last_end)}\n{' '.join(cur_words)}"
                            )
                            idx_num += 1
                            cur_words = []
                            cur_len = 0
                            c_start = None
                    if cur_words and c_start is not None and last_end is not None:
                        blocks.append(
                            f"{idx_num}\n{_format_srt_timestamp(c_start)} --> {_format_srt_timestamp(last_end)}\n{' '.join(cur_words)}"
                        )
                        idx_num += 1
                else:
                    raw_txt = str(seg.get("text", "")).strip()
                    for st, et, ch in _split_text_into_timed_chunks(raw_txt, seg["start"], seg["end"]):
                        blocks.append(
                            f"{idx_num}\n{_format_srt_timestamp(st)} --> {_format_srt_timestamp(et)}\n{ch}"
                        )
                        idx_num += 1
        else:
            for seg in segments:
                raw_txt = str(seg.get("text", "")).strip()
                if not raw_txt:
                    continue
                final_txt = raw_txt
                if translator:
                    try:
                        tr = translator.translate(raw_txt)
                        if tr:
                            final_txt = tr.strip()
                    except Exception:
                        pass
                for st, et, ch in _split_text_into_timed_chunks(final_txt, seg["start"], seg["end"]):
                    blocks.append(
                        f"{idx_num}\n{_format_srt_timestamp(st)} --> {_format_srt_timestamp(et)}\n{ch}"
                    )
                    idx_num += 1

        return "\n\n".join(blocks), whisper_cache
    finally:
        safe_cleanup([wav_path])


def srt_to_ass_file(
    srt_content,
    ass_path,
    canvas_w,
    canvas_h,
    fontsize_pct=3.8,
    color_name="Vàng",
    margin_v_pct=8.0,
    bg_box=False,
):
    """
    Chuyển nội dung SRT thành file .ASS chuẩn khớp độ phân giải (canvas_w x canvas_h).
    Trả về ass_path nếu có ít nhất 1 câu thoại hợp lệ, ngược lại trả về None.
    """
    if not srt_content or not srt_content.strip():
        return None

    events = []
    raw_blocks = re.split(r"\n\s*\n", srt_content.strip().replace("\r\n", "\n"))
    for blk in raw_blocks:
        lines = [ln.strip() for ln in blk.split("\n") if ln.strip()]
        if len(lines) < 2:
            continue
        time_line_idx = -1
        for idx, ln in enumerate(lines):
            if "-->" in ln:
                time_line_idx = idx
                break
        if time_line_idx == -1 or time_line_idx >= len(lines) - 1:
            continue
        t_parts = lines[time_line_idx].split("-->")
        if len(t_parts) != 2:
            continue
        try:
            st = _srt_time_to_seconds(t_parts[0])
            et = _srt_time_to_seconds(t_parts[1])
        except Exception:
            continue
        if et <= st:
            continue
        text_body = "\\N".join(lines[time_line_idx + 1 :])
        text_body = text_body.replace("{", "(").replace("}", ")")
        events.append((_seconds_to_ass_time(st), _seconds_to_ass_time(et), text_body))

    if not events:
        return None

    px_font = max(18, int(round(canvas_h * (float(fontsize_pct) / 100.0))))
    margin_v = max(15, int(round(canvas_h * (float(margin_v_pct) / 100.0))))
    color_hex = TEXT_COLOR_MAP.get(color_name, "#FFD600")
    primary_ass = hex_to_ass_bgr(color_hex, "00")
    outline_ass = "&H00FFFFFF" if color_hex.upper() == "#000000" else "&H00000000"
    back_ass = "&H64000000" if bg_box else "&H80000000"
    border_style = 3 if bg_box else 1
    outline_px = max(3, int(round(px_font * 0.09)))
    shadow_px = 0 if bg_box else 1

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {canvas_w}
PlayResY: {canvas_h}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,{px_font},{primary_ass},&H000000FF,{outline_ass},{back_ass},-1,0,0,0,100,100,0,0,{border_style},{outline_px},{shadow_px},2,40,40,{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    with open(ass_path, "w", encoding="utf-8-sig") as f:
        f.write(header)
        for st, et, txt in events:
            f.write(f"Dialogue: 0,{st},{et},Default,,0,0,0,,{txt}\n")

    return ass_path
