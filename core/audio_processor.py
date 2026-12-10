import os
from core.ffmpeg_utils import (
    FFMPEG_BIN,
    get_audio_duration,
    get_media_info,
    run_cmd,
)

DENOISE_PRESETS = {
    "none": "",
    "light": "highpass=f=80,lowpass=f=14000,afftdn=nr=10:nf=-30",
    "medium": "highpass=f=90,lowpass=f=12000,afftdn=nr=18:nf=-25",
    "strong": "highpass=f=110,lowpass=f=10000,afftdn=nr=28:nf=-20",
}


def build_denoise_filter(denoise_level="none", normalize_voice=False):
    filters = []
    preset = DENOISE_PRESETS.get(denoise_level, "")
    if preset:
        filters.append(preset)
    if normalize_voice:
        filters.append("loudnorm=I=-16:TP=-1.5:LRA=11")
    return ",".join(filters)


def extract_audio(input_path, output_path, denoise_level="none", normalize_voice=False):
    info = get_media_info(input_path)
    if not info["has_audio"]:
        raise ValueError(f"Video '{os.path.basename(input_path)}' không có âm thanh.")

    af = build_denoise_filter(denoise_level, normalize_voice)
    cmd = [FFMPEG_BIN, "-y", "-i", input_path, "-vn"]
    if af:
        cmd.extend(["-af", af])
    cmd.extend(["-q:a", "0", output_path])
    run_cmd(cmd)
    return output_path


def mute_video(input_path, output_path):
    cmd = [FFMPEG_BIN, "-y", "-i", input_path, "-c:v", "copy", "-an", output_path]
    run_cmd(cmd)
    return output_path


def denoise_video_audio(
    input_path,
    output_path,
    denoise_level="medium",
    normalize_voice=True,
    orig_volume=1.0,
):
    """Khử tiếng ồn âm thanh gốc của video (giữ nguyên video stream -c:v copy)."""
    info = get_media_info(input_path)
    if not info["has_audio"]:
        raise ValueError(f"Video '{os.path.basename(input_path)}' không có âm thanh để khử ồn.")

    af_parts = []
    denoise_str = build_denoise_filter(denoise_level, normalize_voice)
    if denoise_str:
        af_parts.append(denoise_str)
    if abs(orig_volume - 1.0) > 0.01:
        af_parts.append(f"volume={orig_volume:.2f}")

    cmd = [FFMPEG_BIN, "-y", "-i", input_path, "-c:v", "copy", "-metadata:s:v:0", "rotate=0"]
    if af_parts:
        cmd.extend(["-af", ",".join(af_parts)])
    cmd.extend(["-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "192k", output_path])
    run_cmd(cmd)
    return output_path


def mix_music_with_video(
    video_path,
    bgm_path,
    output_path,
    keep_original=True,
    orig_volume=1.0,
    bgm_volume=0.25,
    denoise_level="none",
    normalize_voice=False,
    loop_bgm=True,
    fade_bgm_sec=1.5,
):
    """
    Ghép nhạc nền vào video với tùy chỉnh nâng cao:
    - Bật/tắt âm thanh gốc
    - Điều chỉnh âm lượng âm thanh gốc (0.0 - 2.0)
    - Khử tiếng ồn âm thanh gốc trước khi trộn
    - Điều chỉnh âm lượng nhạc ghép (0.0 - 2.0)
    - Lặp nhạc & fade in/out nhạc nền
    """
    info = get_media_info(video_path)
    vid_dur = info["duration"] or get_audio_duration(video_path)
    has_orig_audio = info["has_audio"] and keep_original and orig_volume > 0.001

    cmd = [FFMPEG_BIN, "-y", "-i", video_path]
    if loop_bgm:
        cmd.extend(["-stream_loop", "-1"])
    cmd.extend(["-i", bgm_path])

    # Build BGM filter chain
    bgm_filters = [f"volume={bgm_volume:.2f}"]
    if fade_bgm_sec > 0 and vid_dur > fade_bgm_sec * 2.2:
        fade_out_start = max(0.0, vid_dur - fade_bgm_sec)
        bgm_filters.append(f"afade=t=in:st=0:d={fade_bgm_sec:.2f}")
        bgm_filters.append(f"afade=t=out:st={fade_out_start:.2f}:d={fade_bgm_sec:.2f}")
    bgm_chain = ",".join(bgm_filters)

    if not has_orig_audio:
        filter_complex = f"[1:a]{bgm_chain}[a_out]"
        cmd.extend(
            [
                "-filter_complex",
                filter_complex,
                "-map",
                "0:v:0",
                "-map",
                "[a_out]",
                "-metadata:s:v:0",
                "rotate=0",
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-ar",
                "44100",
                "-ac",
                "2",
                "-b:a",
                "192k",
                "-shortest",
                output_path,
            ]
        )
    else:
        orig_filters = []
        denoise_str = build_denoise_filter(denoise_level, normalize_voice)
        if denoise_str:
            orig_filters.append(denoise_str)
        orig_filters.append(f"volume={orig_volume:.2f}")
        orig_chain = ",".join(orig_filters)

        filter_complex = (
            f"[0:a]{orig_chain}[a_orig];"
            f"[1:a]{bgm_chain}[a_bgm];"
            f"[a_orig][a_bgm]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[a_out]"
        )
        cmd.extend(
            [
                "-filter_complex",
                filter_complex,
                "-map",
                "0:v:0",
                "-map",
                "[a_out]",
                "-metadata:s:v:0",
                "rotate=0",
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-ar",
                "44100",
                "-ac",
                "2",
                "-b:a",
                "192k",
                "-shortest",
                output_path,
            ]
        )

    run_cmd(cmd)
    return output_path
