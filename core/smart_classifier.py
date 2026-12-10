import os
import re
import subprocess
import cv2

from core.ffmpeg_utils import FFMPEG_BIN, generate_uid, get_media_info, safe_cleanup, t_file


def _detect_mean_volume_db(video_path):
    res = subprocess.run(
        [FFMPEG_BIN, "-i", video_path, "-vn", "-af", "volumedetect", "-f", "null", "-"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="ignore",
    )
    m = re.search(r"mean_volume:\s*([-+]?\d+(?:\.\d+)?)\s*dB", res.stderr or "")
    if m:
        return float(m.group(1))
    return -91.0


def _count_face_frames(video_path, duration):
    if not hasattr(cv2, "CascadeClassifier") or not hasattr(cv2, "data"):
        return 0
    cascade_path = os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml")
    if not os.path.exists(cascade_path):
        return 0
    face_cascade = cv2.CascadeClassifier(cascade_path)
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        return 0

    face_hits = 0
    try:
        sample_pcts = (0.15, 0.35, 0.55, 0.75)
        for pct in sample_pcts:
            if duration > 0.4:
                cap.set(cv2.CAP_PROP_POS_MSEC, duration * pct * 1000.0)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            h, w = frame.shape[:2]
            scale = min(1.0, 480.0 / max(1, max(w, h)))
            if scale < 1.0:
                frame = cv2.resize(frame, (int(w * scale), int(h * scale)))
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            faces = face_cascade.detectMultiScale(
                gray, scaleFactor=1.15, minNeighbors=5, minSize=(40, 40)
            )
            if len(faces) > 0:
                face_hits += 1
    finally:
        cap.release()
    return face_hits


def _detect_speech_whisper(video_path, whisper_cache):
    import whisper

    if "tiny" not in whisper_cache:
        import torch
        device = "cuda" if torch.cuda.is_available() else "cpu"
        if device == "cpu":
            torch.set_num_threads(os.cpu_count() or 4)
        whisper_cache["tiny"] = whisper.load_model("tiny", device=device)
    model = whisper_cache["tiny"]

    uid = generate_uid()
    wav_path = t_file(f"cls_aud_{uid}.wav")
    try:
        res = subprocess.run(
            [
                FFMPEG_BIN,
                "-y",
                "-i",
                video_path,
                "-t",
                "12",
                "-vn",
                "-acodec",
                "pcm_s16le",
                "-ar",
                "16000",
                "-ac",
                "1",
                wav_path,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="ignore",
        )
        if res.returncode != 0 or not os.path.exists(wav_path):
            return False, whisper_cache

        result = model.transcribe(wav_path)
        segments = result.get("segments", [])
        for seg in segments:
            txt = str(seg.get("text", "")).strip()
            no_speech = float(seg.get("no_speech_prob", 1.0))
            if len(txt) >= 3 and no_speech < 0.75:
                return True, whisper_cache
        return False, whisper_cache
    finally:
        safe_cleanup([wav_path])


def classify_video_clip(video_path, whisper_cache=None):
    """
    Phân loại tự động clip:
    - 'aroll': Video người nói giới thiệu sản phẩm
    - 'broll': Video quay sản phẩm (không tiếng hoặc chỉ có tạp âm)
    Trả về (role, reason, whisper_cache).
    """
    if whisper_cache is None:
        whisper_cache = {}

    info = get_media_info(video_path)
    if not info["has_audio"]:
        return "broll", "Không có âm thanh", whisper_cache

    mean_db = _detect_mean_volume_db(video_path)
    if mean_db < -50.0:
        return "broll", f"Âm lượng quá nhỏ ({mean_db:.0f} dB)", whisper_cache

    face_hits = _count_face_frames(video_path, info["duration"])
    if face_hits >= 2 and mean_db > -40.0:
        return "aroll", "Có khuôn mặt người nói", whisper_cache

    has_speech, whisper_cache = _detect_speech_whisper(video_path, whisper_cache)

    if has_speech:
        reason = "Có lời thoại + khuôn mặt" if face_hits > 0 else "Có lời thoại"
        return "aroll", reason, whisper_cache

    return "broll", "Không có lời thoại (Cảnh sản phẩm)", whisper_cache
