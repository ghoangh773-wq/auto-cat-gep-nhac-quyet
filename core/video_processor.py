import math
import os
import random
import re
import shutil
import subprocess

from core.audio_processor import (
    denoise_video_audio,
    mix_music_with_video,
    mute_video,
)
from core.ffmpeg_utils import (
    FFMPEG_BIN,
    escape_ff_sub_path,
    generate_uid,
    get_audio_duration,
    get_media_info,
    run_cmd,
    safe_cleanup,
    safe_ff_path,
    t_file,
)
from core.overlay_sub_utils import (
    ASPECT_PRESETS,
    BG_COLOR_MAP,
    compute_video_box,
    generate_vietsub_srt,
    render_text_overlay_png,
    srt_to_ass_file,
)


SILENCE_PRESETS = {
    "Vừa": {"noise_db": -34.0, "min_silence_sec": 0.40, "padding_sec": 0.10},
    "Sát": {"noise_db": -30.0, "min_silence_sec": 0.22, "padding_sec": 0.05},
    "Cực sát": {"noise_db": -26.0, "min_silence_sec": 0.14, "padding_sec": 0.02},
}


def detect_speech_intervals(
    input_path,
    noise_db=-30.0,
    min_silence_sec=0.22,
    padding_sec=0.05,
):
    """Phát hiện các đoạn có âm thanh (loại bỏ khoảng lặng) bằng FFmpeg silencedetect."""
    info = get_media_info(input_path)
    duration = info["duration"]
    if duration <= 0 or not info["has_audio"]:
        return [(0.0, duration)] if duration > 0 else [], duration

    res = subprocess.run(
        [
            FFMPEG_BIN,
            "-i",
            input_path,
            "-vn",
            "-af",
            f"silencedetect=noise={noise_db}dB:d={min_silence_sec}",
            "-f",
            "null",
            "-",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="ignore",
    )
    stderr = res.stderr or ""

    silences = []
    cur_start = None
    for line in stderr.splitlines():
        m_start = re.search(r"silence_start:\s*([0-9.+-]+)", line)
        if m_start:
            cur_start = max(0.0, float(m_start.group(1)))
            continue
        m_end = re.search(r"silence_end:\s*([0-9.+-]+)", line)
        if m_end:
            s_end = min(duration, float(m_end.group(1)))
            s_start = cur_start if cur_start is not None else 0.0
            if s_end > s_start:
                silences.append((s_start, s_end))
            cur_start = None

    if cur_start is not None and cur_start < duration:
        silences.append((cur_start, duration))

    if not silences:
        return [(0.0, duration)], duration

    raw_speech = []
    pos = 0.0
    for s_start, s_end in silences:
        if s_start > pos:
            raw_speech.append((pos, s_start))
        pos = max(pos, s_end)
    if pos < duration:
        raw_speech.append((pos, duration))

    if not raw_speech:
        return [], duration

    padded = []
    merge_gap = 0.02 if padding_sec <= 0.06 else 0.05
    for s, e in raw_speech:
        ps = max(0.0, s - padding_sec)
        pe = min(duration, e + padding_sec)
        if pe - ps < 0.08:
            continue
        if padded and ps <= padded[-1][1] + merge_gap:
            padded[-1] = (padded[-1][0], max(padded[-1][1], pe))
        else:
            padded.append((ps, pe))

    return padded, duration


def _concat_intervals_via_filter(input_path, intervals, has_audio, output_path):
    filter_parts = []
    concat_inputs = []
    for i, (s, e) in enumerate(intervals):
        filter_parts.append(f"[0:v]trim=start={s:.3f}:end={e:.3f},setpts=PTS-STARTPTS[v{i}]")
        if has_audio:
            filter_parts.append(f"[0:a]atrim=start={s:.3f}:end={e:.3f},asetpts=PTS-STARTPTS[a{i}]")
            concat_inputs.append(f"[v{i}][a{i}]")
        else:
            concat_inputs.append(f"[v{i}]")

    n = len(intervals)
    if has_audio:
        filter_parts.append(f"{''.join(concat_inputs)}concat=n={n}:v=1:a=1[outv][outa]")
        maps = ["-map", "[outv]", "-map", "[outa]", "-c:a", "aac", "-ar", "44100", "-ac", "2"]
    else:
        filter_parts.append(f"{''.join(concat_inputs)}concat=n={n}:v=1:a=0[outv]")
        maps = ["-map", "[outv]"]

    cmd = [
        FFMPEG_BIN,
        "-y",
        "-i",
        input_path,
        "-filter_complex",
        ";".join(filter_parts),
        *maps,
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-threads",
        "0",
        output_path,
    ]
    run_cmd(cmd)


def cut_silence_from_video(
    input_path,
    output_path,
    noise_db=-35.0,
    min_silence_sec=0.5,
    padding_sec=0.12,
    status_cb=None,
):
    """Cắt bỏ khoảng lặng khỏi video và nối liền các đoạn có tiếng nói."""
    info = get_media_info(input_path)
    if not info["has_audio"]:
        shutil.copy2(input_path, output_path)
        return output_path, 1, 0.0

    if status_cb:
        status_cb(f"Đang phân tích khoảng lặng: {os.path.basename(input_path)}...", "blue")

    intervals, duration = detect_speech_intervals(
        input_path,
        noise_db=noise_db,
        min_silence_sec=min_silence_sec,
        padding_sec=padding_sec,
    )

    if not intervals:
        shutil.copy2(input_path, output_path)
        return output_path, 1, 0.0

    kept_dur = sum(e - s for s, e in intervals)
    removed_dur = max(0.0, duration - kept_dur)

    if len(intervals) == 1 and intervals[0][0] <= 0.05 and abs(intervals[0][1] - duration) <= 0.1:
        shutil.copy2(input_path, output_path)
        return output_path, 1, 0.0

    if status_cb:
        status_cb(
            f"Đang cắt bỏ {removed_dur:.1f}s khoảng lặng ({len(intervals)} đoạn nói)...",
            "orange",
        )

    if len(intervals) <= 30:
        _concat_intervals_via_filter(input_path, intervals, info["has_audio"], output_path)
        return output_path, len(intervals), removed_dur

    uid = generate_uid()
    temp_files = []
    batch_size = 25
    try:
        concat_txt = t_file(f"sil_concat_{uid}.txt")
        temp_files.append(concat_txt)
        lines = []
        for b_idx in range(0, len(intervals), batch_size):
            batch = intervals[b_idx : b_idx + batch_size]
            chunk_path = t_file(f"sil_chunk_{uid}_{b_idx}.mp4")
            temp_files.append(chunk_path)
            _concat_intervals_via_filter(input_path, batch, info["has_audio"], chunk_path)
            lines.append(f"file '{safe_ff_path(chunk_path)}'\n")

        with open(concat_txt, "w", encoding="utf-8") as f:
            f.writelines(lines)

        run_cmd(
            [
                FFMPEG_BIN,
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                concat_txt,
                "-c",
                "copy",
                output_path,
            ]
        )
        return output_path, len(intervals), removed_dur
    finally:
        safe_cleanup(temp_files)


TRANSITION_PRESETS = {
    "Không (Nối thẳng)": "none",
    "Mờ dần (Fade)": "fade",
    "Trượt trái": "slideleft",
    "Trượt phải": "slideright",
    "Vuốt ngang": "wipeleft",
    "Hòa tan (Dissolve)": "dissolve",
    "Mở tròn (Circle)": "circleopen",
    "Ngẫu nhiên": "random",
}
_RANDOM_XFADE_POOL = ["fade", "slideleft", "slideright", "wipeleft", "dissolve", "circleopen"]


def _build_atempo_chain(speed):
    s = float(speed)
    parts = []
    while s > 2.0:
        parts.append("atempo=2.0")
        s /= 2.0
    while s < 0.5:
        parts.append("atempo=0.5")
        s /= 0.5
    if abs(s - 1.0) > 0.001:
        parts.append(f"atempo={s:.4f}")
    return ",".join(parts)


def render_clip_to_layout(
    input_path,
    output_path,
    canvas_w,
    canvas_h,
    target_fps=30,
    bg_color_hex="#000000",
    scale_pct=100.0,
    norm_cx=0.5,
    norm_cy=0.5,
    force_mute=False,
    speed=1.0,
    text_png_path=None,
    ass_sub_path=None,
):
    """
    Đưa video vào khung tỷ lệ (TikTok / Facebook / YouTube) với vị trí, thu phóng & tốc độ (1x..2x),
    đồng thời xử lý tắt tiếng riêng cho clip (force_mute) và gắn Text PNG / ASS Sub (nếu có).
    """
    info = get_media_info(input_path)
    scaled_w, scaled_h, x, y = compute_video_box(
        info["width"],
        info["height"],
        canvas_w,
        canvas_h,
        scale_pct=scale_pct,
        norm_cx=norm_cx,
        norm_cy=norm_cy,
    )

    speed = max(0.5, min(4.0, float(speed)))
    has_speed = abs(speed - 1.0) > 0.01
    use_real_audio = info["has_audio"] and not force_mute
    inside_bounds = (
        x >= 0 and y >= 0 and (x + scaled_w) <= canvas_w and (y + scaled_h) <= canvas_h
    )

    inputs = ["-i", input_path]
    next_idx = 1

    sil_input_idx = None
    if not use_real_audio:
        inputs.extend(["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"])
        sil_input_idx = next_idx
        next_idx += 1

    png_input_idx = None
    if text_png_path and os.path.exists(text_png_path):
        inputs.extend(["-i", text_png_path])
        png_input_idx = next_idx
        next_idx += 1

    pts_filter = f"setpts=PTS/{speed:.4f}," if has_speed else ""

    # Luôn vẽ video lên nền canvas mới (color=... + overlay) để loại bỏ hoàn toàn side_data displaymatrix xoay ngang của file .MOV
    fc_parts = [
        f"color=c={bg_color_hex}:s={canvas_w}x{canvas_h}:r={target_fps}[bg]",
        f"[0:v]{pts_filter}scale={scaled_w}:{scaled_h},setsar=1,fps={target_fps}[sv]",
        f"[bg][sv]overlay=x={x}:y={y}:shortest=1[v_base]",
    ]

    cur_v = "v_base"
    if png_input_idx is not None:
        fc_parts.append(f"[{cur_v}][{png_input_idx}:v]overlay=0:0[v_txt]")
        cur_v = "v_txt"

    if ass_sub_path and os.path.exists(ass_sub_path):
        esc_ass = escape_ff_sub_path(ass_sub_path)
        fc_parts.append(f"[{cur_v}]ass='{esc_ass}',format=yuv420p[v_out]")
    else:
        fc_parts.append(f"[{cur_v}]format=yuv420p[v_out]")

    if use_real_audio and has_speed:
        atempo_str = _build_atempo_chain(speed)
        fc_parts.append(
            f"[0:a]{atempo_str},aresample=44100:async=1:first_pts=0,aformat=channel_layouts=stereo[a_out]"
        )
        audio_map = "[a_out]"
    elif use_real_audio:
        fc_parts.append(
            "[0:a]aresample=44100:async=1:first_pts=0,aformat=channel_layouts=stereo[a_out]"
        )
        audio_map = "[a_out]"
    else:
        audio_map = f"{sil_input_idx}:a:0"

    extra_flags = ["-shortest"] if not use_real_audio else []

    cmd = [
        FFMPEG_BIN,
        "-y",
        *inputs,
        "-filter_complex",
        ";".join(fc_parts),
        "-map",
        "[v_out]",
        "-map",
        audio_map,
        *extra_flags,
        "-map_metadata",
        "-1",
        "-metadata:s:v:0",
        "rotate=0",
        "-pix_fmt",
        "yuv420p",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-threads",
        "0",
        "-c:a",
        "aac",
        "-ar",
        "44100",
        "-ac",
        "2",
        "-b:a",
        "192k",
        output_path,
    ]
    run_cmd(cmd)
    return output_path


def _xfade_batch(clip_paths, output_path, transition_key, trans_dur):
    if len(clip_paths) == 1:
        shutil.copy2(clip_paths[0], output_path)
        return

    durs = [max(0.4, get_media_info(p)["duration"]) for p in clip_paths]
    eff_d = min(float(trans_dur), min(durs) * 0.4)
    eff_d = max(0.2, eff_d)

    inputs = []
    for p in clip_paths:
        inputs.extend(["-i", p])

    fc_parts = []
    for i in range(len(clip_paths)):
        fc_parts.append(f"[{i}:v]setpts=PTS-STARTPTS,fps=30[vin{i}]")
        fc_parts.append(f"[{i}:a]aresample=44100,asetpts=PTS-STARTPTS[ain{i}]")

    cur_v = "[vin0]"
    cur_a = "[ain0]"
    cum_dur = durs[0]

    for i in range(1, len(clip_paths)):
        t_name = random.choice(_RANDOM_XFADE_POOL) if transition_key == "random" else transition_key
        offset = max(0.05, cum_dur - eff_d)
        v_out = "[v_out]" if i == len(clip_paths) - 1 else f"[vx{i}]"
        a_out = "[a_out]" if i == len(clip_paths) - 1 else f"[ax{i}]"

        if i == len(clip_paths) - 1:
            fc_parts.append(
                f"{cur_v}[vin{i}]xfade=transition={t_name}:duration={eff_d:.3f}:offset={offset:.3f},format=yuv420p{v_out}"
            )
        else:
            fc_parts.append(
                f"{cur_v}[vin{i}]xfade=transition={t_name}:duration={eff_d:.3f}:offset={offset:.3f}{v_out}"
            )
        fc_parts.append(f"{cur_a}[ain{i}]acrossfade=d={eff_d:.3f}{a_out}")
        cur_v = v_out
        cur_a = a_out
        cum_dur = offset + durs[i]

    cmd = [
        FFMPEG_BIN,
        "-y",
        *inputs,
        "-filter_complex",
        ";".join(fc_parts),
        "-map",
        "[v_out]",
        "-map",
        "[a_out]",
        "-map_metadata",
        "-1",
        "-metadata:s:v:0",
        "rotate=0",
        "-pix_fmt",
        "yuv420p",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-threads",
        "0",
        "-c:a",
        "aac",
        "-ar",
        "44100",
        "-ac",
        "2",
        "-b:a",
        "192k",
        output_path,
    ]
    run_cmd(cmd)


def merge_clips_with_transition(clip_paths, output_path, transition_key="none", trans_dur=0.6):
    """Ghép nhiều clip đã chuẩn hóa thành 1 video dài, hỗ trợ hiệu ứng chuyển cảnh xfade siêu nhanh."""
    if len(clip_paths) == 1:
        shutil.copy2(clip_paths[0], output_path)
        return output_path

    if transition_key == "none" or not transition_key:
        uid = generate_uid()
        concat_txt = t_file(f"m_concat_{uid}.txt")
        try:
            with open(concat_txt, "w", encoding="utf-8") as f:
                for cp in clip_paths:
                    f.write(f"file '{safe_ff_path(cp)}'\n")
            run_cmd(
                [
                    FFMPEG_BIN,
                    "-y",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    concat_txt,
                    "-c",
                    "copy",
                    output_path,
                ]
            )
        finally:
            safe_cleanup([concat_txt])
        return output_path

    # Nếu <= 12 clip thì xfade 1 pass; nếu nhiều hơn thì chia cụm 10 clip rồi xfade tiếp các cụm
    try:
        if len(clip_paths) <= 12:
            _xfade_batch(clip_paths, output_path, transition_key, trans_dur)
            return output_path

        uid = generate_uid()
        temp_chunks = []
        try:
            batch_size = 10
            for b_idx in range(0, len(clip_paths), batch_size):
                batch = clip_paths[b_idx : b_idx + batch_size]
                ch_path = t_file(f"xf_chunk_{uid}_{b_idx}.mp4")
                temp_chunks.append(ch_path)
                _xfade_batch(batch, ch_path, transition_key, trans_dur)
            _xfade_batch(temp_chunks, output_path, transition_key, trans_dur)
            return output_path
        finally:
            safe_cleanup(temp_chunks)
    except Exception:
        # Dự phòng an toàn: nếu xfade gặp clip đặc biệt bị lỗi thì nối thẳng chuẩn xác để không gãy chiến dịch
        return merge_clips_with_transition(
            clip_paths, output_path, transition_key="none", trans_dur=trans_dur
        )


def apply_overlays_and_subtitles(input_path, output_path, text_png_path=None, ass_sub_path=None):
    """Đè lớp Text PNG và/hoặc phụ đề ASS lên video đã ghép (giữ nguyên audio -c:a copy)."""
    has_png = bool(text_png_path and os.path.exists(text_png_path))
    has_ass = bool(ass_sub_path and os.path.exists(ass_sub_path))
    if not has_png and not has_ass:
        shutil.copy2(input_path, output_path)
        return output_path

    inputs = ["-i", input_path]
    fc_parts = []
    cur_v = "0:v"

    if has_png:
        inputs.extend(["-i", text_png_path])
        fc_parts.append(f"[{cur_v}][1:v]overlay=0:0[v_txt]")
        cur_v = "v_txt"

    if has_ass:
        esc_ass = escape_ff_sub_path(ass_sub_path)
        fc_parts.append(f"[{cur_v}]ass='{esc_ass}',format=yuv420p[v_out]")
    else:
        fc_parts.append(f"[{cur_v}]format=yuv420p[v_out]")

    cmd = [
        FFMPEG_BIN,
        "-y",
        *inputs,
        "-filter_complex",
        ";".join(fc_parts),
        "-map",
        "[v_out]",
        "-map",
        "0:a?",
        "-map_metadata",
        "-1",
        "-metadata:s:v:0",
        "rotate=0",
        "-pix_fmt",
        "yuv420p",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-threads",
        "0",
        "-c:a",
        "copy",
        output_path,
    ]
    run_cmd(cmd)
    return output_path


def split_video_fast(input_path, output_dir, base_prefix, segment_duration, status_cb=None):
    total_duration = get_audio_duration(input_path)
    if total_duration <= 0:
        raise ValueError(f"Không đọc được thời lượng: {os.path.basename(input_path)}")

    uid = generate_uid()
    total_parts = max(1, math.ceil(total_duration / segment_duration))
    start_time = 0.0
    part_number = 1
    outputs = []

    while start_time < total_duration - 0.05:
        if status_cb:
            status_cb(f"Đang chia đoạn {part_number}/{total_parts}: {base_prefix}...", "blue")
        out_path = os.path.join(output_dir, f"{base_prefix}_Part{part_number}_{uid}.mp4")
        run_cmd(
            [
                FFMPEG_BIN,
                "-y",
                "-ss",
                f"{start_time:.3f}",
                "-i",
                input_path,
                "-t",
                f"{segment_duration:.3f}",
                "-c",
                "copy",
                out_path,
            ]
        )
        outputs.append(out_path)
        start_time += segment_duration
        part_number += 1

    return outputs


def apply_broll_interleave(main_video_path, broll_paths, output_path):
    """
    Chèn các cảnh cận B-Roll xen kẽ lên trên video nói chính (A-Roll) tại các mốc thời gian đều nhau,
    giữ nguyên 100% giọng nói xuyên suốt của A-Roll (L-Cut / J-Cut thông minh).
    """
    if not broll_paths:
        shutil.copy2(main_video_path, output_path)
        return output_path

    main_dur = max(1.0, get_media_info(main_video_path)["duration"])
    if main_dur < 3.5:
        shutil.copy2(main_video_path, output_path)
        return output_path

    # Chừa ~2.2s đầu (Hook) và ~1.5s cuối (CTA) cho nhân vật nói chính
    usable_start = min(2.2, main_dur * 0.2)
    usable_end = max(usable_start + 1.0, main_dur - 1.2)
    usable_span = usable_end - usable_start

    slots = min(len(broll_paths), max(1, int(usable_span // 3.0)))
    slot_step = usable_span / max(1, slots)

    inputs = ["-i", main_video_path]
    fc_parts = []
    cur_v = "[0:v]"
    used = 0

    for i in range(slots):
        bp = broll_paths[i]
        bdur = get_media_info(bp)["duration"]
        if bdur < 0.5:
            continue
        show_dur = min(bdur, min(2.8, slot_step * 0.55))
        if show_dur < 0.5:
            continue
        t_start = usable_start + i * slot_step
        t_end = min(usable_end, t_start + show_dur)
        if t_end - t_start < 0.4:
            continue

        in_idx = len(inputs) // 2
        inputs.extend(["-i", bp])
        fc_parts.append(
            f"[{in_idx}:v]trim=0:{show_dur:.3f},setpts=PTS-STARTPTS+{t_start:.3f}/TB[br{in_idx}]"
        )
        out_lbl = f"[vbr{in_idx}]"
        fc_parts.append(
            f"{cur_v}[br{in_idx}]overlay=0:0:enable='between(t,{t_start:.3f},{t_end:.3f})'{out_lbl}"
        )
        cur_v = out_lbl
        used += 1

    if used == 0:
        shutil.copy2(main_video_path, output_path)
        return output_path

    fc_parts.append(f"{cur_v}format=yuv420p[v_final]")
    cmd = [
        FFMPEG_BIN,
        "-y",
        *inputs,
        "-filter_complex",
        ";".join(fc_parts),
        "-map",
        "[v_final]",
        "-map",
        "0:a?",
        "-map_metadata",
        "-1",
        "-metadata:s:v:0",
        "rotate=0",
        "-pix_fmt",
        "yuv420p",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-threads",
        "0",
        "-c:a",
        "copy",
        output_path,
    ]
    run_cmd(cmd)
    return output_path


def execute_render_job(
    job_config,
    whisper_cache=None,
    status_cb=None,
    progress_cb=None,
):
    """
    Thực thi trọn gói 1 tác vụ render (Ghép nhiều video thành 1 video dài HOẶC Xử lý 1 video đơn).
    Hỗ trợ đầy đủ:
    - Tắt tiếng riêng cho từng clip (per-clip mute)
    - Lọc khoảng lặng (Jump-Cut)
    - Khung tỷ lệ TikTok (9:16), Facebook (1:1), YouTube (16:9) + kéo vị trí & scale video
    - Chèn nhiều dòng Text kéo-thả
    - Gắn Việt Sub (AI Whisper tự động hoặc SRT tùy chỉnh)
    - Khử tiếng ồn (Denoise) & Ghép nhạc nền
    - Chia đoạn theo giây (nếu bật ở chế độ xử lý đơn)
    Trả về (list_output_paths, whisper_cache).
    """
    if whisper_cache is None:
        whisper_cache = {}

    clips = job_config.get("clips", [])
    if not clips:
        raise ValueError("Tác vụ không có video đầu vào!")

    output_dir = job_config["output_dir"]
    os.makedirs(output_dir, exist_ok=True)
    is_merge = job_config.get("job_type", "merge") == "merge"

    aspect_name = job_config.get("aspect_name", "TikTok (9:16 - Dọc)")
    canvas_w, canvas_h = ASPECT_PRESETS.get(aspect_name, (1080, 1920))
    bg_color_hex = BG_COLOR_MAP.get(job_config.get("bg_color_name", "Đen"), "#000000")
    scale_pct = float(job_config.get("vid_scale_pct", 100.0))
    norm_cx = float(job_config.get("vid_cx", 0.5))
    norm_cy = float(job_config.get("vid_cy", 0.5))

    sil_cfg = job_config.get("silence", {})
    cut_sil = bool(sil_cfg.get("enabled", False))
    noise_db = float(sil_cfg.get("noise_db", -35.0))
    min_sil = float(sil_cfg.get("min_silence_sec", 0.5))
    pad_sil = float(sil_cfg.get("padding_sec", 0.12))

    text_items = job_config.get("text_items", [])
    vsub_cfg = job_config.get("vietsub", {})
    vsub_on = bool(vsub_cfg.get("enabled", False))

    den_cfg = job_config.get("denoise", {})
    denoise_level = den_cfg.get("level", "none") if den_cfg.get("enabled", False) else "none"
    normalize_voice = bool(den_cfg.get("normalize_voice", True))

    bgm_cfg = job_config.get("bgm", {})
    bgm_on = bool(bgm_cfg.get("enabled", False))
    bgm_path = bgm_cfg.get("bgm_path", "")
    keep_orig = bool(bgm_cfg.get("keep_orig", True))
    orig_vol = float(bgm_cfg.get("orig_vol", 1.0))
    bgm_vol = float(bgm_cfg.get("bgm_vol", 0.25))
    loop_bgm = bool(bgm_cfg.get("loop_bgm", True))
    bgm_fade_sec = float(bgm_cfg.get("fade_sec", 1.5))

    merge_cfg = job_config.get("merge_opts", {})
    transition_key = merge_cfg.get("transition", "none")
    if transition_key == "none" and merge_cfg.get("crossfade", False):
        transition_key = "fade"
    crossfade_sec = float(merge_cfg.get("fade_sec", 0.6))
    video_speed = float(job_config.get("speed", 1.0))
    smart_flow = bool(job_config.get("smart_flow", True))
    smart_flow_mode = job_config.get("smart_flow_mode", "speaker_first")

    # Nếu bật Smart Flow ở chế độ Ghép: sắp xếp theo 1 trong 3 kịch bản thông minh
    broll_entries = []
    if is_merge and smart_flow and len(clips) > 1:
        hooks = [c for c in clips if c.get("role") == "hook"]
        arolls = [c for c in clips if c.get("role", "auto") in ("auto", "aroll")]
        ctas = [c for c in clips if c.get("role") == "cta"]
        brolls = [c for c in clips if c.get("role") == "broll"]
        if smart_flow_mode == "speaker_first":
            clips = hooks + arolls + brolls + ctas
        elif smart_flow_mode == "product_first":
            clips = hooks + brolls + arolls + ctas
        else:
            main_ordered = hooks + arolls + ctas
            if main_ordered:
                clips = main_ordered
                broll_entries = brolls

    split_cfg = job_config.get("split_opts", {})
    split_on = bool(split_cfg.get("enabled", False)) and not is_merge
    split_sec = float(split_cfg.get("segment_sec", 90.0))

    uid = generate_uid()
    temp_files = []

    try:
        # 1. Tạo lớp ảnh Text PNG (nếu có Text)
        text_png_path = None
        if text_items:
            candidate_png = t_file(f"txt_ov_{uid}.png")
            rendered = render_text_overlay_png(text_items, canvas_w, canvas_h, candidate_png)
            if rendered:
                text_png_path = rendered
                temp_files.append(text_png_path)

        # 2. Tiền xử lý từng clip (Lọc khoảng lặng + Đưa vào khung tỷ lệ + Tắt tiếng riêng từng clip)
        norm_clips = []
        total_clips = len(clips)

        for idx, clip_entry in enumerate(clips):
            c_path = clip_entry["path"]
            c_muted = bool(clip_entry.get("muted", False)) or (not keep_orig)
            bname = os.path.basename(c_path)

            if status_cb:
                status_cb(f"[{idx+1}/{total_clips}] Đang xử lý khung hình: {bname}...", "blue")

            working = c_path
            if cut_sil and not c_muted:
                sil_tmp = t_file(f"job_sil_{uid}_{idx}.mp4")
                temp_files.append(sil_tmp)
                cut_silence_from_video(
                    working,
                    sil_tmp,
                    noise_db=noise_db,
                    min_silence_sec=min_sil,
                    padding_sec=pad_sil,
                    status_cb=status_cb,
                )
                working = sil_tmp

            norm_tmp = t_file(f"job_norm_{uid}_{idx}.mp4")
            temp_files.append(norm_tmp)

            # Nếu chỉ có 1 clip và KHÔNG dùng AI VietSub sau khi ghép, có thể gắn luôn Text PNG ngay bước này
            # Nếu clip được gắn nhãn Hook và đang để scale mặc định 100%, tự zoom nhẹ 108% tạo điểm nhấn
            clip_scale = scale_pct
            if smart_flow and clip_entry.get("role") == "hook" and abs(scale_pct - 100.0) < 1.0:
                clip_scale = 108.0

            inline_png = text_png_path if (not is_merge and total_clips == 1 and not vsub_on) else None
            render_clip_to_layout(
                working,
                norm_tmp,
                canvas_w=canvas_w,
                canvas_h=canvas_h,
                target_fps=30,
                bg_color_hex=bg_color_hex,
                scale_pct=clip_scale,
                norm_cx=norm_cx,
                norm_cy=norm_cy,
                force_mute=c_muted,
                speed=video_speed,
                text_png_path=inline_png,
                ass_sub_path=None,
            )
            norm_clips.append(norm_tmp)
            if progress_cb:
                progress_cb(((idx + 1) / total_clips) * 55.0)

        # 3. Nếu là chế độ Ghép (hoặc >1 clip): nối thành 1 video (có hoặc không có hiệu ứng chuyển cảnh)
        if is_merge and len(norm_clips) > 1:
            if status_cb:
                status_cb(f"Đang ghép {len(norm_clips)} video thành 1 video dài...", "orange")
            merged_tmp = t_file(f"job_merged_{uid}.mp4")
            temp_files.append(merged_tmp)
            merge_clips_with_transition(
                norm_clips,
                merged_tmp,
                transition_key=transition_key,
                trans_dur=crossfade_sec,
            )
            stage_vid = merged_tmp
        else:
            stage_vid = norm_clips[0]

        # 3B. Chèn xen kẽ B-Roll thông minh lên trên A-Roll (giữ nguyên tiếng nói A-Roll)
        if is_merge and smart_flow and broll_entries:
            if status_cb:
                status_cb(f"Đang xen kẽ {len(broll_entries)} cảnh cận B-Roll theo Smart Flow...", "orange")
            norm_brolls = []
            for bi, br in enumerate(broll_entries):
                br_norm = t_file(f"job_broll_{uid}_{bi}.mp4")
                temp_files.append(br_norm)
                render_clip_to_layout(
                    br["path"],
                    br_norm,
                    canvas_w=canvas_w,
                    canvas_h=canvas_h,
                    target_fps=30,
                    bg_color_hex=bg_color_hex,
                    scale_pct=scale_pct,
                    norm_cx=norm_cx,
                    norm_cy=norm_cy,
                    force_mute=True,
                    speed=video_speed,
                )
                norm_brolls.append(br_norm)
            br_out = t_file(f"job_broll_mix_{uid}.mp4")
            temp_files.append(br_out)
            apply_broll_interleave(stage_vid, norm_brolls, br_out)
            stage_vid = br_out

        if progress_cb:
            progress_cb(70.0)

        # 4. Tạo Việt Sub (nếu bật) + Gắn Text PNG & Phụ đề ASS
        ass_sub_path = None
        if vsub_on:
            srt_content = ""
            if vsub_cfg.get("source", "ai") == "srt":
                srt_content = str(vsub_cfg.get("srt_text", "")).strip()
            else:
                srt_content, whisper_cache = generate_vietsub_srt(
                    stage_vid,
                    mode=vsub_cfg.get("ai_mode", "auto_translate"),
                    model_name=vsub_cfg.get("whisper_model", "base"),
                    whisper_cache=whisper_cache,
                    status_cb=status_cb,
                )
            if srt_content:
                cand_ass = t_file(f"job_sub_{uid}.ass")
                made_ass = srt_to_ass_file(
                    srt_content,
                    cand_ass,
                    canvas_w=canvas_w,
                    canvas_h=canvas_h,
                    fontsize_pct=float(vsub_cfg.get("fontsize_pct", 3.8)),
                    color_name=vsub_cfg.get("color_name", "Vàng"),
                    margin_v_pct=float(vsub_cfg.get("margin_v_pct", 8.0)),
                    bg_box=bool(vsub_cfg.get("bg_box", False)),
                )
                if made_ass:
                    ass_sub_path = made_ass
                    temp_files.append(ass_sub_path)

        already_inlined_png = not is_merge and total_clips == 1 and not vsub_on
        eff_png = None if already_inlined_png else text_png_path

        if eff_png or ass_sub_path:
            if status_cb:
                status_cb("Đang gắn lớp Text & Việt Sub vào video...", "orange")
            ov_tmp = t_file(f"job_ov_{uid}.mp4")
            temp_files.append(ov_tmp)
            apply_overlays_and_subtitles(
                stage_vid,
                ov_tmp,
                text_png_path=eff_png,
                ass_sub_path=ass_sub_path,
            )
            stage_vid = ov_tmp

        if progress_cb:
            progress_cb(85.0)

        # 5. Xử lý Âm thanh (Khử ồn / Chỉnh âm lượng gốc / Ghép nhạc nền)
        all_clips_muted = all(bool(c.get("muted", False)) for c in clips) or (not keep_orig)

        base_label = job_config.get("job_name") or (
            "Merged" if is_merge else os.path.splitext(os.path.basename(clips[0]["path"]))[0]
        )
        base_label = re.sub(r'[<>:"/\\|?*]', "_", base_label)
        final_single_path = os.path.join(output_dir, f"{base_label}_{uid}.mp4")

        post_target = t_file(f"job_audio_{uid}.mp4") if split_on else final_single_path
        if split_on:
            temp_files.append(post_target)

        if bgm_on and bgm_path and os.path.exists(bgm_path):
            if status_cb:
                status_cb(f"Đang trộn nhạc nền: {os.path.basename(bgm_path)}...", "orange")
            mix_music_with_video(
                stage_vid,
                bgm_path,
                post_target,
                keep_original=(not all_clips_muted),
                orig_volume=orig_vol,
                bgm_volume=bgm_vol,
                denoise_level=(denoise_level if not all_clips_muted else "none"),
                normalize_voice=(normalize_voice if not all_clips_muted else False),
                loop_bgm=loop_bgm,
                fade_bgm_sec=bgm_fade_sec,
            )
        elif all_clips_muted:
            mute_video(stage_vid, post_target)
        elif denoise_level != "none" or abs(orig_vol - 1.0) > 0.01:
            if status_cb:
                status_cb("Đang khử tiếng ồn & cân chỉnh âm lượng...", "orange")
            denoise_video_audio(
                stage_vid,
                post_target,
                denoise_level=denoise_level,
                normalize_voice=normalize_voice,
                orig_volume=orig_vol,
            )
        else:
            shutil.move(stage_vid, post_target)

        # 6. Chia đoạn theo giây (nếu bật)
        if split_on and split_sec > 0:
            outputs = split_video_fast(
                post_target,
                output_dir,
                base_label,
                split_sec,
                status_cb=status_cb,
            )
        else:
            outputs = [final_single_path]

        if progress_cb:
            progress_cb(100.0)

        return outputs, whisper_cache
    finally:
        safe_cleanup(temp_files)
