import os
import re
import subprocess
import sys
import tempfile
import random
import imageio_ffmpeg

# ==============================================================================
# CẤU HÌNH FFMPEG & VÙNG CÁCH LY TEMP
# ==============================================================================
FFMPEG_BIN = imageio_ffmpeg.get_ffmpeg_exe()
os.environ["PATH"] = os.path.dirname(FFMPEG_BIN) + os.pathsep + os.environ.get("PATH", "")

# Patch subprocess.Popen (dạng subclass để không làm hỏng asyncio.windows_utils)
# Tự động ẩn hoàn toàn cửa sổ đen CMD khi gọi FFmpeg/Whisper trên Windows
_OrigPopen = subprocess.Popen


class _PatchedPopen(_OrigPopen):
    def __init__(self, args, *pargs, **kwargs):
        if isinstance(args, (list, tuple)) and len(args) > 0:
            cmd = args[0]
            if isinstance(cmd, str) and cmd.lower() in ("ffmpeg", "ffmpeg.exe"):
                args = [FFMPEG_BIN, *list(args)[1:]]
        if sys.platform == "win32":
            kwargs["creationflags"] = kwargs.get("creationflags", 0) | subprocess.CREATE_NO_WINDOW
            if "startupinfo" not in kwargs or kwargs["startupinfo"] is None:
                si = subprocess.STARTUPINFO()
                si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                si.wShowWindow = subprocess.SW_HIDE
                kwargs["startupinfo"] = si
        super().__init__(args, *pargs, **kwargs)


subprocess.Popen = _PatchedPopen

TEMP_DIR = os.path.abspath(os.path.join(tempfile.gettempdir(), "AutoVideoEditor_Temp_Pro"))
os.makedirs(TEMP_DIR, exist_ok=True)

VIDEO_EXTENSIONS = (".mp4", ".avi", ".mov", ".mkv", ".webm", ".flv", ".m4v", ".ts")
AUDIO_EXTENSIONS = (".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".wma")


def generate_uid():
    return f"{random.randint(10000, 99999)}"


def t_file(filename):
    return os.path.normpath(os.path.join(TEMP_DIR, filename))


def safe_ff_path(path_str):
    return path_str.replace("\\", "/")


def escape_ff_sub_path(path_str):
    return path_str.replace("\\", "/").replace(":", "\\:")


def format_duration_mmss(seconds):
    seconds = max(0, int(round(seconds)))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def run_cmd(cmd_list):
    res = subprocess.run(
        cmd_list,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="ignore",
    )
    if res.returncode != 0:
        err_tail = res.stderr[-450:] if res.stderr else "Unknown FFmpeg error"
        raise RuntimeError(f"FFmpeg Error: {err_tail}")
    return res.stdout, res.stderr


def get_audio_duration(file_path):
    try:
        res = subprocess.run(
            [FFMPEG_BIN, "-i", file_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="ignore",
        )
        match = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", res.stderr)
        if match:
            return int(match.group(1)) * 3600 + int(match.group(2)) * 60 + float(match.group(3))
    except Exception:
        pass
    return 0.0


def get_media_info(file_path):
    """Trả về dict gồm duration, has_audio, width, height (đã tính xoay MOV), fps."""
    info = {
        "duration": 0.0,
        "has_audio": False,
        "width": 1080,
        "height": 1920,
        "fps": 30.0,
    }
    try:
        res = subprocess.run(
            [FFMPEG_BIN, "-i", file_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="ignore",
        )
        stderr = res.stderr or ""
        dur_m = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", stderr)
        if dur_m:
            info["duration"] = (
                int(dur_m.group(1)) * 3600 + int(dur_m.group(2)) * 60 + float(dur_m.group(3))
            )
        if re.search(r"Stream #\d+:\d+.*Audio:", stderr):
            info["has_audio"] = True
        vid_m = re.search(r"Stream #\d+:\d+.*Video:.*?(\d{2,5})x(\d{2,5})", stderr)
        if vid_m:
            w, h = int(vid_m.group(1)), int(vid_m.group(2))
            rot_m = re.search(r"rotation of\s*([-+]?\d+(?:\.\d+)?)\s*degrees", stderr)
            if not rot_m:
                rot_m = re.search(r"rotate\s*:\s*([-+]?\d+(?:\.\d+)?)", stderr)
            if rot_m:
                angle = abs(int(round(float(rot_m.group(1))))) % 360
                if angle in (90, 270):
                    w, h = h, w
            info["width"] = w
            info["height"] = h
        fps_m = re.search(r"(\d+(?:\.\d+)?)\s*fps", stderr)
        if fps_m:
            info["fps"] = float(fps_m.group(1))
    except Exception:
        pass
    return info


def safe_cleanup(file_list):
    for f in file_list:
        try:
            if f and os.path.exists(f):
                os.chmod(f, 0o777)
                os.remove(f)
        except Exception:
            pass


def natural_sort_key(text):
    return [int(c) if c.isdigit() else c.lower() for c in re.split(r"(\d+)", str(text))]


def scan_videos_in_folder(folder_path, recursive=False):
    videos = []
    if not folder_path or not os.path.isdir(folder_path):
        return videos
    if recursive:
        for root_dir, _, files in os.walk(folder_path):
            for name in sorted(files, key=natural_sort_key):
                if name.lower().endswith(VIDEO_EXTENSIONS):
                    videos.append(os.path.join(root_dir, name))
    else:
        for name in sorted(os.listdir(folder_path), key=natural_sort_key):
            full = os.path.join(folder_path, name)
            if os.path.isfile(full) and name.lower().endswith(VIDEO_EXTENSIONS):
                videos.append(full)
    return videos


def scan_audio_in_folder(folder_path):
    audios = []
    if not folder_path or not os.path.isdir(folder_path):
        return audios
    for name in sorted(os.listdir(folder_path), key=natural_sort_key):
        full = os.path.join(folder_path, name)
        if os.path.isfile(full) and name.lower().endswith(AUDIO_EXTENSIONS):
            audios.append(full)
    return audios
