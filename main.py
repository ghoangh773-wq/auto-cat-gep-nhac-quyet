import os
import sys
import threading

if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")
import tkinter as tk
from tkinter import filedialog, messagebox
import customtkinter as ctk
from PIL import Image

from core.updater import (
    APP_VERSION,
    check_for_updates,
    download_and_apply_update,
    load_update_config,
    restart_application,
    save_update_config,
)
from ui.tab_cut_merge import CutMergeTab

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")


def resource_path(rel_path):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel_path)


class VideoEditorApp:
    def __init__(self, root):
        self.root = root
        self.root.title(f"Auto Video Editor Pro v{APP_VERSION} — CapCut Studio")

        icon_ico = resource_path(os.path.join("assets", "app_icon.ico"))
        if os.path.exists(icon_ico):
            try:
                self.root.iconbitmap(icon_ico)
                self.root.after(200, lambda p=icon_ico: self.root.iconbitmap(p))
            except Exception:
                pass

        sw = root.winfo_screenwidth()
        sh = root.winfo_screenheight()
        win_w = min(1380, max(1000, int(sw * 0.94)))
        win_h = min(840, max(620, int(sh * 0.88)))
        pos_x = max(0, (sw - win_w) // 2)
        pos_y = max(0, (sh - win_h) // 2 - 16)
        self.root.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
        self.root.minsize(980, 600)
        self.root.configure(fg_color="#111318")
        if sh <= 840:
            self.root.after(60, lambda: self.root.state("zoomed"))

        self.is_processing = False
        self.whisper_cache = {}
        self._indeterminate_active = False
        self._pending_update_info = None

        # Thanh Header gọn trên cùng với logo & nút sổ Kiểm tra bản cập nhật
        header = ctk.CTkFrame(root, fg_color="#181A20", corner_radius=10, height=38)
        header.pack(side="top", fill="x", padx=8, pady=(6, 0))

        logo_png = resource_path(os.path.join("assets", "app_logo.png"))
        self._header_logo_img = None
        if os.path.exists(logo_png):
            try:
                pil_logo = Image.open(logo_png)
                self._header_logo_img = ctk.CTkImage(light_image=pil_logo, dark_image=pil_logo, size=(24, 24))
            except Exception:
                self._header_logo_img = None

        ctk.CTkLabel(
            header,
            text=f"  Auto Video Editor Pro  •  v{APP_VERSION}",
            image=self._header_logo_img,
            compound="left",
            font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"),
            text_color="#E5E7EB",
        ).pack(side="left", padx=12, pady=6)

        self.btn_update_menu = ctk.CTkButton(
            header,
            text=f"🔄 Cập nhật (v{APP_VERSION}) ▾",
            height=26,
            width=185,
            corner_radius=8,
            fg_color="#252936",
            hover_color="#32384A",
            text_color="#E5E7EB",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            command=self._show_update_dropdown,
        )
        self.btn_update_menu.pack(side="right", padx=10, pady=5)

        self.btn_update_badge = ctk.CTkButton(
            header,
            text="",
            height=26,
            corner_radius=8,
            fg_color="#10B981",
            hover_color="#059669",
            text_color="#07130E",
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
            command=self._open_available_update_dialog,
        )
        # Chỉ hiện badge khi phát hiện có bản cập nhật mới

        self.main_frame = ctk.CTkFrame(root, fg_color="transparent")
        self.main_frame.pack(expand=True, fill="both", padx=6, pady=(4, 2))

        self.cut_merge_tab = CutMergeTab(self.main_frame, self)

        # Thanh trạng thái & Progress Bar mỏng hiện đại
        frame_status = ctk.CTkFrame(root, fg_color="#181A20", corner_radius=10, height=34)
        frame_status.pack(side="bottom", fill="x", padx=10, pady=(0, 6))

        self.lbl_status = ctk.CTkLabel(
            frame_status,
            text="Sẵn sàng",
            font=ctk.CTkFont(family="Segoe UI", size=12),
            text_color="#9CA3AF",
            anchor="w",
        )
        self.lbl_status.pack(side="left", padx=14, pady=5)

        self.progress_bar = ctk.CTkProgressBar(
            frame_status,
            width=280,
            height=8,
            corner_radius=4,
            fg_color="#282C37",
            progress_color="#00B4D8",
        )
        self.progress_bar.set(0)
        self.progress_bar.pack(side="right", padx=14, pady=10)

        self.root.bind("<space>", self._on_space_key)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        # Tự động kiểm tra bản cập nhật chạy ngầm sau 1.5s khi mở app
        cfg = load_update_config()
        if cfg.get("auto_check", True) and cfg.get("update_url"):
            self.root.after(1500, lambda: self.trigger_check_updates(silent=True))

    # ==========================================================================
    # HỆ THỐNG KIỂM TRA & CẬP NHẬT PHIÊN BẢN MỚI
    # ==========================================================================
    def _show_update_dropdown(self):
        menu = tk.Menu(
            self.root,
            tearoff=0,
            bg="#1F232E",
            fg="#F3F4F6",
            activebackground="#0284C7",
            activeforeground="#FFFFFF",
            font=("Segoe UI", 10),
            bd=1,
        )
        menu.add_command(
            label="🔍 Kiểm tra bản cập nhật ngay",
            command=lambda: self.trigger_check_updates(silent=False),
        )
        menu.add_command(
            label="⚙️ Cài đặt Link / File cập nhật...",
            command=self._open_update_settings_dialog,
        )
        menu.add_separator()
        menu.add_command(
            label=f"ℹ️ Phiên bản hiện tại: v{APP_VERSION}",
            command=lambda: messagebox.showinfo(
                "Thông Tin Phiên Bản",
                f"Auto Video Editor Pro — CapCut Studio\nPhiên bản hiện tại: v{APP_VERSION}",
            ),
        )
        bx = self.btn_update_menu.winfo_rootx()
        by = self.btn_update_menu.winfo_rooty() + self.btn_update_menu.winfo_height() + 2
        menu.tk_popup(bx, by)

    def trigger_check_updates(self, silent=False):
        if not silent:
            self.update_status("Đang kiểm tra bản cập nhật mới...", "#38BDF8")

        def _worker():
            res = check_for_updates()
            self.root.after(0, lambda: self._handle_update_check_result(res, silent=silent))

        threading.Thread(target=_worker, daemon=True).start()

    def _handle_update_check_result(self, res, silent=False):
        st = res.get("status")
        if st == "update_available":
            self._pending_update_info = res
            latest = res.get("latest_version", "")
            self.btn_update_badge.configure(text=f"⬆ Có bản mới v{latest}")
            self.btn_update_badge.pack(side="right", padx=(0, 6), pady=5)
            self.update_status(f"🔔 Đã có bản cập nhật mới v{latest}!", "#10B981")
            self._open_available_update_dialog()
        elif st == "up_to_date":
            if not silent:
                self.update_status(f"Bạn đang dùng phiên bản mới nhất (v{APP_VERSION}).", "#10B981")
                messagebox.showinfo(
                    "Kiểm Tra Cập Nhật",
                    f"Bạn đang sử dụng phiên bản mới nhất (v{APP_VERSION})!",
                )
        elif st == "no_url":
            if not silent:
                self.update_status("Chưa cấu hình nguồn kiểm tra cập nhật.", "#F59E0B")
                if messagebox.askyesno(
                    "Chưa Cấu Hình Nguồn Cập Nhật",
                    "Chưa có Link hoặc File JSON cập nhật.\nBạn có muốn cài đặt nguồn cập nhật ngay không?",
                ):
                    self._open_update_settings_dialog()
        else:
            if not silent:
                err = res.get("message", "Không thể kết nối máy chủ cập nhật.")
                self.update_status(f"Lỗi kiểm tra cập nhật: {err}", "#EF4444")
                messagebox.showerror("Lỗi Kiểm Tra Cập Nhật", err)

    def _open_available_update_dialog(self):
        info = self._pending_update_info
        if not info:
            return
        win = ctk.CTkToplevel(self.root)
        win.title("🔔 Có Bản Cập Nhật Mới")
        win.geometry("540x430")
        win.minsize(480, 380)
        win.configure(fg_color="#14161C")
        win.transient(self.root)
        win.lift()

        ctk.CTkLabel(
            win,
            text=f"Phiên bản mới v{info['latest_version']} đã sẵn sàng!",
            font=ctk.CTkFont(size=16, weight="bold"),
            text_color="#10B981",
        ).pack(anchor="w", padx=18, pady=(16, 4))

        ctk.CTkLabel(
            win,
            text=f"Phiên bản hiện tại: v{info['current_version']}  →  Mới: v{info['latest_version']}",
            font=ctk.CTkFont(size=12),
            text_color="#9CA3AF",
        ).pack(anchor="w", padx=18, pady=(0, 8))

        btn_row = ctk.CTkFrame(win, fg_color="transparent")
        btn_row.pack(side="bottom", fill="x", padx=18, pady=(4, 14))

        pbar = ctk.CTkProgressBar(win, height=10, fg_color="#252936", progress_color="#10B981")
        pbar.set(0)
        pbar.pack(side="bottom", fill="x", padx=18, pady=(2, 8))

        lbl_dl_status = ctk.CTkLabel(
            win,
            text="Sẵn sàng cập nhật",
            font=ctk.CTkFont(size=11),
            text_color="#9CA3AF",
        )
        lbl_dl_status.pack(side="bottom", anchor="w", padx=18, pady=(4, 2))

        tb = ctk.CTkTextbox(
            win,
            fg_color="#0D0F13",
            text_color="#E5E7EB",
            corner_radius=8,
            font=ctk.CTkFont(size=12),
        )
        tb.pack(fill="both", expand=True, padx=18, pady=6)
        tb.insert("1.0", info.get("changelog", ""))
        tb.configure(state="disabled")

        def _do_update():
            dl_url = info.get("download_url", "")
            if not dl_url:
                return messagebox.showwarning(
                    "Thiếu file tải", "Manifest chưa cung cấp 'download_url' (.zip)!", parent=win
                )
            btn_now.configure(state="disabled", text="Đang tải & cập nhật...")
            lbl_dl_status.configure(text="⏳ Đang kết nối máy chủ GitHub...", text_color="#38BDF8")

            def _dl():
                try:
                    def _on_prog(p):
                        def _ui():
                            pbar.set(p / 100.0)
                            if p < 85:
                                lbl_dl_status.configure(text=f"⏳ Đang tải bản cập nhật... {int(p)}%", text_color="#38BDF8")
                            else:
                                lbl_dl_status.configure(text=f"📦 Đang giải nén & cài đặt... {int(p)}%", text_color="#10B981")
                        self.root.after(0, _ui)

                    download_and_apply_update(
                        dl_url,
                        progress_cb=_on_prog,
                    )
                    self.root.after(
                        0,
                        lambda: (
                            messagebox.showinfo(
                                "Cập Nhật Thành Công",
                                f"Đã cập nhật lên v{info['latest_version']}!\nỨng dụng sẽ khởi động lại ngay.",
                                parent=win,
                            ),
                            restart_application(),
                        ),
                    )
                except Exception as ex:
                    self.root.after(
                        0,
                        lambda err=str(ex): (
                            btn_now.configure(state="normal", text="⬇️ Cập Nhật Ngay"),
                            messagebox.showerror("Lỗi Cập Nhật", err, parent=win),
                        ),
                    )

            threading.Thread(target=_dl, daemon=True).start()

        btn_now = ctk.CTkButton(
            btn_row,
            text="⬇️ Cập Nhật Ngay",
            height=34,
            fg_color="#10B981",
            hover_color="#059669",
            text_color="#07130E",
            font=ctk.CTkFont(weight="bold"),
            command=_do_update,
        )
        btn_now.pack(side="right", padx=(6, 0))
        ctk.CTkButton(
            btn_row,
            text="Để sau",
            width=90,
            height=34,
            fg_color="#252936",
            hover_color="#32384A",
            command=win.destroy,
        ).pack(side="right")

    def _open_update_settings_dialog(self):
        cfg = load_update_config()
        win = ctk.CTkToplevel(self.root)
        win.title("⚙️ Cài Đặt Nguồn Cập Nhật")
        win.geometry("540x240")
        win.configure(fg_color="#14161C")
        win.transient(self.root)
        win.lift()

        ctk.CTkLabel(
            win,
            text="Link URL (GitHub / Server) hoặc File version.json nội bộ:",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color="#E5E7EB",
        ).pack(anchor="w", padx=18, pady=(16, 6))

        url_row = ctk.CTkFrame(win, fg_color="transparent")
        url_row.pack(fill="x", padx=18, pady=(0, 10))
        ent_url = ctk.CTkEntry(
            url_row,
            height=32,
            fg_color="#0D0F13",
            border_color="#2E3342",
            placeholder_text="VD: https://.../version.json hoặc C:\\Updates\\version.json",
        )
        ent_url.insert(0, cfg.get("update_url", ""))
        ent_url.pack(side="left", fill="x", expand=True, padx=(0, 6))

        def _browse_json():
            fp = filedialog.askopenfilename(
                parent=win, filetypes=[("JSON Manifest", "*.json"), ("All Files", "*.*")]
            )
            if fp:
                ent_url.delete(0, "end")
                ent_url.insert(0, fp)

        ctk.CTkButton(
            url_row, text="Chọn File", width=85, height=32, fg_color="#252936", command=_browse_json
        ).pack(side="right")

        var_auto = tk.BooleanVar(value=bool(cfg.get("auto_check", True)))
        ctk.CTkSwitch(
            win,
            text="Tự động kiểm tra bản cập nhật mỗi khi mở phần mềm",
            variable=var_auto,
            progress_color="#00B4D8",
        ).pack(anchor="w", padx=18, pady=(0, 14))

        bot = ctk.CTkFrame(win, fg_color="transparent")
        bot.pack(fill="x", padx=18, pady=(0, 14))

        def _save_and_check():
            new_cfg = {
                "update_url": ent_url.get().strip(),
                "auto_check": bool(var_auto.get()),
            }
            save_update_config(new_cfg)
            win.destroy()
            if new_cfg["update_url"]:
                self.trigger_check_updates(silent=False)

        ctk.CTkButton(
            bot,
            text="Lưu & Kiểm Tra Ngay",
            height=34,
            fg_color="#00B4D8",
            text_color="#0B0C10",
            font=ctk.CTkFont(weight="bold"),
            command=_save_and_check,
        ).pack(side="right", padx=(6, 0))
        ctk.CTkButton(
            bot, text="Hủy", width=80, height=34, fg_color="#252936", command=win.destroy
        ).pack(side="right")

    # ==========================================================================
    # PHÍM TẮT, THANH TRẠNG THÁI & LUỒNG XỬ LÝ
    # ==========================================================================
    def _on_space_key(self, event):
        w_cls = event.widget.winfo_class()
        if w_cls in ("Text", "Entry"):
            return
        self.cut_merge_tab.preview_panel.toggle_play()

    def _on_close(self):
        try:
            self.cut_merge_tab.preview_panel.shutdown()
        except Exception:
            pass
        self.root.destroy()

    def update_progress(self, percent):
        val = max(0.0, min(1.0, float(percent) / 100.0))
        self.root.after(0, lambda: self.progress_bar.set(val))

    def start_indeterminate(self):
        self._indeterminate_active = True
        self.root.after(0, lambda: self.progress_bar.configure(mode="indeterminate"))
        self.root.after(0, self.progress_bar.start)

    def stop_indeterminate(self):
        self._indeterminate_active = False
        self.root.after(0, self.progress_bar.stop)
        self.root.after(0, lambda: self.progress_bar.configure(mode="determinate"))
        self.root.after(0, lambda: self.progress_bar.set(0))

    def update_status(self, text, color="#38BDF8"):
        color_map = {
            "blue": "#38BDF8",
            "orange": "#F59E0B",
            "green": "#10B981",
            "red": "#EF4444",
        }
        hex_c = color_map.get(color, color)
        self.root.after(0, lambda: self.lbl_status.configure(text=text, text_color=hex_c))

    def start_thread(self, target_function):
        if self.is_processing:
            return
        self.is_processing = True
        self.progress_bar.set(0)
        btns = self.cut_merge_tab.get_action_buttons()
        for b in btns:
            b.configure(state="disabled")

        def run():
            try:
                target_function()
            finally:
                self.is_processing = False
                self.root.after(0, lambda: self.progress_bar.set(1.0))
                for b in btns:
                    self.root.after(0, lambda btn=b: btn.configure(state="normal"))

        threading.Thread(target=run, daemon=True).start()


if __name__ == "__main__":
    root = ctk.CTk()
    app = VideoEditorApp(root)
    root.mainloop()
