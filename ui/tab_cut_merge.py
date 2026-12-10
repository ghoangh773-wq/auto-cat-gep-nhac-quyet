import copy
import os
import random
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import customtkinter as ctk

from core.ffmpeg_utils import (
    format_duration_mmss,
    generate_uid,
    get_media_info,
    scan_audio_in_folder,
    scan_videos_in_folder,
)
from core.flow_presets import (
    get_all_flow_preset_names,
    get_flow_preset_data,
    save_user_flow_preset,
)
from core.overlay_sub_utils import TEXT_COLOR_MAP, generate_vietsub_srt
from core.smart_classifier import classify_video_clip
from core.video_processor import SILENCE_PRESETS, TRANSITION_PRESETS, execute_render_job

FLOW_MODE_LABEL_TO_KEY = {
    "🗣️ Người nói → Sản phẩm": "speaker_first",
    "🎥 Sản phẩm → Người nói": "product_first",
    "✨ Xen kẽ (L-Cut)": "interleave",
}
FLOW_MODE_KEY_TO_LABEL = {v: k for k, v in FLOW_MODE_LABEL_TO_KEY.items()}
from ui.preview_and_dialogs import InteractivePreviewPanel, open_srt_editor_dialog

ROLE_KEY_TO_LABEL = {
    "auto": "Tự động",
    "hook": "🔥 Hook",
    "aroll": "🎙️ Nói chính",
    "broll": "🎥 Cận cảnh",
    "cta": "🎯 Kết CTA",
}
ROLE_LABEL_TO_KEY = {v: k for k, v in ROLE_KEY_TO_LABEL.items()}

SPEED_SEG_TO_VAL = {"1.0x": 1.0, "1.2x": 1.2, "1.5x": 1.5, "2.0x": 2.0}
SPEED_VAL_TO_SEG = {1.0: "1.0x", 1.2: "1.2x", 1.5: "1.5x", 2.0: "2.0x"}

DENOISE_SEG_TO_KEY = {"Nhẹ": "light", "Vừa": "medium", "Mạnh": "strong"}
DENOISE_KEY_TO_SEG = {v: k for k, v in DENOISE_SEG_TO_KEY.items()}

VSUB_SEG_TO_MODE = {
    "AI Dịch Việt": "auto_translate",
    "AI Tiếng Việt": "vi_native",
    "File .SRT": "srt",
}
VSUB_MODEL_LABEL_TO_KEY = {
    "Nhanh (base)": "base",
    "Chuẩn (small)": "small",
    "Siêu chuẩn (medium)": "medium",
}
VSUB_MODEL_KEY_TO_LABEL = {v: k for k, v in VSUB_MODEL_LABEL_TO_KEY.items()}
VSUB_MODE_TO_SEG = {v: k for k, v in VSUB_SEG_TO_MODE.items()}


def apply_dark_treeview_style():
    style = ttk.Style()
    try:
        style.theme_use("clam")
    except Exception:
        pass

    style.configure(
        "CapCut.Treeview",
        background="#13151C",
        fieldbackground="#13151C",
        foreground="#E5E7EB",
        rowheight=28,
        borderwidth=0,
        relief="flat",
        font=("Segoe UI", 9),
    )
    style.map(
        "CapCut.Treeview",
        background=[("selected", "#0284C7")],
        foreground=[("selected", "#FFFFFF")],
    )
    style.configure(
        "CapCut.Treeview.Heading",
        background="#1E222D",
        foreground="#9CA3AF",
        borderwidth=0,
        relief="flat",
        font=("Segoe UI", 9, "bold"),
    )
    style.map(
        "CapCut.Treeview.Heading",
        background=[("active", "#262B38")],
    )


