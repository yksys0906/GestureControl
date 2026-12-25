import json
import math
import os
import time
import tkinter as tk
from tkinter import messagebox

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageFilter, ImageTk


def hex_to_rgba(hex_color, alpha=255):
    hex_color = hex_color.lstrip("#")
    return (
        int(hex_color[0:2], 16),
        int(hex_color[2:4], 16),
        int(hex_color[4:6], 16),
        alpha,
    )


def load_json_safe(filename, fallback):
    base_dir = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(base_dir, filename)
    if not os.path.exists(path):
        return fallback
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else fallback
    except Exception as e:
        print(f"Ошибка чтения {filename}:", e)
        return fallback


class MockScenario:
    def __init__(self, sc_id, title, subtitle, hint):
        self.id = sc_id
        self.title = title
        self.subtitle = subtitle
        self.hint = hint


def build_preview_scenarios():
    return [
        MockScenario(
            "sign_words_db",
            "Переводчик жестов (35+ слов)",
            "JSON DB • COMBO GESTURES • 30+ WORDS",
            "Собирает длинные фразы из help.json: базовые жесты и связки из 2 жестов",
        ),
        MockScenario(
            "mouse",
            "Мышь пальцем",
            "1 FINGER: MOVE • PINCH: L-CLICK • V: R-CLICK",
            "Указательный палец — курсор, щипок — левый клик, V — правый клик, ладонь — пауза",
        ),
        MockScenario(
            "powerpoint",
            "Управление PowerPoint",
            "FIST: OPEN+MOUSE • PALM: SLIDES • V: F5",
            "Кулак — открыть PPT и включить мышь для выбора файла, ладонь — перейти к слайдам, V — F5",
        ),
        MockScenario(
            "media",
            "Медиа / Браузер",
            "PALM: PLAY/PAUSE • 1 FINGER: VOL+ • V: VOL-",
            "Ладонь — пауза/старт, 1 палец — громче, V — тише",
        ),
        MockScenario(
            "reader",
            "Чтение PDF",
            "SWIPE L/R: PAGES • PINCH: ZOOM • V: FIND",
            "Взмах ладонью влево/вправо — страницы, щипок — зум (Ctrl+колёсо), V — поиск (Ctrl+F)",
        ),
    ]


