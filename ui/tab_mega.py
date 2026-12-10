import asyncio
import os
import re
import shutil
import subprocess
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageOps, ImageTk

from core.ffmpeg_utils import (
    FFMPEG_BIN,
    generate_uid,
    get_audio_duration,
    run_cmd,
    safe_cleanup,
    safe_ff_path,
    t_file,
)


def _clean_text_for_tts(text):
    text = re.sub(r"[*_#~`><]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _sync_edge_tts(text, voice, rate, pitch, output_path):
    import edge_tts

    async def _save():
        communicate = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch)
        await communicate.save(output_path)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(_save())
    finally:
        loop.close()


def _safe_whisper_transcribe(video_path, uid, model):
    wav_path = t_file(f"temp_audio_{uid}.wav")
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
            return {"segments": []}
        return model.transcribe(wav_path)
    finally:
        safe_cleanup([wav_path])


class MegaTab:
    def __init__(self, parent, app):
        self.parent = parent
        self.app = app
        self.mega_vid_list = []
        self.mega_out_dir = ""
        self.current_preview_img_path = ""
        self.tk_thumb = None
        self.drag_data = {"item": None, "x": 0, "y": 0}
        self.pos_top = (0.5, 0.15)
        self.pos_bot = (0.5, 0.85)
        self._build_ui()

    def _build_ui(self):
        pane = tk.PanedWindow(self.parent, orient=tk.HORIZONTAL, sashwidth=5)
        pane.pack(fill="both", expand=True)
        frame_controls = tk.Frame(pane)
        pane.add(frame_controls, minsize=650)
        frame_preview = tk.Frame(pane, bg="#1e1e1e")
        pane.add(frame_preview, minsize=400)

        f_file = tk.LabelFrame(
            frame_controls, text="📁 1. Nạp Tài Nguyên", font=("Arial", 10, "bold"), padx=5, pady=5
        )
        f_file.pack(fill="x", padx=5, pady=2)
        tk.Button(
            f_file,
            text="🎞️ Chọn 1 hoặc NHIỀU Video Gốc",
            command=self.choose_videos,
            width=30,
            bg="#fff9c4",
        ).grid(row=0, column=0, padx=5, pady=5)
        self.lbl_mega_vid = tk.Label(f_file, text="Chưa nạp video...", fg="gray")
        self.lbl_mega_vid.grid(row=0, column=1, sticky="w")

        f_ai = tk.LabelFrame(
            frame_controls,
            text="🤖 2. Lồng Tiếng Cơ Bản (Tự động 100%)",
            font=("Arial", 10, "bold"),
            padx=5,
            pady=5,
        )
        f_ai.pack(fill="x", padx=5, pady=2)
        self.var_ai_enable = tk.BooleanVar(value=False)
        tk.Checkbutton(
            f_ai,
            text="🟢 KÍCH HOẠT LỒNG TIẾNG AI",
            variable=self.var_ai_enable,
            font=("Arial", 10, "bold"),
            fg="green",
        ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 5))
        self.var_ai_mode = tk.StringVar(value="translate")
        tk.Radiobutton(
            f_ai,
            text="🌍 Dịch Tự Động",
            variable=self.var_ai_mode,
            value="translate",
            font=("Arial", 9, "bold"),
            fg="blue",
        ).grid(row=1, column=0, sticky="w")
        tk.Radiobutton(
            f_ai,
            text="🎙️ Đọc Text chung",
            variable=self.var_ai_mode,
            value="srt_text",
            font=("Arial", 9, "bold"),
            fg="blue",
        ).grid(row=1, column=1, sticky="w")
        self.txt_mega_script = tk.Text(f_ai, height=2, width=70, font=("Arial", 9))
        self.txt_mega_script.grid(row=2, column=0, columnspan=3, pady=5, padx=5)
        self.txt_mega_script.insert(tk.END, "Nhập kịch bản để áp dụng cho mọi video...")
        self.cbb_mega_voice = ttk.Combobox(
            f_ai,
            values=["Nữ (Chuẩn) - Hoài My", "Nam (Chuẩn) - Nam Minh"],
            state="readonly",
            width=25,
        )
        self.cbb_mega_voice.current(0)
        self.cbb_mega_voice.grid(row=3, column=0, sticky="w")

        f_visual = tk.LabelFrame(
            frame_controls,
            text="🎨 3. Lách BQ, Kéo Thả Chữ & Thiết Kế",
            font=("Arial", 10, "bold"),
            padx=5,
            pady=5,
        )
        f_visual.pack(fill="x", padx=5, pady=2)
        self.var_mega_edit = tk.BooleanVar(value=True)
        tk.Checkbutton(
            f_visual,
            text="🟢 KÍCH HOẠT EDIT HÌNH ẢNH",
            variable=self.var_mega_edit,
            font=("Arial", 10, "bold"),
            fg="green",
        ).pack(anchor="w", pady=(0, 5))
        f_toggles = tk.Frame(f_visual)
        f_toggles.pack(fill="x")
        self.chk_m_mirror = tk.BooleanVar(value=True)
        tk.Checkbutton(f_toggles, text="🪞 Lật ngang", variable=self.chk_m_mirror).pack(
            side=tk.LEFT, padx=5
        )
        self.chk_m_zoom = tk.BooleanVar(value=True)
        tk.Checkbutton(f_toggles, text="🔍 Zoom 5%", variable=self.chk_m_zoom).pack(side=tk.LEFT)
        self.chk_m_color = tk.BooleanVar(value=True)
        tk.Checkbutton(f_toggles, text="🎨 Lọc sáng", variable=self.chk_m_color).pack(side=tk.LEFT)
        f_layout = tk.Frame(f_visual)
        f_layout.pack(fill="x", pady=5)
        self.cbb_m_ratio = ttk.Combobox(
            f_layout,
            values=["Gốc (16:9)", "Dọc (9:16 Shorts)", "Vuông (1:1 FB)"],
            state="readonly",
            width=15,
        )
        self.cbb_m_ratio.current(1)
        self.cbb_m_ratio.pack(side=tk.LEFT, padx=5)
        self.cbb_m_ratio.bind("<<ComboboxSelected>>", self.update_mega_preview)
        self.cbb_m_padcolor = ttk.Combobox(
            f_layout,
            values=["Đen", "Trắng", "Vàng", "Đỏ", "Xanh Dương", "Xanh Lá", "Xám"],
            state="readonly",
            width=12,
        )
        self.cbb_m_padcolor.current(0)
        self.cbb_m_padcolor.pack(side=tk.LEFT, padx=5)
        self.cbb_m_padcolor.bind("<<ComboboxSelected>>", self.update_mega_preview)

        f_text = tk.Frame(f_visual)
        f_text.pack(fill="x")
        self.ent_m_top = tk.Entry(f_text, width=25)
        self.ent_m_top.insert(0, "TỪ ANH CÔNG NHÂN")
        self.ent_m_top.grid(row=0, column=0, padx=5)
        self.ent_m_top.bind("<KeyRelease>", self.update_mega_preview)
        self.cbb_m_top_c = ttk.Combobox(
            f_text, values=["yellow", "white", "red", "cyan", "green", "black"], state="readonly", width=7
        )
        self.cbb_m_top_c.current(0)
        self.cbb_m_top_c.grid(row=0, column=1, padx=2)
        self.cbb_m_top_c.bind("<<ComboboxSelected>>", self.update_mega_preview)
        self.ent_m_bot = tk.Entry(f_text, width=25)
        self.ent_m_bot.insert(0, "THÀNH SIÊU CHIẾN BINH")
        self.ent_m_bot.grid(row=1, column=0, padx=5)
        self.ent_m_bot.bind("<KeyRelease>", self.update_mega_preview)
        self.cbb_m_bot_c = ttk.Combobox(
            f_text, values=["white", "yellow", "red", "cyan", "green", "black"], state="readonly", width=7
        )
        self.cbb_m_bot_c.current(0)
        self.cbb_m_bot_c.grid(row=1, column=1, padx=2)
        self.cbb_m_bot_c.bind("<<ComboboxSelected>>", self.update_mega_preview)

        f_export = tk.LabelFrame(
            frame_controls, text="🚀 4. Đóng Gói Xuất Bản", font=("Arial", 10, "bold"), padx=5, pady=5
        )
        f_export.pack(fill="x", padx=5, pady=2)
        tk.Button(
            f_export, text="Chọn Thư Mục Lưu", command=self.choose_output_dir, width=18
        ).pack(side=tk.LEFT, padx=10)
        self.lbl_mega_out = tk.Label(f_export, text="Chưa chọn...", fg="gray")
        self.lbl_mega_out.pack(side=tk.LEFT)
        self.btn_run_mega = tk.Button(
            frame_controls,
            text="🔥 RENDER HÀNG LOẠT",
            command=self.trigger_mega,
            bg="#D32F2F",
            fg="white",
            font=("Arial", 14, "bold"),
        )
        self.btn_run_mega.pack(fill="x", pady=15, padx=20)

        tk.Label(
            frame_preview,
            text="Màn Hình Tương Tác",
            fg="white",
            bg="#1e1e1e",
            font=("Arial", 10, "bold"),
        ).pack(pady=5)
        self.mega_canvas = tk.Canvas(
            frame_preview, width=360, height=550, bg="#000000", highlightthickness=0
        )
        self.mega_canvas.pack(padx=10, pady=5)
        self.mega_canvas.tag_bind("draggable", "<ButtonPress-1>", self.on_drag_start)
        self.mega_canvas.tag_bind("draggable", "<B1-Motion>", self.on_drag_motion)

    def get_action_buttons(self):
        return [self.btn_run_mega]

    def choose_videos(self):
        paths = filedialog.askopenfilenames(
            filetypes=[("Video Files", "*.mp4 *.avi *.mov *.mkv")]
        )
        if paths:
            self.mega_vid_list = list(paths)
            self.lbl_mega_vid.config(
                text=f"Đã nạp {len(paths)} video", fg="green", font=("Arial", 9, "bold")
            )
            self._extract_preview_image(self.mega_vid_list[0])
            self.update_mega_preview()

    def choose_output_dir(self):
        path = filedialog.askdirectory()
        if path:
            self.mega_out_dir = path
            self.lbl_mega_out.config(text=path[:40] + "...", fg="black")

    def _extract_preview_image(self, vid_path):
        thumb_path = t_file("mega_preview_temp.jpg")
        try:
            if os.path.exists(thumb_path):
                os.chmod(thumb_path, 0o777)
                os.remove(thumb_path)
            subprocess.run(
                [FFMPEG_BIN, "-y", "-i", vid_path, "-ss", "00:00:01", "-vframes", "1", thumb_path],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            self.current_preview_img_path = thumb_path
        except Exception:
            self.current_preview_img_path = ""

    def on_drag_start(self, event):
        items = self.mega_canvas.find_withtag("current")
        if items:
            self.drag_data["item"] = items[0]
            self.drag_data["x"] = event.x
            self.drag_data["y"] = event.y

    def on_drag_motion(self, event):
        item = self.drag_data["item"]
        if item:
            dx = event.x - self.drag_data["x"]
            dy = event.y - self.drag_data["y"]
            coords = self.mega_canvas.coords(item)
            if len(coords) >= 2:
                new_x, new_y = coords[0] + dx, coords[1] + dy
                if 0 <= new_x <= 360 and 0 <= new_y <= 550:
                    self.mega_canvas.move(item, dx, dy)
                    self.drag_data["x"] = event.x
                    self.drag_data["y"] = event.y
                    tags = self.mega_canvas.gettags(item)
                    if "top_text" in tags:
                        self.pos_top = (new_x / 360, new_y / 550)
                    elif "bot_text" in tags:
                        self.pos_bot = (new_x / 360, new_y / 550)

    def update_mega_preview(self, event=None):
        self.mega_canvas.delete("all")
        ratio = self.cbb_m_ratio.get()
        pad_color_hex = {
            "Đen": "#000000",
            "Trắng": "#FFFFFF",
            "Vàng": "#FFFF00",
            "Đỏ": "#FF0000",
            "Xanh Dương": "#0000FF",
            "Xanh Lá": "#00FF00",
            "Xám": "#808080",
        }.get(self.cbb_m_padcolor.get(), "#000000")
        self.mega_canvas.configure(bg=pad_color_hex)
        cx, cy = 180, 275
        if "9:16" in ratio:
            vid_w, vid_h = 360, 360 * 9 / 16
        elif "1:1" in ratio:
            vid_w, vid_h = 360, 360
        else:
            vid_w, vid_h = 360, 550
        vx1, vy1 = cx - vid_w / 2, cy - vid_h / 2
        vx2, vy2 = cx + vid_w / 2, cy + vid_h / 2

        if self.current_preview_img_path and os.path.exists(self.current_preview_img_path):
            try:
                img = Image.open(self.current_preview_img_path)
                img_resized = ImageOps.fit(img, (int(vid_w), int(vid_h)), Image.LANCZOS)
                self.tk_thumb = ImageTk.PhotoImage(img_resized)
                self.mega_canvas.create_image(cx, cy, image=self.tk_thumb)
            except Exception:
                self.mega_canvas.create_rectangle(vx1, vy1, vx2, vy2, fill="#333", outline="#444")
        else:
            self.mega_canvas.create_rectangle(vx1, vy1, vx2, vy2, fill="#333", outline="#444")

        def draw_text(tag, text, norm_pos, color):
            if not text:
                return
            x = norm_pos[0] * 360
            y = norm_pos[1] * 550
            self.mega_canvas.create_text(
                x + 2, y + 2, text=text, fill="#222", font=("Arial", 16, "bold"), tags=("draggable", tag)
            )
            self.mega_canvas.create_text(
                x, y, text=text, fill=color, font=("Arial", 16, "bold"), tags=("draggable", tag)
            )

        draw_text("top_text", self.ent_m_top.get().strip(), self.pos_top, self.cbb_m_top_c.get())
        draw_text("bot_text", self.ent_m_bot.get().strip(), self.pos_bot, self.cbb_m_bot_c.get())

    def get_ffmpeg_drawtext(self, text, pos, color):
        if not text:
            return ""
        text = text.replace("'", "'\\''")
        x_eq = f"w*{pos[0]:.3f}-tw/2"
        y_eq = f"h*{pos[1]:.3f}-th/2"
        return (
            f"drawtext=font='Arial':text='{text}':fontcolor={color}:fontsize=h*0.08:"
            f"x={x_eq}:y={y_eq}:borderw=4:bordercolor=black"
        )

    def trigger_mega(self):
        if not self.mega_vid_list:
            return messagebox.showwarning("Cảnh báo", "Vui lòng chọn Video đầu vào!")
        if not self.mega_out_dir:
            return messagebox.showwarning("Cảnh báo", "Vui lòng chọn Thư mục Lưu!")
        self.app.start_thread(self.process_mega)

    def process_mega(self):
        v_choice = self.cbb_mega_voice.get()
        v_code = "vi-VN-HoaiMyNeural" if "Nữ" in v_choice else "vi-VN-NamMinhNeural"
        is_ai_on = self.var_ai_enable.get()
        is_edit_on = self.var_mega_edit.get()
        ai_mode = self.var_ai_mode.get()
        total_vids = len(self.mega_vid_list)
        success_count = 0
        self.app.start_indeterminate()

        for idx_vid, original_vid_path in enumerate(self.mega_vid_list):
            base_name = os.path.basename(original_vid_path)
            name_no_ext, ext = os.path.splitext(base_name)
            uid = generate_uid()
            final_output = os.path.join(self.mega_out_dir, f"{name_no_ext}_Mega_{uid}{ext}")
            self.app.update_status(f"[{idx_vid+1}/{total_vids}] Đang xử lý: {base_name}...", "blue")
            temp_files_to_clean = []
            current_working_vid = original_vid_path
            try:
                if is_ai_on:
                    import whisper
                    from deep_translator import GoogleTranslator

                    video_duration = get_audio_duration(current_working_vid)
                    master_vi_voice = ""
                    if ai_mode == "translate":
                        self.app.update_status("Đang dùng Whisper dịch...", "orange")
                        if self.app.whisper_model is None:
                            self.app.whisper_model = whisper.load_model("tiny")
                        result = _safe_whisper_transcribe(
                            current_working_vid, uid, self.app.whisper_model
                        )
                        segments = result.get("segments", [])
                        if segments:
                            concat_list_txt = t_file(f"m_concat_{uid}.txt")
                            current_time = 0.0
                            concat_content = ""
                            for idx, seg in enumerate(segments):
                                text_original = seg["text"].strip()
                                start_sec = seg["start"]
                                end_sec = seg["end"]
                                original_duration = end_sec - start_sec
                                if original_duration <= 0:
                                    continue
                                if start_sec > current_time:
                                    gap = start_sec - current_time
                                    if gap >= 0.05:
                                        silence_mp3 = t_file(f"msil_{uid}_{idx}.mp3")
                                        run_cmd(
                                            [
                                                FFMPEG_BIN,
                                                "-y",
                                                "-f",
                                                "lavfi",
                                                "-i",
                                                "anullsrc=r=44100:cl=stereo",
                                                "-t",
                                                f"{gap:.3f}",
                                                "-c:a",
                                                "libmp3lame",
                                                "-ar",
                                                "44100",
                                                "-ac",
                                                "2",
                                                "-b:a",
                                                "128k",
                                                "-threads",
                                                "0",
                                                silence_mp3,
                                            ]
                                        )
                                        concat_content += f"file '{safe_ff_path(silence_mp3)}'\n"
                                        temp_files_to_clean.append(silence_mp3)
                                        current_time = start_sec
                                try:
                                    text_vietnamese = GoogleTranslator(
                                        source="auto", target="vi"
                                    ).translate(text_original)
                                except Exception:
                                    text_vietnamese = ""
                                temp_raw = t_file(f"mraw_{uid}_{idx}.mp3")
                                temp_adj = t_file(f"madj_{uid}_{idx}.mp3")
                                temp_files_to_clean.extend([temp_raw, temp_adj])
                                text_vietnamese = _clean_text_for_tts(text_vietnamese)
                                if text_vietnamese.strip():
                                    _sync_edge_tts(text_vietnamese, v_code, "+0%", "+0Hz", temp_raw)
                                if os.path.exists(temp_raw) and os.path.getsize(temp_raw) > 500:
                                    tts_duration = get_audio_duration(temp_raw)
                                    if tts_duration > original_duration:
                                        speed_factor = min(tts_duration / original_duration, 1.8)
                                        filter_str = f"atempo={speed_factor},apad,atrim=0:{original_duration:.3f}"
                                    else:
                                        filter_str = f"apad,atrim=0:{original_duration:.3f}"
                                else:
                                    filter_str = f"apad,atrim=0:{original_duration:.3f}"
                                    temp_raw = t_file(f"dummy_{uid}_{idx}.mp3")
                                    run_cmd(
                                        [
                                            FFMPEG_BIN,
                                            "-y",
                                            "-f",
                                            "lavfi",
                                            "-i",
                                            "anullsrc=r=44100:cl=stereo",
                                            "-t",
                                            f"{max(original_duration,0.1):.3f}",
                                            "-c:a",
                                            "libmp3lame",
                                            "-ar",
                                            "44100",
                                            "-ac",
                                            "2",
                                            "-b:a",
                                            "128k",
                                            temp_raw,
                                        ]
                                    )
                                    temp_files_to_clean.append(temp_raw)
                                run_cmd(
                                    [
                                        FFMPEG_BIN,
                                        "-y",
                                        "-i",
                                        temp_raw,
                                        "-af",
                                        filter_str,
                                        "-c:a",
                                        "libmp3lame",
                                        "-ar",
                                        "44100",
                                        "-ac",
                                        "2",
                                        "-b:a",
                                        "128k",
                                        "-threads",
                                        "0",
                                        temp_adj,
                                    ]
                                )
                                concat_content += f"file '{safe_ff_path(temp_adj)}'\n"
                                current_time = end_sec
                            if video_duration > current_time:
                                gap = video_duration - current_time
                                if gap >= 0.05:
                                    silence_mp3 = t_file(f"msil_end_{uid}.mp3")
                                    run_cmd(
                                        [
                                            FFMPEG_BIN,
                                            "-y",
                                            "-f",
                                            "lavfi",
                                            "-i",
                                            "anullsrc=r=44100:cl=stereo",
                                            "-t",
                                            f"{gap:.3f}",
                                            "-c:a",
                                            "libmp3lame",
                                            "-ar",
                                            "44100",
                                            "-ac",
                                            "2",
                                            "-b:a",
                                            "128k",
                                            "-threads",
                                            "0",
                                            silence_mp3,
                                        ]
                                    )
                                    concat_content += f"file '{safe_ff_path(silence_mp3)}'\n"
                                    temp_files_to_clean.append(silence_mp3)
                            with open(concat_list_txt, "w", encoding="utf-8") as f:
                                f.write(concat_content)
                            temp_files_to_clean.append(concat_list_txt)
                            master_vi_voice = t_file(f"master_{uid}.mp3")
                            run_cmd(
                                [
                                    FFMPEG_BIN,
                                    "-y",
                                    "-f",
                                    "concat",
                                    "-safe",
                                    "0",
                                    "-i",
                                    concat_list_txt,
                                    "-c:a",
                                    "libmp3lame",
                                    "-ar",
                                    "44100",
                                    "-ac",
                                    "2",
                                    "-threads",
                                    "0",
                                    master_vi_voice,
                                ]
                            )
                            temp_files_to_clean.append(master_vi_voice)
                    elif ai_mode == "srt_text":
                        script = _clean_text_for_tts(self.txt_mega_script.get("1.0", tk.END).strip())
                        master_vi_voice = t_file(f"master_{uid}.mp3")
                        _sync_edge_tts(script, v_code, "+0%", "+0Hz", master_vi_voice)
                        temp_files_to_clean.append(master_vi_voice)

                    if master_vi_voice and os.path.exists(master_vi_voice):
                        dubbed_vid = t_file(f"dubbed_{uid}.mp4")
                        run_cmd(
                            [
                                FFMPEG_BIN,
                                "-y",
                                "-i",
                                current_working_vid,
                                "-i",
                                master_vi_voice,
                                "-filter_complex",
                                "[0:a]volume=0.1[a1];[1:a]volume=1.0[a2];[a1][a2]amix=inputs=2:duration=first[a]",
                                "-map",
                                "0:v:0",
                                "-map",
                                "[a]",
                                "-c:v",
                                "libx264",
                                "-preset",
                                "ultrafast",
                                "-threads",
                                "0",
                                "-c:a",
                                "aac",
                                "-shortest",
                                dubbed_vid,
                            ]
                        )
                        temp_files_to_clean.append(dubbed_vid)
                        current_working_vid = dubbed_vid

                if is_edit_on:
                    cmd_edit = [FFMPEG_BIN, "-y", "-i", current_working_vid]
                    vf_filters = []
                    if self.chk_m_mirror.get():
                        vf_filters.append("hflip")
                    if self.chk_m_zoom.get():
                        vf_filters.append("scale=1.05*iw:-1,crop=iw/1.05:ih/1.05")
                    if self.chk_m_color.get():
                        vf_filters.append("eq=brightness=0.03:saturation=1.05")
                    ratio_choice = self.cbb_m_ratio.get()
                    pad_color_ff = {
                        "Đen": "black",
                        "Trắng": "white",
                        "Vàng": "yellow",
                        "Đỏ": "red",
                        "Xanh Dương": "blue",
                        "Xanh Lá": "green",
                        "Xám": "gray",
                    }.get(self.cbb_m_padcolor.get(), "black")
                    if "9:16" in ratio_choice:
                        vf_filters.append(f"pad=w=iw:h=iw*16/9:x=0:y=(oh-ih)/2:color={pad_color_ff}")
                    elif "1:1" in ratio_choice:
                        vf_filters.append(f"pad=w=iw:h=iw:x=0:y=(oh-ih)/2:color={pad_color_ff}")
                    dt_top = self.get_ffmpeg_drawtext(
                        self.ent_m_top.get().strip(), self.pos_top, self.cbb_m_top_c.get()
                    )
                    if dt_top:
                        vf_filters.append(dt_top)
                    dt_bot = self.get_ffmpeg_drawtext(
                        self.ent_m_bot.get().strip(), self.pos_bot, self.cbb_m_bot_c.get()
                    )
                    if dt_bot:
                        vf_filters.append(dt_bot)
                    if vf_filters:
                        cmd_edit.extend(["-vf", ",".join(vf_filters)])
                    cmd_edit.extend(
                        ["-c:v", "libx264", "-preset", "ultrafast", "-threads", "0", "-c:a", "aac", final_output]
                    )
                    run_cmd(cmd_edit)
                else:
                    shutil.copy(current_working_vid, final_output)

                success_count += 1
                safe_cleanup(temp_files_to_clean)
            except Exception:
                safe_cleanup(temp_files_to_clean)
                continue
            self.app.update_progress(((idx_vid + 1) / total_vids) * 100)

        self.app.stop_indeterminate()
        self.app.update_status(f"Hoàn thành {success_count}/{total_vids} video!", "#4CAF50")
        self.app.root.after(
            0,
            lambda: messagebox.showinfo(
                "Thành Công", f"Đã xuất xong hàng chờ!\nThành công: {success_count}/{total_vids} video."
            ),
        )
        self.app.root.after(0, lambda: os.startfile(self.mega_out_dir))