class CutMergeTab:
    def __init__(self, parent, app):
        self.parent = parent
        self.app = app
        apply_dark_treeview_style()

        self.media_cache = {}
        self.video_items = []
        self.text_items = []
        self.custom_srt_text = ""

        self.output_dir = ""
        self.music_folder = ""
        self.single_music_file = ""
        self._bgm_shuffle_pool = []
        self._last_bgm_picked = ""

        self._drag_row_idx = None

        # Bộ đếm & Hàng chờ Chiến dịch (Campaign Queue)
        self.campaign_counter = 1
        self.render_queue = []  # list of campaign dicts: id, title, job_type, clips, total_dur_str, config, status, error_msg
        self.active_queue_edit_idx = -1
        self.stop_queue_requested = False
        self._loading_snapshot = False
        self._suppress_queue_select = False
        self._current_ai_event = None
        self._current_ai_items = None

        self._build_ui()

    # ==========================================================================
    # BỐ CỤC 3 CỘT CAPCUT DARK STUDIO
    # ==========================================================================
    def _build_ui(self):
        self.parent.grid_columnconfigure(0, weight=5, minsize=340)
        self.parent.grid_columnconfigure(1, weight=4, minsize=310)
        self.parent.grid_columnconfigure(2, weight=5, minsize=350)
        self.parent.grid_rowconfigure(0, weight=1)

        col_left = ctk.CTkFrame(self.parent, fg_color="transparent")
        col_center = ctk.CTkFrame(self.parent, fg_color="transparent")
        col_right = ctk.CTkScrollableFrame(
            self.parent,
            fg_color="#181A20",
            corner_radius=14,
            scrollbar_button_color="#2A2E3B",
            scrollbar_button_hover_color="#3B4154",
        )

        col_left.grid(row=0, column=0, sticky="nsew", padx=(4, 3), pady=4)
        col_center.grid(row=0, column=1, sticky="nsew", padx=3, pady=4)
        col_right.grid(row=0, column=2, sticky="nsew", padx=(3, 4), pady=4)

        self._build_left_column(col_left)
        self._build_center_column(col_center)
        self._build_right_inspector(col_right)

    # --------------------------------------------------------------------------
    # CỘT TRÁI: BƯỚC 1 (SOẠN CHIẾN DỊCH) -> BƯỚC 2 (HÀNG CHỜ CHIẾN DỊCH KHOA HỌC)
    # --------------------------------------------------------------------------
    def _build_left_column(self, parent):
        # ======================================================================
        # KHUNG 1: SOẠN CHIẾN DỊCH HIỆN TẠI (TẢI VIDEO -> ĐƯA VÀO HÀNG CHỜ)
        # ======================================================================
        card_camp = ctk.CTkFrame(parent, fg_color="#181A20", corner_radius=14)
        card_camp.pack(fill="both", expand=True, pady=(0, 6))

        hdr1 = ctk.CTkFrame(card_camp, fg_color="transparent")
        hdr1.pack(fill="x", padx=12, pady=(10, 4))
        ctk.CTkLabel(
            hdr1,
            text="🎬 1. Thiết Lập Chiến Dịch",
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            text_color="#F3F4F6",
        ).pack(side="left")
        self.lbl_count = ctk.CTkLabel(
            hdr1,
            text="0 video • 00:00",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            text_color="#00B4D8",
        )
        self.lbl_count.pack(side="right")

        # Tên chiến dịch + nút tải video / folder vào chiến dịch này
        name_bar = ctk.CTkFrame(card_camp, fg_color="transparent")
        name_bar.pack(fill="x", padx=12, pady=(0, 5))
        ctk.CTkLabel(
            name_bar,
            text="Tên:",
            font=ctk.CTkFont(size=11),
            text_color="#9CA3AF",
        ).pack(side="left", padx=(0, 6))
        self.ent_campaign_name = ctk.CTkEntry(
            name_bar,
            height=28,
            fg_color="#111319",
            border_color="#2A2F3D",
            font=ctk.CTkFont(size=12),
        )
        self.ent_campaign_name.insert(0, f"Chiến dịch #{self.campaign_counter:02d}")
        self.ent_campaign_name.pack(side="left", fill="x", expand=True, padx=(0, 6))

        self.seg_camp_mode = ctk.CTkSegmentedButton(
            name_bar,
            values=["Ghép chung", "Xuất rời"],
            fg_color="#111319",
            selected_color="#2563EB",
            unselected_color="#111319",
            height=28,
            font=ctk.CTkFont(size=11),
        )
        self.seg_camp_mode.pack(side="right")
        self.seg_camp_mode.set("Ghép chung")

        bar_m = ctk.CTkFrame(card_camp, fg_color="transparent")
        bar_m.pack(fill="x", padx=12, pady=(0, 6))
        ctk.CTkButton(
            bar_m,
            text="📄 + Tải Video",
            width=102,
            height=28,
            corner_radius=8,
            fg_color="#252936",
            hover_color="#32384A",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self.add_video_files,
        ).pack(side="left", padx=(0, 5))
        ctk.CTkButton(
            bar_m,
            text="📁 + Tải Folder",
            width=104,
            height=28,
            corner_radius=8,
            fg_color="#252936",
            hover_color="#32384A",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self.add_video_folder,
        ).pack(side="left", padx=(0, 5))
        ctk.CTkButton(
            bar_m,
            text="Xóa chọn",
            width=74,
            height=28,
            corner_radius=8,
            fg_color="#1F222C",
            hover_color="#3B2328",
            text_color="#9CA3AF",
            command=self.remove_selected,
        ).pack(side="left", padx=(0, 5))
        ctk.CTkButton(
            bar_m,
            text="Làm trống",
            width=76,
            height=28,
            corner_radius=8,
            fg_color="#1F222C",
            hover_color="#3B2328",
            text_color="#9CA3AF",
            command=self.clear_all,
        ).pack(side="left")

        tree_wrap = ctk.CTkFrame(card_camp, fg_color="#13151C", corner_radius=8)
        tree_wrap.pack(fill="both", expand=True, padx=12, pady=(0, 6))

        cols = ("stt", "name", "dur", "role", "audio")
        self.tree_videos = ttk.Treeview(
            tree_wrap,
            columns=cols,
            show="headings",
            selectmode="extended",
            height=4,
            style="CapCut.Treeview",
        )
        self.tree_videos.heading("stt", text="#")
        self.tree_videos.heading("name", text="Video (Kéo-thả đổi thứ tự)")
        self.tree_videos.heading("dur", text="Dài")
        self.tree_videos.heading("role", text="Vai trò Flow")
        self.tree_videos.heading("audio", text="Tiếng")

        self.tree_videos.column("stt", width=30, anchor="center", stretch=False)
        self.tree_videos.column("name", width=165, anchor="w")
        self.tree_videos.column("dur", width=54, anchor="center", stretch=False)
        self.tree_videos.column("role", width=86, anchor="center", stretch=False)
        self.tree_videos.column("audio", width=66, anchor="center", stretch=False)
        self.tree_videos.pack(side="left", fill="both", expand=True, padx=2, pady=2)

        self.tree_videos.bind("<ButtonPress-1>", self._on_video_tree_press)
        self.tree_videos.bind("<B1-Motion>", self._on_video_tree_drag)
        self.tree_videos.bind("<ButtonRelease-1>", self._on_video_tree_release)
        self.tree_videos.bind("<Double-1>", self._on_video_tree_double_click)

        # Thanh gán nhanh Vai trò Flow + nút AI Tự Phân Loại + chọn Kiểu Dàn Dựng
        role_bar = ctk.CTkFrame(card_camp, fg_color="transparent")
        role_bar.pack(fill="x", padx=12, pady=(0, 4))
        self.opt_clip_role = ctk.CTkOptionMenu(
            role_bar,
            values=list(ROLE_KEY_TO_LABEL.values()),
            width=110,
            height=24,
            fg_color="#252936",
            button_color="#32384A",
            font=ctk.CTkFont(size=11),
            command=self._assign_role_to_selected_clips,
        )
        self.opt_clip_role.set("Tự động")
        self.opt_clip_role.pack(side="left", padx=(0, 5))

        self.btn_ai_classify = ctk.CTkButton(
            role_bar,
            text="🤖 AI Phân Loại",
            width=106,
            height=24,
            corner_radius=6,
            fg_color="#7C3AED",
            hover_color="#6D28D9",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self.trigger_ai_classify_clips,
        )
        self.btn_ai_classify.pack(side="left", padx=(0, 5))

        self.opt_flow_mode = ctk.CTkOptionMenu(
            role_bar,
            values=list(FLOW_MODE_LABEL_TO_KEY.keys()),
            width=155,
            height=24,
            fg_color="#1E293B",
            button_color="#334155",
            font=ctk.CTkFont(size=11),
            command=self._on_flow_mode_changed,
        )
        self.opt_flow_mode.set("🗣️ Người nói → Sản phẩm")
        self.opt_flow_mode.pack(side="left", fill="x", expand=True, padx=(0, 5))

        self.var_smart_flow = tk.BooleanVar(value=True)
        ctk.CTkSwitch(
            role_bar,
            text="Flow",
            variable=self.var_smart_flow,
            progress_color="#10B981",
            width=62,
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._auto_sync_custom_queue_item,
        ).pack(side="right")

        # Nút chính: THÊM CHIẾN DỊCH VÀO HÀNG CHỜ (Luôn mở kể cả khi hàng chờ đang chạy!)
        foot_m = ctk.CTkFrame(card_camp, fg_color="transparent")
        foot_m.pack(fill="x", padx=12, pady=(0, 10))
        self.btn_add_campaign = ctk.CTkButton(
            foot_m,
            text="➕ THÊM CHIẾN DỊCH NÀY VÀO HÀNG CHỜ",
            height=34,
            corner_radius=9,
            fg_color="#10B981",
            hover_color="#059669",
            text_color="#07130E",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self.add_campaign_to_queue,
        )
        self.btn_add_campaign.pack(side="left", fill="x", expand=True, padx=(0, 6))

        self.btn_merge = ctk.CTkButton(
            foot_m,
            text="⚡ Xuất lẻ ngay",
            width=106,
            height=34,
            corner_radius=9,
            fg_color="#252936",
            hover_color="#32384A",
            font=ctk.CTkFont(size=11),
            command=self.trigger_direct_merge,
        )
        self.btn_merge.pack(side="right")

        # ======================================================================
        # KHUNG 2: HÀNG CHỜ CHIẾN DỊCH & THANH THỐNG KÊ CHI TIẾT
        # ======================================================================
        card_queue = ctk.CTkFrame(parent, fg_color="#181A20", corner_radius=14)
        card_queue.pack(fill="both", expand=True, pady=(0, 0))

        hdr2 = ctk.CTkFrame(card_queue, fg_color="transparent")
        hdr2.pack(fill="x", padx=12, pady=(10, 4))
        ctk.CTkLabel(
            hdr2,
            text="🚀 2. Hàng Chờ Các Chiến Dịch",
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            text_color="#F3F4F6",
        ).pack(side="left")

        self.var_queue_shared = tk.BooleanVar(value=False)
        self.sw_queue_shared = ctk.CTkSwitch(
            hdr2,
            text="Đè chung 1 cài đặt",
            variable=self.var_queue_shared,
            command=self._on_toggle_queue_mode,
            progress_color="#00B4D8",
            font=ctk.CTkFont(size=11),
        )
        self.sw_queue_shared.pack(side="right")

        # THANH CHI TIẾT HÀNG CHỜ (Hiển thị rõ bao nhiêu chiến dịch đang chờ chạy / đang chạy / đã xong)
        stats_box = ctk.CTkFrame(card_queue, fg_color="#111319", corner_radius=9)
        stats_box.pack(fill="x", padx=12, pady=(2, 6))

        s_row = ctk.CTkFrame(stats_box, fg_color="transparent")
        s_row.pack(fill="x", padx=10, pady=(6, 4))

        self.lbl_q_total = ctk.CTkLabel(
            s_row,
            text="📋 Tổng: 0",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color="#E5E7EB",
        )
        self.lbl_q_total.pack(side="left", padx=(0, 10))

        self.lbl_q_waiting = ctk.CTkLabel(
            s_row,
            text="⏳ Đang chờ chạy: 0",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color="#FBBF24",
        )
        self.lbl_q_waiting.pack(side="left", padx=(0, 10))

        self.lbl_q_running = ctk.CTkLabel(
            s_row,
            text="⚙️ Đang chạy: 0",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color="#38BDF8",
        )
        self.lbl_q_running.pack(side="left", padx=(0, 10))

        self.lbl_q_done = ctk.CTkLabel(
            s_row,
            text="✅ Xong: 0",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color="#10B981",
        )
        self.lbl_q_done.pack(side="left")

        ctk.CTkButton(
            s_row,
            text="✕ Xóa",
            width=52,
            height=22,
            corner_radius=6,
            fg_color="#1F222C",
            hover_color="#3B2328",
            text_color="#9CA3AF",
            font=ctk.CTkFont(size=10),
            command=self.remove_or_clear_queue,
        ).pack(side="right")

        self.queue_overall_bar = ctk.CTkProgressBar(
            stats_box,
            height=6,
            corner_radius=3,
            fg_color="#232734",
            progress_color="#10B981",
        )
        self.queue_overall_bar.set(0)
        self.queue_overall_bar.pack(fill="x", padx=10, pady=(0, 5))

        # Thanh thông tin & % tiến độ trực tiếp của Chiến dịch đang chạy
        camp_pct_row = ctk.CTkFrame(stats_box, fg_color="transparent")
        camp_pct_row.pack(fill="x", padx=10, pady=(0, 3))
        self.lbl_active_camp_pct = ctk.CTkLabel(
            camp_pct_row,
            text="Chưa có chiến dịch nào đang chạy",
            font=ctk.CTkFont(size=11),
            text_color="#9CA3AF",
            anchor="w",
        )
        self.lbl_active_camp_pct.pack(side="left", fill="x", expand=True)
        self.lbl_active_camp_num = ctk.CTkLabel(
            camp_pct_row,
            text="0%",
            font=ctk.CTkFont(family="Consolas", size=11, weight="bold"),
            text_color="#38BDF8",
        )
        self.lbl_active_camp_num.pack(side="right")

        self.camp_progress_bar = ctk.CTkProgressBar(
            stats_box,
            height=6,
            corner_radius=3,
            fg_color="#232734",
            progress_color="#00B4D8",
        )
        self.camp_progress_bar.set(0)
        self.camp_progress_bar.pack(fill="x", padx=10, pady=(0, 7))

        # Nút Hành động & Nơi lưu đặt side="bottom" để KHÔNG BAO GIỜ bị khuất trên màn hình Laptop nhỏ
        run_row = ctk.CTkFrame(card_queue, fg_color="transparent")
        run_row.pack(side="bottom", fill="x", padx=12, pady=(0, 8))
        self.btn_start_queue = ctk.CTkButton(
            run_row,
            text="▶ CHẠY HÀNG CHỜ CHIẾN DỊCH",
            height=34,
            corner_radius=10,
            fg_color="#00B4D8",
            hover_color="#0096C7",
            text_color="#0B0C10",
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self.trigger_render_queue,
        )
        self.btn_start_queue.pack(side="left", fill="x", expand=True, padx=(0, 6))

        self.btn_stop_queue = ctk.CTkButton(
            run_row,
            text="⏹ Dừng",
            width=70,
            height=34,
            corner_radius=10,
            fg_color="#2A2024",
            hover_color="#EF4444",
            text_color="#F87171",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self.request_stop_queue,
        )
        self.btn_stop_queue.pack(side="right")

        out_row = ctk.CTkFrame(card_queue, fg_color="transparent")
        out_row.pack(side="bottom", fill="x", padx=12, pady=(0, 5))
        ctk.CTkButton(
            out_row,
            text="📂 Nơi lưu",
            width=86,
            height=26,
            corner_radius=8,
            fg_color="#252936",
            hover_color="#32384A",
            command=self.choose_output_dir,
        ).pack(side="left", padx=(0, 8))
        self.lbl_out = ctk.CTkLabel(
            out_row,
            text="Chưa chọn thư mục xuất...",
            font=ctk.CTkFont(size=11),
            text_color="#9CA3AF",
            anchor="w",
        )
        self.lbl_out.pack(side="left", fill="x", expand=True)

        # Bảng danh sách Chiến dịch trong Hàng chờ
        q_wrap = ctk.CTkFrame(card_queue, fg_color="#13151C", corner_radius=8)
        q_wrap.pack(fill="both", expand=True, padx=12, pady=(0, 5))

        q_cols = ("stt", "title", "detail", "status")
        self.tree_queue = ttk.Treeview(
            q_wrap,
            columns=q_cols,
            show="headings",
            selectmode="browse",
            height=4,
            style="CapCut.Treeview",
        )
        self.tree_queue.heading("stt", text="#")
        self.tree_queue.heading("title", text="Tên Chiến Dịch")
        self.tree_queue.heading("detail", text="Số Video")
        self.tree_queue.heading("status", text="Trạng thái")

        self.tree_queue.column("stt", width=32, anchor="center", stretch=False)
        self.tree_queue.column("title", width=165, anchor="w")
        self.tree_queue.column("detail", width=102, anchor="center", stretch=False)
        self.tree_queue.column("status", width=95, anchor="center", stretch=False)
        self.tree_queue.pack(side="left", fill="both", expand=True, padx=2, pady=2)
        self.tree_queue.bind("<<TreeviewSelect>>", self._on_queue_select)

    # --------------------------------------------------------------------------
    # CỘT GIỮA: CAPCUT LIVE VIDEO PLAYER + NÚT CĂN KHÍT KHUNG 100%
    # --------------------------------------------------------------------------
    def _build_center_column(self, parent):
        self.preview_panel = InteractivePreviewPanel(
            parent,
            on_layout_changed_cb=self._auto_sync_custom_queue_item,
            on_text_selected_cb=self._on_preview_selected_text,
            on_aspect_changed_cb=lambda _p: self._auto_sync_custom_queue_item(),
            on_clip_ended_cb=self._on_preview_clip_ended,
        )

    def _on_preview_clip_ended(self, finished_path):
        for idx, it in enumerate(self.video_items):
            if it["path"] == finished_path and idx + 1 < len(self.video_items):
                nxt = self.video_items[idx + 1]
                self.tree_videos.selection_set(str(idx + 1))
                self.preview_panel.load_video_frame(
                    nxt["path"], nxt["duration"], is_muted=nxt["muted"], auto_play=True
                )
                return True
        return False

    # --------------------------------------------------------------------------
    # CỘT PHẢI: INSPECTOR 4 THẺ TỐI GIẢN, HIỆN ĐẠI
    # --------------------------------------------------------------------------
    def _make_section_card(self, parent, title):
        card = ctk.CTkFrame(parent, fg_color="#21242D", corner_radius=12)
        card.pack(fill="x", padx=4, pady=5)
        ctk.CTkLabel(
            card,
            text=title,
            font=ctk.CTkFont(family="Segoe UI", size=13, weight="bold"),
            text_color="#F3F4F6",
        ).pack(anchor="w", padx=12, pady=(10, 6))
        return card

    def _build_right_inspector(self, parent):
        # THẺ 0: FLOW MẪU (1-CLICK EDIT THEO FLOW)
        c_flow = self._make_section_card(parent, "✨ Flow Edit Mẫu (1-Click Setup)")
        fl_row = ctk.CTkFrame(c_flow, fg_color="transparent")
        fl_row.pack(fill="x", padx=12, pady=(0, 10))

        self.opt_flow_preset = ctk.CTkOptionMenu(
            fl_row,
            values=get_all_flow_preset_names(),
            height=28,
            fg_color="#13151C",
            button_color="#2A2F3D",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._on_select_flow_preset,
        )
        self.opt_flow_preset.set("Mặc định (Tùy chỉnh)")
        self.opt_flow_preset.pack(side="left", fill="x", expand=True, padx=(0, 6))

        ctk.CTkButton(
            fl_row,
            text="💾 Lưu Flow",
            width=88,
            height=28,
            corner_radius=8,
            fg_color="#2563EB",
            hover_color="#1D4ED8",
            font=ctk.CTkFont(size=11, weight="bold"),
            command=self._save_current_as_flow_preset,
        ).pack(side="right")

        # THẺ 1: TẮT TIẾNG TỪNG VIDEO
        c_mute = self._make_section_card(parent, "🔇 Tắt Tiếng Từng Video Trong Chiến Dịch")

        m_bar = ctk.CTkFrame(c_mute, fg_color="transparent")
        m_bar.pack(fill="x", padx=12, pady=(0, 6))
        ctk.CTkButton(
            m_bar,
            text="Tắt tiếng tất cả",
            height=26,
            corner_radius=6,
            fg_color="#312329",
            hover_color="#4C2630",
            text_color="#FCA5A5",
            font=ctk.CTkFont(size=11),
            command=lambda: self.set_all_mute(True),
        ).pack(side="left", fill="x", expand=True, padx=(0, 4))
        ctk.CTkButton(
            m_bar,
            text="Bật tiếng tất cả",
            height=26,
            corner_radius=6,
            fg_color="#1D2F2A",
            hover_color="#1E463A",
            text_color="#6EE7B7",
            font=ctk.CTkFont(size=11),
            command=lambda: self.set_all_mute(False),
        ).pack(side="left", fill="x", expand=True, padx=(4, 0))

        m_wrap = ctk.CTkFrame(c_mute, fg_color="#13151C", corner_radius=8)
        m_wrap.pack(fill="x", padx=12, pady=(0, 10))
        self.tree_mute = ttk.Treeview(
            m_wrap,
            columns=("state", "vname"),
            show="headings",
            selectmode="browse",
            height=4,
            style="CapCut.Treeview",
        )
        self.tree_mute.heading("state", text="Trạng thái")
        self.tree_mute.heading("vname", text="Click vào video để Bật / Tắt tiếng")
        self.tree_mute.column("state", width=118, anchor="w", stretch=False)
        self.tree_mute.column("vname", width=250, anchor="w")
        self.tree_mute.pack(fill="x", padx=2, pady=2)
        self.tree_mute.bind("<ButtonRelease-1>", self._on_mute_tree_click)

        # THẺ 2: CHÈN CHỮ (TEXT OVERLAY)
        c_txt = self._make_section_card(parent, "✍️ Chèn Chữ Vào Bố Cục")

        self.txt_overlay_input = ctk.CTkTextbox(
            c_txt,
            height=52,
            fg_color="#13151C",
            text_color="#F3F4F6",
            corner_radius=8,
            border_width=1,
            border_color="#2E3342",
            font=ctk.CTkFont(family="Segoe UI", size=12),
        )
        self.txt_overlay_input.pack(fill="x", padx=12, pady=(0, 6))
        self.txt_overlay_input.bind("<KeyRelease>", self._on_live_edit_selected_text)

        t_row1 = ctk.CTkFrame(c_txt, fg_color="transparent")
        t_row1.pack(fill="x", padx=12, pady=(0, 6))
        self.opt_txt_color = ctk.CTkOptionMenu(
            t_row1,
            values=list(TEXT_COLOR_MAP.keys()),
            width=105,
            height=28,
            fg_color="#13151C",
            button_color="#2A2F3D",
            command=lambda _v: self._on_live_edit_selected_text(),
        )
        self.opt_txt_color.set("Vàng")
        self.opt_txt_color.pack(side="left", padx=(0, 8))

        self.slider_txt_size = ctk.CTkSlider(
            t_row1,
            from_=2.0,
            to=12.0,
            number_of_steps=40,
            progress_color="#00B4D8",
            height=16,
            command=lambda _v: self._on_live_edit_selected_text(),
        )
        self.slider_txt_size.set(4.5)
        self.slider_txt_size.pack(side="left", fill="x", expand=True, padx=4)

        self.var_txt_box = tk.BooleanVar(value=True)
        ctk.CTkSwitch(
            t_row1,
            text="Hộp nền",
            variable=self.var_txt_box,
            progress_color="#00B4D8",
            width=70,
            font=ctk.CTkFont(size=11),
            command=self._on_live_edit_selected_text,
        ).pack(side="right", padx=(6, 0))

        t_row2 = ctk.CTkFrame(c_txt, fg_color="transparent")
        t_row2.pack(fill="x", padx=12, pady=(0, 6))
        ctk.CTkButton(
            t_row2,
            text="+ Thêm Chữ Mới",
            height=28,
            corner_radius=8,
            fg_color="#00B4D8",
            hover_color="#0096C7",
            text_color="#0B0C10",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self.add_text_overlay,
        ).pack(side="left", fill="x", expand=True, padx=(0, 5))
        ctk.CTkButton(
            t_row2,
            text="Xóa chữ",
            width=80,
            height=28,
            corner_radius=8,
            fg_color="#2A2E3B",
            hover_color="#3B2328",
            command=self.delete_selected_text,
        ).pack(side="right")

        self.listbox_texts = tk.Listbox(
            c_txt,
            height=3,
            bg="#13151C",
            fg="#E5E7EB",
            selectbackground="#0284C7",
            selectforeground="#FFFFFF",
            highlightthickness=0,
            bd=0,
            font=("Segoe UI", 9),
        )
        self.listbox_texts.pack(fill="x", padx=12, pady=(0, 10))
        self.listbox_texts.bind("<<ListboxSelect>>", self._on_listbox_text_select)

        # THẺ 3: PHỤ ĐỀ VIỆT SUB
        c_sub = self._make_section_card(parent, "💬 Phụ Đề Việt Sub")

        s_top = ctk.CTkFrame(c_sub, fg_color="transparent")
        s_top.pack(fill="x", padx=12, pady=(0, 6))
        self.var_vsub_enable = tk.BooleanVar(value=False)
        ctk.CTkSwitch(
            s_top,
            text="Bật gắn Việt Sub vào video",
            variable=self.var_vsub_enable,
            progress_color="#00B4D8",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._sync_vsub_preview,
        ).pack(side="left")

        ctk.CTkButton(
            s_top,
            text="✏️ Nạp / Sửa SRT",
            width=118,
            height=26,
            corner_radius=6,
            fg_color="#2A2F3D",
            hover_color="#373E50",
            font=ctk.CTkFont(size=11),
            command=self.open_srt_editor,
        ).pack(side="right")

        self.seg_vsub_mode = ctk.CTkSegmentedButton(
            c_sub,
            values=list(VSUB_SEG_TO_MODE.keys()),
            command=lambda _v: self._auto_sync_custom_queue_item(),
            fg_color="#13151C",
            selected_color="#2563EB",
            unselected_color="#13151C",
            height=28,
            font=ctk.CTkFont(size=11),
        )
        self.seg_vsub_mode.pack(fill="x", padx=12, pady=(0, 6))
        self.seg_vsub_mode.set("AI Tiếng Việt")

        s_ai_row = ctk.CTkFrame(c_sub, fg_color="transparent")
        s_ai_row.pack(fill="x", padx=12, pady=(0, 6))
        ctk.CTkLabel(
            s_ai_row, text="Độ chuẩn AI:", font=ctk.CTkFont(size=11), text_color="#9CA3AF"
        ).pack(side="left", padx=(0, 6))
        self.opt_whisper_model = ctk.CTkOptionMenu(
            s_ai_row,
            values=list(VSUB_MODEL_LABEL_TO_KEY.keys()),
            height=26,
            fg_color="#13151C",
            button_color="#2A2F3D",
            font=ctk.CTkFont(size=11),
            command=lambda _v: self._auto_sync_custom_queue_item(),
        )
        self.opt_whisper_model.set("Chuẩn (small)")
        self.opt_whisper_model.pack(side="left", fill="x", expand=True)

        s_style = ctk.CTkFrame(c_sub, fg_color="transparent")
        s_style.pack(fill="x", padx=12, pady=(0, 10))
        self.opt_sub_color = ctk.CTkOptionMenu(
            s_style,
            values=list(TEXT_COLOR_MAP.keys()),
            width=105,
            height=28,
            fg_color="#13151C",
            button_color="#2A2F3D",
            command=lambda _v: self._sync_vsub_preview(),
        )
        self.opt_sub_color.set("Vàng")
        self.opt_sub_color.pack(side="left", padx=(0, 8))

        self.slider_sub_size = ctk.CTkSlider(
            s_style,
            from_=2.2,
            to=8.0,
            number_of_steps=29,
            progress_color="#00B4D8",
            height=16,
            command=lambda _v: self._sync_vsub_preview(),
        )
        self.slider_sub_size.set(3.2)
        self.slider_sub_size.pack(side="left", fill="x", expand=True, padx=4)

        self.var_sub_box = tk.BooleanVar(value=False)
        ctk.CTkSwitch(
            s_style,
            text="Nền",
            variable=self.var_sub_box,
            progress_color="#00B4D8",
            width=60,
            font=ctk.CTkFont(size=11),
            command=self._sync_vsub_preview,
        ).pack(side="right", padx=(6, 0))

        # THẺ 3B: TỐC ĐỘ VIDEO & HIỆU ỨNG CHUYỂN CẢNH
        c_fx = self._make_section_card(parent, "⚡ Tốc Độ Video & Hiệu Ứng Chuyển Cảnh")

        sp_row = ctk.CTkFrame(c_fx, fg_color="transparent")
        sp_row.pack(fill="x", padx=12, pady=(0, 8))
        ctk.CTkLabel(
            sp_row, text="Tốc độ:", width=62, anchor="w", font=ctk.CTkFont(size=12, weight="bold")
        ).pack(side="left")
        self.seg_speed = ctk.CTkSegmentedButton(
            sp_row,
            values=list(SPEED_SEG_TO_VAL.keys()),
            command=self._on_speed_changed,
            fg_color="#13151C",
            selected_color="#00B4D8",
            selected_hover_color="#0096C7",
            unselected_color="#13151C",
            text_color="#F3F4F6",
            height=28,
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        self.seg_speed.pack(side="left", fill="x", expand=True)
        self.seg_speed.set("1.0x")

        tr_row = ctk.CTkFrame(c_fx, fg_color="transparent")
        tr_row.pack(fill="x", padx=12, pady=(0, 10))
        ctk.CTkLabel(
            tr_row, text="Chuyển cảnh:", width=88, anchor="w", font=ctk.CTkFont(size=12, weight="bold")
        ).pack(side="left")
        self.opt_transition = ctk.CTkOptionMenu(
            tr_row,
            values=list(TRANSITION_PRESETS.keys()),
            height=28,
            fg_color="#13151C",
            button_color="#2A2F3D",
            command=lambda _v: self._auto_sync_custom_queue_item(),
        )
        self.opt_transition.set("Không (Nối thẳng)")
        self.opt_transition.pack(side="left", fill="x", expand=True)

        # THẺ 4: LỌC KHOẢNG LẶNG, KHỬ ỒN & NHẠC NỀN
        c_aud = self._make_section_card(parent, "🎵 Xử Lý Âm Thanh & Nhạc Nền")

        sil_top = ctk.CTkFrame(c_aud, fg_color="transparent")
        sil_top.pack(fill="x", padx=12, pady=(0, 6))
        self.var_cut_silence = tk.BooleanVar(value=False)
        ctk.CTkSwitch(
            sil_top,
            text="Cắt khoảng lặng",
            variable=self.var_cut_silence,
            progress_color="#00B4D8",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._auto_sync_custom_queue_item,
        ).pack(side="left")

        self.seg_silence_level = ctk.CTkSegmentedButton(
            sil_top,
            values=["Vừa", "Sát", "Cực sát"],
            command=lambda _v: self._auto_sync_custom_queue_item(),
            fg_color="#13151C",
            selected_color="#00B4D8",
            selected_hover_color="#0096C7",
            unselected_color="#13151C",
            text_color="#F3F4F6",
            height=26,
            width=165,
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        self.seg_silence_level.pack(side="right")
        self.seg_silence_level.set("Sát")

        d_row = ctk.CTkFrame(c_aud, fg_color="transparent")
        d_row.pack(fill="x", padx=12, pady=(0, 8))
        self.var_denoise_on = tk.BooleanVar(value=False)
        ctk.CTkSwitch(
            d_row,
            text="Khử tiếng ồn gốc",
            variable=self.var_denoise_on,
            progress_color="#00B4D8",
            font=ctk.CTkFont(size=12),
            command=self._auto_sync_custom_queue_item,
        ).pack(side="left")

        self.seg_denoise = ctk.CTkSegmentedButton(
            d_row,
            values=["Nhẹ", "Vừa", "Mạnh"],
            command=lambda _v: self._auto_sync_custom_queue_item(),
            fg_color="#13151C",
            selected_color="#2563EB",
            unselected_color="#13151C",
            height=26,
            width=155,
            font=ctk.CTkFont(size=11),
        )
        self.seg_denoise.pack(side="right")
        self.seg_denoise.set("Vừa")

        b_top = ctk.CTkFrame(c_aud, fg_color="transparent")
        b_top.pack(fill="x", padx=12, pady=(0, 6))
        self.var_bgm_enable = tk.BooleanVar(value=False)
        ctk.CTkSwitch(
            b_top,
            text="Ghép nhạc nền",
            variable=self.var_bgm_enable,
            progress_color="#00B4D8",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._auto_sync_custom_queue_item,
        ).pack(side="left")

        ctk.CTkButton(
            b_top,
            text="🎵 File Nhạc",
            width=92,
            height=26,
            corner_radius=6,
            fg_color="#2A2F3D",
            hover_color="#373E50",
            font=ctk.CTkFont(size=11),
            command=self.choose_single_music,
        ).pack(side="right", padx=(4, 0))
        ctk.CTkButton(
            b_top,
            text="📁 Folder Nhạc",
            width=102,
            height=26,
            corner_radius=6,
            fg_color="#2A2F3D",
            hover_color="#373E50",
            font=ctk.CTkFont(size=11),
            command=self.choose_music_folder,
        ).pack(side="right")

        self.lbl_music_src = ctk.CTkLabel(
            c_aud,
            text="Chưa chọn nguồn nhạc nền",
            font=ctk.CTkFont(size=11),
            text_color="#6B7280",
            anchor="w",
        )
        self.lbl_music_src.pack(fill="x", padx=14, pady=(0, 6))

        v1 = ctk.CTkFrame(c_aud, fg_color="transparent")
        v1.pack(fill="x", padx=12, pady=2)
        ctk.CTkLabel(v1, text="Âm lượng gốc", width=95, anchor="w", font=ctk.CTkFont(size=11)).pack(
            side="left"
        )
        self.slider_orig_vol = ctk.CTkSlider(
            v1,
            from_=0,
            to=180,
            number_of_steps=180,
            progress_color="#00B4D8",
            height=16,
            command=self._on_orig_vol_changed,
        )
        self.slider_orig_vol.set(100)
        self.slider_orig_vol.pack(side="left", fill="x", expand=True, padx=6)
        self.lbl_orig_vol = ctk.CTkLabel(
            v1, text="100%", width=42, font=ctk.CTkFont(size=11, weight="bold")
        )
        self.lbl_orig_vol.pack(side="right")

        v2 = ctk.CTkFrame(c_aud, fg_color="transparent")
        v2.pack(fill="x", padx=12, pady=(2, 12))
        ctk.CTkLabel(v2, text="Âm lượng nhạc", width=95, anchor="w", font=ctk.CTkFont(size=11)).pack(
            side="left"
        )
        self.slider_bgm_vol = ctk.CTkSlider(
            v2,
            from_=0,
            to=180,
            number_of_steps=180,
            progress_color="#8B5CF6",
            height=16,
            command=self._on_bgm_vol_changed,
        )
        self.slider_bgm_vol.set(30)
        self.slider_bgm_vol.pack(side="left", fill="x", expand=True, padx=6)
        self.lbl_bgm_vol = ctk.CTkLabel(
            v2, text="30%", width=42, font=ctk.CTkFont(size=11, weight="bold")
        )
        self.lbl_bgm_vol.pack(side="right")

    def get_action_buttons(self):
        # Chỉ khóa nút Chạy Hàng Chờ & Xuất Lẻ Ngay khi đang render;
        # GIỮ MỞ nút '+ Thêm Chiến Dịch Này Vào Hàng Chờ' để người dùng thêm chiến dịch liên tục!
        return [self.btn_start_queue, self.btn_merge]

    # ==========================================================================
    # QUẢN LÝ VIDEO TRONG CHIẾN DỊCH ĐANG SOẠN & KÉO-THẢ THỨ TỰ
    # ==========================================================================
    def _build_video_item(self, path, muted=False, role="auto"):
        if path not in self.media_cache:
            self.media_cache[path] = get_media_info(path)
        info = self.media_cache[path]
        return {
            "path": path,
            "name": os.path.basename(path),
            "duration": info["duration"],
            "dur_str": format_duration_mmss(info["duration"]),
            "has_audio": info["has_audio"],
            "muted": bool(muted),
            "role": role,
        }

    def _sort_clips_by_flow_mode(self):
        if not self.video_items:
            return
        mode_key = FLOW_MODE_LABEL_TO_KEY.get(self.opt_flow_mode.get(), "speaker_first")
        hooks = [c for c in self.video_items if c.get("role") == "hook"]
        arolls = [c for c in self.video_items if c.get("role", "auto") in ("auto", "aroll")]
        brolls = [c for c in self.video_items if c.get("role") == "broll"]
        ctas = [c for c in self.video_items if c.get("role") == "cta"]

        if mode_key == "product_first":
            self.video_items = hooks + brolls + arolls + ctas
        else:
            self.video_items = hooks + arolls + brolls + ctas

        self._refresh_video_trees()
        if self.video_items:
            f0 = self.video_items[0]
            self.preview_panel.load_video_frame(f0["path"], f0["duration"], is_muted=f0["muted"])

    def _on_flow_mode_changed(self, _val=None):
        self._sort_clips_by_flow_mode()
        self._auto_sync_custom_queue_item()

    def trigger_ai_classify_clips(self, auto=False):
        if not self.video_items:
            if not auto:
                return messagebox.showwarning("Chưa có video", "Hãy tải các video vào Khung 1 trước!")
            return
        batch_event = threading.Event()
        items_snapshot = list(self.video_items)
        self._current_ai_event = batch_event
        self._current_ai_items = items_snapshot
        self.btn_ai_classify.configure(state="disabled", text="⏳ Đang phân tích...")

        def _worker():
            total = len(items_snapshot)
            n_aroll = 0
            n_broll = 0
            try:
                for idx, it in enumerate(items_snapshot):
                    if not self.app.is_processing:
                        self.app.update_status(
                            f"🤖 AI đang phân tích ({idx+1}/{total}): {it['name']}...", "#A78BFA"
                        )
                    role, _reason, self.app.whisper_cache = classify_video_clip(
                        it["path"], whisper_cache=self.app.whisper_cache
                    )
                    it["role"] = role
                    if role == "broll":
                        it["muted"] = True
                        n_broll += 1
                    else:
                        it["muted"] = False
                        n_aroll += 1
                    if not self.app.is_processing:
                        self.app.update_progress(((idx + 1) / total) * 100.0)

                def _finish_ui():
                    if self.video_items and any(x in self.video_items for x in items_snapshot):
                        self._sort_clips_by_flow_mode()
                        self._auto_sync_custom_queue_item()
                    if self._current_ai_event is batch_event:
                        self.btn_ai_classify.configure(state="normal", text="🤖 AI Phân Loại")
                    if not self.app.is_processing:
                        self.app.update_status(
                            f"✅ Đã phân loại xong: {n_aroll} Người nói • {n_broll} Sản phẩm",
                            "#10B981",
                        )

                self.app.root.after(0, _finish_ui)
            except Exception as ex:
                self.app.root.after(
                    0,
                    lambda: (
                        self.btn_ai_classify.configure(state="normal", text="🤖 AI Phân Loại")
                        if self._current_ai_event is batch_event
                        else None,
                        self.app.update_status(f"Lỗi phân loại: {ex}", "#EF4444")
                        if not self.app.is_processing
                        else None,
                    ),
                )
            finally:
                batch_event.set()

        threading.Thread(target=_worker, daemon=True).start()

    def _assign_role_to_selected_clips(self, role_label):
        role_key = ROLE_LABEL_TO_KEY.get(role_label, "auto")
        sel = [int(i) for i in self.tree_videos.selection()]
        if not sel:
            return
        for idx in sel:
            if 0 <= idx < len(self.video_items):
                self.video_items[idx]["role"] = role_key
                if role_key == "broll":
                    self.video_items[idx]["muted"] = True
        self._refresh_video_trees(keep_selected_idx=sel[0])
        self._auto_sync_custom_queue_item()

    def _on_select_flow_preset(self, preset_name):
        pdata = get_flow_preset_data(preset_name)
        if not pdata:
            return
        cur_snap = self._capture_ui_settings_snapshot()
        # Trộn các trường từ Flow Mẫu vào snapshot hiện tại (giữ nguyên nguồn nhạc nếu mẫu không ghi đè)
        for k in ("aspect_name", "speed", "smart_flow", "text_items"):
            if k in pdata:
                cur_snap[k] = copy.deepcopy(pdata[k])
        for section in ("silence", "denoise", "merge_opts", "vietsub", "bgm"):
            if section in pdata and isinstance(pdata[section], dict):
                cur_snap[section].update(copy.deepcopy(pdata[section]))
        self._apply_settings_snapshot_to_ui(cur_snap, clips_list=None)
        self.app.update_status(f"Đã áp dụng Flow Mẫu: {preset_name}", "#10B981")
        self._auto_sync_custom_queue_item()

    def _save_current_as_flow_preset(self):
        dlg = ctk.CTkInputDialog(
            text="Nhập tên cho Flow Mẫu mới (VD: Flow Gốm TikTok):",
            title="💾 Lưu Flow Edit Mẫu",
        )
        name = dlg.get_input()
        if not name or not name.strip():
            return
        name = name.strip()
        snap = self._capture_ui_settings_snapshot()
        save_user_flow_preset(name, snap)
        self.opt_flow_preset.configure(values=get_all_flow_preset_names())
        self.opt_flow_preset.set(name)
        self.app.update_status(f"Đã lưu Flow Mẫu '{name}' thành công!", "#10B981")

    def _refresh_video_trees(self, keep_selected_idx=None):
        self.tree_videos.delete(*self.tree_videos.get_children())
        self.tree_mute.delete(*self.tree_mute.get_children())

        total_dur = 0.0
        for idx, it in enumerate(self.video_items):
            iid = str(idx)
            total_dur += it["duration"]
            aud_txt = "🔇 Tắt" if it["muted"] else ("🔊 Bật" if it["has_audio"] else "Không")
            role_txt = ROLE_KEY_TO_LABEL.get(it.get("role", "auto"), "Tự động")
            self.tree_videos.insert(
                "",
                tk.END,
                iid=iid,
                values=(f"{idx+1:02d}", it["name"], it["dur_str"], role_txt, aud_txt),
            )
            chk_txt = "☑ 🔇 Đã tắt tiếng" if it["muted"] else "☐ 🔊 Đang bật"
            self.tree_mute.insert(
                "",
                tk.END,
                iid=iid,
                values=(chk_txt, f"{idx+1:02d}. {it['name']}"),
            )

        spd = SPEED_SEG_TO_VAL.get(self.seg_speed.get(), 1.0) if hasattr(self, "seg_speed") else 1.0
        eff_dur = total_dur / spd if spd > 0 else total_dur
        if abs(spd - 1.0) > 0.01 and len(self.video_items) > 0:
            self.lbl_count.configure(
                text=f"{len(self.video_items)} video • {format_duration_mmss(total_dur)} (x{spd:g} → {format_duration_mmss(eff_dur)})"
            )
        else:
            self.lbl_count.configure(
                text=f"{len(self.video_items)} video • {format_duration_mmss(total_dur)}"
            )

        if keep_selected_idx is not None and 0 <= keep_selected_idx < len(self.video_items):
            sid = str(keep_selected_idx)
            self.tree_videos.selection_set(sid)
            self.tree_videos.focus(sid)
            self.tree_videos.see(sid)

    def add_video_files(self):
        paths = filedialog.askopenfilenames(
            title="Chọn các video cho Chiến dịch hiện tại",
            filetypes=[("Video Files", "*.mp4 *.avi *.mov *.mkv *.webm *.flv *.m4v")],
        )
        if not paths:
            return
        self.active_queue_edit_idx = -1
        existing = {it["path"] for it in self.video_items}
        was_empty = len(self.video_items) == 0
        for p in paths:
            if p not in existing:
                self.video_items.append(self._build_video_item(p))
                existing.add(p)
        self._refresh_video_trees()
        if was_empty and self.video_items:
            f0 = self.video_items[0]
            self.preview_panel.load_video_frame(f0["path"], f0["duration"], is_muted=f0["muted"])
        if self.var_smart_flow.get():
            self.trigger_ai_classify_clips(auto=True)

    def add_video_folder(self):
        folder = filedialog.askdirectory(title="Chọn thư mục video cho Chiến dịch hiện tại")
        if not folder:
            return
        found = scan_videos_in_folder(folder, recursive=True)
        if not found:
            return messagebox.showinfo("Thông báo", "Không tìm thấy video nào trong thư mục này.")
        self.active_queue_edit_idx = -1
        existing = {it["path"] for it in self.video_items}
        was_empty = len(self.video_items) == 0
        for p in found:
            if p not in existing:
                self.video_items.append(self._build_video_item(p))
                existing.add(p)
        self._refresh_video_trees()
        if was_empty and self.video_items:
            f0 = self.video_items[0]
            self.preview_panel.load_video_frame(f0["path"], f0["duration"], is_muted=f0["muted"])
        if self.var_smart_flow.get():
            self.trigger_ai_classify_clips(auto=True)

    def _on_video_tree_press(self, event):
        row_id = self.tree_videos.identify_row(event.y)
        if row_id:
            idx = int(row_id)
            self._drag_row_idx = idx
            it = self.video_items[idx]
            if self.preview_panel.current_video_path != it["path"]:
                self.preview_panel.load_video_frame(
                    it["path"], it["duration"], is_muted=it["muted"]
                )
        else:
            self._drag_row_idx = None

    def _on_video_tree_drag(self, event):
        if self._drag_row_idx is None:
            return
        target_id = self.tree_videos.identify_row(event.y)
        if not target_id:
            return
        dst_idx = int(target_id)
        src_idx = self._drag_row_idx
        if dst_idx != src_idx and 0 <= src_idx < len(self.video_items) and 0 <= dst_idx < len(self.video_items):
            item = self.video_items.pop(src_idx)
            self.video_items.insert(dst_idx, item)
            self._drag_row_idx = dst_idx
            self._refresh_video_trees(keep_selected_idx=dst_idx)
            self._auto_sync_custom_queue_item()
            return "break"

    def _on_video_tree_release(self, _event):
        self._drag_row_idx = None

    def _on_video_tree_double_click(self, event):
        row_id = self.tree_videos.identify_row(event.y)
        if row_id:
            self._toggle_clip_mute_at(int(row_id))

    def _on_mute_tree_click(self, event):
        row_id = self.tree_mute.identify_row(event.y)
        if row_id:
            self._toggle_clip_mute_at(int(row_id))

    def _toggle_clip_mute_at(self, idx):
        if 0 <= idx < len(self.video_items):
            self.video_items[idx]["muted"] = not self.video_items[idx]["muted"]
            if self.preview_panel.current_video_path == self.video_items[idx]["path"]:
                self.preview_panel.set_clip_muted_live(self.video_items[idx]["muted"])
            self._refresh_video_trees(keep_selected_idx=idx)
            self._auto_sync_custom_queue_item()

    def set_all_mute(self, muted_state):
        for it in self.video_items:
            it["muted"] = bool(muted_state)
        self.preview_panel.set_clip_muted_live(bool(muted_state))
        self._refresh_video_trees()
        self._auto_sync_custom_queue_item()

    def remove_selected(self):
        sel = [int(i) for i in self.tree_videos.selection()]
        if not sel:
            return
        for idx in sorted(sel, reverse=True):
            if 0 <= idx < len(self.video_items):
                del self.video_items[idx]
        self._refresh_video_trees()
        if self.video_items:
            f0 = self.video_items[0]
            self.preview_panel.load_video_frame(f0["path"], f0["duration"], is_muted=f0["muted"])
        else:
            self.preview_panel.load_video_frame("", 0)
        self._auto_sync_custom_queue_item()

    def clear_all(self):
        self.video_items.clear()
        self.active_queue_edit_idx = -1
        self._refresh_video_trees()
        self.preview_panel.load_video_frame("", 0)

    # ==========================================================================
    # TEXT OVERLAY & VIỆT SUB
    # ==========================================================================
    def _refresh_text_listbox(self, select_idx=None):
        self.listbox_texts.delete(0, tk.END)
        for i, it in enumerate(self.text_items):
            one_line = it["text"].replace("\n", " ↵ ")
            self.listbox_texts.insert(tk.END, f" {i+1}. [{it['color_name']}] {one_line}")
        if select_idx is not None and 0 <= select_idx < len(self.text_items):
            self.listbox_texts.selection_set(select_idx)
            self.preview_panel.set_state(
                text_items=self.text_items, selected_text_idx=select_idx
            )
        else:
            self.preview_panel.set_state(text_items=self.text_items, selected_text_idx=-1)

    def add_text_overlay(self):
        raw = self.txt_overlay_input.get("1.0", "end").strip()
        if not raw:
            raw = "Nhập chữ của bạn"
            self.txt_overlay_input.delete("1.0", "end")
            self.txt_overlay_input.insert("1.0", raw)

        offset_y = min(0.82, 0.14 + len(self.text_items) * 0.11)
        self.text_items.append(
            {
                "text": raw,
                "x": 0.5,
                "y": round(offset_y, 3),
                "fontsize_pct": round(float(self.slider_txt_size.get()), 1),
                "color_name": self.opt_txt_color.get(),
                "bg_box": bool(self.var_txt_box.get()),
            }
        )
        self._refresh_text_listbox(select_idx=len(self.text_items) - 1)
        self._auto_sync_custom_queue_item()

    def _on_preview_selected_text(self, idx):
        if 0 <= idx < len(self.text_items):
            self.listbox_texts.selection_clear(0, tk.END)
            self.listbox_texts.selection_set(idx)
            self._load_text_item_to_inputs(idx)

    def _on_listbox_text_select(self, _event=None):
        sel = self.listbox_texts.curselection()
        if not sel:
            return
        idx = sel[0]
        self.preview_panel.set_state(selected_text_idx=idx)
        self._load_text_item_to_inputs(idx)

    def _load_text_item_to_inputs(self, idx):
        it = self.text_items[idx]
        self._loading_snapshot = True
        try:
            self.txt_overlay_input.delete("1.0", "end")
            self.txt_overlay_input.insert("1.0", it["text"])
            self.opt_txt_color.set(it.get("color_name", "Vàng"))
            self.slider_txt_size.set(float(it.get("fontsize_pct", 4.5)))
            self.var_txt_box.set(bool(it.get("bg_box", True)))
        finally:
            self._loading_snapshot = False

    def _on_live_edit_selected_text(self, _event=None):
        if self._loading_snapshot:
            return
        idx = self.preview_panel.selected_text_idx
        if 0 <= idx < len(self.text_items):
            self.text_items[idx]["text"] = self.txt_overlay_input.get("1.0", "end").strip()
            self.text_items[idx]["color_name"] = self.opt_txt_color.get()
            self.text_items[idx]["fontsize_pct"] = round(float(self.slider_txt_size.get()), 1)
            self.text_items[idx]["bg_box"] = bool(self.var_txt_box.get())
            self._refresh_text_listbox(select_idx=idx)
            self._auto_sync_custom_queue_item()

    def delete_selected_text(self):
        idx = self.preview_panel.selected_text_idx
        if 0 <= idx < len(self.text_items):
            del self.text_items[idx]
            nxt = min(idx, len(self.text_items) - 1) if self.text_items else None
            self._refresh_text_listbox(select_idx=nxt)
            self._auto_sync_custom_queue_item()

    def _sync_vsub_preview(self):
        self.preview_panel.set_state(
            vietsub_preview={
                "enabled": self.var_vsub_enable.get(),
                "fontsize_pct": round(float(self.slider_sub_size.get()), 1),
                "color_name": self.opt_sub_color.get(),
                "bg_box": self.var_sub_box.get(),
            }
        )
        self._auto_sync_custom_queue_item()

    def open_srt_editor(self):
        def _on_save(new_srt):
            self.custom_srt_text = new_srt
            self.var_vsub_enable.set(True)
            self.seg_vsub_mode.set("File .SRT")
            self._sync_vsub_preview()

        def _on_ai_gen(text_widget, dialog_win):
            target_vid = self.preview_panel.current_video_path
            if not target_vid and self.video_items:
                target_vid = self.video_items[0]["path"]
            if not target_vid:
                return messagebox.showwarning(
                    "Chưa có video", "Hãy chọn 1 video trước!", parent=dialog_win
                )
            self.preview_panel.stop_playback()

            def _worker():
                self.app.start_indeterminate()
                try:
                    m_key = VSUB_SEG_TO_MODE.get(self.seg_vsub_mode.get(), "auto_translate")
                    ai_m = "vi_native" if m_key == "vi_native" else "auto_translate"
                    srt_out, self.app.whisper_cache = generate_vietsub_srt(
                        target_vid,
                        mode=ai_m,
                        model_name=VSUB_MODEL_LABEL_TO_KEY.get(
                            self.opt_whisper_model.get(), "small"
                        ),
                        whisper_cache=self.app.whisper_cache,
                        status_cb=self.app.update_status,
                    )
                    self.app.stop_indeterminate()
                    if srt_out:
                        self.app.root.after(0, lambda: text_widget.delete("1.0", "end"))
                        self.app.root.after(0, lambda: text_widget.insert("1.0", srt_out))
                        self.app.update_status("AI đã tạo xong Việt Sub!", "#10B981")
                    else:
                        self.app.update_status("Không nghe thấy lời thoại trong video.", "#F59E0B")
                except Exception as ex:
                    self.app.stop_indeterminate()
                    self.app.update_status(f"Lỗi AI: {ex}", "#EF4444")

            self.app.start_thread(_worker)

        open_srt_editor_dialog(
            self.app.root,
            self.custom_srt_text,
            on_save_cb=_on_save,
            on_ai_generate_cb=_on_ai_gen,
        )

    # ==========================================================================
    # ÂM THANH & NHẠC NỀN
    # ==========================================================================
    def _on_speed_changed(self, _val=None):
        self._refresh_video_trees()
        self._auto_sync_custom_queue_item()

    def _on_orig_vol_changed(self, val):
        self.lbl_orig_vol.configure(text=f"{int(round(float(val)))}%")
        self._auto_sync_custom_queue_item()

    def _on_bgm_vol_changed(self, val):
        self.lbl_bgm_vol.configure(text=f"{int(round(float(val)))}%")
        self._auto_sync_custom_queue_item()

    def choose_music_folder(self):
        folder = filedialog.askdirectory(title="Chọn thư mục nhạc nền")
        if folder:
            tracks = scan_audio_in_folder(folder)
            if not tracks:
                return messagebox.showwarning("Cảnh báo", "Thư mục này không có file nhạc!")
            self.music_folder = folder
            self.single_music_file = ""
            self.var_bgm_enable.set(True)
            self.lbl_music_src.configure(
                text=f"📁 {os.path.basename(folder)} ({len(tracks)} bài)", text_color="#10B981"
            )
            self._auto_sync_custom_queue_item()

    def choose_single_music(self):
        path = filedialog.askopenfilename(
            filetypes=[("Audio Files", "*.mp3 *.wav *.m4a *.aac *.flac *.ogg")]
        )
        if path:
            self.single_music_file = path
            self.music_folder = ""
            self.var_bgm_enable.set(True)
            self.lbl_music_src.configure(
                text=f"🎵 {os.path.basename(path)}", text_color="#10B981"
            )
            self._auto_sync_custom_queue_item()

    def choose_output_dir(self):
        path = filedialog.askdirectory(title="Chọn thư mục lưu video xuất ra")
        if path:
            self.output_dir = path
            disp = path if len(path) <= 34 else "..." + path[-31:]
            self.lbl_out.configure(text=disp, text_color="#10B981")

    def _get_bgm_tracks(self, music_folder=None, single_file=None):
        sf = single_file if single_file is not None else self.single_music_file
        mf = music_folder if music_folder is not None else self.music_folder
        if sf and os.path.exists(sf):
            return [sf]
        if mf and os.path.isdir(mf):
            return scan_audio_in_folder(mf)
        return []

    # ==========================================================================
    # QUẢN LÝ CHIẾN DỊCH & HÀNG CHỜ KHOA HỌC (CÓ THỐNG KÊ CHI TIẾT LIVE)
    # ==========================================================================
    def _capture_ui_settings_snapshot(self):
        vmode = VSUB_SEG_TO_MODE.get(self.seg_vsub_mode.get(), "auto_translate")
        orig_ratio = round(float(self.slider_orig_vol.get()) / 100.0, 2)
        return {
            "aspect_name": self.preview_panel.aspect_name,
            "bg_color_name": "Đen",
            "vid_scale_pct": float(self.preview_panel.vid_scale_pct),
            "vid_cx": float(self.preview_panel.vid_cx),
            "vid_cy": float(self.preview_panel.vid_cy),
            "speed": SPEED_SEG_TO_VAL.get(self.seg_speed.get(), 1.0),
            "text_items": copy.deepcopy(self.text_items),
            "vietsub": {
                "enabled": bool(self.var_vsub_enable.get()),
                "source": "srt" if vmode == "srt" else "ai",
                "ai_mode": "vi_native" if vmode == "vi_native" else "auto_translate",
                "vmode_raw": vmode,
                "whisper_model": VSUB_MODEL_LABEL_TO_KEY.get(
                    self.opt_whisper_model.get(), "small"
                ),
                "srt_text": self.custom_srt_text,
                "fontsize_pct": round(float(self.slider_sub_size.get()), 1),
                "color_name": self.opt_sub_color.get(),
                "margin_v_pct": float(self.preview_panel.vietsub_preview.get("margin_v_pct", 8.0)),
                "bg_box": bool(self.var_sub_box.get()),
            },
            "silence": {
                "enabled": bool(self.var_cut_silence.get()),
                "level": self.seg_silence_level.get(),
                **SILENCE_PRESETS.get(self.seg_silence_level.get(), SILENCE_PRESETS["Sát"]),
            },
            "smart_flow": bool(self.var_smart_flow.get()),
            "smart_flow_mode": FLOW_MODE_LABEL_TO_KEY.get(
                self.opt_flow_mode.get(), "speaker_first"
            ),
            "denoise": {
                "enabled": bool(self.var_denoise_on.get()),
                "level": DENOISE_SEG_TO_KEY.get(self.seg_denoise.get(), "medium"),
                "normalize_voice": True,
            },
            "bgm": {
                "enabled": bool(self.var_bgm_enable.get()),
                "music_folder": self.music_folder,
                "single_music_file": self.single_music_file,
                "music_order": "random",
                "keep_orig": orig_ratio > 0.005,
                "orig_vol": orig_ratio,
                "bgm_vol": round(float(self.slider_bgm_vol.get()) / 100.0, 2),
                "loop_bgm": True,
                "fade_sec": 1.5,
            },
            "merge_opts": {
                "crossfade": TRANSITION_PRESETS.get(self.opt_transition.get(), "none") != "none",
                "transition": TRANSITION_PRESETS.get(self.opt_transition.get(), "none"),
                "transition_label": self.opt_transition.get(),
                "fade_sec": 0.8,
            },
            "split_opts": {"enabled": False, "segment_sec": 90.0},
        }

    def _apply_settings_snapshot_to_ui(self, snap, clips_list=None, camp_title=None):
        self._loading_snapshot = True
        try:
            if camp_title:
                self.ent_campaign_name.delete(0, "end")
                self.ent_campaign_name.insert(0, camp_title)

            if clips_list is not None:
                self.video_items = [
                    self._build_video_item(
                        c["path"], muted=c.get("muted", False), role=c.get("role", "auto")
                    )
                    for c in clips_list
                    if os.path.exists(c["path"])
                ]
                self._refresh_video_trees()
                if self.video_items:
                    f0 = self.video_items[0]
                    self.preview_panel.load_video_frame(
                        f0["path"], f0["duration"], is_muted=f0["muted"]
                    )

            self.seg_speed.set(SPEED_VAL_TO_SEG.get(float(snap.get("speed", 1.0)), "1.0x"))
            tr_label = snap.get("merge_opts", {}).get("transition_label", "Không (Nối thẳng)")
            if tr_label in TRANSITION_PRESETS:
                self.opt_transition.set(tr_label)
            else:
                self.opt_transition.set("Không (Nối thẳng)")

            self.text_items = copy.deepcopy(snap.get("text_items", []))
            self._refresh_text_listbox()

            vs = snap.get("vietsub", {})
            self.var_vsub_enable.set(bool(vs.get("enabled", False)))
            self.seg_vsub_mode.set(
                VSUB_MODE_TO_SEG.get(vs.get("vmode_raw", "vi_native"), "AI Tiếng Việt")
            )
            self.opt_whisper_model.set(
                VSUB_MODEL_KEY_TO_LABEL.get(vs.get("whisper_model", "small"), "Chuẩn (small)")
            )
            self.custom_srt_text = vs.get("srt_text", "")
            self.slider_sub_size.set(float(vs.get("fontsize_pct", 3.8)))
            self.opt_sub_color.set(vs.get("color_name", "Vàng"))
            self.var_sub_box.set(bool(vs.get("bg_box", False)))

            sil = snap.get("silence", {})
            self.var_cut_silence.set(bool(sil.get("enabled", False)))
            sil_lvl = sil.get("level", "Sát")
            if sil_lvl in SILENCE_PRESETS:
                self.seg_silence_level.set(sil_lvl)
            self.var_smart_flow.set(bool(snap.get("smart_flow", True)))
            self.opt_flow_mode.set(
                FLOW_MODE_KEY_TO_LABEL.get(
                    snap.get("smart_flow_mode", "speaker_first"), "🗣️ Người nói → Sản phẩm"
                )
            )

            den = snap.get("denoise", {})
            self.var_denoise_on.set(bool(den.get("enabled", False)))
            self.seg_denoise.set(DENOISE_KEY_TO_SEG.get(den.get("level", "medium"), "Vừa"))

            bgm = snap.get("bgm", {})
            self.var_bgm_enable.set(bool(bgm.get("enabled", False)))
            self.music_folder = bgm.get("music_folder", "")
            self.single_music_file = bgm.get("single_music_file", "")
            if self.single_music_file:
                self.lbl_music_src.configure(
                    text=f"🎵 {os.path.basename(self.single_music_file)}", text_color="#10B981"
                )
            elif self.music_folder:
                self.lbl_music_src.configure(
                    text=f"📁 {os.path.basename(self.music_folder)}", text_color="#10B981"
                )
            else:
                self.lbl_music_src.configure(text="Chưa chọn nguồn nhạc nền", text_color="#6B7280")

            orig_pct = int(round(float(bgm.get("orig_vol", 1.0)) * 100))
            bgm_pct = int(round(float(bgm.get("bgm_vol", 0.30)) * 100))
            self.slider_orig_vol.set(orig_pct)
            self.lbl_orig_vol.configure(text=f"{orig_pct}%")
            self.slider_bgm_vol.set(bgm_pct)
            self.lbl_bgm_vol.configure(text=f"{bgm_pct}%")

            self.preview_panel.set_state(
                aspect_name=snap.get("aspect_name", "TikTok (9:16 - Dọc)"),
                vid_scale_pct=float(snap.get("vid_scale_pct", 100.0)),
                vid_cx=float(snap.get("vid_cx", 0.5)),
                vid_cy=float(snap.get("vid_cy", 0.5)),
                text_items=self.text_items,
                vietsub_preview={
                    "enabled": self.var_vsub_enable.get(),
                    "fontsize_pct": float(self.slider_sub_size.get()),
                    "color_name": self.opt_sub_color.get(),
                    "margin_v_pct": float(vs.get("margin_v_pct", 8.0)),
                    "bg_box": self.var_sub_box.get(),
                },
            )
        finally:
            self._loading_snapshot = False

    def add_campaign_to_queue(self):
        """
        Đóng gói toàn bộ các video đang tải ở Khung 1 thành 1 Chiến dịch hoàn chỉnh
        và thêm vào Hàng chờ bên dưới (hỗ trợ thêm mới ngay cả khi Hàng chờ đang chạy!).
        """
        if not self.video_items:
            return messagebox.showwarning(
                "Chiến dịch trống",
                "Hãy bấm '+ Tải Video' hoặc '+ Tải Folder' ở khung trên để nạp video vào Chiến dịch trước!",
            )
        if self.var_bgm_enable.get() and not self._get_bgm_tracks():
            return messagebox.showwarning(
                "Thiếu nhạc nền",
                "Bạn đang bật 'Ghép nhạc nền', vui lòng chọn File Nhạc hoặc Folder Nhạc trước khi thêm Chiến dịch!",
            )

        snap = self._capture_ui_settings_snapshot()
        clips = [
            {"path": it["path"], "muted": it["muted"], "role": it.get("role", "auto")}
            for it in self.video_items
        ]
        total_dur = sum(it["duration"] for it in self.video_items)
        dur_str = format_duration_mmss(total_dur)

        raw_name = self.ent_campaign_name.get().strip()
        if not raw_name:
            raw_name = f"Chiến dịch #{self.campaign_counter:02d}"

        camp_mode = self.seg_camp_mode.get()  # "Ghép chung" | "Xuất rời"
        job_mode = "merge" if (camp_mode == "Ghép chung" and len(clips) > 1) else (
            "batch_single" if camp_mode == "Xuất rời" else "single"
        )

        waiting_ai = self._current_ai_event is not None and not self._current_ai_event.is_set()
        self.render_queue.append(
            {
                "id": generate_uid(),
                "title": raw_name,
                "camp_mode": job_mode,
                "clips": clips,
                "detail_str": f"{len(clips)} video • {dur_str}",
                "config": copy.deepcopy(snap),
                "status": "pending",
                "error_msg": "",
                "ai_event": self._current_ai_event if waiting_ai else None,
                "ai_source_items": list(self.video_items) if waiting_ai else None,
                "flow_mode": self.combo_flow_mode.get() if self.var_smart_flow.get() else "",
            }
        )

        # Tự động tăng mã Chiến dịch tiếp theo và dọn bảng video Khung 1 để người dùng nạp Chiến dịch mới ngay
        self.campaign_counter += 1
        self.active_queue_edit_idx = -1
        self.preview_panel.stop_playback()
        self.video_items.clear()
        self._refresh_video_trees()
        self.preview_panel.load_video_frame("", 0)
        self.ent_campaign_name.delete(0, "end")
        self.ent_campaign_name.insert(0, f"Chiến dịch #{self.campaign_counter:02d}")

        self._refresh_queue_tree()
        if self.render_queue:
            self.tree_queue.see(str(len(self.render_queue) - 1))
        self.app.root.update_idletasks()
        waiting_cnt = sum(1 for q in self.render_queue if q["status"] == "pending")
        self.app.update_status(
            f"Đã thêm '{raw_name}' ({len(clips)} video) vào Hàng chờ! Hiện có {waiting_cnt} chiến dịch đang chờ chạy.",
            "#10B981",
        )

    def _update_queue_stats_bar(self):
        total = len(self.render_queue)
        waiting = sum(1 for q in self.render_queue if q["status"] == "pending")
        running = sum(1 for q in self.render_queue if q["status"] == "running")
        done = sum(1 for q in self.render_queue if q["status"] == "done")

        self.lbl_q_total.configure(text=f"📋 Tổng: {total}")
        self.lbl_q_waiting.configure(text=f"⏳ Đang chờ chạy: {waiting}")
        self.lbl_q_running.configure(text=f"⚙️ Đang chạy: {running}")
        self.lbl_q_done.configure(text=f"✅ Xong: {done}")

        if total > 0:
            self.queue_overall_bar.set(done / float(total))
        else:
            self.queue_overall_bar.set(0)

    def _refresh_queue_tree(self, keep_idx=None):
        self.tree_queue.delete(*self.tree_queue.get_children())
        st_map = {
            "pending": "⏳ Đang chờ",
            "running": "⚙️ Đang chạy...",
            "done": "✅ Hoàn thành",
            "error": "❌ Lỗi",
        }
        for idx, q in enumerate(self.render_queue):
            mode_tag = "Ghép" if q["camp_mode"] == "merge" else "Rời"
            if q["status"] == "running":
                pct_val = int(round(q.get("pct", 0.0)))
                st_str = f"⚙️ {pct_val}%"
            elif q["status"] == "error":
                st_str = "❌ Lỗi (Bỏ qua)"
            else:
                st_str = st_map.get(q["status"], q["status"])
            self.tree_queue.insert(
                "",
                tk.END,
                iid=str(idx),
                values=(
                    f"{idx+1:02d}",
                    q["title"],
                    f"{q['detail_str']} ({mode_tag})",
                    st_str,
                ),
            )
        if keep_idx is not None and 0 <= keep_idx < len(self.render_queue):
            self._suppress_queue_select = True
            self.tree_queue.selection_set(str(keep_idx))
            self.tree_queue.see(str(keep_idx))
            self.app.root.after_idle(lambda: setattr(self, "_suppress_queue_select", False))
        self._update_queue_stats_bar()

    def _on_toggle_queue_mode(self):
        if self.var_queue_shared.get():
            self.app.update_status(
                "Chế độ Đè chung cài đặt: Mọi chiến dịch đang chờ sẽ dùng chung cài đặt hiện tại ở cột phải.",
                "#38BDF8",
            )
        else:
            self.app.update_status(
                "Chế độ Riêng từng chiến dịch: Mỗi chiến dịch giữ nguyên thiết lập riêng lúc bạn bấm Thêm.",
                "#10B981",
            )

    def _on_queue_select(self, _event=None):
        if self._suppress_queue_select:
            return
        sel = self.tree_queue.selection()
        if not sel:
            return
        idx = int(sel[0])
        if not (0 <= idx < len(self.render_queue)):
            return
        q_item = self.render_queue[idx]

        if q_item.get("error_msg"):
            self.app.update_status(f"Chi tiết lỗi {q_item['title']}: {q_item['error_msg']}", "#EF4444")

        # Nếu hàng chờ đang chạy thì không ghi đè vùng soạn thảo chiến dịch mới của người dùng
        if self.app.is_processing:
            return

        if idx == self.active_queue_edit_idx:
            return
        if not self.var_queue_shared.get() and 0 <= self.active_queue_edit_idx < len(self.render_queue):
            self._save_ui_into_queue_idx(self.active_queue_edit_idx)

        self.active_queue_edit_idx = idx
        self._apply_settings_snapshot_to_ui(
            q_item["config"], clips_list=q_item["clips"], camp_title=q_item["title"]
        )
        self.app.update_status(
            f"Đang xem/chỉnh sửa '{q_item['title']}' ({q_item['detail_str']})",
            "#38BDF8",
        )

    def _save_ui_into_queue_idx(self, idx):
        if 0 <= idx < len(self.render_queue) and self.render_queue[idx]["status"] != "running":
            self.render_queue[idx]["config"] = self._capture_ui_settings_snapshot()
            if self.video_items:
                self.render_queue[idx]["clips"] = [
                    {"path": it["path"], "muted": it["muted"], "role": it.get("role", "auto")}
                    for it in self.video_items
                ]

    def _auto_sync_custom_queue_item(self, *_args):
        if self._loading_snapshot or self.var_queue_shared.get() or self.app.is_processing:
            return
        if 0 <= self.active_queue_edit_idx < len(self.render_queue):
            self._save_ui_into_queue_idx(self.active_queue_edit_idx)

    def remove_or_clear_queue(self):
        sel = self.tree_queue.selection()
        if sel:
            idx = int(sel[0])
            if 0 <= idx < len(self.render_queue):
                if self.render_queue[idx]["status"] == "running":
                    return messagebox.showwarning("Đang chạy", "Không thể xóa chiến dịch đang render!")
                del self.render_queue[idx]
                self.active_queue_edit_idx = -1
                self._refresh_queue_tree()
        elif self.render_queue:
            if any(q["status"] == "running" for q in self.render_queue):
                # Chỉ xóa các mục đã xong hoặc đang chờ, giữ mục đang chạy
                self.render_queue = [q for q in self.render_queue if q["status"] == "running"]
                self._refresh_queue_tree()
            elif messagebox.askyesno("Làm trống hàng chờ", "Xóa toàn bộ các chiến dịch trong Hàng chờ?"):
                self.render_queue.clear()
                self.active_queue_edit_idx = -1
                self._refresh_queue_tree()

    def request_stop_queue(self):
        if self.app.is_processing:
            self.stop_queue_requested = True
            self.app.update_status(
                "Đã nhận lệnh dừng: Sẽ dừng ngay sau khi hoàn tất chiến dịch hiện tại...",
                "#F59E0B",
            )

    def _pick_next_bgm_track(self, tracks):
        """Luân chuyển ngẫu nhiên các bài nhạc trong folder, không lặp lại bài vừa dùng cho đến khi hết vòng."""
        if not tracks:
            return ""
        if len(tracks) == 1:
            self._last_bgm_picked = tracks[0]
            return tracks[0]

        valid_set = set(tracks)
        self._bgm_shuffle_pool = [p for p in self._bgm_shuffle_pool if p in valid_set]
        if not self._bgm_shuffle_pool:
            pool = list(tracks)
            random.shuffle(pool)
            if pool[0] == self._last_bgm_picked and len(pool) > 1:
                pool.append(pool.pop(0))
            self._bgm_shuffle_pool = pool

        chosen = self._bgm_shuffle_pool.pop(0)
        self._last_bgm_picked = chosen
        return chosen

    def _build_executable_job_dict(self, job_type, clips, title, snap):
        bgm_cfg = copy.deepcopy(snap["bgm"])
        bgm_path = ""
        if bgm_cfg.get("enabled"):
            tracks = self._get_bgm_tracks(
                music_folder=bgm_cfg.get("music_folder"),
                single_file=bgm_cfg.get("single_music_file"),
            )
            if not tracks:
                raise ValueError("Đã bật Ghép nhạc nền nhưng chưa chọn File hoặc Folder nhạc!")
            bgm_path = self._pick_next_bgm_track(tracks)
        bgm_cfg["bgm_path"] = bgm_path

        clean_name = os.path.splitext(title)[0]
        return {
            "job_type": job_type,
            "job_name": clean_name,
            "clips": clips,
            "output_dir": self.output_dir,
            "aspect_name": snap["aspect_name"],
            "bg_color_name": snap["bg_color_name"],
            "vid_scale_pct": snap["vid_scale_pct"],
            "vid_cx": snap["vid_cx"],
            "vid_cy": snap["vid_cy"],
            "speed": snap.get("speed", 1.0),
            "text_items": snap["text_items"],
            "vietsub": snap["vietsub"],
            "silence": snap["silence"],
            "smart_flow": snap.get("smart_flow", True),
            "smart_flow_mode": snap.get("smart_flow_mode", "speaker_first"),
            "denoise": snap["denoise"],
            "bgm": bgm_cfg,
            "merge_opts": snap["merge_opts"],
            "split_opts": snap["split_opts"],
        }

    def trigger_render_queue(self):
        # Nếu người dùng đang có video ở Khung 1 mà chưa bấm Thêm vào Hàng chờ -> hỏi hoặc tự thêm luôn nếu hàng chờ trống!
        if not self.render_queue and self.video_items:
            self.add_campaign_to_queue()

        if not self.render_queue:
            return messagebox.showwarning(
                "Hàng chờ trống",
                "Hãy tải video vào Chiến dịch ở khung trên rồi bấm '➕ THÊM CHIẾN DỊCH NÀY VÀO HÀNG CHỜ'!",
            )
        if not self.output_dir:
            self.choose_output_dir()
            if not self.output_dir:
                return

        if self.var_queue_shared.get() and self.var_bgm_enable.get() and not self._get_bgm_tracks():
            return messagebox.showwarning(
                "Thiếu nhạc nền", "Vui lòng chọn File hoặc Folder nhạc nền trước khi chạy!"
            )

        self.preview_panel.stop_playback()

        if not self.var_queue_shared.get() and 0 <= self.active_queue_edit_idx < len(self.render_queue):
            self._save_ui_into_queue_idx(self.active_queue_edit_idx)
        self.active_queue_edit_idx = -1

        # Nếu tất cả đã xong (hoặc lỗi), đặt lại các mục chưa xong / toàn bộ để chạy
        pending = [q for q in self.render_queue if q["status"] in ("pending", "error")]
        if not pending:
            for q in self.render_queue:
                q["status"] = "pending"
                q["error_msg"] = ""
        else:
            for q in self.render_queue:
                if q["status"] == "error":
                    q["status"] = "pending"
                    q["error_msg"] = ""
        self._refresh_queue_tree()

        self.stop_queue_requested = False
        self.app.start_thread(self._run_dynamic_campaign_queue_worker)

    def _run_dynamic_campaign_queue_worker(self):
        """
        Vòng lặp Hàng chờ Chiến dịch thông minh (Dynamic Queue):
        Chạy lần lượt từng Chiến dịch. Nếu trong lúc đang chạy mà người dùng tiếp tục
        thêm Chiến dịch mới vào Hàng chờ, hệ thống sẽ tự động cuốn chiếu chạy tiếp luôn!
        """
        done_in_run = 0
        err_msgs = []

        while not self.stop_queue_requested:
            next_idx = -1
            for i, q in enumerate(self.render_queue):
                if q["status"] == "pending":
                    next_idx = i
                    break

            if next_idx == -1:
                break

            q_item = self.render_queue[next_idx]
            q_item["status"] = "running"
            q_item["pct"] = 0.0
            q_item["error_msg"] = ""
            ai_evt = q_item.get("ai_event")
            if ai_evt is not None and not ai_evt.is_set():
                self.app.root.after(
                    0,
                    lambda t=q_item["title"]: (
                        self.lbl_active_camp_pct.configure(
                            text=f"🤖 Đang đợi AI phân loại: {t}...", text_color="#A78BFA"
                        ),
                        self.app.update_status(
                            f"⏳ Đang đợi AI phân loại xong cho '{t}' rồi mới ghép...", "#A78BFA"
                        ),
                    ),
                )
                ai_evt.wait()
                if self.stop_queue_requested:
                    q_item["status"] = "pending"
                    break
            src_items = q_item.get("ai_source_items")
            if src_items:
                role_map = {
                    it["path"]: (it.get("role", "aroll"), it.get("muted", False))
                    for it in src_items
                }
                for c in q_item["clips"]:
                    if c["path"] in role_map:
                        c["role"], c["muted"] = role_map[c["path"]]
                flow_mode = q_item.get("flow_mode", "")
                arolls = [c for c in q_item["clips"] if c.get("role") == "aroll"]
                brolls = [c for c in q_item["clips"] if c.get("role") != "aroll"]
                if "Sản phẩm → Người nói" in flow_mode:
                    q_item["clips"] = brolls + arolls
                elif "Xen kẽ" in flow_mode:
                    merged = []
                    for i in range(max(len(arolls), len(brolls))):
                        if i < len(arolls):
                            merged.append(arolls[i])
                        if i < len(brolls):
                            merged.append(brolls[i])
                    q_item["clips"] = merged
                elif flow_mode:
                    q_item["clips"] = arolls + brolls
                q_item["ai_source_items"] = None
                q_item["ai_event"] = None
            self.app.root.after(0, lambda idx=next_idx: self._refresh_queue_tree(keep_idx=idx))
            self.app.root.after(
                0,
                lambda t=q_item["title"]: (
                    self.lbl_active_camp_pct.configure(text=f"Đang chạy: {t}", text_color="#38BDF8"),
                    self.lbl_active_camp_num.configure(text="0%"),
                    self.camp_progress_bar.set(0),
                ),
            )

            def _update_camp_pct(pct_val, idx=next_idx, title=q_item["title"]):
                pct_val = max(0.0, min(100.0, float(pct_val)))
                q_item["pct"] = pct_val
                self.app.update_progress(pct_val)

                def _ui_sync():
                    self.camp_progress_bar.set(pct_val / 100.0)
                    self.lbl_active_camp_num.configure(text=f"{int(round(pct_val))}%")
                    self.lbl_active_camp_pct.configure(text=f"Đang chạy: {title}")
                    if self.tree_queue.exists(str(idx)):
                        cur_vals = list(self.tree_queue.item(str(idx), "values"))
                        if len(cur_vals) >= 4:
                            cur_vals[3] = f"⚙️ {int(round(pct_val))}%"
                            self.tree_queue.item(str(idx), values=cur_vals)

                self.app.root.after(0, _ui_sync)

            try:
                use_snap = (
                    self._capture_ui_settings_snapshot()
                    if self.var_queue_shared.get()
                    else q_item["config"]
                )
                waiting_rem = sum(1 for x in self.render_queue if x["status"] == "pending")
                self.app.update_status(
                    f"Đang chạy '{q_item['title']}' ({q_item['detail_str']}) • Còn {waiting_rem} chiến dịch đang chờ...",
                    "#38BDF8",
                )

                if q_item["camp_mode"] == "batch_single":
                    n_sub = len(q_item["clips"])
                    for s_i, single_clip in enumerate(q_item["clips"]):
                        if self.stop_queue_requested:
                            break
                        sub_title = f"{q_item['title']}_Vid{s_i+1:02d}"
                        job_dict = self._build_executable_job_dict(
                            job_type="single",
                            clips=[single_clip],
                            title=sub_title,
                            snap=use_snap,
                        )
                        _, self.app.whisper_cache = execute_render_job(
                            job_dict,
                            whisper_cache=self.app.whisper_cache,
                            status_cb=self.app.update_status,
                            progress_cb=lambda p, si=s_i, ns=n_sub: _update_camp_pct(
                                ((si + p / 100.0) / ns) * 100.0
                            ),
                        )
                else:
                    j_type = "merge" if len(q_item["clips"]) > 1 else "single"
                    job_dict = self._build_executable_job_dict(
                        job_type=j_type,
                        clips=q_item["clips"],
                        title=q_item["title"],
                        snap=use_snap,
                    )
                    _, self.app.whisper_cache = execute_render_job(
                        job_dict,
                        whisper_cache=self.app.whisper_cache,
                        status_cb=self.app.update_status,
                        progress_cb=_update_camp_pct,
                    )

                q_item["status"] = "done"
                q_item["pct"] = 100.0
                done_in_run += 1
            except Exception as ex:
                # Chiến dịch lỗi -> tự động bỏ qua và chạy tiếp chiến dịch kế tiếp, KHÔNG dừng lại!
                q_item["status"] = "error"
                q_item["error_msg"] = str(ex)
                err_msgs.append(f"• {q_item['title']}: {ex}")
                self.app.update_status(
                    f"⚠️ Lỗi '{q_item['title']}' — Tự động bỏ qua, chuyển sang chiến dịch kế tiếp...",
                    "#F59E0B",
                )

            self.app.root.after(0, self._refresh_queue_tree)

        self.app.root.after(
            0,
            lambda: (
                self.lbl_active_camp_pct.configure(text="Đã hoàn tất phiên chạy hàng chờ", text_color="#10B981"),
                self.lbl_active_camp_num.configure(text="100%"),
                self.camp_progress_bar.set(1.0),
            ),
        )

        total_done = sum(1 for q in self.render_queue if q["status"] == "done")
        total_all = len(self.render_queue)

        if self.stop_queue_requested:
            self.app.update_status(
                f"Đã tạm dừng hàng chờ ({total_done}/{total_all} chiến dịch hoàn tất).",
                "#F59E0B",
            )
        else:
            self.app.update_status(
                f"Hoàn tất toàn bộ Hàng chờ: {total_done}/{total_all} chiến dịch thành công!",
                "#10B981",
            )
            summary = f"Đã chạy xong Hàng Chờ Chiến Dịch!\nHoàn thành: {total_done}/{total_all} chiến dịch."
            if err_msgs:
                summary += "\n\nChi tiết lỗi:\n" + "\n".join(err_msgs[:5])
            self.app.root.after(0, lambda m=summary: messagebox.showinfo("Hoàn Tất Hàng Chờ", m))
            self.app.root.after(0, lambda: os.startfile(self.output_dir))

    def trigger_direct_merge(self):
        if not self.video_items:
            return messagebox.showwarning("Chưa có video", "Hãy tải video vào Chiến dịch ở trên trước!")
        if not self.output_dir:
            self.choose_output_dir()
            if not self.output_dir:
                return
        if self.var_bgm_enable.get() and not self._get_bgm_tracks():
            return messagebox.showwarning("Thiếu nhạc nền", "Vui lòng chọn File hoặc Folder nhạc nền!")

        self.preview_panel.stop_playback()
        snap = self._capture_ui_settings_snapshot()
        clips = [
            {"path": it["path"], "muted": it["muted"], "role": it.get("role", "auto")}
            for it in self.video_items
        ]
        jtype = "merge" if len(clips) > 1 else "single"
        jtitle = self.ent_campaign_name.get().strip() or "ChienDich"

        def _worker():
            try:
                job = self._build_executable_job_dict(jtype, clips, jtitle, snap)
                outs, self.app.whisper_cache = execute_render_job(
                    job,
                    whisper_cache=self.app.whisper_cache,
                    status_cb=self.app.update_status,
                    progress_cb=self.app.update_progress,
                )
                self.app.update_status(f"Đã xuất xong: {os.path.basename(outs[0])}", "#10B981")
                self.app.root.after(
                    0,
                    lambda: messagebox.showinfo("Thành Công", f"Đã xuất Chiến dịch:\n{outs[0]}"),
                )
                self.app.root.after(0, lambda: os.startfile(self.output_dir))
            except Exception as ex:
                self.app.update_status(f"Lỗi: {ex}", "#EF4444")
                self.app.root.after(0, lambda err=str(ex): messagebox.showerror("Lỗi", err))

        self.app.start_thread(_worker)