class RippleCard(tk.Canvas):
    def __init__(self, master, scenario, is_selected, on_click, **kwargs):
        super().__init__(master, height=86, bg="#ffffff", highlightthickness=0, cursor="hand2", **kwargs)
        self.scenario = scenario
        self.is_selected = is_selected
        self.on_click = on_click

        self.ripples = []
        self.sweep_start = None
        self.sweep_duration = 0.34
        self._anim_job = None
        self._destroyed = False

        self._bg_photo = None
        self._ripple_photo = None
        self._cached_size = (0, 0, None)
        self._box = None
        self._radius = None

        self.bind("<Configure>", lambda _e: self._redraw(now=time.time()))
        self.bind("<Button-1>", self._handle_click)
        self.bind("<Destroy>", self._on_destroy, add="+")

    def _on_destroy(self, _event=None):
        self._destroyed = True
        self._cancel_anim()

    def _cancel_anim(self):
        if self._anim_job is not None:
            try:
                self.after_cancel(self._anim_job)
            except tk.TclError:
                pass
            self._anim_job = None

    def set_selected(self, selected: bool):
        if self._destroyed:
            return
        changed = self.is_selected != selected
        self.is_selected = selected
        if changed:
            self._cached_size = (0, 0, None)
            if selected:
                self.sweep_start = time.time()
            self._ensure_anim()
            self._redraw(now=time.time())

    def _handle_click(self, event):
        if self._destroyed:
            return
        w = max(1, self.winfo_width())
        h = max(1, self.winfo_height())
        max_r = math.hypot(w, h) * 0.85
        now = time.time()

        self.ripples.append((event.x, event.y, now, max_r, 0.40))
        self.ripples.append((event.x, event.y, now + 0.07, max_r * 0.75, 0.40))
        if len(self.ripples) > 6:
            self.ripples = self.ripples[-6:]

        self._ensure_anim()
        if self.on_click:
            self.on_click(self.scenario)

    def _ensure_anim(self):
        if not self._destroyed and self._anim_job is None:
            self._anim_job = self.after(16, self._tick)

    def _tick(self):
        self._anim_job = None
        if self._destroyed or not self.winfo_exists():
            return

        now = time.time()
        self.ripples = [r for r in self.ripples if (now - r[2]) < r[4]]
        sweep_active = self.sweep_start is not None and (now - self.sweep_start) < self.sweep_duration
        if not sweep_active:
            self.sweep_start = None

        self._redraw(now=now)

        if self.ripples or sweep_active:
            self._anim_job = self.after(20, self._tick)
        else:
            self._ripple_photo = None
            self.delete("wave")

    def _build_bg_image(self, w, h):
        scale = 2
        img = Image.new("RGBA", (w * scale, h * scale), (0, 0, 0, 0))
        pad_x, pad_top, pad_bot = 10 * scale, 6 * scale, 12 * scale
        radius = 26 * scale
        box = [pad_x, pad_top, w * scale - pad_x, h * scale - pad_bot]

        shadow = Image.new("RGBA", (w * scale, h * scale), (0, 0, 0, 0))
        ImageDraw.Draw(shadow).rounded_rectangle(
            [box[0], box[1] + 4 * scale, box[2], box[3] + 5 * scale],
            radius=radius,
            fill=(15, 23, 42, 34 if self.is_selected else 20),
        )
        shadow = shadow.filter(ImageFilter.GaussianBlur(6 * scale))
        img = Image.alpha_composite(img, shadow)

        bg_hex = "#eef2ff" if self.is_selected else "#ffffff"
        border_hex = "#4f46e5" if self.is_selected else "#e2e8f0"
        ImageDraw.Draw(img).rounded_rectangle(
            box,
            radius=radius,
            fill=hex_to_rgba(bg_hex, 255),
            outline=hex_to_rgba(border_hex, 255),
            width=3 if self.is_selected else 2,
        )
        return ImageTk.PhotoImage(img.resize((w, h), Image.Resampling.LANCZOS)), box, radius

    def _build_wave_overlay(self, w, h, box, radius, now):
        sw, sh = max(40, w // 2), max(30, h // 2)
        layer = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)

        for rx, ry, start, max_r, dur in self.ripples:
            if now < start:
                continue
            t = min(1.0, (now - start) / dur)
            ease = 1.0 - (1.0 - t) ** 3
            r = max(4.0, ease * max_r * 0.5)
            alpha = int((1.0 - t) * 72)
            draw.ellipse(
                [rx * 0.5 - r, ry * 0.5 - r, rx * 0.5 + r, ry * 0.5 + r],
                fill=(79, 70, 229, alpha),
            )

        if self.sweep_start is not None:
            t = min(1.0, (now - self.sweep_start) / self.sweep_duration)
            ease = 1.0 - (1.0 - t) ** 2
            band_w = sw * 0.42
            cx = -band_w + ease * (sw + band_w * 2)
            alpha = int((1.0 - abs(t * 2 - 1.0)) * 65)
            draw.rectangle([cx - band_w * 0.5, 0, cx + band_w * 0.5, sh], fill=(99, 102, 241, alpha))

        layer = layer.filter(ImageFilter.GaussianBlur(5)).resize((w, h), Image.Resampling.BILINEAR)
        mask = Image.new("L", (w * 2, h * 2), 0)
        ImageDraw.Draw(mask).rounded_rectangle(box, radius=radius, fill=255)
        mask = mask.resize((w, h), Image.Resampling.BILINEAR)
        r_alpha = layer.split()[3]
        layer.putalpha(Image.composite(r_alpha, Image.new("L", (w, h), 0), mask))
        return ImageTk.PhotoImage(layer)

    def _redraw(self, now=None):
        if self._destroyed or not self.winfo_exists():
            return
        now = time.time() if now is None else now
        w = max(80, self.winfo_width())
        h = max(60, self.winfo_height())

        key = (w, h, self.is_selected)
        if key != self._cached_size:
            self._bg_photo, self._box, self._radius = self._build_bg_image(w, h)
            self._cached_size = key

        self.delete("all")
        self.create_image(0, 0, anchor="nw", image=self._bg_photo, tags="bg")

        if (self.ripples or self.sweep_start is not None) and self._box is not None:
            self._ripple_photo = self._build_wave_overlay(w, h, self._box, self._radius, now)
            self.create_image(0, 0, anchor="nw", image=self._ripple_photo, tags="wave")

        title = self.scenario.title
        right_reserve = 104 if self.is_selected else 24
        max_chars = max(14, int((w - right_reserve - 24) / 8.5))
        if len(title) > max_chars:
            title = title[: max_chars - 1].rstrip() + "…"

        self.create_text(22, 26, anchor="w", text=title, fill="#0f172a", font=("Segoe UI", 11, "bold"), tags="content")
        if self.is_selected:
            self.create_rectangle(w - 94, 15, w - 22, 37, fill="#e0e7ff", outline="", tags="content")
            self.create_text(w - 58, 26, text="ВЫБРАН", fill="#4f46e5", font=("Segoe UI", 8, "bold"), tags="content")

        sub_color = "#4f46e5" if self.is_selected else "#64748b"
        self.create_text(22, 54, anchor="w", text=self.scenario.subtitle, fill=sub_color, font=("Segoe UI", 8, "bold"), tags="content")

        self.tag_lower("bg")
        if self.find_withtag("wave"):
            self.tag_raise("wave", "bg")
            self.tag_raise("content", "wave")
        else:
            self.tag_raise("content", "bg")


