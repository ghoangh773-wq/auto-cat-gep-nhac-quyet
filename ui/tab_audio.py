import os
import random
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from core.audio_processor import (
    denoise_video_audio,
    extract_audio,
    mix_music_with_video,
    mute_video,
)
from core.ffmpeg_utils import (
    generate_uid,
    scan_audio_in_folder,
    scan_videos_in_folder,
)

DENOISE_MAP = {
    "Nhẹ (Light)": "light",
    "Vừa (Khuyên dùng)": "medium",
    "Mạnh (Ồn lớn)": "strong",
}


class AudioTab:
    def __init__(self, parent, app):
        self.parent = parent
        self.app = app
        self.video_list = []
        self.music_folder = ""
        self.single_music_file = ""
        self.output_dir = ""
        self._build_ui()

    def _build_ui(self):
        container = tk.Frame(self.parent)
        container.pack(fill="both", expand=True, padx=10, pady=8)

        # 1. Nguồn Video
        f_in = tk.LabelFrame(
            container,
            text="📁 1. Video Đầu Vào",
            font=("Arial", 10, "bold"),
            padx=10,
            pady=8,
        )
        f_in.pack(fill="x", pady=4)

        tk.Button(
            f_in,
            text="📄 Chọn Nhiều Video",
            command=self.add_video_files,
            bg="#fff9c4",
            width=18,
        ).pack(side=tk.LEFT, padx=(0, 6))
        tk.Button(
            f_in,
            text="📁 Thêm Từ Thư Mục",
            command=self.add_video_folder,
            bg="#e1f5fe",
            width=18,
        ).pack(side=tk.LEFT, padx=4)
        tk.Button(f_in, text="🧹 Xóa hết", command=self.clear_videos, width=10).pack(
            side=tk.LEFT, padx=4
        )
        self.lbl_videos = tk.Label(f_in, text="Chưa chọn video nào...", fg="gray")
        self.lbl_videos.pack(side=tk.LEFT, padx=10)

        # 2. Chế độ xử lý
        f_mode = tk.LabelFrame(
            container,
            text="⚙️ 2. Chọn Chế Độ Xử Lý Âm Thanh",
            font=("Arial", 10, "bold"),
            padx=10,
            pady=8,
        )
        f_mode.pack(fill="x", pady=4)

        self.var_action = tk.StringVar(value="mix")
        modes = [
            ("🎵 Ghép Nhạc Nền (Nâng cao)", "mix"),
            ("🎙️ Chỉ Khử Tiếng Ồn Âm Thanh Gốc", "denoise"),
            ("🎧 Xuất File Âm Thanh (.MP3)", "mp3"),
            ("🔇 Tắt Tiếng Video (Mute)", "mute"),
        ]
        for text, val in modes:
            tk.Radiobutton(
                f_mode,
                text=text,
                variable=self.var_action,
                value=val,
                font=("Arial", 9, "bold"),
            ).pack(side=tk.LEFT, padx=10)

        # 3. Khử tiếng ồn (Denoise)
        f_denoise = tk.LabelFrame(
            container,
            text="🎙️ 3. Khử Tiếng Ồn Âm Thanh Gốc (Denoise)",
            font=("Arial", 10, "bold"),
            padx=10,
            pady=8,
        )
        f_denoise.pack(fill="x", pady=4)

        row_d1 = tk.Frame(f_denoise)
        row_d1.pack(fill="x")
        self.var_denoise_on = tk.BooleanVar(value=False)
        tk.Checkbutton(
            row_d1,
            text="Bật khử tiếng ồn âm thanh gốc (khi Ghép Nhạc / Xuất MP3)",
            variable=self.var_denoise_on,
            fg="#1565C0",
            font=("Arial", 9, "bold"),
        ).pack(side=tk.LEFT)

        tk.Label(row_d1, text="Mức độ:").pack(side=tk.LEFT, padx=(18, 4))
        self.cbb_denoise_level = ttk.Combobox(
            row_d1,
            values=list(DENOISE_MAP.keys()),
            state="readonly",
            width=20,
        )
        self.cbb_denoise_level.current(1)
        self.cbb_denoise_level.pack(side=tk.LEFT)

        self.var_normalize_voice = tk.BooleanVar(value=True)
        tk.Checkbutton(
            f_denoise,
            text="Chuẩn hóa độ lớn giọng nói (Loudnorm - giúp tiếng nói rõ và đều hơn)",
            variable=self.var_normalize_voice,
        ).pack(anchor="w", pady=(4, 0))

        # 4. Ghép nhạc nền nâng cao
        f_bgm = tk.LabelFrame(
            container,
            text="🎶 4. Cài Đặt Ghép Nhạc Nền Nâng Cao",
            font=("Arial", 10, "bold"),
            padx=10,
            pady=8,
        )
        f_bgm.pack(fill="x", pady=4)

        # Nguồn nhạc
        row_b1 = tk.Frame(f_bgm)
        row_b1.pack(fill="x", pady=3)
        tk.Button(
            row_b1,
            text="📁 Chọn Thư Mục Nhạc",
            command=self.choose_music_folder,
            bg="#f3e5f5",
            width=20,
        ).pack(side=tk.LEFT, padx=(0, 6))
        tk.Button(
            row_b1,
            text="🎵 Hoặc Chọn 1 File Nhạc",
            command=self.choose_single_music,
            width=20,
        ).pack(side=tk.LEFT, padx=4)
        self.lbl_music_src = tk.Label(row_b1, text="Chưa chọn nguồn nhạc...", fg="gray")
        self.lbl_music_src.pack(side=tk.LEFT, padx=8)

        row_b_pick = tk.Frame(f_bgm)
        row_b_pick.pack(fill="x", pady=2)
        tk.Label(row_b_pick, text="Kiểu chọn nhạc trong thư mục:").pack(side=tk.LEFT)
        self.var_music_order = tk.StringVar(value="random")
        tk.Radiobutton(
            row_b_pick, text="Ngẫu nhiên", variable=self.var_music_order, value="random"
        ).pack(side=tk.LEFT, padx=8)
        tk.Radiobutton(
            row_b_pick, text="Lần lượt theo thứ tự", variable=self.var_music_order, value="seq"
        ).pack(side=tk.LEFT, padx=4)

        # Âm thanh gốc
        row_b2 = tk.Frame(f_bgm)
        row_b2.pack(fill="x", pady=4)
        self.var_keep_orig = tk.BooleanVar(value=True)
        tk.Checkbutton(
            row_b2,
            text="Hiển thị / Giữ âm thanh gốc (Bỏ tích = Tắt hẳn âm thanh gốc)",
            variable=self.var_keep_orig,
            command=self._toggle_orig_slider,
            font=("Arial", 9, "bold"),
        ).pack(anchor="w")

        row_vol_orig = tk.Frame(f_bgm)
        row_vol_orig.pack(fill="x", pady=2)
        tk.Label(row_vol_orig, text="🔊 Âm lượng âm thanh gốc:", width=24, anchor="w").pack(
            side=tk.LEFT
        )
        self.var_orig_vol = tk.IntVar(value=100)
        self.scale_orig_vol = tk.Scale(
            row_vol_orig,
            from_=0,
            to=200,
            orient=tk.HORIZONTAL,
            variable=self.var_orig_vol,
            length=280,
            command=lambda v: self.lbl_orig_vol.config(text=f"{int(float(v))}%"),
        )
        self.scale_orig_vol.pack(side=tk.LEFT, padx=6)
        self.lbl_orig_vol = tk.Label(row_vol_orig, text="100%", width=6, font=("Arial", 9, "bold"))
        self.lbl_orig_vol.pack(side=tk.LEFT)

        # Âm lượng nhạc ghép
        row_vol_bgm = tk.Frame(f_bgm)
        row_vol_bgm.pack(fill="x", pady=2)
        tk.Label(row_vol_bgm, text="🎵 Âm lượng nhạc ghép:", width=24, anchor="w").pack(
            side=tk.LEFT
        )
        self.var_bgm_vol = tk.IntVar(value=25)
        self.scale_bgm_vol = tk.Scale(
            row_vol_bgm,
            from_=0,
            to=200,
            orient=tk.HORIZONTAL,
            variable=self.var_bgm_vol,
            length=280,
            command=lambda v: self.lbl_bgm_vol.config(text=f"{int(float(v))}%"),
        )
        self.scale_bgm_vol.pack(side=tk.LEFT, padx=6)
        self.lbl_bgm_vol = tk.Label(row_vol_bgm, text="25%", width=6, font=("Arial", 9, "bold"))
        self.lbl_bgm_vol.pack(side=tk.LEFT)

        row_b_adv = tk.Frame(f_bgm)
        row_b_adv.pack(fill="x", pady=(4, 0))
        self.var_loop_bgm = tk.BooleanVar(value=True)
        tk.Checkbutton(
            row_b_adv,
            text="Tự động lặp nhạc nếu video dài hơn nhạc",
            variable=self.var_loop_bgm,
        ).pack(side=tk.LEFT, padx=(0, 15))
        self.var_fade_bgm = tk.BooleanVar(value=True)
        tk.Checkbutton(
            row_b_adv,
            text="Làm mượt đầu/cuối nhạc (Fade In/Out 1.5s)",
            variable=self.var_fade_bgm,
        ).pack(side=tk.LEFT)

        # 5. Thư mục lưu & Thực thi
        f_out = tk.LabelFrame(
            container,
            text="💾 5. Thư Mục Lưu & Xuất File",
            font=("Arial", 10, "bold"),
            padx=10,
            pady=8,
        )
        f_out.pack(fill="x", pady=4)

        tk.Button(f_out, text="Chọn Thư Mục Lưu", command=self.choose_output_dir, width=20).pack(
            side=tk.LEFT, padx=(0, 10)
        )
        self.lbl_out = tk.Label(f_out, text="Chưa chọn...", fg="gray")
        self.lbl_out.pack(side=tk.LEFT)

        self.btn_run = tk.Button(
            container,
            text="▶ BẮT ĐẦU XỬ LÝ ÂM THANH",
            command=self.trigger_run,
            bg="#FF9800",
            fg="white",
            font=("Arial", 12, "bold"),
            pady=8,
        )
        self.btn_run.pack(fill="x", pady=10)

    def get_action_buttons(self):
        return [self.btn_run]

    def _toggle_orig_slider(self):
        state = tk.NORMAL if self.var_keep_orig.get() else tk.DISABLED
        self.scale_orig_vol.config(state=state)

    def _update_video_label(self):
        if self.video_list:
            self.lbl_videos.config(
                text=f"Đã chọn {len(self.video_list)} video",
                fg="green",
                font=("Arial", 9, "bold"),
            )
        else:
            self.lbl_videos.config(text="Chưa chọn video nào...", fg="gray", font=("Arial", 9))

    def add_video_files(self):
        paths = filedialog.askopenfilenames(
            filetypes=[("Video Files", "*.mp4 *.avi *.mov *.mkv *.webm *.flv *.m4v")]
        )
        if paths:
            existing = set(self.video_list)
            for p in paths:
                if p not in existing:
                    self.video_list.append(p)
                    existing.add(p)
            self._update_video_label()

    def add_video_folder(self):
        folder = filedialog.askdirectory(title="Chọn thư mục chứa video")
        if folder:
            found = scan_videos_in_folder(folder, recursive=False)
            if not found:
                return messagebox.showinfo("Thông báo", "Không tìm thấy video nào trong thư mục này.")
            existing = set(self.video_list)
            for p in found:
                if p not in existing:
                    self.video_list.append(p)
                    existing.add(p)
            self._update_video_label()

    def clear_videos(self):
        self.video_list.clear()
        self._update_video_label()

    def choose_music_folder(self):
        folder = filedialog.askdirectory(title="Chọn thư mục chứa nhạc nền")
        if folder:
            tracks = scan_audio_in_folder(folder)
            if not tracks:
                return messagebox.showwarning(
                    "Cảnh báo", "Thư mục này không có file nhạc (.mp3, .wav, .m4a, .aac, .flac, .ogg)!"
                )
            self.music_folder = folder
            self.single_music_file = ""
            self.lbl_music_src.config(
                text=f"Thư mục: {os.path.basename(folder)} ({len(tracks)} bài)",
                fg="green",
            )

    def choose_single_music(self):
        path = filedialog.askopenfilename(
            filetypes=[("Audio Files", "*.mp3 *.wav *.m4a *.aac *.flac *.ogg")]
        )
        if path:
            self.single_music_file = path
            self.music_folder = ""
            self.lbl_music_src.config(text=f"File: {os.path.basename(path)}", fg="green")

    def choose_output_dir(self):
        path = filedialog.askdirectory()
        if path:
            self.output_dir = path
            display = path if len(path) <= 45 else "..." + path[-42:]
            self.lbl_out.config(text=display, fg="black")

    def trigger_run(self):
        if not self.video_list:
            return messagebox.showwarning("Cảnh báo", "Vui lòng chọn ít nhất 1 video đầu vào!")
        if not self.output_dir:
            return messagebox.showwarning("Cảnh báo", "Vui lòng chọn thư mục lưu kết quả!")
        if self.var_action.get() == "mix" and not self.music_folder and not self.single_music_file:
            return messagebox.showwarning("Cảnh báo", "Vui lòng chọn Thư mục nhạc hoặc 1 File nhạc!")
        self.app.start_thread(self._process_audio)

    def _process_audio(self):
        act = self.var_action.get()
        denoise_level = DENOISE_MAP.get(self.cbb_denoise_level.get(), "medium")
        use_denoise = True if act == "denoise" else self.var_denoise_on.get()
        effective_denoise = denoise_level if use_denoise else "none"
        normalize_voice = self.var_normalize_voice.get()

        keep_orig = self.var_keep_orig.get()
        orig_vol = self.var_orig_vol.get() / 100.0
        bgm_vol = self.var_bgm_vol.get() / 100.0
        loop_bgm = self.var_loop_bgm.get()
        fade_sec = 1.5 if self.var_fade_bgm.get() else 0.0

        tracks = []
        if act == "mix":
            if self.single_music_file:
                tracks = [self.single_music_file]
            else:
                tracks = scan_audio_in_folder(self.music_folder)

        total = len(self.video_list)
        success = 0
        errors = []
        self.app.start_indeterminate()

        try:
            for idx, vid_path in enumerate(self.video_list):
                bname = os.path.basename(vid_path)
                name_no_ext, _ = os.path.splitext(bname)
                uid = generate_uid()
                self.app.update_status(f"[{idx+1}/{total}] Đang xử lý: {bname}...", "blue")

                try:
                    if act == "mp3":
                        out_path = os.path.join(self.output_dir, f"{name_no_ext}_{uid}.mp3")
                        extract_audio(
                            vid_path,
                            out_path,
                            denoise_level=effective_denoise,
                            normalize_voice=normalize_voice,
                        )
                    elif act == "mute":
                        out_path = os.path.join(self.output_dir, f"{name_no_ext}_Mute_{uid}.mp4")
                        mute_video(vid_path, out_path)
                    elif act == "denoise":
                        out_path = os.path.join(self.output_dir, f"{name_no_ext}_Denoised_{uid}.mp4")
                        denoise_video_audio(
                            vid_path,
                            out_path,
                            denoise_level=denoise_level,
                            normalize_voice=normalize_voice,
                            orig_volume=orig_vol,
                        )
                    elif act == "mix":
                        if not tracks:
                            raise ValueError("Không có file nhạc nào trong nguồn đã chọn!")
                        bgm = (
                            random.choice(tracks)
                            if self.var_music_order.get() == "random"
                            else tracks[idx % len(tracks)]
                        )
                        out_path = os.path.join(self.output_dir, f"{name_no_ext}_Music_{uid}.mp4")
                        mix_music_with_video(
                            vid_path,
                            bgm,
                            out_path,
                            keep_original=keep_orig,
                            orig_volume=orig_vol,
                            bgm_volume=bgm_vol,
                            denoise_level=effective_denoise,
                            normalize_voice=normalize_voice,
                            loop_bgm=loop_bgm,
                            fade_bgm_sec=fade_sec,
                        )
                    success += 1
                except Exception as ex:
                    errors.append(f"{bname}: {ex}")

                self.app.update_progress(((idx + 1) / total) * 100.0)

            self.app.stop_indeterminate()
            self.app.update_status(f"Hoàn thành {success}/{total} video!", "#4CAF50")
            msg = f"Đã xử lý xong {success}/{total} video!"
            if errors:
                msg += "\n\nLỗi:\n" + "\n".join(errors[:5])
            self.app.root.after(0, lambda m=msg: messagebox.showinfo("Hoàn Thành", m))
            self.app.root.after(0, lambda: os.startfile(self.output_dir))
        except Exception as e:
            self.app.stop_indeterminate()
            self.app.update_status(f"Lỗi: {e}", "red")
            self.app.root.after(0, lambda err=str(e): messagebox.showerror("Lỗi", err))
