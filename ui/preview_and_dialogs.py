import ctypes
import hashlib
import os
import subprocess
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox
import customtkinter as ctk
import cv2
from PIL import Image, ImageDraw, ImageTk

from core.ffmpeg_utils import FFMPEG_BIN, format_duration_mmss, safe_cleanup, t_file
from core.overlay_sub_utils import (
    ASPECT_PRESETS,
    BG_COLOR_MAP,
    TEXT_COLOR_MAP,
    compute_video_box,
    hex_to_rgba,
    load_vn_font,
)

# Bản đồ nhãn ngắn gọn trên thanh Segmented Pill -> tên preset chuẩn
RATIO_PILL_TO_PRESET = {
    "TikTok 9:16": "TikTok (9:16 - Dọc)",
    "Facebook 1:1": "Facebook (1:1 - Vuông)",
    "YouTube 16:9": "YouTube (16:9 - Ngang)",
}
PRESET_TO_RATIO_PILL = {v: k for k, v in RATIO_PILL_TO_PRESET.items()}

_mciSendStringW = ctypes.windll.winmm.mciSendStringW


def _mci_cmd(command):
    buf = ctypes.create_unicode_buffer(256)
    rc = _mciSendStringW(command, buf, 255, 0)
    return rc, buf.value


class InteractivePreviewPanel:
    """
    Trình phát Xem Trước hiện đại phong cách CapCut Desktop:
    - Phát video chuyển động thực (OpenCV) đồng bộ âm thanh thực (Windows MCI)
    - Nút Play / Pause + Đồng hồ thời gian + Thanh Timeline tua mượt
    - Segmented Pill chọn nhanh TikTok 9:16 | Facebook 1:1 | YouTube 16:9
    - Kéo-thả trực tiếp Text, kéo chỉnh độ cao Việt Sub, kéo/lăn chuột căn khung Video (nháy đúp để căn giữa)
    """

    STAGE_W = 376
    STAGE_H = 530
    MCI_ALIAS = "capcut_prev_aud"

    def __init__(
        self,
        parent,
        on_layout_changed_cb=None,
        on_text_selected_cb=None,
        on_aspect_changed_cb=None,
        on_clip_ended_cb=None,
    ):
        self.parent = parent
        self.on_layout_changed_cb = on_layout_changed_cb
        self.on_text_selected_cb = on_text_selected_cb
        self.on_aspect_changed_cb = on_aspect_changed_cb
        self.on_clip_ended_cb = on_clip_ended_cb

        self.aspect_name = "TikTok (9:16 - Dọc)"
        self.bg_color_name = "Đen"
        self.vid_scale_pct = 100.0
        self.vid_cx = 0.5
        self.vid_cy = 0.5

        self.text_items = []
        self.selected_text_idx = -1
        self.vietsub_preview = {
            "enabled": False,
            "fontsize_pct": 3.8,
            "color_name": "Vàng",
            "margin_v_pct": 8.0,
            "bg_box": False,
        }

        # Trạng thái Video & Audio Player
        self.current_video_path = ""
        self.current_video_dur = 0.0
        self.current_clip_muted = False
        self.current_sec = 0.0
        self.is_playing = False

        self._cap = None
        self._vid_fps = 30.0
        self._total_frames = 0
        self._cur_frame_idx = 0
        self._raw_bgr_frame = None
        self._play_after_id = None
        self._play_start_wall = 0.0
        self._play_start_sec = 0.0
        self._is_scrubbing = False

        # Cache WAV cho phát âm thanh
        self._audio_wav_cache = {}  # video_path -> wav_path
        self._audio_extracting = set()
        self._mci_opened = False

        # Cache lớp chữ & sub RGBA để phát 30fps siêu mượt
        self._overlay_dirty = True
        self._cached_overlay_pil = None
        self._cached_overlay_size = (0, 0)
        self.tk_preview_img = None

        # Hitbox tương tác trên Stage
        self._stage_w = self.STAGE_W
        self._stage_h = self.STAGE_H
        self._vp_x = 0
        self._vp_y = 0
        self._vp_w = 270
        self._vp_h = 480
        self._text_hitboxes = []
        self._sub_hitbox = None
        self._drag_mode = None  # "text" | "sub" | "video" | None
        self._drag_start_xy = (0, 0)
        self._drag_orig_norm = (0.5, 0.5)

        self._build_ui()

    def _build_ui(self):
        card = ctk.CTkFrame(self.parent, fg_color="#181A20", corner_radius=14)
        card.pack(fill="both", expand=True, padx=4, pady=4)

        # Thanh chọn tỷ lệ khung hình kiểu CapCut Segmented Pill + Nút Căn Khung 100%
        top_bar = ctk.CTkFrame(card, fg_color="transparent")
        top_bar.pack(fill="x", padx=12, pady=(10, 6))

        self.seg_ratio = ctk.CTkSegmentedButton(
            top_bar,
            values=list(RATIO_PILL_TO_PRESET.keys()),
            command=self._on_ratio_pill_clicked,
            fg_color="#101216",
            selected_color="#00B4D8",
            selected_hover_color="#0096C7",
            unselected_color="#101216",
            unselected_hover_color="#252834",
            text_color="#F3F4F6",
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            height=32,
            corner_radius=8,
        )
        self.seg_ratio.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.seg_ratio.set("TikTok 9:16")

        self.btn_reset_frame = ctk.CTkButton(
            top_bar,
            text="⛶ Căn 100%",
            width=96,
            height=32,
            corner_radius=8,
            fg_color="#252936",
            hover_color="#00B4D8",
            text_color="#E5E7EB",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            command=self.reset_video_to_100,
        )
        self.btn_reset_frame.pack(side="right")

        # Khung màn hình Player tối sâu (tự co giãn theo chiều cao màn hình Laptop/PC)
        stage_wrap = ctk.CTkFrame(card, fg_color="#0D0E12", corner_radius=12)
        stage_wrap.pack(fill="both", expand=True, padx=10, pady=3)

        self.canvas = tk.Canvas(
            stage_wrap,
            bg="#0D0E12",
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.canvas.pack(fill="both", expand=True, padx=4, pady=4)
        self.canvas.bind("<Configure>", self._on_canvas_resize)

        self.canvas.bind("<ButtonPress-1>", self._on_mouse_down)
        self.canvas.bind("<B1-Motion>", self._on_mouse_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_mouse_up)
        self.canvas.bind("<Double-Button-1>", self._on_double_click)
        self.canvas.bind("<MouseWheel>", self._on_mouse_wheel_zoom)

        # Thanh Transport Player (Play/Pause + Time + Scrubber) chuẩn CapCut
        transport = ctk.CTkFrame(card, fg_color="#12141A", corner_radius=10)
        transport.pack(fill="x", padx=12, pady=(4, 6))

        row_p = ctk.CTkFrame(transport, fg_color="transparent")
        row_p.pack(fill="x", padx=8, pady=6)

        self.btn_play = ctk.CTkButton(
            row_p,
            text="▶",
            width=40,
            height=32,
            corner_radius=16,
            fg_color="#00B4D8",
            hover_color="#0096C7",
            text_color="#0B0C10",
            font=ctk.CTkFont(family="Segoe UI", size=14, weight="bold"),
            command=self.toggle_play,
        )
        self.btn_play.pack(side="left", padx=(0, 8))

        self.slider_timeline = ctk.CTkSlider(
            row_p,
            from_=0.0,
            to=100.0,
            number_of_steps=500,
            progress_color="#00B4D8",
            button_color="#FFFFFF",
            button_hover_color="#00E5FF",
            fg_color="#2A2E3B",
            height=16,
            command=self._on_timeline_drag,
        )
        self.slider_timeline.set(0)
        self.slider_timeline.pack(side="left", fill="x", expand=True, padx=4)
        self.slider_timeline.bind("<ButtonPress-1>", self._on_scrub_start)
        self.slider_timeline.bind("<ButtonRelease-1>", self._on_scrub_end)

        self.lbl_time = ctk.CTkLabel(
            row_p,
            text="00:00 / 00:00",
            font=ctk.CTkFont(family="Consolas", size=11, weight="bold"),
            text_color="#9CA3AF",
            width=86,
        )
        self.lbl_time.pack(side="right", padx=(6, 0))

        self.lbl_hint = ctk.CTkLabel(
            card,
            text="Kéo chữ/sub để đặt vị trí • Lăn chuột trên khung để phóng to/thu nhỏ • Nháy đúp căn giữa",
            font=ctk.CTkFont(family="Segoe UI", size=11),
            text_color="#6B7280",
        )
        self.lbl_hint.pack(pady=(0, 8))

        self.redraw()

    # ==========================================================================
    # QUẢN LÝ VIDEO & AUDIO PLAYBACK (30 FPS + MCI AUDIO SYNC)
    # ==========================================================================
    def _close_mci_audio(self):
        if self._mci_opened:
            _mci_cmd(f"stop {self.MCI_ALIAS}")
            _mci_cmd(f"close {self.MCI_ALIAS}")
            self._mci_opened = False

    def _release_capture(self):
        if self._cap is not None:
            try:
                self._cap.release()
            except Exception:
                pass
            self._cap = None

    def stop_playback(self):
        self.is_playing = False
        if self._play_after_id is not None:
            try:
                self.parent.after_cancel(self._play_after_id)
            except Exception:
                pass
            self._play_after_id = None
        self._close_mci_audio()
        if hasattr(self, "btn_play"):
            self.btn_play.configure(text="▶")

    def shutdown(self):
        self.stop_playback()
        self._release_capture()
        safe_cleanup(list(self._audio_wav_cache.values()))

    def _prepare_preview_wav_async(self, video_path):
        if (
            not video_path
            or video_path in self._audio_wav_cache
            or video_path in self._audio_extracting
        ):
            return
        self._audio_extracting.add(video_path)
        digest = hashlib.md5(video_path.encode("utf-8", errors="ignore")).hexdigest()[:10]
        wav_out = t_file(f"prev_wav_{digest}.wav")

        def _extract():
            try:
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
                        "22050",
                        "-ac",
                        "1",
                        "-threads",
                        "0",
                        wav_out,
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                if res.returncode == 0 and os.path.exists(wav_out):
                    self._audio_wav_cache[video_path] = wav_out
                    # Nếu người dùng đang bấm Play đúng video này và không tắt tiếng -> bật âm thanh đuổi kịp ngay
                    if (
                        self.is_playing
                        and self.current_video_path == video_path
                        and not self.current_clip_muted
                    ):
                        self.parent.after(0, self._start_mci_at_current_sec)
            except Exception:
                pass
            finally:
                self._audio_extracting.discard(video_path)

        threading.Thread(target=_extract, daemon=True).start()

    def _start_mci_at_current_sec(self):
        self._close_mci_audio()
        if self.current_clip_muted or not self.is_playing:
            return
        wav_p = self._audio_wav_cache.get(self.current_video_path)
        if not wav_p or not os.path.exists(wav_p):
            return
        q = '"'
        rc, _ = _mci_cmd(f"open {q}{wav_p}{q} type waveaudio alias {self.MCI_ALIAS}")
        if rc == 0:
            self._mci_opened = True
            _mci_cmd(f"set {self.MCI_ALIAS} time format milliseconds")
            ms = max(0, int(round(self.current_sec * 1000)))
            _mci_cmd(f"play {self.MCI_ALIAS} from {ms}")

    def load_video_frame(self, video_path, duration=0.0, is_muted=False, auto_play=False):
        self.stop_playback()
        self._release_capture()

        self.current_video_path = video_path or ""
        self.current_clip_muted = bool(is_muted)
        self.current_sec = 0.0
        self._cur_frame_idx = 0
        self._raw_bgr_frame = None

        if not video_path or not os.path.exists(video_path):
            self.current_video_dur = 0.0
            self.slider_timeline.set(0)
            self._update_time_label()
            self.redraw()
            return

        cap = cv2.VideoCapture(video_path)
        if cap.isOpened():
            self._cap = cap
            fps = cap.get(cv2.CAP_PROP_FPS)
            self._vid_fps = fps if (fps and fps > 1.0) else 30.0
            self._total_frames = max(1, int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 1))
            calc_dur = self._total_frames / self._vid_fps
            self.current_video_dur = float(duration) if duration > 0.1 else calc_dur
            ok, fr = cap.read()
            if ok and fr is not None:
                self._raw_bgr_frame = fr
                self._cur_frame_idx = 1
        else:
            self.current_video_dur = max(0.0, float(duration))

        self._prepare_preview_wav_async(video_path)
        self.slider_timeline.set(0)
        self._update_time_label()
        self.redraw()

        if auto_play and self._cap is not None:
            self.start_playback()

    def set_clip_muted_live(self, is_muted):
        self.current_clip_muted = bool(is_muted)
        if self.is_playing:
            if self.current_clip_muted:
                self._close_mci_audio()
            else:
                self._start_mci_at_current_sec()

    def toggle_play(self):
        if self.is_playing:
            self.stop_playback()
        else:
            self.start_playback()

    def start_playback(self):
        if not self.current_video_path or self._cap is None:
            return
        if self.current_sec >= max(0.1, self.current_video_dur - 0.08):
            self.seek_to_seconds(0.0)

        self.is_playing = True
        self.btn_play.configure(text="⏸")
        self._play_start_sec = self.current_sec
        self._play_start_wall = time.perf_counter()
        self._start_mci_at_current_sec()
        self._schedule_next_tick()

    def _schedule_next_tick(self):
        if self.is_playing:
            self._play_after_id = self.parent.after(33, self._playback_tick)

    def _playback_tick(self):
        self._play_after_id = None
        if not self.is_playing or self._cap is None:
            return

        target_sec = self._play_start_sec + (time.perf_counter() - self._play_start_wall)
        if target_sec >= self.current_video_dur:
            self.current_sec = self.current_video_dur
            self._update_time_label()
            self.slider_timeline.set(100.0)
            self.stop_playback()
            # Nếu có clip tiếp theo trong playlist thì chuyển sang phát tiếp như CapCut
            if self.on_clip_ended_cb and self.on_clip_ended_cb(self.current_video_path):
                return
            return

        self.current_sec = target_sec
        target_frame = min(self._total_frames - 1, max(0, int(target_sec * self._vid_fps)))

        if target_frame > self._cur_frame_idx:
            diff = target_frame - self._cur_frame_idx
            if diff > int(self._vid_fps * 1.5):
                self._cap.set(cv2.CAP_PROP_POS_FRAMES, target_frame)
                ok, fr = self._cap.read()
                if ok and fr is not None:
                    self._raw_bgr_frame = fr
                self._cur_frame_idx = target_frame + 1
            else:
                for _ in range(diff - 1):
                    self._cap.grab()
                if self._cap.grab():
                    ok, fr = self._cap.retrieve()
                    if ok and fr is not None:
                        self._raw_bgr_frame = fr
                self._cur_frame_idx = target_frame + 1

        if not self._is_scrubbing and self.current_video_dur > 0:
            self.slider_timeline.set(min(100.0, (self.current_sec / self.current_video_dur) * 100.0))
        self._update_time_label()
        self.redraw()
        self._schedule_next_tick()

    def seek_to_seconds(self, sec):
        if self._cap is None or self.current_video_dur <= 0:
            return
        sec = max(0.0, min(self.current_video_dur, float(sec)))
        self.current_sec = sec
        target_frame = min(self._total_frames - 1, max(0, int(sec * self._vid_fps)))
        self._cap.set(cv2.CAP_PROP_POS_FRAMES, target_frame)
        ok, fr = self._cap.read()
        if ok and fr is not None:
            self._raw_bgr_frame = fr
        self._cur_frame_idx = target_frame + 1
        self._update_time_label()
        self.redraw()

    def _on_scrub_start(self, _event):
        self._is_scrubbing = True
        if self.is_playing:
            self.stop_playback()

    def _on_timeline_drag(self, pct_val):
        if self.current_video_dur <= 0:
            return
        target_sec = (float(pct_val) / 100.0) * self.current_video_dur
        self.seek_to_seconds(target_sec)

    def _on_scrub_end(self, _event):
        self._is_scrubbing = False

    def _update_time_label(self):
        c_str = format_duration_mmss(self.current_sec)
        t_str = format_duration_mmss(self.current_video_dur)
        self.lbl_time.configure(text=f"{c_str} / {t_str}")

    # ==========================================================================
    # VẼ BỐ CỤC WYSIWYG & TƯƠNG TÁC KÉO-THẢ TRÊN MÀN HÌNH XEM TRƯỚC
    # ==========================================================================
    def reset_video_to_100(self):
        """Tự động căn chỉnh khung hình video về chuẩn 100% chính giữa khung tỷ lệ đang chọn."""
        self.vid_scale_pct = 100.0
        self.vid_cx = 0.5
        self.vid_cy = 0.5
        self.redraw()
        if self.on_layout_changed_cb:
            self.on_layout_changed_cb()

    def _update_reset_btn_highlight(self):
        if not hasattr(self, "btn_reset_frame"):
            return
        is_default = (
            abs(self.vid_scale_pct - 100.0) < 0.5
            and abs(self.vid_cx - 0.5) < 0.005
            and abs(self.vid_cy - 0.5) < 0.005
        )
        if is_default:
            self.btn_reset_frame.configure(
                fg_color="#252936", text_color="#9CA3AF", text="⛶ Khung 100%"
            )
        else:
            self.btn_reset_frame.configure(
                fg_color="#0284C7", text_color="#FFFFFF", text="⛶ Căn về 100%"
            )
    def _on_ratio_pill_clicked(self, pill_val):
        preset = RATIO_PILL_TO_PRESET.get(pill_val, "TikTok (9:16 - Dọc)")
        self.aspect_name = preset
        self._overlay_dirty = True
        self.redraw()
        if self.on_aspect_changed_cb:
            self.on_aspect_changed_cb(preset)
        if self.on_layout_changed_cb:
            self.on_layout_changed_cb()

    def set_state(
        self,
        aspect_name=None,
        bg_color_name=None,
        vid_scale_pct=None,
        vid_cx=None,
        vid_cy=None,
        text_items=None,
        selected_text_idx=None,
        vietsub_preview=None,
    ):
        if aspect_name is not None:
            self.aspect_name = aspect_name
            pill = PRESET_TO_RATIO_PILL.get(aspect_name)
            if pill:
                self.seg_ratio.set(pill)
        if bg_color_name is not None:
            self.bg_color_name = bg_color_name
        if vid_scale_pct is not None:
            self.vid_scale_pct = float(vid_scale_pct)
        if vid_cx is not None:
            self.vid_cx = float(vid_cx)
        if vid_cy is not None:
            self.vid_cy = float(vid_cy)
        if text_items is not None:
            self.text_items = text_items
        if selected_text_idx is not None:
            self.selected_text_idx = selected_text_idx
        if vietsub_preview is not None:
            self.vietsub_preview.update(vietsub_preview)

        self._overlay_dirty = True
        self.redraw()

    def _rebuild_overlay_cache(self, vp_w, vp_h):
        ov = Image.new("RGBA", (vp_w, vp_h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(ov)

        self._text_hitboxes = []
        for idx, it in enumerate(self.text_items):
            txt = str(it.get("text", "")).strip()
            if not txt:
                continue
            nx = float(it.get("x", 0.5))
            ny = float(it.get("y", 0.15))
            size_pct = float(it.get("fontsize_pct", 4.5))
            color_hex = TEXT_COLOR_MAP.get(it.get("color_name", "Vàng"), "#FFD600")
            bg_box = bool(it.get("bg_box", False))

            px_font = max(10, int(round(vp_h * (size_pct / 100.0))))
            font = load_vn_font(px_font)
            stroke_w = max(1, int(round(px_font * 0.08)))

            cx = nx * vp_w
            cy = ny * vp_h
            bbox = draw.multiline_textbbox(
                (cx, cy),
                txt,
                font=font,
                anchor="mm",
                align="center",
                stroke_width=stroke_w,
            )
            pad_x = max(5, int(px_font * 0.35))
            pad_y = max(4, int(px_font * 0.22))
            rx1, ry1, rx2, ry2 = (
                bbox[0] - pad_x,
                bbox[1] - pad_y,
                bbox[2] + pad_x,
                bbox[3] + pad_y,
            )
            if bg_box:
                draw.rounded_rectangle(
                    [rx1, ry1, rx2, ry2],
                    radius=max(4, int(px_font * 0.25)),
                    fill=(0, 0, 0, 175),
                )

            stroke_rgba = (
                (255, 255, 255, 255) if color_hex.upper() == "#000000" else (0, 0, 0, 255)
            )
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

            if idx == self.selected_text_idx:
                draw.rounded_rectangle(
                    [rx1 - 2, ry1 - 2, rx2 + 2, ry2 + 2],
                    radius=4,
                    outline=(0, 229, 255, 230),
                    width=2,
                )

            self._text_hitboxes.append((idx, rx1, ry1, rx2, ry2))

        # Dòng Việt Sub xem trước (kéo lên/xuống trực tiếp được!)
        self._sub_hitbox = None
        if self.vietsub_preview.get("enabled", False):
            sub_pct = float(self.vietsub_preview.get("fontsize_pct", 3.8))
            sub_col = TEXT_COLOR_MAP.get(
                self.vietsub_preview.get("color_name", "Vàng"), "#FFD600"
            )
            margin_pct = float(self.vietsub_preview.get("margin_v_pct", 8.0))
            sub_box = bool(self.vietsub_preview.get("bg_box", False))

            sub_px = max(10, int(round(vp_h * (sub_pct / 100.0))))
            f_sub = load_vn_font(sub_px)
            sub_y = vp_h - max(10, int(round(vp_h * (margin_pct / 100.0)))) - sub_px // 2
            sub_x = vp_w / 2
            sample_sub = "Phụ đề Việt Sub hiển thị tại đây"
            sb = draw.textbbox((sub_x, sub_y), sample_sub, font=f_sub, anchor="mm")
            sx1, sy1, sx2, sy2 = sb[0] - 8, sb[1] - 4, sb[2] + 8, sb[3] + 4
            if sub_box:
                draw.rounded_rectangle([sx1, sy1, sx2, sy2], radius=4, fill=(0, 0, 0, 175))
            draw.text(
                (sub_x, sub_y),
                sample_sub,
                font=f_sub,
                fill=hex_to_rgba(sub_col, 255),
                anchor="mm",
                stroke_width=max(1, int(round(sub_px * 0.09))),
                stroke_fill=(0, 0, 0, 255),
            )
            self._sub_hitbox = (sx1, sy1, sx2, sy2)

        self._cached_overlay_pil = ov
        self._cached_overlay_size = (vp_w, vp_h)
        self._overlay_dirty = False

    def _on_canvas_resize(self, event):
        nw = max(200, int(event.width))
        nh = max(220, int(event.height))
        if abs(nw - self._stage_w) >= 4 or abs(nh - self._stage_h) >= 4:
            self._stage_w = nw
            self._stage_h = nh
            self._overlay_dirty = True
            self.redraw()

    def redraw(self):
        self._update_reset_btn_highlight()
        cw_real, ch_real = ASPECT_PRESETS.get(self.aspect_name, (1080, 1920))
        st_w = max(200, self._stage_w)
        st_h = max(220, self._stage_h)
        pad = 8
        avail_w = st_w - pad * 2
        avail_h = st_h - pad * 2
        fit = min(avail_w / cw_real, avail_h / ch_real)
        vp_w = max(60, int(round(cw_real * fit)))
        vp_h = max(60, int(round(ch_real * fit)))
        vp_x = (st_w - vp_w) // 2
        vp_y = (st_h - vp_h) // 2
        self._vp_x, self._vp_y, self._vp_w, self._vp_h = vp_x, vp_y, vp_w, vp_h

        bg_hex = BG_COLOR_MAP.get(self.bg_color_name, "#000000")
        viewport_img = Image.new("RGBA", (vp_w, vp_h), hex_to_rgba(bg_hex, 255))

        if self._raw_bgr_frame is not None:
            fh, fw = self._raw_bgr_frame.shape[:2]
            sw, sh, vx, vy = compute_video_box(
                fw,
                fh,
                vp_w,
                vp_h,
                scale_pct=self.vid_scale_pct,
                norm_cx=self.vid_cx,
                norm_cy=self.vid_cy,
            )
            resized_bgr = cv2.resize(
                self._raw_bgr_frame, (max(2, sw), max(2, sh)), interpolation=cv2.INTER_LINEAR
            )
            rgb = cv2.cvtColor(resized_bgr, cv2.COLOR_BGR2RGB)
            viewport_img.paste(Image.fromarray(rgb), (vx, vy))
        else:
            draw_bg = ImageDraw.Draw(viewport_img)
            f_empty = load_vn_font(max(13, int(vp_w * 0.048)))
            draw_bg.multiline_text(
                (vp_w / 2, vp_h / 2),
                "▶ Chọn hoặc Tải Video\nđể xem trước như CapCut",
                font=f_empty,
                fill=(130, 140, 160, 255),
                anchor="mm",
                align="center",
            )

        if self._overlay_dirty or self._cached_overlay_size != (vp_w, vp_h):
            self._rebuild_overlay_cache(vp_w, vp_h)

        if self._cached_overlay_pil is not None:
            viewport_img = Image.alpha_composite(viewport_img, self._cached_overlay_pil)

        self.canvas.delete("all")
        self.tk_preview_img = ImageTk.PhotoImage(viewport_img)
        self.canvas.create_image(vp_x, vp_y, image=self.tk_preview_img, anchor="nw")
        self.canvas.create_rectangle(
            vp_x - 1,
            vp_y - 1,
            vp_x + vp_w,
            vp_y + vp_h,
            outline="#2B303C",
            width=1,
        )

    # ==========================================================================
    # SỰ KIỆN CHUỘT: KÉO TEXT / KÉO SUB / KÉO VIDEO / LĂN CHUỘT ZOOM / NHÁY ĐÚP
    # ==========================================================================
    def _on_mouse_down(self, event):
        lx = event.x - self._vp_x
        ly = event.y - self._vp_y
        if not (0 <= lx <= self._vp_w and 0 <= ly <= self._vp_h):
            self._drag_mode = None
            return

        # 1. Kiểm tra kéo Text
        for idx, x1, y1, x2, y2 in reversed(self._text_hitboxes):
            if (x1 - 6) <= lx <= (x2 + 6) and (y1 - 6) <= ly <= (y2 + 6):
                self._drag_mode = "text"
                self.selected_text_idx = idx
                self._drag_start_xy = (event.x, event.y)
                self._drag_orig_norm = (
                    float(self.text_items[idx].get("x", 0.5)),
                    float(self.text_items[idx].get("y", 0.5)),
                )
                self._overlay_dirty = True
                self.redraw()
                if self.on_text_selected_cb:
                    self.on_text_selected_cb(idx)
                return

        # 2. Kiểm tra kéo độ cao dòng Việt Sub
        if self._sub_hitbox is not None:
            sx1, sy1, sx2, sy2 = self._sub_hitbox
            if (sx1 - 6) <= lx <= (sx2 + 6) and (sy1 - 6) <= ly <= (sy2 + 6):
                self._drag_mode = "sub"
                self._drag_start_xy = (event.x, event.y)
                self._drag_orig_norm = (
                    0.5,
                    float(self.vietsub_preview.get("margin_v_pct", 8.0)),
                )
                return

        # 3. Kéo di chuyển khung Video
        self._drag_mode = "video"
        self._drag_start_xy = (event.x, event.y)
        self._drag_orig_norm = (self.vid_cx, self.vid_cy)

    def _on_mouse_drag(self, event):
        if not self._drag_mode or self._vp_w <= 0 or self._vp_h <= 0:
            return
        dx_norm = (event.x - self._drag_start_xy[0]) / float(self._vp_w)
        dy_norm = (event.y - self._drag_start_xy[1]) / float(self._vp_h)

        if self._drag_mode == "text" and 0 <= self.selected_text_idx < len(self.text_items):
            nx = min(0.97, max(0.03, self._drag_orig_norm[0] + dx_norm))
            ny = min(0.97, max(0.03, self._drag_orig_norm[1] + dy_norm))
            self.text_items[self.selected_text_idx]["x"] = round(nx, 4)
            self.text_items[self.selected_text_idx]["y"] = round(ny, 4)
            self._overlay_dirty = True
            self.redraw()
            if self.on_layout_changed_cb:
                self.on_layout_changed_cb()
        elif self._drag_mode == "sub":
            new_margin = min(48.0, max(2.0, self._drag_orig_norm[1] - dy_norm * 100.0))
            self.vietsub_preview["margin_v_pct"] = round(new_margin, 1)
            self._overlay_dirty = True
            self.redraw()
            if self.on_layout_changed_cb:
                self.on_layout_changed_cb()
        elif self._drag_mode == "video":
            self.vid_cx = round(min(1.5, max(-0.5, self._drag_orig_norm[0] + dx_norm)), 4)
            self.vid_cy = round(min(1.5, max(-0.5, self._drag_orig_norm[1] + dy_norm)), 4)
            self.redraw()
            if self.on_layout_changed_cb:
                self.on_layout_changed_cb()

    def _on_mouse_up(self, _event):
        self._drag_mode = None

    def _on_double_click(self, event):
        lx = event.x - self._vp_x
        ly = event.y - self._vp_y
        for _, x1, y1, x2, y2 in self._text_hitboxes:
            if x1 <= lx <= x2 and y1 <= ly <= y2:
                return
        # Nháy đúp vào nền video -> tự động căn giữa 100% chuẩn xác
        self.vid_scale_pct = 100.0
        self.vid_cx = 0.5
        self.vid_cy = 0.5
        self.redraw()
        if self.on_layout_changed_cb:
            self.on_layout_changed_cb()

    def _on_mouse_wheel_zoom(self, event):
        step = 5.0 if event.delta > 0 else -5.0
        self.vid_scale_pct = min(240.0, max(30.0, self.vid_scale_pct + step))
        self.redraw()
        if self.on_layout_changed_cb:
            self.on_layout_changed_cb()


def open_srt_editor_dialog(parent, initial_srt, on_save_cb, on_ai_generate_cb=None):
    """Hộp thoại biên tập phụ đề Việt Sub (.SRT) phong cách Dark hiện đại."""
    win = ctk.CTkToplevel(parent)
    win.title("Trình Biên Tập Phụ Đề Việt Sub (.SRT)")
    win.geometry("700x500")
    win.configure(fg_color="#14161C")
    win.transient(parent)
    win.lift()

    top_bar = ctk.CTkFrame(win, fg_color="transparent")
    top_bar.pack(fill="x", padx=14, pady=(12, 6))

    textbox = ctk.CTkTextbox(
        win,
        fg_color="#0D0F13",
        text_color="#E5E7EB",
        font=ctk.CTkFont(family="Consolas", size=13),
        corner_radius=10,
        border_width=1,
        border_color="#282C37",
    )

    def _load_file():
        fp = filedialog.askopenfilename(
            parent=win,
            filetypes=[("SRT Subtitle", "*.srt"), ("Text Files", "*.txt"), ("All Files", "*.*")],
        )
        if fp:
            with open(fp, "r", encoding="utf-8-sig", errors="ignore") as f:
                content = f.read()
            textbox.delete("1.0", "end")
            textbox.insert("1.0", content)

    def _save_file():
        fp = filedialog.asksaveasfilename(
            parent=win,
            defaultextension=".srt",
            filetypes=[("SRT Subtitle", "*.srt")],
        )
        if fp:
            content = textbox.get("1.0", "end").strip()
            with open(fp, "w", encoding="utf-8") as f:
                f.write(content)
            messagebox.showinfo("Đã lưu", f"Đã lưu file SRT:\n{fp}", parent=win)

    ctk.CTkButton(
        top_bar,
        text="📂 Mở File .SRT",
        width=130,
        height=32,
        fg_color="#252834",
        hover_color="#323646",
        command=_load_file,
    ).pack(side="left", padx=(0, 6))

    ctk.CTkButton(
        top_bar,
        text="💾 Lưu thành .SRT",
        width=135,
        height=32,
        fg_color="#252834",
        hover_color="#323646",
        command=_save_file,
    ).pack(side="left", padx=4)

    if on_ai_generate_cb:
        ctk.CTkButton(
            top_bar,
            text="✨ AI Tự Nghe & Tạo SRT",
            width=180,
            height=32,
            fg_color="#00B4D8",
            hover_color="#0096C7",
            text_color="#0B0C10",
            font=ctk.CTkFont(weight="bold"),
            command=lambda: on_ai_generate_cb(textbox, win),
        ).pack(side="left", padx=8)

    textbox.pack(fill="both", expand=True, padx=14, pady=6)
    if initial_srt:
        textbox.insert("1.0", initial_srt)
    else:
        textbox.insert(
            "1.0",
            "1\n00:00:00,500 --> 00:00:03,000\nNhập nội dung Việt Sub tại đây...\n",
        )

    bot = ctk.CTkFrame(win, fg_color="transparent")
    bot.pack(fill="x", padx=14, pady=(4, 12))

    def _apply():
        on_save_cb(textbox.get("1.0", "end").strip())
        win.destroy()

    ctk.CTkButton(
        bot,
        text="Áp Dụng Phụ Đề",
        width=150,
        height=34,
        fg_color="#10B981",
        hover_color="#059669",
        font=ctk.CTkFont(weight="bold"),
        command=_apply,
    ).pack(side="right", padx=(6, 0))

    ctk.CTkButton(
        bot,
        text="Đóng",
        width=90,
        height=34,
        fg_color="#252834",
        hover_color="#323646",
        command=win.destroy,
    ).pack(side="right")