class RoundPowerButton(tk.Canvas):
    def __init__(self, master, on_click, size=270, **kwargs):
        super().__init__(master, width=size, height=size, bg="#f5f7fb", highlightthickness=0, cursor="hand2", **kwargs)
        self.size = size
        self.on_click = on_click
        self.active = False
        self.launch_progress = 0.0
        self._target_progress = 0.0
        self.ripples = []
        self._base_photo = None
        self._cached_active = None
        self._anim_job = None
        self._destroyed = False

        self.bind("<Button-1>", self._handle_click)
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._rebuild_base_image()
        self._render_static()

    def _on_destroy(self, _event=None):
        self._destroyed = True
        self._cancel_anim()

    def _cancel_anim(self):
        if self._anim_job is not None:
            try:
                self.after_cancel(self._anim_job)
            except tk.TclError:
                pass
            self._anim_job = None

    def set_active(self, active: bool):
        if self._destroyed:
            return
        self.active = active
        self._target_progress = 1.0 if active else 0.0
        self.ripples.append((self.size / 2, self.size / 2, time.time(), 92, 0.55))
        if len(self.ripples) > 5:
            self.ripples = self.ripples[-5:]
        self._ensure_anim()

    def _handle_click(self, event):
        if self._destroyed:
            return
        self.ripples.append((event.x, event.y, time.time(), 88, 0.42))
        if len(self.ripples) > 5:
            self.ripples = self.ripples[-5:]
        self._ensure_anim()
        if self.on_click:
            self.on_click()

    def _ensure_anim(self):
        if not self._destroyed and self._anim_job is None:
            self._anim_job = self.after(20, self._tick)

    def _rebuild_base_image(self):
        s = self.size
        scale = 2
        w = h = s * scale
        cx = cy = w / 2

        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        r_btn, r_outer = 92 * scale, 104 * scale

        shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(shadow).ellipse(
            [cx - r_btn, cy - r_btn + 10 * scale, cx + r_btn, cy + r_btn + 14 * scale],
            fill=(15, 23, 42, 46),
        )
        shadow = shadow.filter(ImageFilter.GaussianBlur(12 * scale))
        img = Image.alpha_composite(img, shadow)

        draw = ImageDraw.Draw(img)
        fill_hex = "#f0fdf4" if self.active else "#ffffff"
        ring_hex = "#22c55e" if self.active else "#cbd5e1"
        outer_hex = "#bbf7d0" if self.active else "#e2e8f0"
        icon_hex = "#16a34a" if self.active else "#0f172a"

        draw.ellipse([cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer], outline=hex_to_rgba(outer_hex, 255), width=3 * scale)
        draw.ellipse([cx - r_btn, cy - r_btn, cx + r_btn, cy + r_btn], fill=hex_to_rgba(fill_hex, 255), outline=hex_to_rgba(ring_hex, 255), width=4 * scale)

        ir = 28 * scale
        draw.arc([cx - ir, cy - ir + 4 * scale, cx + ir, cy + ir + 4 * scale], start=125, end=415, fill=hex_to_rgba(icon_hex, 255), width=6 * scale)
        draw.line([cx, cy - ir - 4 * scale, cx, cy - 2 * scale], fill=hex_to_rgba(icon_hex, 255), width=6 * scale)

        self._base_photo = ImageTk.PhotoImage(img.resize((s, s), Image.Resampling.LANCZOS))
        self._cached_active = self.active

    def _render_static(self):
        if self._destroyed or not self.winfo_exists():
            return
        if self._cached_active != self.active or self._base_photo is None:
            self._rebuild_base_image()
        self.delete("base")
        self.create_image(self.size // 2, self.size // 2, image=self._base_photo, tags="base")
        self.tag_lower("base")

    def _tick(self):
        self._anim_job = None
        if self._destroyed or not self.winfo_exists():
            return

        now = time.time()
        diff = self._target_progress - self.launch_progress
        self.launch_progress = self.launch_progress + diff * 0.22 if abs(diff) > 0.02 else self._target_progress
        self.ripples = [r for r in self.ripples if (now - r[2]) < r[4]]
        self._render_static()

        self.delete("fx")
        cx = cy = self.size // 2
        if self.launch_progress > 0.05:
            wave_colors = ("#4ade80", "#86efac", "#bbf7d0", "#dcfce7")
            for idx in range(2):
                phase = ((now * 0.7) + idx * 0.5) % 1.0
                wr = 96 + phase * 30
                c_idx = min(len(wave_colors) - 1, int(phase * len(wave_colors)))
                self.create_oval(cx - wr, cy - wr, cx + wr, cy + wr, outline=wave_colors[c_idx], width=2, tags="fx")

        for rx, ry, start, max_r, dur in self.ripples:
            t = min(1.0, (now - start) / dur)
            r = max(8, (1.0 - (1.0 - t) ** 2) * max_r)
            self.create_oval(rx - r, ry - r, rx + r, ry + r, outline="#a5b4fc", width=1, tags="fx")

        if self.active or self.ripples or abs(self._target_progress - self.launch_progress) > 0.02:
            self._anim_job = self.after(33, self._tick)
        else:
            self.delete("fx")


ctk.set_appearance_mode("light")
ctk.set_default_color_theme("blue")


class UIPreviewApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.config_data = load_json_safe("config.json", {})
        self.ui_schema = load_json_safe("ui_schema.json", {})

        app_cfg = self.config_data.get("app", {})
        self.title(f"{app_cfg.get('title', 'Gesture Scenarios')} — UI Preview")
        self.geometry(app_cfg.get("geometry", "1060x660"))
        min_w, min_h = app_cfg.get("min_size", [900, 580])
        self.minsize(min_w, min_h)

        self.scenarios = build_preview_scenarios()
        default_id = app_cfg.get("default_scenario", self.scenarios[0].id)
        self.selected_scenario = next((s for s in self.scenarios if s.id == default_id), self.scenarios[0])
        self.cards = []
        self.is_running = False
        self.start_timestamp = None
        self._timer_job = None

        self._build_layout()
        self._render_scenario_list()
        self._update_right_panel()
        self._tick_timer()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_layout(self):
        self.grid_columnconfigure(0, weight=0, minsize=395)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        left = ctk.CTkFrame(self, width=395, corner_radius=0, fg_color="#ffffff", border_width=1, border_color="#e2e8f0")
        left.grid(row=0, column=0, sticky="nsew")
        left.grid_propagate(False)

        ctk.CTkLabel(
            left, text="Сценарии (Preview)",
            font=ctk.CTkFont(family="Segoe UI", size=22, weight="bold"),
            text_color="#0f172a", anchor="w",
        ).pack(fill="x", padx=24, pady=(24, 12))

        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._render_scenario_list())
        ctk.CTkEntry(
            left, textvariable=self.search_var, placeholder_text="Поиск сценария...",
            height=40, corner_radius=14, fg_color="#f1f5f9", border_color="#e2e8f0",
            border_width=1, text_color="#0f172a", font=ctk.CTkFont(family="Segoe UI", size=13),
        ).pack(fill="x", padx=24, pady=(0, 14))

        self.list_container = ctk.CTkScrollableFrame(left, fg_color="transparent", corner_radius=0)
        self.list_container.pack(fill="both", expand=True, padx=12, pady=(0, 16))

        right = ctk.CTkFrame(self, corner_radius=0, fg_color="#f5f7fb")
        right.grid(row=0, column=1, sticky="nsew")
        right.grid_rowconfigure(1, weight=1)
        right.grid_columnconfigure(0, weight=1)

        top_bar = ctk.CTkFrame(right, fg_color="transparent")
        top_bar.grid(row=0, column=0, sticky="ew", padx=28, pady=(22, 0))
        ctk.CTkLabel(
            top_bar, text="UI PREVIEW • NO CAMERA",
            fg_color="#dbeafe", text_color="#1d4ed8",
            corner_radius=14, padx=14, pady=6,
            font=ctk.CTkFont(family="Segoe UI", size=11, weight="bold"),
        ).pack(side="right")

        center = ctk.CTkFrame(right, fg_color="transparent")
        center.grid(row=1, column=0, sticky="nsew")
        center.grid_columnconfigure(0, weight=1)

        self.power_btn = RoundPowerButton(center, on_click=self.toggle_preview, size=270)
        self.power_btn.grid(row=0, column=0, pady=(12, 4))

        self.status_label = ctk.CTkLabel(center, text="ОСТАНОВЛЕН", text_color="#64748b", font=ctk.CTkFont(family="Segoe UI", size=12, weight="bold"))
        self.status_label.grid(row=1, column=0, pady=(2, 2))

        self.timer_label = ctk.CTkLabel(center, text="00:00:00", text_color="#0f172a", font=ctk.CTkFont(family="Segoe UI", size=24, weight="bold"))
        self.timer_label.grid(row=2, column=0)

        self.active_title_label = ctk.CTkLabel(center, text="", text_color="#0f172a", font=ctk.CTkFont(family="Segoe UI", size=19, weight="bold"))
        self.active_title_label.grid(row=3, column=0, pady=(14, 4))

        wrap = int(self.ui_schema.get("limits", {}).get("wraplength", 470))
        self.hint_label = ctk.CTkLabel(
            center, text="", text_color="#64748b",
            font=ctk.CTkFont(family="Segoe UI", size=13),
            wraplength=wrap, justify="center", height=44,
        )
        self.hint_label.grid(row=4, column=0)

        self.action_btn = ctk.CTkButton(
            center, text="Тестовый запуск", width=240, height=46, corner_radius=23,
            fg_color="#4f46e5", hover_color="#4338ca", text_color="#ffffff",
            font=ctk.CTkFont(family="Segoe UI", size=14, weight="bold"),
            command=self.toggle_preview,
        )
        self.action_btn.grid(row=5, column=0, pady=(18, 16))

    def _render_scenario_list(self):
        for c in self.cards:
            c._cancel_anim()
        for w in self.list_container.winfo_children():
            w.destroy()
        self.cards.clear()

        query = self.search_var.get().strip().lower()
        for sc in self.scenarios:
            if query and query not in sc.title.lower() and query not in sc.hint.lower():
                continue
            card = RippleCard(self.list_container, sc, is_selected=(sc.id == self.selected_scenario.id), on_click=self.select_scenario)
            card.pack(fill="x", pady=4, padx=4)
            self.cards.append(card)

    def select_scenario(self, scenario):
        if self.is_running:
            messagebox.showinfo("Превью активно", "Остановите тест перед переключением сценария.")
            return
        self.selected_scenario = scenario
        for c in self.cards:
            c.set_selected(c.scenario.id == scenario.id)
        self._update_right_panel()

    def _update_right_panel(self):
        colors = self.ui_schema.get("colors", {})
        self.active_title_label.configure(text=self.selected_scenario.title)
        self.hint_label.configure(text=self.selected_scenario.hint)
        self.power_btn.set_active(self.is_running)

        if self.is_running:
            self.status_label.configure(text="АКТИВЕН (ТЕСТ)", text_color=colors.get("active", "#16a34a"))
            self.action_btn.configure(text="Остановить", fg_color=colors.get("stop_btn", "#dc2626"), hover_color="#b91c1c")
        else:
            self.status_label.configure(text="ОСТАНОВЛЕН", text_color=colors.get("stopped", "#64748b"))
            self.action_btn.configure(text="Тестовый запуск", fg_color=colors.get("start_btn", "#4f46e5"), hover_color="#4338ca")

    def toggle_preview(self):
        self.is_running = not self.is_running
        self.start_timestamp = time.time() if self.is_running else None
        if not self.is_running:
            self.timer_label.configure(text="00:00:00")
        self._update_right_panel()

    def _tick_timer(self):
        self._timer_job = None
        if self.is_running and self.start_timestamp is not None:
            elapsed = int(time.time() - self.start_timestamp)
            self.timer_label.configure(text=f"{elapsed // 3600:02d}:{(elapsed % 3600) // 60:02d}:{elapsed % 60:02d}")
        self._timer_job = self.after(500, self._tick_timer)

    def _on_close(self):
        if self._timer_job is not None:
            try:
                self.after_cancel(self._timer_job)
            except tk.TclError:
                pass
            self._timer_job = None
        for c in self.cards:
            c._cancel_anim()
        self.power_btn._cancel_anim()
        self.destroy()


if __name__ == "__main__":
    app = UIPreviewApp()
    app.mainloop()